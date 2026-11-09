# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/core/connection_manager.py
# PURPOSE: WebSocket ConnectionManager and TelemetryEventBus patient room registry.
# ══════════════════════════════════════════════════════════════════════════════

import asyncio
import logging
from typing import Dict, Set
from collections import defaultdict
from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """
    O(1) Connection Manager utilizing targeted patient rooms.
    Eliminates global connection scans and isolates data delivery.
    """
    def __init__(self):
        # Maps patient_id -> set of active WebSockets
        self.patient_connections: Dict[str, Set[WebSocket]] = defaultdict(set)

    async def connect_patient(self, patient_id: str, websocket: WebSocket):
        """
        Directly registers and accepts a WebSocket connection for the specified Patient ID.
        """
        self.patient_connections[patient_id].add(websocket)
        logger.info(
            f"WebSocket connection established for Patient: {patient_id}. "
            f"Active connections for this patient: {len(self.patient_connections[patient_id])}"
        )

    def disconnect_patient(self, patient_id: str, websocket: WebSocket):
        """
        Safely removes a WebSocket connection matching the specified Patient ID.
        Cleans up key allocations once all connections are closed.
        """
        if patient_id in self.patient_connections:
            self.patient_connections[patient_id].discard(websocket)
            if not self.patient_connections[patient_id]:
                del self.patient_connections[patient_id]
        logger.info(f"WebSocket connection closed for Patient: {patient_id}.")

    async def broadcast_to_patient(self, patient_id: str, message: dict):
        """
        Directly broadcasts JSON telemetry payloads to all listeners for a given Patient ID.
        Identifies and prunes stale/dead connections in real-time.
        """
        if patient_id not in self.patient_connections:
            return

        stale_connections: Set[WebSocket] = set()
        tasks = []

        # Iterate over a copied list to prevent set modification errors during runtime
        active_viewers = list(self.patient_connections[patient_id])

        for connection in active_viewers:
            async def safe_send(conn: WebSocket = connection):
                try:
                    await conn.send_json(message)
                except Exception as e:
                    logger.warning(
                        f"Failed to stream JSON to WebSocket for Patient {patient_id}: {e}"
                    )
                    stale_connections.add(conn)

            tasks.append(safe_send())

        if tasks:
            # Gather tasks concurrently; do not let single client errors abort other broadcasts
            await asyncio.gather(*tasks, return_exceptions=True)

        # Dynamic pruning: Clean up stale connections discovered during the transmission loop
        for dead_conn in stale_connections:
            self.disconnect_patient(patient_id, dead_conn)


# Global Connection Manager Instance
manager = ConnectionManager()


class EventBusBackend:
    """Interface class designed for future horizontal clustering (Redis Pub/Sub, Kafka, etc.)"""
    async def publish(self, patient_id: str, payload: dict):
        raise NotImplementedError()


class TelemetryEventBus(EventBusBackend):
    """
    Core event distribution layer managing patient streams in-memory with ultra-low latency.
    """
    def __init__(self, connection_manager: ConnectionManager):
        self.cm = connection_manager

    async def publish(self, patient_id: str, payload: dict):
        # DIRECT EVENT -> WS PUSH: Broadcast immediately
        await self.cm.broadcast_to_patient(patient_id, payload)


# Global event bus singleton mapped to our socket rooms
event_bus = TelemetryEventBus(manager)

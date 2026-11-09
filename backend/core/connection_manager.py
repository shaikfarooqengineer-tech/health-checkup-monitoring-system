"""Ordered, bounded per-viewer sends. Slow viewers reconnect and replay."""
import asyncio
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)


class Viewer:
    def __init__(self, websocket, on_closed):
        self.websocket = websocket
        self.queue = asyncio.Queue(maxsize=32)
        self.send_lock = asyncio.Lock()
        self.ready = asyncio.Event()
        self.on_closed = on_closed
        self.task = asyncio.create_task(self.run())

    async def send(self, payload):
        async with self.send_lock:
            await asyncio.wait_for(self.websocket.send_json(payload), timeout=3)

    async def run(self):
        try:
            await self.ready.wait()
            while True:
                payload = await self.queue.get()
                try:
                    await self.send(payload)
                finally:
                    self.queue.task_done()
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.close(1013)
        finally:
            self.on_closed()

    async def close(self, code=1000):
        try:
            await asyncio.wait_for(self.websocket.close(code=code), 1)
        except Exception:
            pass
        if self.task is not asyncio.current_task():
            self.task.cancel()


class ConnectionManager:
    def __init__(self):
        self.patient_connections = defaultdict(set)
        self.viewers = {}
        self.slow_disconnects = 0

    async def connect_patient(self, patient_id, websocket):
        self.patient_connections[patient_id].add(websocket)
        self.viewers[websocket] = Viewer(
            websocket, lambda: self.disconnect_patient(patient_id, websocket))

    def disconnect_patient(self, patient_id, websocket):
        self.patient_connections[patient_id].discard(websocket)
        if not self.patient_connections[patient_id]:
            self.patient_connections.pop(patient_id, None)
        viewer = self.viewers.pop(websocket, None)
        if viewer and viewer.task is not asyncio.current_task():
            viewer.task.cancel()

    async def send_to(self, websocket, message):
        viewer = self.viewers.get(websocket)
        if viewer:
            await viewer.send(message)

    def activate(self, websocket):
        viewer = self.viewers.get(websocket)
        if viewer:
            viewer.ready.set()

    async def broadcast_to_patient(self, patient_id, message):
        for ws in tuple(self.patient_connections.get(patient_id, ())):
            viewer = self.viewers.get(ws)
            if viewer is None:
                continue
            try:
                viewer.queue.put_nowait(message)
            except asyncio.QueueFull:
                # Never silently overwrite a sample range. The viewer can use
                # its last acknowledged per-device cursor on reconnection.
                self.slow_disconnects += 1
                self.disconnect_patient(patient_id, ws)
                await viewer.close(1013)

    async def close(self):
        await asyncio.gather(*(v.close(1001) for v in list(self.viewers.values())),
                             return_exceptions=True)


class TelemetryEventBus:
    def __init__(self, connection_manager):
        self.cm = connection_manager

    async def publish(self, patient_id, payload):
        await self.cm.broadcast_to_patient(patient_id, payload)


manager = ConnectionManager()
event_bus = TelemetryEventBus(manager)

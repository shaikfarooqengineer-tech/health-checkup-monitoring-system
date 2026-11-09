"""One endpoint definition per telemetry domain, for cache and stream reads."""
import asyncio
import hashlib
import json
import os
import valkey.asyncio as valkey
from valkey.exceptions import WatchError
from backend.services.stream_contract import newer

PUBLISH = """
local old = redis.call('GET', KEYS[1])
if old then return old end
local id = redis.call('XADD', KEYS[2], 'MAXLEN', '~', ARGV[3], '*', 'data', ARGV[1])
redis.call('SET', KEYS[1], id, 'EX', 604800)
redis.call('PUBLISH', ARGV[2], ARGV[1])
return id
"""


def connection_options(domain="berry"):
    prefix = "BERRY" if domain == "berry" else "SLEEP"
    fallback = os.getenv if domain == "berry" else lambda k, default=None: default
    pwd = os.getenv(f"{prefix}_VALKEY_PASS", fallback("VALKEY_PASSWORD"))
    if not pwd or pwd.strip().lower() in ("none", "null"):
        pwd = None
    options = dict(host=os.getenv(f"{prefix}_VALKEY_HOST", fallback("VALKEY_HOST", "127.0.0.1")),
                   port=int(os.getenv(f"{prefix}_VALKEY_PORT", fallback("VALKEY_PORT", 6380 if domain == "berry" else 6381))),
                   password=pwd, decode_responses=True, socket_connect_timeout=3,
                   socket_timeout=6, health_check_interval=30,
                   ssl=os.getenv(f"{prefix}_VALKEY_USE_TLS", "false").lower() in ("true", "1", "yes"))
    ca = os.getenv(f"{prefix}_VALKEY_CA_CERTS")
    if options["ssl"] and ca:
        options["ssl_ca_certs"] = ca
    return options


def channel_for(domain):
    return os.getenv(f"{domain.upper()}_VALKEY_CHANNEL",
                     os.getenv("VALKEY_CHANNEL", "hivemq.telemetry.events")
                     if domain == "berry" else "sleep.telemetry.events")


def stream_for(domain):
    return os.getenv(f"{domain.upper()}_VALKEY_STREAM", channel_for(domain) + ":stream")


class ValkeyManager:
    def __init__(self):
        self.client = None
        self.sleep_client = None

    def connect(self):
        if self.client is None:
            self.client = valkey.Valkey(**connection_options("berry"))
        if self.sleep_client is None:
            self.sleep_client = valkey.Valkey(**connection_options("sleep"))

    def for_domain(self, domain):
        return self.client if domain == "berry" else self.sleep_client

    async def check_health(self):
        try:
            return bool(self.client and await asyncio.wait_for(self.client.ping(), 3))
        except Exception:
            return False

    async def cache_payload(self, domain, key, payload, ttl=3600):
        client = self.for_domain(domain)
        if client is None:
            raise RuntimeError("Telemetry cache unavailable")
        for _ in range(5):
            async with client.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(key)
                    value = await pipe.get(key)
                    if value and not newer(payload, json.loads(value)):
                        await pipe.unwatch()
                        return False
                    pipe.multi()
                    pipe.setex(key, ttl, json.dumps(payload, default=str))
                    await pipe.execute()
                    return True
                except WatchError:
                    continue
        raise RuntimeError("Telemetry cache contention; retry event")

    async def publish_event(self, channel, message, domain="berry"):
        client = self.for_domain(domain)
        if client is None:
            return False
        encoded = json.dumps(message, sort_keys=True, default=str, separators=(",", ":"))
        key = hashlib.sha256(encoded.encode()).hexdigest()
        try:
            await asyncio.wait_for(client.eval(PUBLISH, 2,
                f"{stream_for(domain)}:seen:{key}", stream_for(domain),
                encoded, channel, 100000), 5)
            return True
        except Exception:
            return False

    async def close(self):
        for client in (self.client, self.sleep_client):
            if client is not None:
                await client.aclose()
        self.client = self.sleep_client = None


valkey_manager = ValkeyManager()

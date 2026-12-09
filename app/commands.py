import json
import threading
import time
import uuid
from dataclasses import dataclass, field

from config import (
    TOPIC_PREFIX,
    COMMAND_TIMEOUT_SECONDS,
    IDEMPOTENCY_TTL_SECONDS,
)
from database import get_latest_reading


@dataclass
class PendingCommand:
    cmd_id: str
    device_id: str
    action: str
    event: threading.Event = field(
        default_factory=threading.Event
    )
    result: dict | None = None
    confirmed_state: str | None = None


@dataclass
class CachedCommand:
    command: PendingCommand
    expires_at: float = float("inf")


class CommandManager:

    def __init__(self):
        self.lock = threading.RLock()
        self.pending = {}
        self.cache = {}
        self.publisher = None

    def set_publisher(self, publisher):
        self.publisher = publisher

    def _cleanup_cache(self):
        current = time.monotonic()

        expired = [
            key
            for key, entry in self.cache.items()
            if entry.expires_at <= current
        ]

        for key in expired:
            self.cache.pop(key, None)

    def _latest_state(self, device_id):
        reading = get_latest_reading(device_id)

        if reading is None:
            return None

        return reading["data"].get("state")

    def _finish(self, command, result, state):
        with self.lock:
            if command.result is not None:
                return command.result

            command.result = {
                "cmd_id": command.cmd_id,
                "result": result,
                "state": state,
            }

            self.pending.pop(command.cmd_id, None)

            for entry in self.cache.values():
                if entry.command is command:
                    entry.expires_at = (
                        time.monotonic()
                        + IDEMPOTENCY_TTL_SECONDS
                    )

            command.event.set()

            return command.result

    def execute(
        self,
        device,
        action,
        idempotency_key=None,
        principal="manager",
    ):
        device_id = device["device_id"]

        if action not in ("on", "off"):
            raise ValueError("Invalid action")

        if device["type"] != "vent":
            raise ValueError("Device is not a vent")

        cache_key = (
            (principal, device_id, idempotency_key)
            if idempotency_key is not None
            else None
        )

        with self.lock:
            self._cleanup_cache()

            cached = (
                self.cache.get(cache_key)
                if cache_key is not None
                else None
            )

            if cached is not None:
                command = cached.command
                owner = False

            else:
                command = PendingCommand(
                    cmd_id=uuid.uuid4().hex,
                    device_id=device_id,
                    action=action,
                )

                self.pending[command.cmd_id] = command

                if cache_key is not None:
                    self.cache[cache_key] = CachedCommand(
                        command=command
                    )

                owner = True

        # Concurrent duplicate requests wait for the
        # original command instead of publishing again.
        if not owner:
            command.event.wait(
                COMMAND_TIMEOUT_SECONDS + 1
            )

            if command.result is not None:
                return dict(command.result)

            return self._finish(
                command,
                "failed",
                self._latest_state(device_id),
            )

        topic = (
            f"{TOPIC_PREFIX}/{device['room']}"
            f"/vent/{device_id}/cmd"
        )

        payload = json.dumps({
            "cmd_id": command.cmd_id,
            "action": action,
        })

        try:
            if self.publisher is None:
                return self._finish(
                    command,
                    "failed",
                    self._latest_state(device_id),
                )

            published = self.publisher(
                topic,
                payload,
                qos=1,
                retain=False,
            )

            if not published:
                return self._finish(
                    command,
                    "failed",
                    self._latest_state(device_id),
                )

            command.event.wait(COMMAND_TIMEOUT_SECONDS)

            with self.lock:
                if command.result is not None:
                    return dict(command.result)

                if command.confirmed_state == action:
                    return self._finish(
                        command,
                        "state_confirmed",
                        action,
                    )

            return self._finish(
                command,
                "failed",
                self._latest_state(device_id),
            )

        except Exception:
            return self._finish(
                command,
                "failed",
                self._latest_state(device_id),
            )

    def handle_ack(self, device_id, payload):
        if not isinstance(payload, dict):
            return

        cmd_id = payload.get("cmd_id")

        if not isinstance(cmd_id, str):
            return

        with self.lock:
            command = self.pending.get(cmd_id)

            if command is None:
                return

            if command.device_id != device_id:
                return

            result = payload.get("result")
            state = payload.get("state")

            if state not in ("on", "off"):
                return

            if result == "ok":
                if state == command.action:
                    self._finish(
                        command,
                        "acked",
                        state,
                    )

            elif result == "rejected":
                self._finish(
                    command,
                    "failed",
                    state,
                )

    def handle_reading(self, reading):
        if reading["type"] != "vent":
            return

        data = reading["data"]
        cmd_id = data.get("last_cmd")

        if not isinstance(cmd_id, str):
            return

        with self.lock:
            command = self.pending.get(cmd_id)

            if command is None:
                return

            if command.device_id != reading["device_id"]:
                return

            if data.get("state") == command.action:
                command.confirmed_state = command.action


command_manager = CommandManager()
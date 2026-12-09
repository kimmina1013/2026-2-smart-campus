import math
import threading
import uuid
from dataclasses import dataclass

from config import (
    OVERHEAT_THRESHOLD,
    CO2_HIGH_THRESHOLD,
    OVERLOAD_THRESHOLD,
    FALL_THRESHOLD,
    DOOR_OPEN_LONG_MS,
    ALERT_MERGE_MS,
)
from database import now_ms, save_alert


@dataclass
class Episode:
    started_at: int
    active: bool = True
    ended_at: int | None = None


@dataclass
class DoorState:
    room: str
    opened_at: int


class AlertEngine:

    def __init__(self):
        self.episodes = {}
        self.open_doors = {}
        self.lock = threading.RLock()

    def get_active_episodes(self):
        with self.lock:
            return [
                {
                    "device_id": device_id,
                    "type": alert_type,
                    "started_at": episode.started_at,
                }
                for (device_id, alert_type), episode
                in self.episodes.items()
                if episode.active
            ]

    def _update_episode(
        self,
        alert_type,
        device_id,
        room,
        abnormal,
        timestamp,
        message,
        started_at=None,
    ):
        key = (device_id, alert_type)
        episode = self.episodes.get(key)

        if not abnormal:
            if episode is not None and episode.active:
                episode.active = False
                episode.ended_at = timestamp

            return None

        # An ongoing abnormal episode already has an alert.
        if episode is not None and episode.active:
            return None

        # Merge episodes recurring within 60 seconds.
        if (
            episode is not None
            and episode.ended_at is not None
            and timestamp - episode.ended_at <= ALERT_MERGE_MS
        ):
            episode.active = True
            episode.ended_at = None
            return None

        start = (
            timestamp
            if started_at is None
            else started_at
        )

        alert = {
            "alert_id": uuid.uuid4().hex,
            "type": alert_type,
            "device_id": device_id,
            "room": room,
            "started_at": start,
            "created_at": timestamp,
            "message": message,
        }

        if save_alert(alert):
            self.episodes[key] = Episode(
                started_at=start
            )
            return alert

        return None

    def process_reading(self, reading, received_at=None):
        timestamp = (
            now_ms()
            if received_at is None
            else received_at
        )

        device_id = reading["device_id"]
        device_type = reading["type"]
        room = reading["room"]
        data = reading["data"]

        with self.lock:

            if device_type == "env":
                value = data["temperature"]

                alert_type = "overheat"
                abnormal = value >= OVERHEAT_THRESHOLD
                message = f"High temperature: {value} C"

            elif device_type == "co2":
                value = data["co2"]

                alert_type = "co2_high"
                abnormal = value >= CO2_HIGH_THRESHOLD
                message = f"High CO2: {value} ppm"

            elif device_type == "power":
                value = data["power"]

                alert_type = "overload"
                abnormal = value >= OVERLOAD_THRESHOLD
                message = f"Power overload: {value} W"

            elif device_type == "occupancy":
                count = data["count"]
                capacity = data["capacity"]

                alert_type = "over_capacity"
                abnormal = count > capacity
                message = f"Occupancy: {count}/{capacity}"

            elif device_type == "imu":
                peak = max(
                    math.sqrt(
                        sample[0] ** 2
                        + sample[1] ** 2
                        + sample[2] ** 2
                    )
                    for sample in data["samples"]
                )

                alert_type = "fall"
                abnormal = peak >= FALL_THRESHOLD
                message = f"Fall detected: {peak:.2f} g"

            elif device_type == "door":
                if data["state"] == "open":
                    if device_id not in self.open_doors:
                        self.open_doors[device_id] = DoorState(
                            room=room,
                            opened_at=timestamp,
                        )

                    return self.check_doors(timestamp)

                self.open_doors.pop(device_id, None)

                self._update_episode(
                    "door_open_long",
                    device_id,
                    room,
                    False,
                    timestamp,
                    "",
                )

                return []

            else:
                return []

            alert = self._update_episode(
                alert_type,
                device_id,
                room,
                abnormal,
                timestamp,
                message,
            )

            return [alert] if alert else []

    def check_doors(self, current_ms=None):
        timestamp = (
            now_ms()
            if current_ms is None
            else current_ms
        )

        alerts = []

        with self.lock:
            for device_id, door in self.open_doors.items():

                elapsed = timestamp - door.opened_at

                if elapsed < DOOR_OPEN_LONG_MS:
                    continue

                alert = self._update_episode(
                    "door_open_long",
                    device_id,
                    door.room,
                    True,
                    timestamp,
                    "Door has been open for at least 120 seconds",
                    started_at=(
                        door.opened_at + DOOR_OPEN_LONG_MS
                    ),
                )

                if alert is not None:
                    alerts.append(alert)

        return alerts


alert_engine = AlertEngine()

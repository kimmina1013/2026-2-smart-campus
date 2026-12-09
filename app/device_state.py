from config import DEFAULT_STALE_MS, VENT_STALE_MS
from database import now_ms, get_devices, get_device


def calculate_status(device, current_ms=None):
    if current_ms is None:
        current_ms = now_ms()

    # Explicit offline status has the highest priority.
    if device.get("mqtt_status") == "offline":
        return "offline"

    device_type = device["type"]
    last_seen = device.get("last_seen")

    # Door sensors publish only when events occur.
    if device_type == "door":
        return "online"

    # A newly registered device may have no readings yet.
    if last_seen is None:
        return "online"

    threshold = (
        VENT_STALE_MS
        if device_type == "vent"
        else DEFAULT_STALE_MS
    )

    if current_ms - last_seen > threshold:
        return "stale"

    return "online"


def serialize_device(device, current_ms=None):
    return {
        "device_id": device["device_id"],
        "type": device["type"],
        "room": device["room"],
        "status": calculate_status(device, current_ms),
        "last_seen": device["last_seen"],
    }


def list_device_states():
    current_ms = now_ms()

    return [
        serialize_device(device, current_ms)
        for device in get_devices()
    ]


def get_device_state(device_id):
    device = get_device(device_id)

    if device is None:
        return None

    return serialize_device(device)

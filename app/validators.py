import json
import math

from config import DEVICE_TYPES, TOPIC_PREFIX


MAX_SQLITE_INT = 2**63 - 1


def is_integer(value):
    return (
        type(value) is int
        and 0 <= value <= MAX_SQLITE_INT
    )


def is_number(value, minimum=None, maximum=None):
    if type(value) not in (int, float):
        return False

    try:
        if not math.isfinite(value):
            return False
    except (OverflowError, ValueError):
        return False

    if minimum is not None and value < minimum:
        return False

    if maximum is not None and value > maximum:
        return False

    return True


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def parse_json(payload):
    try:
        return json.loads(
            payload,
            parse_constant=reject_constant,
        )
    except (
        ValueError,
        TypeError,
        UnicodeError,
        RecursionError,
    ):
        return None

def parse_topic(topic):
    if not isinstance(topic, str):
        return None

    parts = topic.split("/")

    if len(parts) not in (5, 6):
        return None

    prefix = "/".join(parts[:2])

    if prefix != TOPIC_PREFIX:
        return None

    room = parts[2]
    device_type = parts[3]
    device_id = parts[4]

    if not room or not device_id:
        return None

    if device_type not in DEVICE_TYPES:
        return None

    # Data topics must contain exactly five segments.
    if len(parts) == 5:
        kind = "data"

    else:
        kind = parts[5]

        # Only valid control/status suffixes are allowed.
        if kind not in ("status", "ack", "cmd"):
            return None

    # Commands and acknowledgements are only valid for vents.
    if kind in ("ack", "cmd") and device_type != "vent":
        return None

    return {
        "room": room,
        "type": device_type,
        "device_id": device_id,
        "kind": kind,
    }



def validate_sensor_data(device_type, data):
    if not isinstance(data, dict):
        return False

    if device_type == "env":
        return (
            is_number(data.get("temperature"), -40, 85)
            and is_number(data.get("humidity"), 0, 100)
        )

    if device_type == "co2":
        return is_number(
            data.get("co2"), 0, 10000
        )

    if device_type == "occupancy":
        return (
            is_number(data.get("count"), 0, 1000)
            and is_number(data.get("capacity"), 0, 1000)
        )

    if device_type == "power":
        return (
            is_number(data.get("power"), 0, 20000)
            and is_number(data.get("energy"), 0)
        )

    if device_type == "door":
        return data.get("state") in ("open", "closed")

    if device_type == "vent":
        if data.get("state") not in ("on", "off"):
            return False

        if "power" in data:
            if not is_number(data["power"], 0, 20000):
                return False

        if "last_cmd" in data:
            value = data["last_cmd"]

            if value is not None and not isinstance(value, str):
                return False

        return True

    if device_type == "imu":
        samples = data.get("samples")

        if not isinstance(samples, list) or not samples:
            return False

        for sample in samples:
            if not isinstance(sample, list):
                return False

            if len(sample) != 6:
                return False

            if not all(
                is_number(value, -16, 16)
                for value in sample[:3]
            ):
                return False

            if not all(
                is_number(value, -2000, 2000)
                for value in sample[3:]
            ):
                return False

        if "hz" in data:
            if not is_number(data["hz"], 0):
                return False

            if data["hz"] == 0:
                return False

        if "fields" in data:
            if data["fields"] != [
                "ax", "ay", "az", "gx", "gy", "gz"
            ]:
                return False

        return True

    return False


def validate_reading(topic_info, payload):
    if topic_info is None:
        return None

    if topic_info["kind"] != "data":
        return None

    message = parse_json(payload)

    if not isinstance(message, dict):
        return None

    required = ("device_id", "seq", "ts", "data")

    if not all(key in message for key in required):
        return None

    if message["device_id"] != topic_info["device_id"]:
        return None

    if not is_integer(message["seq"]):
        return None

    if not is_integer(message["ts"]):
        return None

    if "type" in message:
        if message["type"] != topic_info["type"]:
            return None

    if "room" in message:
        if message["room"] != topic_info["room"]:
            return None

    if not validate_sensor_data(
        topic_info["type"], message["data"]
    ):
        return None

    unit = message.get("unit", {})

    if not isinstance(unit, dict):
        return None

    try:
        json.dumps(message["data"], allow_nan=False)
        json.dumps(unit, allow_nan=False)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None

    return {
        "device_id": topic_info["device_id"],
        "type": topic_info["type"],
        "room": topic_info["room"],
        "seq": message["seq"],
        "ts": message["ts"],
        "data": message["data"],
        "unit": unit,
    }

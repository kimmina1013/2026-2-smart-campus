import os
import sys
import json
import tempfile
import unittest
from pathlib import Path

# Test environment
TEMP_DIR = tempfile.TemporaryDirectory()

os.environ["STUDENT_ID"] = "202401648"
os.environ["MQTT_USER"] = "bridge"
os.environ["MQTT_PW"] = "test-password"
os.environ["VIEWER_PW"] = "test-viewer"
os.environ["MANAGER_PW"] = "test-manager"
os.environ["DATA_DIR"] = TEMP_DIR.name

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app")
)

from config import TOPIC_PREFIX
from database import (
    init_db,
    db,
    save_reading,
    save_status,
    get_device,
    get_readings,
    get_devices,
)
from validators import parse_topic, validate_reading


class StorageTests(unittest.TestCase):

    def setUp(self):
        init_db()

        with db() as conn:
            conn.execute("DELETE FROM alerts")
            conn.execute("DELETE FROM readings")
            conn.execute("DELETE FROM devices")

    def make_message(self, seq=1, temperature=24.5):
        return {
            "device_id": "test-env-01",
            "type": "env",
            "room": "test-room",
            "seq": seq,
            "ts": 1700000000000,
            "data": {
                "temperature": temperature,
                "humidity": 50.0,
            },
        }

    def validate(self, message):
        topic = (
            f"{TOPIC_PREFIX}/test-room/env/test-env-01"
        )

        return validate_reading(
            parse_topic(topic),
            json.dumps(message),
        )

    def test_01_valid_reading(self):
        message = self.validate(self.make_message())
        self.assertIsNotNone(message)
        self.assertTrue(save_reading(message))

        result = get_readings("test-env-01")
        self.assertEqual(len(result["items"]), 1)

    def test_02_duplicate_reading(self):
        message = self.validate(self.make_message())

        self.assertTrue(save_reading(message))
        self.assertFalse(save_reading(message))

        result = get_readings("test-env-01")
        self.assertEqual(len(result["items"]), 1)

    def test_03_invalid_temperature(self):
        message = self.make_message(temperature=100)
        self.assertIsNone(self.validate(message))

    def test_04_string_temperature(self):
        message = self.make_message(temperature="25")
        self.assertIsNone(self.validate(message))

    def test_05_boolean_temperature(self):
        message = self.make_message(temperature=True)
        self.assertIsNone(self.validate(message))

    def test_06_valid_anomaly(self):
        message = self.make_message(temperature=35)
        self.assertIsNotNone(self.validate(message))

    def test_07_missing_field(self):
        message = self.make_message()
        del message["seq"]

        self.assertIsNone(self.validate(message))

    def test_08_sequence_order(self):
        for seq in [3, 1, 2]:
            message = self.validate(
                self.make_message(seq=seq)
            )
            save_reading(message)

        result = get_readings("test-env-01")

        self.assertEqual(
            [item["seq"] for item in result["items"]],
            [1, 2, 3],
        )

    def test_09_pagination(self):
        for seq in range(1, 6):
            message = self.validate(
                self.make_message(seq=seq)
            )
            save_reading(message)

        first = get_readings("test-env-01", limit=2)

        self.assertEqual(len(first["items"]), 2)
        self.assertEqual(first["next_cursor"], "2")

        second = get_readings(
            "test-env-01",
            limit=2,
            after_seq=int(first["next_cursor"]),
        )

        self.assertEqual(
            [item["seq"] for item in second["items"]],
            [3, 4],
        )

    def test_10_status_only_device(self):
        save_status(
            "test-door-01",
            "door",
            "test-room",
            "online",
        )

        device = get_device("test-door-01")

        self.assertIsNotNone(device)
        self.assertIsNone(device["last_seen"])
        self.assertEqual(device["mqtt_status"], "online")

    def test_11_dynamic_device_registration(self):
        message = self.validate(self.make_message())
        save_reading(message)

        devices = get_devices()

        self.assertEqual(len(devices), 1)
        self.assertEqual(
            devices[0]["device_id"],
            "test-env-01",
        )

    def test_12_received_at_filter(self):
        for seq, received_at in [
            (1, 1000),
            (2, 2000),
            (3, 3000),
        ]:
            message = self.validate(
                self.make_message(seq=seq)
            )

            save_reading(message, received_at)

        result = get_readings(
            "test-env-01",
            from_ms=1500,
            to_ms=2500,
        )

        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["seq"], 2)

    def test_13_invalid_json(self):
        topic = (
            f"{TOPIC_PREFIX}/test-room/env/test-env-01"
        )

        self.assertIsNone(
            validate_reading(
                parse_topic(topic),
                b"{invalid json",
            )
        )

    def test_14_imu_data_preservation(self):
        topic = f"{TOPIC_PREFIX}/test-room/imu/test-imu-01"

        message = {
            "device_id": "test-imu-01",
            "type": "imu",
            "room": "test-room",
            "seq": 1,
            "ts": 1700000000000,
            "data": {
                "hz": 50,
                "fields": [
                    "ax", "ay", "az", "gx", "gy", "gz"
                ],
                "samples": [
                    [0.1, 0.2, 1.0, 0.3, 0.4, 0.5],
                    [0.2, 0.3, 1.1, 0.4, 0.5, 0.6],
                ],
            },
        }

        validated = validate_reading(
            parse_topic(topic),
            json.dumps(message),
        )

        self.assertIsNotNone(validated)
        save_reading(validated)

        result = get_readings("test-imu-01")

        self.assertEqual(
            result["items"][0]["data"],
            message["data"],
        )


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()

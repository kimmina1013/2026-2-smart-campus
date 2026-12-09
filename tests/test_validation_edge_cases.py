
import os
import sys
import json
import unittest
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app")
)

os.environ.setdefault("STUDENT_ID", "202401648")
os.environ.setdefault("MQTT_USER", "bridge")
os.environ.setdefault("MQTT_PW", "test-password")
os.environ.setdefault("VIEWER_PW", "test-viewer")
os.environ.setdefault("MANAGER_PW", "test-manager")

from config import TOPIC_PREFIX
from validators import (
    parse_topic,
    parse_json,
    validate_reading,
    validate_sensor_data,
    is_integer,
    is_number,
)


class ValidationEdgeCaseTests(unittest.TestCase):

    def setUp(self):
        self.topic = (
            f"{TOPIC_PREFIX}/new-room/env/new-env-99"
        )

    def test_01_valid_dynamic_topic(self):
        result = parse_topic(self.topic)

        self.assertEqual(result["room"], "new-room")
        self.assertEqual(result["device_id"], "new-env-99")
        self.assertEqual(result["kind"], "data")

    def test_02_invalid_data_suffix(self):
        self.assertIsNone(
            parse_topic(self.topic + "/data")
        )

    def test_03_unknown_suffix(self):
        self.assertIsNone(
            parse_topic(self.topic + "/unknown")
        )

    def test_04_extra_topic_segments(self):
        self.assertIsNone(
            parse_topic(self.topic + "/status/extra")
        )

    def test_05_empty_room(self):
        self.assertIsNone(
            parse_topic(f"{TOPIC_PREFIX}//env/device")
        )

    def test_06_empty_device_id(self):
        self.assertIsNone(
            parse_topic(f"{TOPIC_PREFIX}/room/env/")
        )

    def test_07_unknown_sensor_type(self):
        self.assertIsNone(
            parse_topic(
                f"{TOPIC_PREFIX}/room/unknown/device"
            )
        )

    def test_08_non_string_topic(self):
        for value in (None, 123, [], {}, b"topic"):
            with self.subTest(value=value):
                self.assertIsNone(parse_topic(value))

    def test_09_wrong_prefix(self):
        self.assertIsNone(
            parse_topic("wrong/prefix/room/env/device")
        )

    def test_10_non_vent_command(self):
        self.assertIsNone(
            parse_topic(self.topic + "/cmd")
        )

    def test_11_non_vent_ack(self):
        self.assertIsNone(
            parse_topic(self.topic + "/ack")
        )

    def test_12_valid_vent_topics(self):
        for kind in ("cmd", "ack", "status"):
            with self.subTest(kind=kind):
                result = parse_topic(
                    f"{TOPIC_PREFIX}/room/vent/device/{kind}"
                )

                self.assertEqual(result["kind"], kind)

    def test_13_valid_status_topic(self):
        result = parse_topic(self.topic + "/status")
        self.assertEqual(result["kind"], "status")

    def test_14_invalid_utf8(self):
        self.assertIsNone(parse_json(b"\xff\xfe"))

    def test_15_nonfinite_json(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(value=value):
                self.assertIsNone(
                    parse_json('{"value":' + value + '}')
                )

    def test_16_nonfinite_numbers(self):
        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
        ):
            with self.subTest(value=value):
                self.assertFalse(is_number(value))

    def test_17_integer_boundaries(self):
        self.assertTrue(is_integer(0))
        self.assertTrue(is_integer(2**63 - 1))

        for value in (-1, 2**63, True, 1.5, "10"):
            with self.subTest(value=value):
                self.assertFalse(is_integer(value))

    def test_18_invalid_numeric_types(self):
        for value in (True, False, "30", None, [], {}):
            with self.subTest(value=value):
                self.assertFalse(is_number(value))

    def test_19_env_boundaries(self):
        for temperature in (-40, 30, 85):
            for humidity in (0, 100):
                self.assertTrue(
                    validate_sensor_data(
                        "env",
                        {
                            "temperature": temperature,
                            "humidity": humidity,
                        },
                    )
                )

        for temperature in (-40.01, 85.01):
            self.assertFalse(
                validate_sensor_data(
                    "env",
                    {
                        "temperature": temperature,
                        "humidity": 50,
                    },
                )
            )

    def test_20_co2_boundaries(self):
        for value in (0, 2500, 10000):
            self.assertTrue(
                validate_sensor_data("co2", {"co2": value})
            )

        for value in (-1, 10001):
            self.assertFalse(
                validate_sensor_data("co2", {"co2": value})
            )

    def test_21_occupancy_boundaries(self):
        self.assertTrue(
            validate_sensor_data(
                "occupancy",
                {"count": 1000, "capacity": 0},
            )
        )

        self.assertFalse(
            validate_sensor_data(
                "occupancy",
                {"count": 1001, "capacity": 100},
            )
        )

    def test_22_power_boundaries(self):
        for power in (0, 600, 20000):
            self.assertTrue(
                validate_sensor_data(
                    "power",
                    {"power": power, "energy": 0},
                )
            )

        self.assertFalse(
            validate_sensor_data(
                "power",
                {"power": 20001, "energy": 0},
            )
        )

        self.assertFalse(
            validate_sensor_data(
                "power",
                {"power": 100, "energy": -1},
            )
        )

    def test_23_door_states(self):
        for state in ("open", "closed"):
            self.assertTrue(
                validate_sensor_data("door", {"state": state})
            )

        for state in ("OPEN", "unknown", None, True):
            self.assertFalse(
                validate_sensor_data("door", {"state": state})
            )

    def test_24_vent_states(self):
        for state in ("on", "off"):
            self.assertTrue(
                validate_sensor_data("vent", {"state": state})
            )

        for state in ("running", "ON", None, True):
            self.assertFalse(
                validate_sensor_data("vent", {"state": state})
            )

    def test_25_imu_boundaries(self):
        data = {
            "hz": 50,
            "fields": [
                "ax", "ay", "az", "gx", "gy", "gz"
            ],
            "samples": [
                [-16, 16, 0, -2000, 2000, 0]
            ],
        }

        self.assertTrue(
            validate_sensor_data("imu", data)
        )

    def test_26_invalid_imu_samples(self):
        invalid_samples = [
            [],
            None,
            [[1, 2, 3]],
            [[1, 2, 3, 4, 5, 6, 7]],
            [[17, 0, 0, 0, 0, 0]],
            [[0, 0, 0, 2001, 0, 0]],
            [[True, 0, 0, 0, 0, 0]],
            [["1", 0, 0, 0, 0, 0]],
        ]

        for samples in invalid_samples:
            with self.subTest(samples=samples):
                self.assertFalse(
                    validate_sensor_data(
                        "imu", {"samples": samples}
                    )
                )

    def test_27_invalid_data_structure(self):
        for value in (None, [], "data", 123, True):
            self.assertFalse(
                validate_sensor_data("env", value)
            )

    def test_28_valid_skewed_timestamp(self):
        info = parse_topic(self.topic)

        for ts in (1, 4102444800000):
            message = {
                "device_id": "new-env-99",
                "seq": 1,
                "ts": ts,
                "data": {
                    "temperature": 25,
                    "humidity": 50,
                },
            }

            result = validate_reading(
                info, json.dumps(message)
            )

            self.assertIsNotNone(result)
            self.assertEqual(result["ts"], ts)

    def test_29_payload_topic_mismatch(self):
        info = parse_topic(self.topic)

        message = {
            "device_id": "wrong-device",
            "seq": 1,
            "ts": 1000,
            "data": {
                "temperature": 25,
                "humidity": 50,
            },
        }

        self.assertIsNone(
            validate_reading(info, json.dumps(message))
        )

    def test_30_invalid_topic_reading(self):
        info = parse_topic(self.topic + "/data")

        message = {
            "device_id": "new-env-99",
            "seq": 1,
            "ts": 1000,
            "data": {
                "temperature": 25,
                "humidity": 50,
            },
        }

        self.assertIsNone(
            validate_reading(info, json.dumps(message))
        )


if __name__ == "__main__":
    unittest.main()

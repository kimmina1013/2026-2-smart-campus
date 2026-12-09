import json
import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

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
    get_device,
    get_devices,
    get_readings,
    get_alerts,
)
from mqtt_client import MQTTBridge
from device_state import calculate_status


BASE = 1700000000000


class MQTTBridgeTests(unittest.TestCase):

    def setUp(self):
        init_db()

        with db() as conn:
            conn.execute("DELETE FROM alerts")
            conn.execute("DELETE FROM readings")
            conn.execute("DELETE FROM devices")

        self.bridge = MQTTBridge()
        self.seq = 0

        event_patch = patch(
            "mqtt_client.event_bus.publish"
        )

        self.events = event_patch.start()
        self.addCleanup(event_patch.stop)

    def topic(
        self,
        kind="env",
        device_id="test-env-01",
        room="test-room",
        suffix=None,
    ):
        topic = (
            f"{TOPIC_PREFIX}/{room}"
            f"/{kind}/{device_id}"
        )

        if suffix:
            topic += f"/{suffix}"

        return topic

    def feed(
        self,
        kind="env",
        data=None,
        elapsed=0,
        device_id=None,
        room="test-room",
        seq=None,
    ):
        if device_id is None:
            device_id = f"test-{kind}-01"

        if data is None:
            data = {
                "temperature": 25,
                "humidity": 50,
            }

        if seq is None:
            self.seq += 1
            seq = self.seq

        timestamp = BASE + elapsed

        payload = {
            "device_id": device_id,
            "type": kind,
            "room": room,
            "seq": seq,
            "ts": timestamp,
            "data": data,
            "unit": {},
        }

        return self.bridge.process_message(
            self.topic(kind, device_id, room),
            json.dumps(payload).encode("utf-8"),
            timestamp,
        )

    def readings(self, device_id="test-env-01"):
        return get_readings(device_id)["items"]

    def status(self, value, elapsed=0):
        return self.bridge.process_message(
            self.topic(suffix="status"),
            value.encode("utf-8"),
            BASE + elapsed,
        )

    def emitted(self, event_type):
        return [
            call.args[1]
            for call in self.events.call_args_list
            if call.args[0] == event_type
        ]

    def test_01_valid_reading(self):
        self.assertTrue(self.feed())

        items = self.readings()

        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0]["received_at"], BASE
        )

        self.assertEqual(
            items[0]["data"]["temperature"], 25
        )

    def test_02_duplicate_reading(self):
        self.assertTrue(self.feed(seq=1))

        self.assertFalse(
            self.feed(seq=1, elapsed=1000)
        )

        self.assertEqual(len(self.readings()), 1)
        self.assertEqual(
            len(self.emitted("reading")), 1
        )

    def test_03_invalid_json(self):
        result = self.bridge.process_message(
            self.topic(),
            b"{invalid json",
            BASE,
        )

        self.assertFalse(result)
        self.assertEqual(self.readings(), [])
        self.assertEqual(get_devices(), [])
        self.assertEqual(self.events.call_count, 0)

    def test_04_invalid_range(self):
        self.assertFalse(
            self.feed(
                data={
                    "temperature": 100,
                    "humidity": 50,
                }
            )
        )

        self.assertEqual(self.readings(), [])
        self.assertEqual(get_alerts(), [])

    def test_05_numeric_string(self):
        self.assertFalse(
            self.feed(
                data={
                    "temperature": "35",
                    "humidity": 50,
                }
            )
        )

        self.assertEqual(self.readings(), [])

    def test_06_wrong_prefix(self):
        result = self.bridge.process_message(
            "other/prefix/room/env/device/status",
            b"online",
            BASE,
        )

        self.assertFalse(result)
        self.assertEqual(get_devices(), [])

    def test_07_device_id_mismatch(self):
        payload = {
            "device_id": "wrong-device",
            "seq": 1,
            "ts": BASE,
            "data": {
                "temperature": 25,
                "humidity": 50,
            },
        }

        result = self.bridge.process_message(
            self.topic(),
            json.dumps(payload),
            BASE,
        )

        self.assertFalse(result)
        self.assertEqual(get_devices(), [])

    def test_08_dynamic_registration(self):
        self.assertTrue(
            self.feed(
                device_id="new-device-99",
                room="new-building-99",
            )
        )

        device = get_device("new-device-99")

        self.assertIsNotNone(device)
        self.assertEqual(
            device["room"], "new-building-99"
        )

    def test_09_online_status(self):
        self.assertTrue(self.status("online"))

        device = get_device("test-env-01")

        self.assertEqual(
            calculate_status(device, BASE),
            "online",
        )

        self.assertIsNone(device["last_seen"])

    def test_10_offline_status(self):
        self.feed()
        self.status("offline", 1000)

        device = get_device("test-env-01")

        self.assertEqual(
            calculate_status(device, BASE + 1000),
            "offline",
        )

        self.assertEqual(
            self.emitted("status")[-1]["status"],
            "offline",
        )

    def test_11_stale_detection(self):
        self.feed()

        self.bridge.monitor_once(BASE + 30001)

        self.assertEqual(
            self.emitted("status")[-1]["status"],
            "stale",
        )

    def test_12_stale_recovery(self):
        self.feed()

        self.bridge.monitor_once(BASE + 40000)

        self.feed(elapsed=41000)

        self.assertEqual(
            self.emitted("status")[-1]["status"],
            "online",
        )

    def test_13_overheat_alert(self):
        self.feed(
            data={
                "temperature": 35,
                "humidity": 50,
            }
        )

        alerts = get_alerts()

        self.assertEqual(len(alerts), 1)
        self.assertEqual(
            alerts[0]["type"], "overheat"
        )

        self.assertEqual(
            len(self.emitted("alert")), 1
        )

    def test_14_door_long_open(self):
        self.feed(
            kind="door",
            data={"state": "open"},
        )

        self.bridge.monitor_once(BASE + 119999)

        self.assertEqual(get_alerts(), [])

        self.bridge.monitor_once(BASE + 120000)

        alerts = get_alerts()

        self.assertEqual(len(alerts), 1)
        self.assertEqual(
            alerts[0]["type"],
            "door_open_long",
        )

    def test_15_no_duplicate_alert(self):
        for elapsed in [0, 1000, 5000, 10000]:
            self.feed(
                data={
                    "temperature": 35,
                    "humidity": 50,
                },
                elapsed=elapsed,
            )

        self.assertEqual(len(get_alerts()), 1)
        self.assertEqual(
            len(self.emitted("alert")), 1
        )

    def imu_data(self):
        return {
            "hz": 50,
            "fields": [
                "ax", "ay", "az",
                "gx", "gy", "gz",
            ],
            "samples": [
                [0.1, 0.2, 1.0, 0, 0, 0],
                [0.2, 0.1, 1.1, 1, 2, 3],
            ],
        }

    def test_16_imu_storage(self):
        data = self.imu_data()

        self.assertTrue(
            self.feed(kind="imu", data=data)
        )

        items = self.readings("test-imu-01")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["data"], data)

    def test_17_imu_sse_exclusion(self):
        self.feed(
            kind="imu",
            data=self.imu_data(),
        )

        self.assertEqual(
            self.emitted("reading"), []
        )

    def test_18_reading_sse(self):
        self.feed()

        events = self.emitted("reading")

        self.assertEqual(len(events), 1)

        self.assertEqual(
            events[0]["device_id"],
            "test-env-01",
        )

        self.assertEqual(
            events[0]["received_at"], BASE
        )

    def test_19_ack_forwarding(self):
        ack = {
            "cmd_id": "test-command",
            "result": "ok",
            "state": "on",
            "ts": BASE,
        }

        with patch(
            "mqtt_client.command_manager.handle_ack"
        ) as handler:

            result = self.bridge.process_message(
                self.topic(
                    kind="vent",
                    device_id="test-vent-01",
                    suffix="ack",
                ),
                json.dumps(ack),
                BASE,
            )

            self.assertTrue(result)

            handler.assert_called_once_with(
                "test-vent-01",
                ack,
            )

    def test_20_invalid_status(self):
        self.assertFalse(self.status("unknown"))
        self.assertEqual(get_devices(), [])
        self.assertEqual(self.events.call_count, 0)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()

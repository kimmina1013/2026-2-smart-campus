import asyncio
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

from database import init_db
from commands import CommandManager
from events import EventBus


class CommandTests(unittest.TestCase):

    def setUp(self):
        init_db()

        self.manager = CommandManager()
        self.published = []

        self.device = {
            "device_id": "test-vent-01",
            "type": "vent",
            "room": "test-room",
        }

        timeout = patch(
            "commands.COMMAND_TIMEOUT_SECONDS",
            0.1,
        )

        timeout.start()
        self.addCleanup(timeout.stop)

        latest = patch(
            "commands.get_latest_reading",
            return_value={
                "data": {"state": "off"}
            },
        )

        latest.start()
        self.addCleanup(latest.stop)

    def publisher(self, mode):

        def publish(topic, payload, qos, retain):
            cmd = json.loads(payload)

            self.published.append({
                "topic": topic,
                "payload": cmd,
                "qos": qos,
                "retain": retain,
            })

            device_id = self.device["device_id"]

            if mode == "publish_failed":
                return False

            if mode == "ack":
                self.manager.handle_ack(
                    device_id,
                    {
                        "cmd_id": cmd["cmd_id"],
                        "result": "ok",
                        "state": cmd["action"],
                    },
                )

            elif mode == "state":
                self.manager.handle_reading({
                    "device_id": device_id,
                    "type": "vent",
                    "data": {
                        "state": cmd["action"],
                        "last_cmd": cmd["cmd_id"],
                    },
                })

            elif mode == "rejected":
                self.manager.handle_ack(
                    device_id,
                    {
                        "cmd_id": cmd["cmd_id"],
                        "result": "rejected",
                        "state": "off",
                    },
                )

            elif mode == "wrong_cmd":
                self.manager.handle_ack(
                    device_id,
                    {
                        "cmd_id": "wrong-id",
                        "result": "ok",
                        "state": cmd["action"],
                    },
                )

            elif mode == "wrong_device":
                self.manager.handle_ack(
                    "another-vent",
                    {
                        "cmd_id": cmd["cmd_id"],
                        "result": "ok",
                        "state": cmd["action"],
                    },
                )

            return True

        self.manager.set_publisher(publish)

    def test_01_normal_on(self):
        self.publisher("ack")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "acked")
        self.assertEqual(result["state"], "on")
        self.assertEqual(self.published[0]["qos"], 1)
        self.assertFalse(self.published[0]["retain"])

        self.assertTrue(
            self.published[0]["topic"].endswith(
                "/test-room/vent/test-vent-01/cmd"
            )
        )

    def test_02_normal_off(self):
        self.publisher("ack")

        result = self.manager.execute(
            self.device, "off"
        )

        self.assertEqual(result["result"], "acked")
        self.assertEqual(result["state"], "off")

    def test_03_no_ack_state_confirmed(self):
        self.publisher("state")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(
            result["result"], "state_confirmed"
        )

        self.assertEqual(result["state"], "on")

    def test_04_timeout(self):
        self.publisher("silent")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "failed")

    def test_05_rejected(self):
        self.publisher("rejected")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "failed")

    def test_06_wrong_cmd_id(self):
        self.publisher("wrong_cmd")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "failed")

    def test_07_wrong_device(self):
        self.publisher("wrong_device")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "failed")

    def test_08_idempotency(self):
        self.publisher("ack")

        first = self.manager.execute(
            self.device,
            "on",
            idempotency_key="same-key",
        )

        second = self.manager.execute(
            self.device,
            "on",
            idempotency_key="same-key",
        )

        self.assertEqual(first, second)
        self.assertEqual(len(self.published), 1)

    def test_09_different_keys(self):
        self.publisher("ack")

        first = self.manager.execute(
            self.device,
            "on",
            idempotency_key="key-1",
        )

        second = self.manager.execute(
            self.device,
            "off",
            idempotency_key="key-2",
        )

        self.assertNotEqual(
            first["cmd_id"],
            second["cmd_id"],
        )

        self.assertEqual(len(self.published), 2)

    def test_10_invalid_action(self):
        self.publisher("ack")

        with self.assertRaises(ValueError):
            self.manager.execute(
                self.device, "invalid"
            )

        self.assertEqual(len(self.published), 0)

    def test_11_non_vent_device(self):
        self.publisher("ack")

        device = {
            "device_id": "test-env",
            "type": "env",
            "room": "test-room",
        }

        with self.assertRaises(ValueError):
            self.manager.execute(device, "on")

        self.assertEqual(len(self.published), 0)

    def test_12_publish_failed(self):
        self.publisher("publish_failed")

        result = self.manager.execute(
            self.device, "on"
        )

        self.assertEqual(result["result"], "failed")


class EventTests(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.bus = EventBus()

    async def check_event(self, event_type, payload):
        subscriber_id, queue = self.bus.subscribe()

        try:
            self.bus.publish(event_type, payload)

            message = await asyncio.wait_for(
                queue.get(),
                timeout=1,
            )

            lines = message.splitlines()

            self.assertEqual(
                lines[0],
                f"event: {event_type}",
            )

            self.assertEqual(
                json.loads(lines[1][6:]),
                payload,
            )

            self.assertTrue(message.endswith("\n\n"))

        finally:
            self.bus.unsubscribe(subscriber_id)

    async def test_13_reading_event(self):
        await self.check_event(
            "reading",
            {
                "device_id": "env-01",
                "data": {"temperature": 25},
            },
        )

    async def test_14_alert_event(self):
        await self.check_event(
            "alert",
            {
                "type": "overheat",
                "device_id": "env-01",
            },
        )

    async def test_15_status_event(self):
        await self.check_event(
            "status",
            {
                "device_id": "env-01",
                "status": "offline",
            },
        )

    async def test_16_multiple_subscribers(self):
        id1, queue1 = self.bus.subscribe()
        id2, queue2 = self.bus.subscribe()

        try:
            self.bus.publish(
                "reading",
                {"device_id": "env-01"},
            )

            first = await asyncio.wait_for(
                queue1.get(), timeout=1
            )

            second = await asyncio.wait_for(
                queue2.get(), timeout=1
            )

            self.assertEqual(first, second)

        finally:
            self.bus.unsubscribe(id1)
            self.bus.unsubscribe(id2)

    async def test_17_unsubscribe(self):
        subscriber_id, queue = self.bus.subscribe()

        self.bus.unsubscribe(subscriber_id)

        self.assertNotIn(
            subscriber_id,
            self.bus.subscribers,
        )

        self.bus.publish(
            "reading",
            {"device_id": "env-01"},
        )

        await asyncio.sleep(0)

        self.assertTrue(queue.empty())

    async def test_18_invalid_event(self):
        subscriber_id, queue = self.bus.subscribe()

        try:
            self.bus.publish(
                "invalid",
                {"value": 123},
            )

            await asyncio.sleep(0)

            self.assertTrue(queue.empty())

        finally:
            self.bus.unsubscribe(subscriber_id)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()

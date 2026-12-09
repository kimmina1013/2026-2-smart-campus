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

from fastapi.testclient import TestClient

from main import app
from database import (
    save_status,
    save_reading,
    save_alert,
    now_ms,
)

from auth import create_access_token
from mqtt_client import mqtt_bridge
from commands import command_manager
from events import event_bus


class APITests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.start_patch = patch.object(
            mqtt_bridge, "start"
        )
        cls.stop_patch = patch.object(
            mqtt_bridge, "stop"
        )

        cls.start_patch.start()
        cls.stop_patch.start()

        cls.addClassCleanup(cls.start_patch.stop)
        cls.addClassCleanup(cls.stop_patch.stop)

        cls.client = TestClient(app)
        cls.client.__enter__()

        cls.addClassCleanup(
            cls.client.__exit__, None, None, None
        )

        cls.viewer_token = create_access_token(
            "viewer", "viewer"
        )

        cls.manager_token = create_access_token(
            "manager", "manager"
        )

        cls.viewer = {
            "Authorization":
                f"Bearer {cls.viewer_token}"
        }

        cls.manager = {
            "Authorization":
                f"Bearer {cls.manager_token}"
        }

        cls.base_time = now_ms()

        # Synthetic devices for isolated API tests.
        save_status(
            "test-env", "env",
            "test-room", "online"
        )

        save_status(
            "test-vent", "vent",
            "test-room", "online"
        )

        save_status(
            "test-door", "door",
            "test-room", "offline"
        )

        for seq in range(1, 6):
            save_reading(
                {
                    "device_id": "test-env",
                    "type": "env",
                    "room": "test-room",
                    "seq": seq,
                    "ts": cls.base_time + seq,
                    "unit": {
                        "temperature": "C",
                        "humidity": "%"
                    },
                    "data": {
                        "temperature": 24.0 + seq,
                        "humidity": 50.0,
                    },
                },
                cls.base_time + seq * 1000,
            )

        save_alert({
            "alert_id": "test-alert-1",
            "type": "overheat",
            "device_id": "test-env",
            "room": "test-room",
            "started_at": cls.base_time,
            "created_at": cls.base_time + 1000,
            "message": "Test overheat alert",
        })

    def test_01_health(self):
        r = self.client.get("/api/v1/health")

        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok"})

    def test_02_viewer_login(self):
        r = self.client.post(
            "/api/v1/auth/login",
            json={
                "username": "viewer",
                "password": "test-viewer",
            },
        )

        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["role"], "viewer")
        self.assertEqual(
            r.json()["token_type"], "bearer"
        )
        self.assertTrue(r.json()["access_token"])

    def test_03_manager_login(self):
        r = self.client.post(
            "/api/v1/auth/login",
            json={
                "username": "manager",
                "password": "test-manager",
            },
        )

        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["role"], "manager")

    def test_04_wrong_password(self):
        r = self.client.post(
            "/api/v1/auth/login",
            json={
                "username": "viewer",
                "password": "wrong",
            },
        )

        self.assertEqual(r.status_code, 401)

    def test_05_invalid_login_body(self):
        r = self.client.post(
            "/api/v1/auth/login",
            json={"username": "viewer"},
        )

        self.assertEqual(r.status_code, 422)

    def test_06_missing_token(self):
        r = self.client.get("/api/v1/devices")

        self.assertEqual(r.status_code, 401)

    def test_07_invalid_token(self):
        r = self.client.get(
            "/api/v1/devices",
            headers={
                "Authorization": "Bearer invalid"
            },
        )

        self.assertEqual(r.status_code, 401)

    def test_08_device_list(self):
        r = self.client.get(
            "/api/v1/devices",
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)

        devices = {
            d["device_id"]: d for d in r.json()
        }

        self.assertEqual(len(devices), 3)

        self.assertEqual(
            devices["test-env"]["status"],
            "online",
        )

        self.assertEqual(
            devices["test-door"]["status"],
            "offline",
        )

        self.assertIsNone(
            devices["test-door"]["last_seen"]
        )

        for device in devices.values():
            self.assertEqual(
                set(device.keys()),
                {
                    "device_id",
                    "type",
                    "room",
                    "status",
                    "last_seen",
                },
            )

    def test_09_readings(self):
        r = self.client.get(
            "/api/v1/readings",
            params={"device_id": "test-env"},
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)

        body = r.json()

        self.assertEqual(
            set(body.keys()), {"items", "next"}
        )

        self.assertEqual(len(body["items"]), 5)
        self.assertIsNone(body["next"])

        self.assertEqual(
            [i["seq"] for i in body["items"]],
            [1, 2, 3, 4, 5],
        )

        self.assertEqual(
            body["items"][0]["data"],
            {
                "temperature": 25.0,
                "humidity": 50.0,
            },
        )

        for item in body["items"]:
            self.assertEqual(
                set(item.keys()),
                {
                    "device_id",
                    "seq",
                    "ts",
                    "received_at",
                    "data",
                },
            )

    def test_10_readings_time_filter(self):
        r = self.client.get(
            "/api/v1/readings",
            params={
                "device_id": "test-env",
                "from": self.base_time + 2000,
                "to": self.base_time + 4000,
            },
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)

        self.assertEqual(
            [i["seq"] for i in r.json()["items"]],
            [2, 3, 4],
        )

    def test_11_pagination(self):
        cursor = None
        collected = []

        for _ in range(5):
            params = {
                "device_id": "test-env",
                "limit": 2,
            }

            if cursor is not None:
                params["cursor"] = cursor

            r = self.client.get(
                "/api/v1/readings",
                params=params,
                headers=self.viewer,
            )

            self.assertEqual(r.status_code, 200)

            body = r.json()

            self.assertLessEqual(
                len(body["items"]), 2
            )

            collected.extend(
                i["seq"] for i in body["items"]
            )

            cursor = body["next"]

            if cursor is None:
                break

            self.assertIsInstance(cursor, str)

        self.assertEqual(
            collected, [1, 2, 3, 4, 5]
        )
        self.assertIsNone(cursor)

    def test_12_missing_device_id(self):
        r = self.client.get(
            "/api/v1/readings",
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 422)

    def test_13_unknown_device(self):
        r = self.client.get(
            "/api/v1/readings",
            params={"device_id": "unknown"},
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 404)

    def test_14_invalid_limit(self):
        for limit in (0, -1, 10001, "abc"):
            with self.subTest(limit=limit):
                r = self.client.get(
                    "/api/v1/readings",
                    params={
                        "device_id": "test-env",
                        "limit": limit,
                    },
                    headers=self.viewer,
                )

                self.assertEqual(r.status_code, 422)

    def test_15_invalid_cursor(self):
        for cursor in (
            "abc", "-1", "1.5",
            "999999999999999999999",
        ):
            with self.subTest(cursor=cursor):
                r = self.client.get(
                    "/api/v1/readings",
                    params={
                        "device_id": "test-env",
                        "cursor": cursor,
                    },
                    headers=self.viewer,
                )

                self.assertEqual(r.status_code, 422)

    def test_16_invalid_time_range(self):
        r = self.client.get(
            "/api/v1/readings",
            params={
                "device_id": "test-env",
                "from": 2000,
                "to": 1000,
            },
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 422)

    def test_17_alerts(self):
        r = self.client.get(
            "/api/v1/alerts",
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["items"]), 1)

        alert = r.json()["items"][0]

        self.assertEqual(
            alert["alert_id"], "test-alert-1"
        )

        self.assertEqual(
            alert["type"], "overheat"
        )

    def test_18_alert_time_filter(self):
        r = self.client.get(
            "/api/v1/alerts",
            params={
                "from": self.base_time + 2000
            },
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])

    def test_19_viewer_command_forbidden(self):
        r = self.client.post(
            "/api/v1/devices/test-vent/commands",
            json={"action": "on"},
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 403)

    def test_20_manager_command(self):
        expected = {
            "cmd_id": "test-command",
            "result": "acked",
            "state": "on",
        }

        with patch.object(
            command_manager,
            "execute",
            return_value=expected,
        ) as execute:

            r = self.client.post(
                "/api/v1/devices/test-vent/commands",
                json={"action": "on"},
                headers={
                    **self.manager,
                    "Idempotency-Key": "test-key",
                },
            )

            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json(), expected)

            execute.assert_called_once()

            kwargs = execute.call_args.kwargs

            self.assertEqual(
                kwargs["device"]["device_id"],
                "test-vent",
            )

            self.assertEqual(kwargs["action"], "on")

            self.assertEqual(
                kwargs["idempotency_key"],
                "test-key",
            )

            self.assertEqual(
                kwargs["principal"], "manager"
            )

    def test_21_non_vent_command(self):
        r = self.client.post(
            "/api/v1/devices/test-env/commands",
            json={"action": "on"},
            headers=self.manager,
        )

        self.assertEqual(r.status_code, 422)

    def test_22_unknown_device_command(self):
        r = self.client.post(
            "/api/v1/devices/unknown/commands",
            json={"action": "on"},
            headers=self.manager,
        )

        self.assertEqual(r.status_code, 404)

    def test_23_invalid_action(self):
        r = self.client.post(
            "/api/v1/devices/test-vent/commands",
            json={"action": "invalid"},
            headers=self.manager,
        )

        self.assertEqual(r.status_code, 422)

    def test_24_sse_missing_token(self):
        r = self.client.get("/api/v1/events")

        self.assertEqual(r.status_code, 401)

    def test_25_sse_invalid_token(self):
        r = self.client.get(
            "/api/v1/events",
            params={"token": "invalid"},
        )

        self.assertEqual(r.status_code, 401)

    def test_26_sse_header_only_rejected(self):
        r = self.client.get(
            "/api/v1/events",
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 401)

    def test_27_sse_valid_token(self):
        async def finite_stream():
            yield (
                'event: reading\n'
                'data: {"device_id":"test-env"}\n\n'
            )

        with patch.object(
            event_bus,
            "stream",
            side_effect=finite_stream,
        ):
            r = self.client.get(
                "/api/v1/events",
                params={"token": self.viewer_token},
            )

            self.assertEqual(r.status_code, 200)

            self.assertIn(
                "text/event-stream",
                r.headers["content-type"],
            )

            self.assertIn("event: reading", r.text)

    def test_28_rest_query_token_rejected(self):
        r = self.client.get(
            "/api/v1/devices",
            params={"token": self.viewer_token},
        )

        self.assertEqual(r.status_code, 401)

    def test_29_protected_endpoints(self):
        for path in (
            "/api/v1/devices",
            "/api/v1/readings?device_id=test-env",
            "/api/v1/alerts",
        ):
            with self.subTest(path=path):
                r = self.client.get(path)

                self.assertEqual(r.status_code, 401)

        r = self.client.post(
            "/api/v1/devices/test-vent/commands",
            json={"action": "on"},
        )

        self.assertEqual(r.status_code, 401)

    def test_30_status_only_device_readings(self):
        r = self.client.get(
            "/api/v1/readings",
            params={"device_id": "test-door"},
            headers=self.viewer,
        )

        self.assertEqual(r.status_code, 200)

        self.assertEqual(
            r.json(),
            {"items": [], "next": None},
        )


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()

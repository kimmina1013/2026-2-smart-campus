import os
import sys
import tempfile
import unittest
from pathlib import Path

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

from database import (
    init_db,
    db,
    save_status,
    save_reading,
    get_alerts,
    get_device,
)
from device_state import calculate_status
from alerts import AlertEngine


BASE = 1700000000000


class StateAlertTests(unittest.TestCase):

    def setUp(self):
        init_db()

        with db() as conn:
            conn.execute("DELETE FROM alerts")
            conn.execute("DELETE FROM readings")
            conn.execute("DELETE FROM devices")

        self.engine = AlertEngine()
        self.seq = 0

    def device(
        self,
        kind="env",
        status="online",
        last_seen=BASE,
    ):
        return {
            "device_id": "test-device",
            "type": kind,
            "room": "test-room",
            "mqtt_status": status,
            "last_seen": last_seen,
        }

    def feed(
        self,
        kind,
        data,
        elapsed=0,
        device_id=None,
    ):
        self.seq += 1

        if device_id is None:
            device_id = f"test-{kind}-01"

        timestamp = BASE + elapsed

        reading = {
            "device_id": device_id,
            "type": kind,
            "room": "test-room",
            "seq": self.seq,
            "ts": timestamp,
            "data": data,
            "unit": {},
        }

        save_reading(reading, timestamp)

        return self.engine.process_reading(
            reading,
            timestamp,
        )

    def env(self, temperature, elapsed=0):
        return self.feed(
            "env",
            {
                "temperature": temperature,
                "humidity": 50,
            },
            elapsed,
        )

    def test_01_online(self):
        self.assertEqual(
            calculate_status(
                self.device(), BASE + 5000
            ),
            "online",
        )

    def test_02_offline_priority(self):
        self.assertEqual(
            calculate_status(
                self.device(status="offline"),
                BASE + 1000,
            ),
            "offline",
        )

    def test_03_stale_boundary(self):
        self.assertEqual(
            calculate_status(
                self.device(), BASE + 30000
            ),
            "online",
        )

    def test_04_stale(self):
        self.assertEqual(
            calculate_status(
                self.device(), BASE + 30001
            ),
            "stale",
        )

    def test_05_vent_boundary(self):
        self.assertEqual(
            calculate_status(
                self.device(kind="vent"),
                BASE + 90000,
            ),
            "online",
        )

    def test_06_vent_stale(self):
        self.assertEqual(
            calculate_status(
                self.device(kind="vent"),
                BASE + 90001,
            ),
            "stale",
        )

    def test_07_door_never_stale(self):
        self.assertEqual(
            calculate_status(
                self.device(kind="door"),
                BASE + 999999,
            ),
            "online",
        )

    def test_08_status_only(self):
        self.assertEqual(
            calculate_status(
                self.device(last_seen=None),
                BASE,
            ),
            "online",
        )

    def test_09_without_status(self):
        self.assertEqual(
            calculate_status(
                self.device(status=None),
                BASE + 1000,
            ),
            "online",
        )

    def test_10_recovery(self):
        self.env(25, 0)

        device = get_device("test-env-01")

        self.assertEqual(
            calculate_status(device, BASE + 40000),
            "stale",
        )

        self.env(25, 40000)

        device = get_device("test-env-01")

        self.assertEqual(
            calculate_status(device, BASE + 40000),
            "online",
        )

    def test_11_overheat(self):
        self.assertEqual(self.env(29.99), [])

        alerts = self.env(30, 1000)

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "overheat")

    def test_12_co2_high(self):
        self.assertEqual(
            self.feed("co2", {"co2": 2499}),
            [],
        )

        alerts = self.feed(
            "co2", {"co2": 2500}, 1000
        )

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "co2_high")

    def test_13_overload(self):
        self.assertEqual(
            self.feed(
                "power",
                {"power": 599, "energy": 100},
            ),
            [],
        )

        alerts = self.feed(
            "power",
            {"power": 600, "energy": 101},
            1000,
        )

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "overload")

    def test_14_over_capacity(self):
        self.assertEqual(
            self.feed(
                "occupancy",
                {"count": 30, "capacity": 30},
            ),
            [],
        )

        alerts = self.feed(
            "occupancy",
            {"count": 31, "capacity": 30},
            1000,
        )

        self.assertEqual(len(alerts), 1)
        self.assertEqual(
            alerts[0]["type"], "over_capacity"
        )

    def test_15_fall(self):
        self.assertEqual(
            self.feed(
                "imu",
                {"samples": [[0, 0, 1, 0, 0, 0]]},
            ),
            [],
        )

        alerts = self.feed(
            "imu",
            {
                "samples": [
                    [0, 0, 1, 0, 0, 0],
                    [1.5, 2.0, 0, 0, 0, 0],
                ]
            },
            1000,
        )

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "fall")

    def test_16_door_open_long(self):
        self.feed("door", {"state": "open"})

        self.assertEqual(
            self.engine.check_doors(BASE + 119999),
            [],
        )

        alerts = self.engine.check_doors(
            BASE + 120000
        )

        self.assertEqual(len(alerts), 1)
        self.assertEqual(
            alerts[0]["type"], "door_open_long"
        )

        self.assertEqual(
            self.engine.check_doors(BASE + 121000),
            [],
        )

    def test_17_door_closed_early(self):
        self.feed("door", {"state": "open"})

        self.feed(
            "door",
            {"state": "closed"},
            119000,
        )

        self.assertEqual(
            self.engine.check_doors(BASE + 130000),
            [],
        )

    def test_18_no_duplicate_alert(self):
        self.assertEqual(len(self.env(35)), 1)

        for elapsed in [1000, 5000, 10000, 70000]:
            self.assertEqual(
                self.env(36, elapsed),
                [],
            )

        self.assertEqual(len(get_alerts()), 1)

    def test_19_merge_within_60_seconds(self):
        self.env(35, 0)
        self.env(25, 10000)

        self.assertEqual(
            self.env(35, 70000),
            [],
        )

        self.assertEqual(len(get_alerts()), 1)

    def test_20_new_episode_after_60_seconds(self):
        self.env(35, 0)
        self.env(25, 10000)

        alerts = self.env(35, 70001)

        self.assertEqual(len(alerts), 1)
        self.assertEqual(len(get_alerts()), 2)

    def test_21_independent_devices(self):
        first = self.feed(
            "env",
            {"temperature": 35, "humidity": 50},
            device_id="env-A",
        )

        second = self.feed(
            "env",
            {"temperature": 36, "humidity": 50},
            device_id="env-B",
        )

        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(len(get_alerts()), 2)

    def test_22_alert_database(self):
        self.env(35, 1000)
        self.env(25, 2000)
        self.env(35, 70000)

        alerts = get_alerts(
            from_ms=BASE + 500,
            to_ms=BASE + 1500,
        )

        self.assertEqual(len(alerts), 1)

        alert = alerts[0]

        required = {
            "alert_id",
            "type",
            "device_id",
            "room",
            "started_at",
            "created_at",
            "message",
        }

        self.assertTrue(
            required.issubset(alert.keys())
        )

        self.assertEqual(
            alert["created_at"],
            BASE + 1000,
        )


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        TEMP_DIR.cleanup()

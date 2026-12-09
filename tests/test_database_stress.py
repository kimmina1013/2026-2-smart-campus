
import os
import sys
import time
import sqlite3
import tempfile
import unittest
import threading

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app")
)

TEMP_DIR = tempfile.TemporaryDirectory()

os.environ["DATA_DIR"] = TEMP_DIR.name
os.environ["STUDENT_ID"] = "202401648"
os.environ["MQTT_USER"] = "bridge"
os.environ["MQTT_PW"] = "test-password"
os.environ["VIEWER_PW"] = "test-viewer"
os.environ["MANAGER_PW"] = "test-manager"

from database import (
    DB_PATH,
    db,
    init_db,
    save_reading,
    get_readings,
    get_device,
    now_ms,
)


def make_reading(device_id, seq, device_type="env"):
    if device_type == "imu":
        data = {
            "hz": 50,
            "fields": [
                "ax", "ay", "az",
                "gx", "gy", "gz"
            ],
            "samples": [
                [0.1, 0.2, 1.0, 0.5, 0.6, 0.7]
                for _ in range(10)
            ],
        }
    else:
        data = {
            "temperature": 25.5,
            "humidity": 50.0,
        }

    return {
        "device_id": device_id,
        "type": device_type,
        "room": "stress-test-room",
        "seq": seq,
        "ts": now_ms(),
        "data": data,
        "unit": {},
    }


class DatabaseStressTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_db()

    def setUp(self):
        with db() as conn:
            conn.execute("DELETE FROM alerts")
            conn.execute("DELETE FROM readings")
            conn.execute("DELETE FROM devices")

    def count_readings(self):
        with db() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM readings"
            ).fetchone()[0]

    def test_01_connection_settings(self):
        with db() as conn:
            journal = conn.execute(
                "PRAGMA journal_mode"
            ).fetchone()[0]

            synchronous = conn.execute(
                "PRAGMA synchronous"
            ).fetchone()[0]

            foreign_keys = conn.execute(
                "PRAGMA foreign_keys"
            ).fetchone()[0]

            busy_timeout = conn.execute(
                "PRAGMA busy_timeout"
            ).fetchone()[0]

        self.assertEqual(journal.lower(), "wal")
        self.assertEqual(synchronous, 1)
        self.assertEqual(foreign_keys, 1)
        self.assertEqual(busy_timeout, 10000)

    def test_02_concurrent_writes(self):
        def writer(worker_id):
            device_id = f"device-{worker_id}"

            return sum(
                save_reading(
                    make_reading(device_id, seq)
                )
                for seq in range(1, 501)
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(writer, range(8)))

        self.assertEqual(results, [500] * 8)
        self.assertEqual(self.count_readings(), 4000)

        for worker_id in range(8):
            result = get_readings(
                f"device-{worker_id}",
                limit=1000,
            )

            self.assertEqual(
                [item["seq"] for item in result["items"]],
                list(range(1, 501)),
            )

    def test_03_duplicate_storm(self):
        message = make_reading("duplicate-device", 1)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(
                pool.map(
                    lambda _: save_reading(message),
                    range(1000),
                )
            )

        self.assertEqual(sum(results), 1)
        self.assertEqual(self.count_readings(), 1)

    def test_04_same_seq_different_devices(self):
        for i in range(100):
            self.assertTrue(
                save_reading(
                    make_reading(f"device-{i}", 1)
                )
            )

        self.assertEqual(self.count_readings(), 100)

    def test_05_bulk_storage_and_pagination(self):
        start = time.perf_counter()

        for seq in range(1, 10001):
            self.assertTrue(
                save_reading(
                    make_reading("bulk-device", seq)
                )
            )

        elapsed = time.perf_counter() - start

        self.assertEqual(self.count_readings(), 10000)

        print(
            f"\nBulk storage: 10000 readings, "
            f"{elapsed:.3f}s, "
            f"{10000 / elapsed:.1f} readings/s"
        )

        sequences = []
        cursor = None

        while True:
            result = get_readings(
                "bulk-device",
                limit=333,
                after_seq=cursor,
            )

            sequences.extend(
                item["seq"]
                for item in result["items"]
            )

            next_cursor = result["next_cursor"]

            if next_cursor is None:
                break

            next_cursor = int(next_cursor)

            if cursor is not None:
                self.assertGreater(next_cursor, cursor)

            cursor = next_cursor

        self.assertEqual(
            sequences,
            list(range(1, 10001)),
        )

    def test_06_concurrent_reads_and_writes(self):
        started = threading.Event()
        reader_ready = threading.Event()
        finished = threading.Event()

        def writer():
            started.set()

            if not reader_ready.wait(timeout=5):
                raise TimeoutError("Reader did not start")

            try:
                for seq in range(1, 2001):
                    save_reading(
                        make_reading("live-device", seq)
                    )
            finally:
                finished.set()

        def reader():
            if not started.wait(timeout=5):
                raise TimeoutError("Writer did not start")

            checks = 0
            previous_count = 0

            reader_ready.set()

            while not finished.is_set():
                result = get_readings(
                    "live-device",
                    limit=10000,
                )

                sequences = [
                    item["seq"]
                    for item in result["items"]
                ]

                self.assertEqual(
                    sequences,
                    sorted(set(sequences)),
                )

                self.assertGreaterEqual(
                    len(sequences),
                    previous_count,
                )

                previous_count = len(sequences)
                checks += 1

                time.sleep(0.01)

            return checks

        with ThreadPoolExecutor(max_workers=2) as pool:
            writer_future = pool.submit(writer)
            reader_future = pool.submit(reader)

            writer_future.result()
            checks = reader_future.result()

        self.assertGreater(checks, 0)
        self.assertEqual(self.count_readings(), 2000)

    def test_07_temporary_database_lock(self):
        blocker = sqlite3.connect(str(DB_PATH))

        started = threading.Event()

        def writer():
            started.set()

            return save_reading(
                make_reading("locked-device", 1)
            )

        try:
            blocker.execute("BEGIN IMMEDIATE")

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(writer)

                try:
                    self.assertTrue(
                        started.wait(timeout=2)
                    )

                    time.sleep(0.5)

                    self.assertFalse(future.done())

                finally:
                    blocker.rollback()

                self.assertTrue(
                    future.result(timeout=12)
                )

        finally:
            blocker.close()

        self.assertEqual(self.count_readings(), 1)

    def test_08_transaction_rollback(self):
        message = make_reading("rollback-device", 1)

        message["data"]["temperature"] = float("nan")

        with self.assertRaises(ValueError):
            save_reading(message)

        self.assertEqual(self.count_readings(), 0)

        self.assertIsNone(
            get_device("rollback-device")
        )

    def test_09_database_reopen(self):
        message = make_reading("persistent-device", 1)

        self.assertTrue(save_reading(message))

        # Reopen and initialize the existing database.
        init_db()

        result = get_readings("persistent-device")

        self.assertEqual(len(result["items"]), 1)

        self.assertEqual(
            result["items"][0]["data"],
            message["data"],
        )

    def test_10_imu_data_preservation(self):
        expected = []

        for seq in range(1, 1001):
            message = make_reading(
                "imu-stress-device",
                seq,
                "imu",
            )

            expected.append(message["data"])

            self.assertTrue(save_reading(message))

        result = get_readings(
            "imu-stress-device",
            limit=10000,
        )

        actual = [
            item["data"]
            for item in result["items"]
        ]

        self.assertEqual(actual, expected)
        self.assertEqual(self.count_readings(), 1000)

    def test_11_last_seen_never_moves_backward(self):
        save_reading(
            make_reading("time-device", 2),
            received_at=2000,
        )

        save_reading(
            make_reading("time-device", 1),
            received_at=1000,
        )

        device = get_device("time-device")

        self.assertEqual(device["last_seen"], 2000)

    def test_12_duplicate_does_not_refresh_last_seen(self):
        message = make_reading("duplicate-time", 1)

        self.assertTrue(
            save_reading(message, received_at=1000)
        )

        self.assertFalse(
            save_reading(message, received_at=5000)
        )

        device = get_device("duplicate-time")

        self.assertEqual(device["last_seen"], 1000)


if __name__ == "__main__":
    unittest.main()

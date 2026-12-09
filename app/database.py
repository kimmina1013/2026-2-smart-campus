import json
import sqlite3
import time
from contextlib import contextmanager

from config import DB_PATH


def now_ms():
    return time.time_ns() // 1_000_000



@contextmanager
def db():
    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=10,
    )

    conn.row_factory = sqlite3.Row

    try:
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")

        yield conn

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



def init_db():
    with db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

        conn.executescript("""
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                room TEXT NOT NULL,
                mqtt_status TEXT,
                last_seen INTEGER
            );

            CREATE TABLE IF NOT EXISTS readings (
                device_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                ts INTEGER NOT NULL,
                received_at INTEGER NOT NULL,
                data TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT '{}',

                PRIMARY KEY (device_id, seq),
                FOREIGN KEY (device_id)
                    REFERENCES devices(device_id)
            );

            CREATE TABLE IF NOT EXISTS alerts (
                alert_id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                device_id TEXT NOT NULL,
                room TEXT NOT NULL,
                started_at INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                message TEXT NOT NULL,

                FOREIGN KEY (device_id)
                    REFERENCES devices(device_id)
            );

            CREATE INDEX IF NOT EXISTS idx_readings_time
                ON readings(device_id, received_at);

            CREATE INDEX IF NOT EXISTS idx_alerts_time
                ON alerts(created_at);
        """)


def save_status(device_id, device_type, room, status):
    with db() as conn:
        conn.execute("""
            INSERT INTO devices (
                device_id, type, room, mqtt_status
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                type = excluded.type,
                room = excluded.room,
                mqtt_status = excluded.mqtt_status
        """, (device_id, device_type, room, status))


def save_reading(message, received_at=None):
    if received_at is None:
        received_at = now_ms()

    device_id = message["device_id"]

    with db() as conn:
        conn.execute("""
            INSERT INTO devices (
                device_id, type, room
            )
            VALUES (?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                type = excluded.type,
                room = excluded.room
        """, (
            device_id,
            message["type"],
            message["room"],
        ))

        result = conn.execute("""
            INSERT INTO readings (
                device_id, seq, ts,
                received_at, data, unit
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, seq) DO NOTHING
        """, (
            device_id,
            message["seq"],
            message["ts"],
            received_at,
            json.dumps(
                message["data"],
                ensure_ascii=False,
                allow_nan=False,
            ),
            json.dumps(
                message.get("unit", {}),
                ensure_ascii=False,
                allow_nan=False,
            ),
        ))

        inserted = result.rowcount == 1

        if inserted:
            conn.execute("""
                UPDATE devices
                SET last_seen = CASE
                    WHEN last_seen IS NULL
                         OR last_seen < ?
                    THEN ?
                    ELSE last_seen
                END
                WHERE device_id = ?
            """, (
                received_at,
                received_at,
                device_id,
            ))

        return inserted


def get_devices():
    with db() as conn:
        rows = conn.execute("""
            SELECT * FROM devices
            ORDER BY room, type, device_id
        """).fetchall()

        return [dict(row) for row in rows]


def get_device(device_id):
    with db() as conn:
        row = conn.execute("""
            SELECT * FROM devices
            WHERE device_id = ?
        """, (device_id,)).fetchone()

        return dict(row) if row else None


def get_readings(
    device_id,
    from_ms=None,
    to_ms=None,
    limit=1000,
    after_seq=None,
):
    conditions = ["device_id = ?"]
    params = [device_id]

    if from_ms is not None:
        conditions.append("received_at >= ?")
        params.append(from_ms)

    if to_ms is not None:
        conditions.append("received_at <= ?")
        params.append(to_ms)

    if after_seq is not None:
        conditions.append("seq > ?")
        params.append(after_seq)

    query = """
        SELECT device_id, seq, ts,
               received_at, data, unit
        FROM readings
        WHERE
    """ + " AND ".join(conditions)

    query += " ORDER BY seq ASC LIMIT ?"
    params.append(limit + 1)

    with db() as conn:
        rows = conn.execute(query, params).fetchall()

    has_more = len(rows) > limit
    items = []

    for row in rows[:limit]:
        item = dict(row)
        item["data"] = json.loads(item["data"])
        item["unit"] = json.loads(item["unit"])
        items.append(item)

    next_cursor = (
        str(items[-1]["seq"])
        if has_more and items
        else None
    )

    return {
        "items": items,
        "next_cursor": next_cursor,
    }


def get_latest_reading(device_id):
    with db() as conn:
        row = conn.execute("""
            SELECT * FROM readings
            WHERE device_id = ?
            ORDER BY received_at DESC, seq DESC
            LIMIT 1
        """, (device_id,)).fetchone()

    if row is None:
        return None

    item = dict(row)
    item["data"] = json.loads(item["data"])
    item["unit"] = json.loads(item["unit"])
    return item


def save_alert(alert):
    with db() as conn:
        result = conn.execute("""
            INSERT INTO alerts (
                alert_id, type, device_id, room,
                started_at, created_at, message
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(alert_id) DO NOTHING
        """, (
            alert["alert_id"],
            alert["type"],
            alert["device_id"],
            alert["room"],
            alert["started_at"],
            alert["created_at"],
            alert["message"],
        ))

        return result.rowcount == 1


def get_alerts(from_ms=None, to_ms=None):
    conditions = ["1 = 1"]
    params = []

    if from_ms is not None:
        conditions.append("created_at >= ?")
        params.append(from_ms)

    if to_ms is not None:
        conditions.append("created_at <= ?")
        params.append(to_ms)

    query = (
        "SELECT * FROM alerts WHERE "
        + " AND ".join(conditions)
        + " ORDER BY created_at ASC, alert_id ASC"
    )

    with db() as conn:
        rows = conn.execute(query, params).fetchall()

        return [dict(row) for row in rows]

import hashlib
import os
import secrets
from pathlib import Path


# Student configuration
STUDENT_ID = os.environ["STUDENT_ID"]

# MQTT topic prefix
TOPIC_PREFIX = (
    "inu/s"
    + hashlib.sha256(STUDENT_ID.encode()).hexdigest()[:4]
)

# MQTT broker
MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PW = os.environ["MQTT_PW"]
MQTT_KEEPALIVE = 30

# Database
DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "smart_campus.db"

# Authentication
VIEWER_PW = os.environ["VIEWER_PW"]
MANAGER_PW = os.environ["MANAGER_PW"]

JWT_SECRET = os.getenv("JWT_SECRET") or secrets.token_hex(32)
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_SECONDS = 86400

# Device types
DEVICE_TYPES = frozenset({
    "env",
    "co2",
    "occupancy",
    "door",
    "power",
    "imu",
    "vent",
})

# Device status thresholds (milliseconds)
DEFAULT_STALE_MS = 30_000
VENT_STALE_MS = 90_000

# Alert thresholds
OVERHEAT_THRESHOLD = 30
CO2_HIGH_THRESHOLD = 2500
OVERLOAD_THRESHOLD = 600
FALL_THRESHOLD = 2.5

DOOR_OPEN_LONG_MS = 120_000
ALERT_MERGE_MS = 60_000

# Command configuration
COMMAND_TIMEOUT_SECONDS = 12
IDEMPOTENCY_TTL_SECONDS = 600
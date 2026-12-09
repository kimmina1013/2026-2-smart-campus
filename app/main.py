import re

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Query,
    Header,
)

from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictStr

from database import (
    init_db,
    get_device,
    get_readings,
    get_alerts,
)

from device_state import list_device_states

from auth import (
    authenticate_user,
    create_access_token,
    get_current_user,
    require_manager,
    get_sse_user,
    unauthorized,
)

from mqtt_client import mqtt_bridge
from commands import command_manager
from events import event_bus

from config import (
    TOPIC_PREFIX,
    OVERHEAT_THRESHOLD,
    CO2_HIGH_THRESHOLD,
    OVERLOAD_THRESHOLD,
    FALL_THRESHOLD,
)


# --------------------------------------------------
# Application lifecycle
# --------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()

    try:
        mqtt_bridge.start()
        yield
    finally:
        mqtt_bridge.stop()


app = FastAPI(
    title="Smart Campus IoT Service",
    description=(
        "Smart Campus IoT monitoring "
        "and ventilation control API"
    ),
    version="1.0.0",
    lifespan=lifespan,
)

API_PREFIX = "/api/v1"
MAX_SQLITE_INT = 9223372036854775807


# --------------------------------------------------
# Request models
# --------------------------------------------------

class LoginRequest(BaseModel):
    username: StrictStr
    password: StrictStr


class CommandRequest(BaseModel):
    action: Literal["on", "off"]


# --------------------------------------------------
# Query validation
# --------------------------------------------------

def validate_time_range(from_ms, to_ms):
    if (
        from_ms is not None
        and to_ms is not None
        and from_ms > to_ms
    ):
        raise HTTPException(
            status_code=422,
            detail="from must not exceed to",
        )


def decode_cursor(cursor):
    if cursor is None:
        return None

    if not re.fullmatch(r"[0-9]{1,19}", cursor):
        raise HTTPException(
            status_code=422,
            detail="Invalid cursor",
        )

    value = int(cursor)

    if value > MAX_SQLITE_INT:
        raise HTTPException(
            status_code=422,
            detail="Invalid cursor",
        )

    return value


def require_device(device_id):
    device = get_device(device_id)

    if device is None:
        raise HTTPException(
            status_code=404,
            detail="Device not found",
        )

    return device


# --------------------------------------------------
# 1. Health check
# --------------------------------------------------

@app.get(f"{API_PREFIX}/health")
def health():
    return {"status": "ok"}

@app.get(f"{API_PREFIX}/dashboard/config")
def dashboard_config(
    user: dict = Depends(get_current_user),
):
    return {
        "topic_prefix": TOPIC_PREFIX,
        "thresholds": {
            "env:temperature": OVERHEAT_THRESHOLD,
            "co2:co2": CO2_HIGH_THRESHOLD,
            "power:power": OVERLOAD_THRESHOLD,
            "imu:accel_peak": FALL_THRESHOLD,
        },
    }
# --------------------------------------------------
# 2. Authentication
# --------------------------------------------------

@app.post(f"{API_PREFIX}/auth/login")
def login(body: LoginRequest):
    role = authenticate_user(
        body.username,
        body.password,
    )

    if role is None:
        raise unauthorized()

    token = create_access_token(
        body.username,
        role,
    )

    return {
        "access_token": token,
        "token_type": "bearer",
        "role": role,
    }


# --------------------------------------------------
# 3. Device list
# --------------------------------------------------

@app.get(f"{API_PREFIX}/devices")
def devices(
    user: dict = Depends(get_current_user),
):
    return list_device_states()


# --------------------------------------------------
# 4. Sensor readings
# --------------------------------------------------

@app.get(f"{API_PREFIX}/readings")
def readings(
    device_id: str = Query(
        ...,
        min_length=1,
    ),
    from_ms: int | None = Query(
        default=None,
        alias="from",
        ge=0,
        le=MAX_SQLITE_INT,
    ),
    to_ms: int | None = Query(
        default=None,
        alias="to",
        ge=0,
        le=MAX_SQLITE_INT,
    ),
    limit: int = Query(
        default=1000,
        ge=1,
        le=10000,
    ),
    cursor: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    validate_time_range(from_ms, to_ms)

    after_seq = decode_cursor(cursor)

    require_device(device_id)

    result = get_readings(
        device_id=device_id,
        from_ms=from_ms,
        to_ms=to_ms,
        limit=limit,
        after_seq=after_seq,
    )

    items = [
        {
            "device_id": item["device_id"],
            "seq": item["seq"],
            "ts": item["ts"],
            "received_at": item["received_at"],
            "data": item["data"],
        }
        for item in result["items"]
    ]

    return {
        "items": items,
        "next": result["next_cursor"],
    }


# --------------------------------------------------
# 5. Alerts
# --------------------------------------------------

@app.get(f"{API_PREFIX}/alerts")
def alerts(
    from_ms: int | None = Query(
        default=None,
        alias="from",
        ge=0,
        le=MAX_SQLITE_INT,
    ),
    to_ms: int | None = Query(
        default=None,
        alias="to",
        ge=0,
        le=MAX_SQLITE_INT,
    ),
    user: dict = Depends(get_current_user),
):
    validate_time_range(from_ms, to_ms)

    return {
        "items": get_alerts(
            from_ms=from_ms,
            to_ms=to_ms,
        )
    }

# --------------------------------------------------
# 5-1. Active alerts for dashboard
# --------------------------------------------------

@app.get(f"{API_PREFIX}/alerts/active")
def active_alerts(
    user: dict = Depends(get_current_user),
):
    episodes = (
        mqtt_bridge.alert_engine.get_active_episodes()
    )

    devices = {
        device["device_id"]: device
        for device in list_device_states()
    }

    items = []
    unavailable = []

    for episode in episodes:
        device = devices.get(episode["device_id"])

        if device is None:
            continue

        items.append({
            **episode,
            "room": device["room"],
            "status": device["status"],
            "last_seen": device["last_seen"],
            "confirmed": device["status"] == "online",
        })

    for device in devices.values():
        if device["status"] != "online":
            unavailable.append({
                "device_id": device["device_id"],
                "room": device["room"],
                "type": device["type"],
                "status": device["status"],
            })

    return {
        "items": items,
        "unavailable": unavailable,
    }
# --------------------------------------------------
# 6. Ventilation commands
# --------------------------------------------------

@app.post(
    f"{API_PREFIX}/devices/{{device_id}}/commands"
)
def commands(
    device_id: str,
    body: CommandRequest,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    user: dict = Depends(require_manager),
):
    device = require_device(device_id)

    if device["type"] != "vent":
        raise HTTPException(
            status_code=422,
            detail="Device is not a vent",
        )

    return command_manager.execute(
        device=device,
        action=body.action,
        idempotency_key=idempotency_key,
        principal=user["username"],
    )


# --------------------------------------------------
# 7. Server-Sent Events
# --------------------------------------------------

@app.get(f"{API_PREFIX}/events")
async def events(
    user: dict = Depends(get_sse_user),
):
    return StreamingResponse(
        event_bus.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


# --------------------------------------------------
# Web dashboard
# --------------------------------------------------

STATIC_DIR = Path(__file__).resolve().parent / "static"

if STATIC_DIR.is_dir():
    app.mount(
        "/",
        StaticFiles(
            directory=str(STATIC_DIR),
            html=True,
        ),
        name="dashboard",
    )

import logging
import threading
import uuid

import paho.mqtt.client as mqtt

from config import (
    MQTT_HOST,
    MQTT_PORT,
    MQTT_USER,
    MQTT_PW,
    MQTT_KEEPALIVE,
    TOPIC_PREFIX,
)

from database import (
    now_ms,
    save_status,
    save_reading,
    get_device,
    get_devices,
)

from validators import (
    parse_topic,
    parse_json,
    validate_reading,
)

from device_state import calculate_status
from alerts import AlertEngine
from commands import command_manager
from events import event_bus


logger = logging.getLogger("smart-campus.mqtt")


class MQTTBridge:

    def __init__(self):
        self.client = mqtt.Client(
            callback_api_version=(
                mqtt.CallbackAPIVersion.VERSION2
            ),
            client_id=f"bridge-{uuid.uuid4().hex[:12]}",
            protocol=mqtt.MQTTv311,
        )

        self.client.username_pw_set(
            MQTT_USER,
            MQTT_PW,
        )

        self.client.reconnect_delay_set(
            min_delay=1,
            max_delay=30,
        )

        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.client.on_subscribe = self.on_subscribe

        self.alert_engine = AlertEngine()

        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.connected = threading.Event()

        self.monitor_thread = None
        self.started = False

        self.status_cache = {}

    def start(self):
        if self.started:
            return

        self.stop_event.clear()

        command_manager.set_publisher(self.publish)

        self.client.connect_async(
            MQTT_HOST,
            MQTT_PORT,
            keepalive=MQTT_KEEPALIVE,
        )

        self.client.loop_start()

        self.monitor_thread = threading.Thread(
            target=self.monitor_loop,
            name="device-monitor",
            daemon=True,
        )

        self.monitor_thread.start()
        self.started = True

        logger.info("MQTT bridge started")

    def stop(self):
        if not self.started:
            return

        self.stop_event.set()

        if self.monitor_thread is not None:
            self.monitor_thread.join(timeout=5)

        self.connected.clear()

        self.client.disconnect()
        self.client.loop_stop()

        self.started = False

        logger.info("MQTT bridge stopped")

    def on_connect(
        self,
        client,
        userdata,
        flags,
        reason_code,
        properties,
    ):
        if reason_code.is_failure:
            self.connected.clear()

            logger.warning(
                "MQTT connection rejected: %s",
                reason_code,
            )

            return

        self.connected.clear()

        result, mid = client.subscribe(
            f"{TOPIC_PREFIX}/#",
            qos=1,
        )

        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.error(
                "MQTT subscribe failed: %s",
                result,
            )

            client.disconnect()
            return

        logger.info(
            "MQTT connected, subscribing: %s/#",
            TOPIC_PREFIX,
        )

    def on_subscribe(
        self,
        client,
        userdata,
        mid,
        reason_code_list,
        properties,
    ):
        if any(
            code.is_failure
            for code in reason_code_list
        ):
            self.connected.clear()
            logger.error("MQTT subscription rejected")
            return

        self.connected.set()

        logger.info("MQTT subscription ready")

    def on_disconnect(
        self,
        client,
        userdata,
        disconnect_flags,
        reason_code,
        properties,
    ):
        self.connected.clear()

        if not self.stop_event.is_set():
            logger.warning(
                "MQTT disconnected: %s",
                reason_code,
            )

    def publish(
        self,
        topic,
        payload,
        qos=1,
        retain=False,
    ):
        if not self.connected.is_set():
            return False

        info = parse_topic(topic)

        if info is None or info["kind"] != "cmd":
            return False

        try:
            result = self.client.publish(
                topic,
                payload,
                qos=qos,
                retain=retain,
            )

            return (
                result.rc == mqtt.MQTT_ERR_SUCCESS
            )

        except Exception:
            logger.exception("MQTT publish failed")
            return False

    def on_message(
        self,
        client,
        userdata,
        message,
    ):
        received_at = now_ms()

        try:
            self.process_message(
                message.topic,
                message.payload,
                received_at,
            )

        except Exception:
            logger.exception(
                "MQTT message processing failed: %s",
                message.topic,
            )

    def process_message(
        self,
        topic,
        payload,
        received_at=None,
    ):
        if received_at is None:
            received_at = now_ms()

        info = parse_topic(topic)

        if info is None:
            return False

        kind = info["kind"]

        # Ignore our own command messages.
        if kind == "cmd":
            return False

        with self.lock:

            if kind == "status":
                return self.process_status(
                    info,
                    payload,
                    received_at,
                )

            if kind == "ack":
                return self.process_ack(
                    info,
                    payload,
                )

            if kind == "data":
                return self.process_reading(
                    info,
                    payload,
                    received_at,
                )

        return False

    def process_status(
        self,
        info,
        payload,
        received_at,
    ):
        try:
            status = (
                payload.decode("utf-8")
                if isinstance(payload, bytes)
                else payload
            )

        except UnicodeError:
            return False

        if status not in ("online", "offline"):
            return False

        save_status(
            info["device_id"],
            info["type"],
            info["room"],
            status,
        )

        self.refresh_device_status(
            info["device_id"],
            received_at,
        )

        return True

    def process_ack(self, info, payload):
        ack = parse_json(payload)

        if not isinstance(ack, dict):
            return False

        command_manager.handle_ack(
            info["device_id"],
            ack,
        )

        return True

    def process_reading(
        self,
        info,
        payload,
        received_at,
    ):
        reading = validate_reading(
            info,
            payload,
        )

        if reading is None:
            return False

        inserted = save_reading(
            reading,
            received_at,
        )

        if not inserted:
            return False

        self.refresh_device_status(
            reading["device_id"],
            received_at,
        )

        if reading["type"] == "vent":
            command_manager.handle_reading(reading)

        # Preserve every valid reading in SQLite.
        # IMU readings are excluded from live SSE
        # to avoid excessive browser traffic.
        if reading["type"] != "imu":
            event_bus.publish(
                "reading",
                {
                    **reading,
                    "received_at": received_at,
                },
            )

        alerts = self.alert_engine.process_reading(
            reading,
            received_at,
        )

        for alert in alerts:
            event_bus.publish(
                "alert",
                alert,
            )

        return True

    def refresh_device_status(
        self,
        device_id,
        current_time,
    ):
        device = get_device(device_id)

        if device is None:
            return

        self.emit_status_if_changed(
            device,
            current_time,
        )

    def emit_status_if_changed(
        self,
        device,
        current_time,
    ):
        device_id = device["device_id"]

        status = calculate_status(
            device,
            current_time,
        )

        previous = self.status_cache.get(device_id)

        if previous == status:
            return

        self.status_cache[device_id] = status

        event_bus.publish(
            "status",
            {
                "device_id": device_id,
                "type": device["type"],
                "room": device["room"],
                "status": status,
                "last_seen": device["last_seen"],
            },
        )

    def monitor_once(self, current_time=None):
        if current_time is None:
            current_time = now_ms()

        with self.lock:

            for device in get_devices():
                self.emit_status_if_changed(
                    device,
                    current_time,
                )

            alerts = self.alert_engine.check_doors(
                current_time,
            )

            for alert in alerts:
                event_bus.publish(
                    "alert",
                    alert,
                )

    def monitor_loop(self):
        while not self.stop_event.is_set():

            try:
                self.monitor_once()

            except Exception:
                logger.exception(
                    "Device monitoring failed"
                )

            self.stop_event.wait(1)


mqtt_bridge = MQTTBridge()
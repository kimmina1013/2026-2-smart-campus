import asyncio
import json
import threading
import uuid


class EventBus:

    def __init__(self):
        self.lock = threading.RLock()
        self.subscribers = {}
        self.queue_size = 1024

    def subscribe(self):
        subscriber_id = uuid.uuid4().hex

        loop = asyncio.get_running_loop()

        queue = asyncio.Queue(
            maxsize=self.queue_size
        )

        with self.lock:
            self.subscribers[subscriber_id] = (
                loop,
                queue,
            )

        return subscriber_id, queue

    def unsubscribe(self, subscriber_id):
        with self.lock:
            self.subscribers.pop(
                subscriber_id,
                None,
            )

    @staticmethod
    def _enqueue(queue, message):
        # Prevent unbounded memory usage.
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass

        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            pass

    def publish(self, event_type, data):
        if event_type not in (
            "reading",
            "alert",
            "status",
        ):
            return

        message = (
            f"event: {event_type}\n"
            f"data: {json.dumps(data, ensure_ascii=False, allow_nan=False)}\n\n"
        )

        with self.lock:
            subscribers = list(
                self.subscribers.items()
            )

        for subscriber_id, (loop, queue) in subscribers:
            try:
                loop.call_soon_threadsafe(
                    self._enqueue,
                    queue,
                    message,
                )
            except RuntimeError:
                self.unsubscribe(subscriber_id)

    async def stream(self):
        subscriber_id, queue = self.subscribe()

        try:
            yield ": connected\n\n"

            while True:
                try:
                    message = await asyncio.wait_for(
                        queue.get(),
                        timeout=10,
                    )

                    yield message

                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"

        finally:
            self.unsubscribe(subscriber_id)


event_bus = EventBus()

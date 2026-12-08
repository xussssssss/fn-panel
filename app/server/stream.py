"""SSE 实时推送：心跳 + 断线自动重连，广播线程安全。"""
from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Iterator

_subscribers: set[queue.Queue] = set()
_lock = threading.Lock()


def subscribe() -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=20)
    with _lock:
        _subscribers.add(q)
    return q


def unsubscribe(q: queue.Queue) -> None:
    with _lock:
        _subscribers.discard(q)


def broadcast(event: str, data: object) -> None:
    payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    with _lock:
        targets = list(_subscribers)
    for q in targets:
        try:
            q.put_nowait(payload)
        except queue.Full:
            # 慢消费者直接丢帧，不影响主循环
            pass


def stream(q: queue.Queue, heartbeat: float = 15.0) -> Iterator[bytes]:
    try:
        while True:
            try:
                item = q.get(timeout=heartbeat)
                yield item.encode("utf-8")
            except queue.Empty:
                yield b": heartbeat\n\n"
    finally:
        unsubscribe(q)

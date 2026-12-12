import ipaddress
import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.config import DAILY_CAPS, DIMENSIONS, VISITOR_PER_DAY, VISITOR_PER_MINUTE
from app.errors import AppError, provider_call
from app.index import get_index

log = logging.getLogger("mini_rag")
NAMESPACE = "usage"
RECORD = "daily-usage"

lock = threading.Lock()
writer = ThreadPoolExecutor(1)
usage = {"day": None, "counts": {}}
visitors = {"day": None, "requests": {}}


def today():
    return datetime.now(timezone.utc).date().isoformat()


# Stops work early if the remaining daily calls cannot finish it.
def check_caps(**calls):
    with lock:
        load_usage()
        for name, count in calls.items():
            require_room(name, count)


def spend(name):
    with lock:
        load_usage()
        require_room(name, 1)
        usage["counts"][name] = usage["counts"].get(name, 0) + 1
        snapshot = {"day": usage["day"], **usage["counts"]}
    writer.submit(save_usage, snapshot)


def require_room(name, count):
    if usage["counts"].get(name, 0) + count > DAILY_CAPS[name]:
        log.warning("daily %s cap reached", name)
        raise AppError(429, "This demo has used its shared limit for today. It resets at midnight UTC.")


def load_usage():
    # The server restarts often on a free plan, so the count is kept in Pinecone and read once a day or restart.
    day = today()
    if usage["day"] == day:
        return
    index = get_index()
    with provider_call("Pinecone"):
        record = index.fetch(ids=[RECORD], namespace=NAMESPACE).vectors.get(RECORD)
    saved = record.metadata if record and record.metadata["day"] == day else {}
    usage["counts"] = {name: int(saved.get(name, 0)) for name in DAILY_CAPS}
    usage["day"] = day


def save_usage(snapshot):
    try:
        values = [1.0] + [0.0] * (DIMENSIONS - 1)
        get_index().upsert(vectors=[{"id": RECORD, "values": values, "metadata": snapshot}], namespace=NAMESPACE)
    except Exception as error:
        log.warning("daily usage was not saved: %s", type(error).__name__)


def limit_visitor(visitor):
    now = time.monotonic()
    with lock:
        if visitors["day"] != today():
            visitors.update(day=today(), requests={})
        count, recent = visitors["requests"].setdefault(visitor, [0, deque()])
        while recent and now - recent[0] >= 60:
            recent.popleft()
        if count >= VISITOR_PER_DAY:
            raise AppError(429, f"You have reached the limit of {VISITOR_PER_DAY} requests a day. It resets at midnight UTC.")
        if len(recent) >= VISITOR_PER_MINUTE:
            wait = int(60 - (now - recent[0])) + 1
            raise AppError(429, f"That is too many requests. Try again in {wait} seconds.")
        recent.append(now)
        visitors["requests"][visitor][0] += 1


def visitor_address(request):
    address = request.client.host if request.client else "unknown"
    if os.getenv("RENDER"):
        # Visitors can fake X-Forwarded-For. Cloudflare, in front of Render, sets this header itself.
        address = request.headers.get("cf-connecting-ip") or address
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    # One IPv6 visitor usually controls a whole /64 block.
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)

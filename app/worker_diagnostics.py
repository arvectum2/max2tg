"""Read-only local MAX observation; no network probe or message data."""
import math
import time

RX_TTL = 240
STATES = frozenset({"AUTH_REQUIRED", "DISCONNECTED", "AUTHORIZED_RECENT_RX",
                    "AUTHORIZED_STALE_RX", "UNKNOWN"})


def observe(client, *, clock=time.monotonic):
    if getattr(client, "_auth_required", None) is True:
        return "AUTH_REQUIRED"
    socket = getattr(client, "_ws", None)
    if socket is None or getattr(socket, "closed", None) is True:
        return "DISCONNECTED"
    if getattr(socket, "closed", None) is not False or getattr(client, "_authorized", None) is not True:
        return "UNKNOWN"
    rx = getattr(client, "_last_rx_monotonic", None)
    if type(rx) not in (int, float) or not math.isfinite(rx):
        return "UNKNOWN"
    age = clock() - rx
    if not math.isfinite(age) or age < 0:
        return "UNKNOWN"
    return "AUTHORIZED_RECENT_RX" if age <= RX_TTL else "AUTHORIZED_STALE_RX"

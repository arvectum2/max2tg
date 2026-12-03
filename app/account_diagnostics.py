"""Read-only, owner-scoped registry diagnostics. Never assert live health."""
import math
import sqlite3
import time

STATES = {
    "UNCONFIGURED": "не настроена", "STOPPED": "остановлена",
    "STARTING": "запускается", "ONLINE": "ранее отмечена как online",
    "AUTH_REQUIRED": "нужен повторный вход", "RECONNECTING": "переподключение",
    "ERROR": "ошибка", "PAUSED": "приостановлена", "CRASHED": "сбой",
}
MAX_ROWS = 20
MAX_AGE = 120
UNAVAILABLE = "MAX2TG — диагностика\nДанные временно недоступны. Повтори /diagnostics позже."


def diagnostic_text(plane, actor, *, now=None, gateway=None, worker_labels=None):
    if type(actor) is not int or not 0 < actor < 2**63:
        raise ValueError("Invalid actor")
    now = time.time() if now is None else now
    try:
        rows = plane.db.execute("""
            SELECT c.session_id,c.status,c.desired_active,c.updated_at
            FROM tg_owners o JOIN capsules c ON c.user_id=o.user_id
            WHERE o.tg_user_id=? ORDER BY c.session_id LIMIT ?
        """, (str(actor), MAX_ROWS + 1)).fetchall()
    except sqlite3.Error:
        return UNAVAILABLE
    return format_diagnostic(rows, now=now, gateway=gateway, actor=actor, worker_labels=worker_labels)


def format_diagnostic(rows, *, now, gateway=None, actor=None, worker_labels=None):
    lines = ["MAX2TG — диагностика", "Состояние реестра (не проверка соединения)."]
    if not rows:
        lines.append("Нет доступных сессий.")
    for i, row in enumerate(rows[:MAX_ROWS], 1):
        stamp = row["updated_at"]
        fresh = (type(stamp) in (int, float) and math.isfinite(stamp)
                 and 0 <= now - stamp <= MAX_AGE)
        state = STATES.get(row["status"], "неизвестно") if fresh else "неизвестно (данные устарели или недостоверны)"
        active = {0: "выключена", 1: "включена"}.get(row["desired_active"], "неизвестно")
        lines.append(f"Сессия {i}: {state}; настройка: {active}.")
        if gateway is not None and i <= 4:
            try:
                lines.extend(gateway.describe(actor, row["session_id"], worker_state=(worker_labels or {}).get(row["session_id"])))
            except (PermissionError, ValueError, sqlite3.Error):
                lines.append("Шлюз: данные недоступны.")
    if gateway is not None and len(rows) > 4:
        lines.append("Телеметрия шлюза показана для первых 4 сессий.")
    if len(rows) > MAX_ROWS:
        lines.append("Показаны первые 20 сессий.")
    footer = ["MAX: живое соединение не проверено.",
                  "Telegram: polling и доставка не проверены." if gateway is None else "Доставка до MAX/Telegram не подтверждается статусом шлюза.",
                  "Очередь, задержка, последний успех: нет подтверждённых данных." if gateway is None else "Сквозная задержка доставки: нет подтверждённых данных.",
                  "Если требуется помощь, повтори /diagnostics позже."]
    def units(value):
        return len(value.encode("utf-16-le"))//2
    text="\n".join(lines+footer)
    if units(text)<=4096:
        return text
    # Preserve the disclaimers even when the bounded page is too long.
    note="Часть диагностических данных не показана из-за лимита сообщения."
    while lines and units("\n".join(lines+[note]+footer))>4096:
        lines.pop()
    return "\n".join(lines+[note]+footer)

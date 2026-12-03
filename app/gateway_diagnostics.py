"""Bounded read-only central gateway observation, never a MAX health probe."""
import asyncio
import math
import os
import stat
from contextlib import ExitStack, closing
from types import SimpleNamespace
import sqlite3
import time

LIMIT = 100
POLL_TTL = 75
READ_SECONDS = .25
PAGE_SECONDS = 1.25
WORKER_LABELS = {
    "AUTH_REQUIRED": "требуется повторный вход",
    "DISCONNECTED": "worker сообщает об отключении",
    "AUTHORIZED_RECENT_RX": "worker авторизован, недавно получены данные",
    "AUTHORIZED_STALE_RX": "worker авторизован, входящие данные устарели",
    "UNKNOWN": "нет подтверждения",
}


def bounded_count(db, table, sid, status):
    # Fixed table names; leading (status, session_id) indexes already exist.
    if table == "telegram_ingress":
        sql = "SELECT COUNT(*) FROM (SELECT 1 FROM telegram_ingress WHERE status=? AND session_id=? LIMIT ?)"
    elif table == "telegram_egress":
        sql = "SELECT COUNT(*) FROM (SELECT 1 FROM telegram_egress WHERE status=? AND session_id=? LIMIT ?)"
    else:
        raise ValueError("Unknown ledger")
    n = db.execute(sql, (status, sid, LIMIT + 1)).fetchone()[0]
    return f">{LIMIT}" if n > LIMIT else str(n)


def _receipt_observation(db, table, sid, now):
    # The existing session/status indexes support bounded sampling. Only
    # claim the latest within the complete retained set, never a partial scan.
    if table=="telegram_ingress":
        rows=db.execute("SELECT updated_at,NULL AS created_at FROM telegram_ingress WHERE status='ACKED' AND session_id=? LIMIT ?",(sid,LIMIT+1)).fetchall()
    elif table=="telegram_egress":
        rows=db.execute("SELECT updated_at,created_at,telegram_id FROM telegram_egress WHERE status='SENT' AND session_id=? LIMIT ?",(sid,LIMIT+1)).fetchall()
    else:
        raise ValueError("Unknown ledger")
    if not rows or len(rows)>LIMIT:
        return "нет полного подтверждения в пределах выборки"
    def valid(value):
        return type(value) in (int,float) and math.isfinite(value) and 0<value<=now
    if any(not valid(r["updated_at"]) or (table=="telegram_egress" and (type(r["telegram_id"]) is not int or r["telegram_id"]<=0)) for r in rows):
        return "нет достоверного времени подтверждения"
    last=max(rows,key=lambda r:r["updated_at"])
    result=f"последнее подтверждение текстового журнала {int(now-last['updated_at'])} с назад"
    if table=="telegram_egress":
        created=last["created_at"]
        if valid(created) and created<=last["updated_at"]:
            result+=f"; время в журнале {last['updated_at']-created:.1f} с"
    return result


def _open_read(stack, path, deadline):
    # Trusted paths only; never create a database or alter the live connection.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Unsafe diagnostic database")
    db = stack.enter_context(closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,
                                                     timeout=.05,isolation_level=None)))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.set_progress_handler(lambda: int(time.monotonic()>=deadline),100)
    db.execute("BEGIN")
    return db


def _read_snapshot(paths, actor, mounted, key_paths, *, deadline):
    from app.account_diagnostics import MAX_ROWS
    with ExitStack() as stack:
        db = _open_read(stack,paths[0],deadline)
        rows = db.execute("""
            SELECT c.session_id,c.status,c.desired_active,c.updated_at
            FROM tg_owners o JOIN capsules c ON c.user_id=o.user_id
            WHERE o.tg_user_id=? ORDER BY c.session_id LIMIT ?
        """,(str(actor),MAX_ROWS+1)).fetchall()
        ledgers = None
        details = {}
        now=time.time()
        for row in rows[:4]:
            if time.monotonic()>=deadline:
                raise TimeoutError()
            sid = row["session_id"]
            if sid not in mounted or row["desired_active"]!=1:
                continue
            route = db.execute("""
                SELECT r.tg_chat_id,r.user_id FROM tg_routes r
                JOIN tg_owners o ON o.user_id=r.user_id
                JOIN capsules c ON c.session_id=r.session_id AND c.user_id=r.user_id
                WHERE r.session_id=? AND o.tg_user_id=? AND r.status='ACTIVE' AND c.desired_active=1
            """,(sid,str(actor))).fetchone()
            if route is None:
                continue
            if ledgers is None:
                ledgers=(_open_read(stack,paths[1],deadline),_open_read(stack,paths[2],deadline))
            lines=[]
            for ledger,table,direction,pending,inflight in (
                (ledgers[0],"telegram_ingress","TG→MAX","RECEIVED","INFLIGHT"),
                (ledgers[1],"telegram_egress","MAX→TG","QUEUED","SENDING")):
                values=[bounded_count(ledger,table,sid,status) for status in (pending,inflight,"UNKNOWN","BLOCKED")]
                lines.append(f"{direction}: ждут {values[0]}, в работе {values[1]}, неизвестно {values[2]}, заблокировано {values[3]}.")
                lines.append(direction+": "+_receipt_observation(ledger,table,sid,now)+".")
            key=None
            if sid in key_paths:
                try:
                    fd=os.open(key_paths[sid],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    try:
                        info=os.fstat(fd)
                        if (stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
                                and not info.st_mode&0o077 and info.st_nlink==1 and info.st_size==32):
                            candidate=os.read(fd,33)
                            if len(candidate)==32:key=candidate
                    finally:os.close(fd)
                except OSError:pass
            details[sid]=(tuple(route),lines,key)
        if time.monotonic()>=deadline:raise TimeoutError()
        return rows,details


class GatewayDiagnostics:
    def __init__(self, runtime, *, clock=time.monotonic):
        self.runtime = runtime
        self.clock = clock
        self.last_poll = None
        self.poll_state = "unknown"
        self._read_job = None
        self._page_active = False

    def poll_success(self):
        self.last_poll = self.clock()
        self.poll_state = "received"

    def poll_unavailable(self):
        self.poll_state = "unavailable"

    def polling_label(self):
        if self.poll_state == "unavailable":
            return "последняя попытка недоступна"
        if self.last_poll is not None:
            age = self.clock() - self.last_poll
            if math.isfinite(age) and 0 <= age <= POLL_TTL:
                return f"ответ Bot API получен {int(age)} с назад"
        return "нет свежего подтверждения"

    async def _read(self, actor, mounted, keys):
        rt=self.runtime
        if self._read_job is not None and not self._read_job.done():
            raise TimeoutError("Diagnostic reader occupied")
        if not rt.started or rt.inbox is None or rt.egress is None:
            raise RuntimeError("Diagnostic runtime stopped")
        paths=(rt.registry.db_path,rt.inbox.path,rt.egress.path)
        task=asyncio.create_task(asyncio.to_thread(_read_snapshot,paths,actor,mounted,keys,
                                                   deadline=time.monotonic()+READ_SECONDS))
        self._read_job=task
        # Cancellation of the caller must not free a still-running thread slot.
        def finished(t):
            if self._read_job is t:
                self._read_job=None
            if not t.cancelled():
                t.exception()
        task.add_done_callback(finished)
        return await asyncio.wait_for(asyncio.shield(task),READ_SECONDS)

    def _ready_generation(self,sid):
        rt=self.runtime
        if rt.started and rt.channels is not None and sid in rt.channels and sid in rt._opened and rt._dispatch_allowed(sid):
            return rt.guard.generation.get(sid,0)
        return None

    async def read_text(self, actor):
        from app.account_diagnostics import UNAVAILABLE,format_diagnostic
        from app.telegram_ipc import ipc_key_path,worker_diagnostic
        if type(actor) is not int or not 0<actor<2**63:
            return UNAVAILABLE
        if self._page_active:
            return UNAVAILABLE
        self._page_active=True
        rt=self.runtime
        try:
            async with asyncio.timeout(PAGE_SECONDS):
                mounted=frozenset(rt.channels or ())
                # First read is owner-scoped; no key read for a foreign session.
                _,first=await self._read(actor,mounted,{})
                generations={sid:self._ready_generation(sid) for sid in first}
                keys={sid:ipc_key_path(rt.registry,sid) for sid,gen in generations.items() if gen is not None}
                if keys:
                    _,prepared=await self._read(actor,mounted,keys)
                else:
                    prepared={}
                async def one(sid):
                    route,_,key=prepared[sid]
                    if key is None or route!=first[sid][0] or self._ready_generation(sid)!=generations[sid]:
                        return sid,"UNKNOWN"
                    try:
                        state=await worker_diagnostic(sid,actor,rt.channels[sid]/"ingress.sock",key)
                        return sid,state if state in WORKER_LABELS else "UNKNOWN"
                    except (OSError,EOFError,ValueError,TypeError,KeyError,sqlite3.Error,TimeoutError):
                        return sid,"UNKNOWN"
                labels=dict(await asyncio.gather(*(one(sid) for sid in keys if sid in prepared)))
                rows,final=await self._read(actor,mounted,keys)
                if not rt.started:
                    return UNAVAILABLE
                def describe(_actor,sid,*,worker_state=None):
                    if sid not in final:
                        return ["Шлюз: канал сессии недоступен; очереди не проверены."]
                    route,lines,key=final[sid]
                    current=self._ready_generation(sid)
                    ready=(current is not None and sid in first
                           and route==first[sid][0] and current==generations[sid])
                    result=["Telegram Bot API: "+self.polling_label(),
                            "Маршрут шлюза: "+("допущен" if ready else "не допущен")]
                    if sid in labels:
                        same=(ready and current==generations[sid] and sid in prepared
                              and route==prepared[sid][0] and key is not None and key==prepared[sid][2])
                        state=labels[sid] if same else "UNKNOWN"
                        result.append("MAX (наблюдение worker): "+WORKER_LABELS[state])
                    return result+lines
                return format_diagnostic(rows,now=time.time(),actor=actor,
                    gateway=SimpleNamespace(describe=describe),worker_labels=labels)
        except (OSError,sqlite3.Error,TimeoutError,ValueError,RuntimeError,TypeError,KeyError):
            return UNAVAILABLE
        finally:
            self._page_active=False

    def _owned_ready(self, actor, sid):
        rt = self.runtime
        if not rt.started or rt.channels is None or sid not in rt.channels:
            return False
        row = rt.plane.db.execute("""
            SELECT r.tg_chat_id FROM capsules c
            JOIN tg_owners o ON o.user_id=c.user_id
            JOIN tg_routes r ON r.session_id=c.session_id AND r.user_id=c.user_id
            WHERE o.tg_user_id=? AND c.session_id=? AND c.desired_active=1
              AND r.status='ACTIVE'
        """, (str(actor), sid)).fetchone()
        return (row is not None and rt.plane.route_group(row[0], actor)==sid
                and sid in rt._opened and rt._dispatch_allowed(sid))

    async def worker_labels(self, actor):
        from app.telegram_egress_ipc import _read_private_key
        from app.telegram_ipc import ipc_key_path, worker_diagnostic
        if type(actor) is not int or not 0 < actor < 2**63:
            return {}
        rt = self.runtime
        rows = rt.plane.db.execute("""
            SELECT c.session_id FROM capsules c JOIN tg_owners o ON o.user_id=c.user_id
            WHERE o.tg_user_id=? ORDER BY c.session_id LIMIT 4
        """, (str(actor),)).fetchall()

        async def one(sid):
            try:
                if not self._owned_ready(actor, sid):
                    return sid, "UNKNOWN"
                key = _read_private_key(ipc_key_path(rt.registry, sid))
                state = await worker_diagnostic(sid, actor, rt.channels[sid]/"ingress.sock", key)
                return sid, state if self._owned_ready(actor, sid) else "UNKNOWN"
            except (OSError, EOFError, ValueError, TypeError, KeyError, sqlite3.Error, TimeoutError):
                return sid, "UNKNOWN"

        return dict(await asyncio.gather(*(one(r[0]) for r in rows)))

    def describe(self, actor, sid, *, worker_state=None):
        rt = self.runtime
        if type(actor) is not int or not 0 < actor < 2**63:
            raise PermissionError("Invalid actor")
        # Independently check ownership; do not trust a caller-supplied sid.
        row = rt.plane.db.execute("""
            SELECT c.desired_active FROM capsules c
            JOIN tg_owners o ON o.user_id=c.user_id
            WHERE o.tg_user_id=? AND c.session_id=?
        """, (str(actor), sid)).fetchone()
        if row is None:
            raise PermissionError("Session not available")
        if not rt.started or not row["desired_active"] or rt.inbox is None or rt.egress is None:
            return ["Шлюз: сессия не активна; очереди не проверены."]
        try:
            if rt.channels is None or sid not in rt.channels:
                return ["Шлюз: канал сессии недоступен; очереди не проверены."]
            # Do not expose global data to unlinked or inactive accounts.
            ready = sid in rt._opened and rt._dispatch_allowed(sid)
            lines = ["Telegram Bot API: " + self.polling_label(),
                     "Маршрут шлюза: " + ("допущен" if ready else "не допущен")]
            if worker_state is not None:
                state = worker_state if self._owned_ready(actor, sid) else "UNKNOWN"
                lines.append("MAX (наблюдение worker): " + WORKER_LABELS.get(state, WORKER_LABELS["UNKNOWN"]))
            for db, table, direction, pending, inflight in (
                (rt.inbox.db, "telegram_ingress", "TG→MAX", "RECEIVED", "INFLIGHT"),
                (rt.egress.db, "telegram_egress", "MAX→TG", "QUEUED", "SENDING"),
            ):
                values = [bounded_count(db, table, sid, status)
                          for status in (pending, inflight, "UNKNOWN", "BLOCKED")]
                lines.append(f"{direction}: ждут {values[0]}, в работе {values[1]}, неизвестно {values[2]}, заблокировано {values[3]}.")
            return lines
        except (sqlite3.Error, ValueError, RuntimeError):
            return ["Шлюз: данные очередей временно недоступны."]

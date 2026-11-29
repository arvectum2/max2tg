"""Restricted broker for a separately protected network namespace.
No credentials, DNS, firewall installation or live launch authority.
Reviewed generations; all listeners and tunnels close on expiry or ambiguity.
"""
import asyncio,re,time
from pathlib import Path
from app.egress_policy import EgressDenied
from app.controller_lease import renew
from app.egress_tunnel import TunnelServer,close_writer
from app.linux_egress_policy import BrokerPins
from app.linux_pin_rotation import rotation_batch
from app.recovery_manifest import _private_dir

SID=re.compile(r'[0-9a-f]{24}')


class PinnedBroker:
    def __init__(self,pins,channels,*,dial=None):
        if type(pins) is not BrokerPins:raise ValueError('Reviewed pin bundle required')
        self.pins=pins.validated()
        if type(channels) is not dict or 'telegram' not in channels or not 2<=len(channels)<=33 or any(k!='telegram' and (type(k) is not str or not SID.fullmatch(k)) for k in channels):raise ValueError('Explicit gateway and 1–32 tenant channels required')
        paths={};identities=set()
        for role,value in channels.items():
            p=Path(value)
            if not p.is_absolute() or p.resolve()!=p:raise PermissionError('Canonical private channel required')
            p=_private_dir(p);st=p.stat();identity=(st.st_dev,st.st_ino)
            if identity in identities or any(p.is_relative_to(q) or q.is_relative_to(p) for q in paths.values()):raise PermissionError('Aliased or overlapping channels')
            if any(p.iterdir()):raise PermissionError('Fresh empty broker channel required')
            paths[role]=p;identities.add(identity)
        self._dial=dial;self._deadline=time.monotonic()+self.pins.remaining();self._accepting=False;self._used=False;self.ready=asyncio.Event()
        self._generation=0;self._rotating=False;self._failed=False;self._running=False
        self._streams={};self._dials=set();self._rotation_cancels=set();self._stop=None;self._lease=None;self._admission=None
        self.servers={k:TunnelServer('telegram' if k=='telegram' else 'max-text',p/'proxy.sock',connector=self._connect,max_connections=16 if k=='telegram' else 8) for k,p in paths.items()}

    def _lifetime(self):
        if self._failed or self._deadline is None or time.monotonic()>=self._deadline:
            raise EgressDenied('Broker pin generation closed')
        self.pins.remaining()
        if self._lease is not None and not self._lease.valid():
            raise EgressDenied('Controller lease closed')

    def _valid(self):
        self._lifetime()
        if (not self._accepting or (self._stop is not None and self._stop.is_set())
                or (self._admission is not None and not self._admission.is_set())):
            raise EgressDenied('Broker admission closed')

    def _prune(self):
        self._streams={w:pair for w,pair in self._streams.items() if not w.is_closing()}

    def _abort_streams(self, keep=None):
        self._prune()
        for writer,(role,ip) in list(self._streams.items()):
            if keep is None or ip not in keep[role]:
                # Abort, not a graceful flush of queued revoked bytes.
                writer.transport.abort()
                self._streams.pop(writer,None)

    async def _connect(self,role,authority):
        self._valid()
        generation=self._generation;pins=self.pins
        addresses=pins.max_text if role=='max-text' else pins.telegram
        task=asyncio.current_task()
        self._dials.add(task)
        try:
            reader,writer=await pins.connect(role,authority,dial=self._dial)
            try:
                self._valid()
                if generation!=self._generation:
                    raise EgressDenied('Dial crossed pin generation')
            except BaseException:
                writer.close()
                await close_writer(writer)
                raise
            self._prune()
            self._streams[writer]=(role,addresses[0])
            return reader,writer
        except asyncio.CancelledError as exc:
            # A rotation-owned cancellation is a denied CONNECT, not an
            # abrupt protocol EOF. Do not swallow unrelated shutdown cancels.
            if task in self._rotation_cancels and task.cancelling()==1 and not self._stop.is_set():
                task.uncancel()
                raise EgressDenied('Dial revoked by rotation') from exc
            raise
        finally:
            self._dials.discard(task)
            self._rotation_cancels.discard(task)

    async def _quiesce_dials(self,deadline):
        # Do not merely reject the result of an older dial after mutation:
        # cancel and verify every admitted in-flight dial has exited first.
        tasks=tuple(self._dials)
        for task in tasks:
            if not task.cancelling():
                self._rotation_cancels.add(task)
                task.cancel()
        if tasks:
            remaining=min(1,deadline-time.monotonic())
            if remaining<=0:raise EgressDenied('Dial quiescence deadline elapsed')
            _,pending=await asyncio.wait(tasks,timeout=remaining)
            if pending or self._dials:raise EgressDenied('Unverified dial quiescence')

    async def rotate(self,replacement,*,verified_update):
        """Trusted async controller, no privilege or external launch authority.

        Pause admission, fence in-flight dials, abort revoked streams before
        the single kernel transaction. On ambiguous outcome never reopen.
        The caller must own the exact namespace and return verified evidence.
        """
        if not self._running or self._rotating or not self.ready.is_set() or self._stop.is_set():
            raise EgressDenied('Broker not ready for rotation')
        self._valid()
        current=self.pins
        rotation_batch(current,replacement,now=time.time())
        old_deadline=self._deadline
        new_deadline=time.monotonic()+replacement.remaining()
        self._rotating=True;self._accepting=False;self.ready.clear()
        self._generation+=1
        try:
            self._abort_streams({'max-text':replacement.max_text,'telegram':replacement.telegram})
            rotation_deadline=min(old_deadline,time.monotonic()+5)
            await self._quiesce_dials(rotation_deadline)
            self._lifetime()
            if not self._running or self._stop.is_set() or (self._admission is not None and not self._admission.is_set()):
                raise EgressDenied('Broker stopped before mutation')
            remaining=rotation_deadline-time.monotonic()
            if remaining<=0:raise EgressDenied('Rotation deadline elapsed')
            result=await asyncio.wait_for(verified_update(current,replacement),remaining)
            expected={'verified':True,'pins':len(replacement.max_text)+len(replacement.telegram),
                      'rotated':True,'live_launch_authorized':False}
            if (type(result) is not dict or result!=expected or result['verified'] is not True
                    or result['rotated'] is not True or result['live_launch_authorized'] is not False
                    or type(result['pins']) is not int):
                raise EgressDenied('Missing verified kernel rotation evidence')
            self._lifetime()
            if not self._running or self._stop.is_set() or time.monotonic()>=new_deadline:
                raise EgressDenied('Broker stopped during rotation')
            self.pins=replacement.validated()
            self._deadline=min(new_deadline,time.monotonic()+self.pins.remaining())
            self._accepting=True;self._valid();self.ready.set()
        except BaseException:
            self._failed=True;self._accepting=False;self.ready.clear()
            self._abort_streams()
            raise
        finally:
            self._rotating=False

    def _claim_service(self):
        # Claim synchronously before adopting any pipe or awaiting readiness.
        # All public entrypoints consume the same single-use lifetime.
        if self._used:raise PermissionError('Pin generation cannot be restarted')
        self._used=True

    async def serve_guarded(self,stop,*,lifeline_fd):
        """Operator-owned broker lifetime tied to a dedicated private pipe."""
        from app.controller_lifeline import ControllerLifeline
        self._claim_service()
        with ControllerLifeline(lifeline_fd,stop) as lifeline:
            result=await self._serve(stop)
            return result,lifeline.reason

    async def serve_leased(self,stop,*,lease_fd,seconds):
        """Wait for initial progress or stop, with one consumed lifetime."""
        from app.controller_lease import ControllerLease
        self._claim_service()
        with ControllerLease(lease_fd,stop,seconds=seconds) as lease:
            self._lease=lease
            if not stop.is_set() and not lease.ready.is_set():
                ready_task=asyncio.create_task(lease.ready.wait())
                stop_task=asyncio.create_task(stop.wait())
                try:
                    await asyncio.wait((ready_task,stop_task),return_when=asyncio.FIRST_COMPLETED)
                finally:
                    ready_task.cancel();stop_task.cancel()
                    await asyncio.gather(ready_task,stop_task,return_exceptions=True)
            if not lease.valid():
                return 'STOPPED',lease.reason
            result=await self._serve(stop)
            return ("STOPPED" if lease.reason is not None else result),lease.reason

    async def serve(self,stop,*,progress_fd=None,admission=None):
        self._claim_service()
        return await self._serve(stop,progress_fd=progress_fd,admission=admission)

    async def _serve(self,stop,*,progress_fd=None,admission=None):
        if admission is not None and (type(admission) is not asyncio.Event or progress_fd is None
                                      or admission.is_set()):
            raise ValueError('Explicit progress and admission gate required')
        self._admission=admission;self._stop=stop;self._deadline=min(self._deadline,time.monotonic()+self.pins.remaining())
        try:
            for server in self.servers.values():
                if stop.is_set():return 'STOPPED'
                await server.start()
            if stop.is_set():return 'STOPPED'
            self._running=True
            admitted=False
            if admission is None:
                self._accepting=True;self._valid();self.ready.set();admitted=True
            while not stop.is_set():
                try:self._lifetime()
                except EgressDenied:return 'ROTATION_FAILED' if self._failed else 'EXPIRED'
                # Only this actual service loop may renew. No separate task
                # can mask a stalled loop, failed rotation or closed lifetime.
                if progress_fd is not None:
                    renew(progress_fd)
                if admission is not None:
                    if admitted and not admission.is_set():return 'STOPPED'
                    if not admitted and admission.is_set():
                        self._accepting=True;self._valid();self.ready.set();admitted=True
                try:await asyncio.wait_for(stop.wait(),min(.1,max(.001,self._deadline-time.monotonic())))
                except TimeoutError:pass
            return 'STOPPED'
        finally:
            self._running=False;self._accepting=False;self.ready.clear()
            self._abort_streams()
            await asyncio.gather(*(s.close() for s in self.servers.values()))

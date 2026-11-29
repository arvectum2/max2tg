"""One-use absolute deadline for an already owned Linux process boundary.

Trusted launcher supplies an exact, open pidfd for its isolated namespace
init and an absolute monotonic deadline before admitting any browser work.
No process lookup, renewal, launch, adoption or retirement certification.
"""
import math
import os
import select
import signal
import sys
import time


class BrowserDeadline:
    def __init__(self,pidfd,*,deadline):
        now=time.monotonic()
        if (sys.platform!='linux' or type(pidfd) is not int or pidfd<=2
                or type(deadline) not in (int,float) or not math.isfinite(deadline)
                or not 0<deadline-now<=120
                or os.readlink(f'/proc/self/fd/{pidfd}')!='anon_inode:[pidfd]'):
            raise PermissionError('Invalid owned deadline')
        # Duplicate the exact descriptor; subsequent caller close/reuse cannot
        # retarget this guard. Caller remains responsible for namespace identity.
        self._fd=os.dup(pidfd)
        self._deadline=deadline
        self._used=False

    def wait(self):
        if self._used or self._fd is None:raise PermissionError('Deadline already consumed')
        self._used=True
        try:
            poll=select.poll();poll.register(self._fd,select.POLLIN)
            while True:
                remaining=self._deadline-time.monotonic()
                if remaining<=0:break
                if poll.poll(math.ceil(remaining*1000)):
                    return {'state':'EXITED','reason':'TARGET_EXIT'}
            # No extension or reset. An already exited target is not signalled.
            if poll.poll(0):return {'state':'EXITED','reason':'TARGET_EXIT'}
            try:signal.pidfd_send_signal(self._fd,signal.SIGKILL)
            except ProcessLookupError:return {'state':'EXITED','reason':'TARGET_EXIT'}
            end=time.monotonic()+3
            while time.monotonic()<end:
                if poll.poll(max(0,math.ceil((end-time.monotonic())*1000))):
                    return {'state':'EXITED','reason':'DEADLINE'}
            raise PermissionError('Deadline exit unverified')
        finally:self.close()

    def close(self):
        if self._fd is not None:os.close(self._fd);self._fd=None

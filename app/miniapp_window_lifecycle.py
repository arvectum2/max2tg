"""Cooperative lifecycle for an explicitly reserved authorization window.

The adapter is trusted and must supply independent containment and verified
retirement. This does not authorize browser launch or expose a network API.
"""
import asyncio
from app.miniapp_window_owner import WindowOwner
from app.miniapp_worker_fence import WorkerWindowFence


class WindowLifecycle:
    def __init__(self,owner,fence):
        if (type(owner) is not WindowOwner or type(fence) is not WorkerWindowFence
                or owner.admission.plane is not fence.plane
                or owner.verify_stopped!=fence.verify):
            raise PermissionError('Exact worker fence required')
        self.owner=owner;self.fence=fence;self.used=False

    async def run(self,*,operate,retire_and_verify):
        """Run one trusted adapter and supervise cancellation/expiry.

        operate must be cancellation cooperative; retire_and_verify is a
        separate synchronous complete-cohort check/teardown. Keep the worker
        lock until it returns and the durable retirement record commits.
        """
        if self.used or not callable(operate) or not callable(retire_and_verify):
            raise PermissionError('One trusted operation required')
        self.used=True
        r=self.owner.reservation
        if r is None or (r.sid,r.owner,r.actor)!=(self.fence.sid,self.fence.owner,self.fence.actor):
            raise PermissionError('Reservation mismatch')
        task=None
        reason='INVALID'
        error=None
        try:
            if self.owner.valid():
                task=asyncio.create_task(operate(r))
                while self.owner.valid():
                    remaining=r.deadline-self.owner.clock()
                    if remaining<=0:break
                    done,_=await asyncio.wait({task},timeout=min(.1,remaining))
                    if done:
                        task.result()
                        if self.owner.valid():reason='COMPLETED'
                        break
        except BaseException as exc:
            error=exc
        finally:
            # Close admission before teardown, even for task failure.
            # A task that ignores cancellation must not be certified retired.
            if task is not None and not task.done():
                task.cancel()
                done,_=await asyncio.wait({task},timeout=.5)
                if not done:
                    # Persist STOPPING and let the independent adapter tear
                    # down its exact process boundary. Never certify success.
                    def unverified(reservation):
                        retire_and_verify(reservation)
                        return False
                    self.owner.retire(retire_and_verify=unverified)
                    raise PermissionError('Operation cancellation unverified')
            if task is not None and task.done() and not task.cancelled():
                # Retrieve terminal exception even if invalidation won the race.
                exc=task.exception()
                if exc is not None and error is None:error=exc
            def verify(reservation):
                if retire_and_verify(reservation) is not True:return False
                return self.fence.verify(reservation.sid) is True
            result=self.owner.retire(retire_and_verify=verify)
        if error is not None:raise error
        return {'state':result['state'],'reason':reason,'browser_launch_authorized':False}

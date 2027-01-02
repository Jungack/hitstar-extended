"""Long tasks of the admin page: adding folders of songs or photos, finding moved files,
printing. They run one after the other in a thread of their own, and the page asks how
far they are. The command line does the same work directly, without this.

That thread runs at a lower priority (nice 10), so that a long print leaves the
processor to the rest of the server, the player included.
"""

import itertools
import logging
import os
import queue
import sys
import threading
import time

from .errors import UserError

log = logging.getLogger("hitstar_extended.jobs")
KEEP = 50  # finished tasks the page can still see
NICE = 10  # the tasks' priority, as 'nice' counts: higher is lower


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, job_id: int, kind: str, func, params: dict, version_id=None):
        self.id, self.kind, self.func, self.params = job_id, kind, func, params
        self.version_id = version_id
        self.state = "queued"  # running, done, failed, cancelled
        self.step, self.done, self.total = "", 0, 0
        self.result, self.error = None, None
        self.created, self.started, self.finished = time.time(), None, None
        self._cancel = threading.Event()

    def progress(self, step: str, done: int, total: int) -> None:
        """Called by the work: where it is. Raises Cancelled when the task was cancelled."""
        self.step, self.done, self.total = step, done, total
        if self._cancel.is_set():
            raise Cancelled()

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "params": self.params,
                "version_id": self.version_id, "state": self.state, "step": self.step,
                "done": self.done, "total": self.total, "result": self.result,
                "error": self.error, "created": self.created, "started": self.started,
                "finished": self.finished}


class Runner:
    def __init__(self):
        self._jobs: dict[int, Job] = {}
        self._queue: queue.Queue = queue.Queue()
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._thread = None

    def submit(self, kind: str, func, version_id=None, /, **params) -> Job:
        """Queue func(job) -> result dict."""
        with self._lock:
            job = Job(next(self._ids), kind, func, params, version_id)
            self._jobs[job.id] = job
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="hitstar-jobs",
                                                daemon=True)
                self._thread.start()
        self._queue.put(job)
        return job

    def get(self, job_id: int) -> Job | None:
        return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        return sorted(self._jobs.values(), key=lambda job: job.id, reverse=True)

    def busy(self, version_id: int) -> bool:
        return any(job.version_id == version_id and job.state in ("queued", "running")
                   for job in self._jobs.values())

    def cancel(self, job_id: int) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.state not in ("queued", "running"):
            return False
        job._cancel.set()
        return True

    def wait(self, timeout: float = 60) -> None:
        """Until the queue is empty (for tests)."""
        deadline = time.monotonic() + timeout
        while any(job.state in ("queued", "running") for job in self._jobs.values()):
            if time.monotonic() > deadline:
                raise TimeoutError("tasks still running")
            time.sleep(0.02)

    def _work(self) -> None:
        lower_priority()
        while True:
            job = self._queue.get()
            if job.cancelled():
                job.state, job.finished = "cancelled", time.time()
                continue
            job.state, job.started = "running", time.time()
            try:
                job.result = job.func(job)
                job.state = "done"
            except Cancelled:
                job.state = "cancelled"
            except UserError as exc:
                job.state = "failed"
                job.error = {"code": exc.code, "message": exc.message, "params": exc.params}
            except Exception as exc:  # the page must hear of any failure
                log.exception("task %s (%s) failed", job.id, job.kind)
                job.state = "failed"
                job.error = {"code": "internal", "message": f"{type(exc).__name__}: {exc}",
                             "params": {}}
            job.finished = time.time()
            self._forget_old()

    def _forget_old(self) -> None:
        with self._lock:
            finished = [job for job in self.all() if job.state not in ("queued", "running")]
            for job in finished[KEEP:]:
                del self._jobs[job.id]


def lower_priority() -> None:
    """Lower the calling thread's priority to NICE, unless it is lower already. Only on
    Linux, where each thread has its own priority: the other threads keep theirs."""
    if sys.platform != "linux":
        return
    thread = threading.get_native_id()
    try:
        now = os.getpriority(os.PRIO_PROCESS, thread)
        if now < NICE:
            os.setpriority(os.PRIO_PROCESS, thread, NICE)
    except OSError as exc:  # not allowed here: the tasks run as they are
        log.info("tasks keep their priority: %s", exc)

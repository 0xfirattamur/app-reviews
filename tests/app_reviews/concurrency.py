"""Deterministic coordination for concurrent first-request tests."""

from _thread import LockType
from threading import Event, Lock
from types import TracebackType


class ObservedLock:
    """Wrap a real lock and signal its second entry attempt before it blocks."""

    def __init__(self, lock: LockType) -> None:
        self._lock: LockType = lock
        self._attempts_lock: LockType = Lock()
        self._attempts: int = 0
        self.second_attempt: Event = Event()

    def __enter__(self) -> None:
        with self._attempts_lock:
            self._attempts += 1
            if self._attempts == 2:
                self.second_attempt.set()
        self._lock.acquire()

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._lock.release()

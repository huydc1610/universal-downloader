import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import ClassVar

from universal_downloader.core.models.common import JobState


@dataclass(frozen=True)
class AppEvent:
    event_name: ClassVar[str] = "AppEvent"

    def to_envelope(self, api_version: str = "1.0") -> dict[str, object]:
        return {
            "api_version": api_version,
            "event": self.event_name,
            "payload": asdict(self),
        }


@dataclass(frozen=True)
class ProbeStarted(AppEvent):
    url: str
    event_name: ClassVar[str] = "ProbeStarted"


@dataclass(frozen=True)
class ProbeCompleted(AppEvent):
    url: str
    provider_id: str
    content_kind: str
    item_count: int
    event_name: ClassVar[str] = "ProbeCompleted"


@dataclass(frozen=True)
class SelectionRequired(AppEvent):
    url: str
    reason: str
    event_name: ClassVar[str] = "SelectionRequired"


@dataclass(frozen=True)
class JobQueued(AppEvent):
    job_id: str
    batch_id: str | None
    title: str
    event_name: ClassVar[str] = "JobQueued"


@dataclass(frozen=True)
class JobProgress(AppEvent):
    job_id: str
    state: str
    current_activity_step: str | None
    progress_percent: float
    bytes_downloaded: int
    total_bytes: int | None
    speed_bytes_per_sec: float | None
    eta_seconds: float | None
    event_name: ClassVar[str] = "JobProgress"


@dataclass(frozen=True)
class JobPaused(AppEvent):
    job_id: str
    event_name: ClassVar[str] = "JobPaused"


@dataclass(frozen=True)
class JobCompleted(AppEvent):
    job_id: str
    final_path: str
    warnings: tuple[str, ...]
    event_name: ClassVar[str] = "JobCompleted"


@dataclass(frozen=True)
class JobFailed(AppEvent):
    job_id: str
    error_code: str
    error_message: str
    retryable: bool
    event_name: ClassVar[str] = "JobFailed"


@dataclass(frozen=True)
class JobCancelled(AppEvent):
    job_id: str
    event_name: ClassVar[str] = "JobCancelled"


class EventBus:
    def __init__(self) -> None:
        self._listeners: list[Callable[[AppEvent], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, listener: Callable[[AppEvent], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def publish(self, event: AppEvent) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            listener(event)


class ThrottledProgressEmitter:
    def __init__(self, event_bus: EventBus, min_interval_seconds: float = 0.1) -> None:
        self._event_bus = event_bus
        self._min_interval_seconds = min_interval_seconds
        self._last_emit: dict[str, tuple[float, str, str | None]] = {}
        self._lock = threading.Lock()

    def emit(
        self,
        job_id: str,
        state: JobState,
        current_activity_step: str | None,
        progress_percent: float,
        bytes_downloaded: int,
        total_bytes: int | None,
        speed_bytes_per_sec: float | None,
        eta_seconds: float | None,
        force: bool = False,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            prev = self._last_emit.get(job_id)
            state_str = str(state)
            if not force and prev is not None:
                prev_time, prev_state, prev_step = prev
                if (
                    prev_state == state_str
                    and prev_step == current_activity_step
                    and (now - prev_time) < self._min_interval_seconds
                ):
                    return False
            self._last_emit[job_id] = (now, state_str, current_activity_step)

        self._event_bus.publish(
            JobProgress(
                job_id=job_id,
                state=state_str,
                current_activity_step=current_activity_step,
                progress_percent=round(progress_percent, 2),
                bytes_downloaded=bytes_downloaded,
                total_bytes=total_bytes,
                speed_bytes_per_sec=speed_bytes_per_sec,
                eta_seconds=eta_seconds,
            )
        )
        return True

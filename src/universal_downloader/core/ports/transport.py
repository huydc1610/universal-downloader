import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ResolvedResource


@dataclass(frozen=True)
class TransportManifest:
    transport_id: str
    display_name: str
    version: str
    capabilities: frozenset[Capability]
    plugin_api_version: str = "1.0"


@dataclass(frozen=True)
class DownloadedFile:
    path: Path
    resource_role: str
    mime_type: str | None = None
    size_bytes: int | None = None
    metadata: dict[str, object] = field(default_factory=dict)


class ProgressReporter(Protocol):
    def update(
        self,
        bytes_downloaded: int,
        total_bytes: int | None,
        speed_bytes_per_sec: float | None = None,
        eta_seconds: float | None = None,
    ) -> None: ...


class CancelToken:
    def __init__(self) -> None:
        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()

    def request_pause(self) -> None:
        self._pause_event.set()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()


class Transport(Protocol):
    manifest: TransportManifest

    def supports(self, resource: ResolvedResource) -> bool: ...

    def download(
        self,
        resource: ResolvedResource,
        destination: Path,
        progress: ProgressReporter,
        cancel_token: CancelToken,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> DownloadedFile: ...


ProgressCallback = Callable[[int, int | None, float | None, float | None], None]

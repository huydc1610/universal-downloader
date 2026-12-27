from typing import Protocol

from universal_downloader.core.models.common import OutputKind
from universal_downloader.core.models.download import (
    AppSettings,
    DownloadHistoryEntry,
    DownloadJob,
    Preset,
)


class JobRepository(Protocol):
    def save(self, job: DownloadJob) -> None: ...

    def get(self, job_id: str) -> DownloadJob | None: ...

    def list_all(self) -> list[DownloadJob]: ...

    def list_by_batch(self, batch_id: str) -> list[DownloadJob]: ...

    def delete(self, job_id: str) -> None: ...


class HistoryRepository(Protocol):
    def add(self, entry: DownloadHistoryEntry) -> None: ...

    def find_duplicate(
        self,
        normalized_source_id: str,
        output_kind: OutputKind,
        format_name: str,
    ) -> DownloadHistoryEntry | None: ...

    def list_all(self, query: str | None = None) -> list[DownloadHistoryEntry]: ...

    def clear(self) -> None: ...


class PresetRepository(Protocol):
    def list_all(self) -> list[Preset]: ...

    def get(self, preset_id: str) -> Preset | None: ...

    def save(self, preset: Preset) -> None: ...

    def delete(self, preset_id: str) -> None: ...


class SettingsRepository(Protocol):
    def load(self) -> AppSettings: ...

    def save(self, settings: AppSettings) -> None: ...

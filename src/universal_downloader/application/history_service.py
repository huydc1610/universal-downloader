import uuid

from universal_downloader.core.models.common import OutputKind
from universal_downloader.core.models.download import DownloadHistoryEntry, DownloadJob
from universal_downloader.core.ports.persistence import HistoryRepository


class HistoryService:
    def __init__(self, history_repo: HistoryRepository) -> None:
        self._repo = history_repo

    def record_completion(self, job: DownloadJob, file_size_bytes: int | None) -> DownloadHistoryEntry:
        entry = DownloadHistoryEntry(
            entry_id=str(uuid.uuid4()),
            normalized_source_id=job.item.normalized_source_id,
            output_kind=job.config.output_kind,
            format_name=job.config.format_name.lower(),
            title=job.item.title,
            final_path=job.final_path,
            file_size_bytes=file_size_bytes,
        )
        self._repo.add(entry)
        return entry

    def find_duplicate(
        self,
        normalized_source_id: str,
        output_kind: OutputKind,
        format_name: str,
    ) -> DownloadHistoryEntry | None:
        return self._repo.find_duplicate(
            normalized_source_id=normalized_source_id,
            output_kind=output_kind,
            format_name=format_name,
        )

    def list_history(self, query: str | None = None) -> list[DownloadHistoryEntry]:
        return self._repo.list_all(query=query)

    def clear_history(self) -> None:
        self._repo.clear()

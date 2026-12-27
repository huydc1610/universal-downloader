from dataclasses import dataclass
from pathlib import Path

from universal_downloader import __version__
from universal_downloader.application.contract import LocalCoreApiDispatcher
from universal_downloader.application.download_service import DownloadService
from universal_downloader.application.history_service import HistoryService
from universal_downloader.application.planning_service import PlanningService
from universal_downloader.application.preset_service import PresetService
from universal_downloader.application.probe_service import ProbeService
from universal_downloader.application.queue_service import QueueService
from universal_downloader.core.events import EventBus, ThrottledProgressEmitter
from universal_downloader.core.models.common import CollisionPolicy
from universal_downloader.core.models.download import SelectionConfig
from universal_downloader.core.models.probe import DownloadableItem
from universal_downloader.core.registry import ComponentRegistry
from universal_downloader.infrastructure.config import (
    EnvironmentStatus,
    detect_environment,
)
from universal_downloader.infrastructure.cookies import (
    redact_mapping,
    redact_secrets,
    resolve_credentials,
)
from universal_downloader.infrastructure.filesystem import (
    ensure_writable_and_space,
    render_output_path,
    resolve_collision_path,
    temp_part_path,
)
from universal_downloader.infrastructure.logging import configure_logging
from universal_downloader.infrastructure.persistence.sqlite_store import (
    SqliteDatabase,
    SqliteHistoryRepository,
    SqliteJobRepository,
    SqlitePresetRepository,
    SqliteSettingsRepository,
)
from universal_downloader.processors.pipeline import ProcessorPipeline
from universal_downloader.providers.builtins import register_builtin_components


class _FilesystemAdapter:
    def render_output_path(
        self, item: DownloadableItem, config: SelectionConfig
    ) -> Path:
        return render_output_path(item, config)

    def resolve_collision_path(
        self, target_path: Path, policy: CollisionPolicy
    ) -> tuple[Path, bool]:
        return resolve_collision_path(target_path, policy)

    def temp_part_path(self, final_path: Path) -> Path:
        return temp_part_path(final_path)

    def ensure_writable_and_space(
        self, directory: Path, required_bytes: int | None = None
    ) -> None:
        ensure_writable_and_space(directory, required_bytes)


class _CredentialAdapter:
    def resolve(
        self,
        credential_profile_id: str | None,
        cookie_file_path: str | None,
        active_browser_profile: str | None,
    ) -> tuple[str | None, str | None, str | None]:
        res = resolve_credentials(
            credential_profile_id, cookie_file_path, active_browser_profile
        )
        return res.profile_id, res.cookie_file_path, res.browser_profile

    def redact_secrets(self, text: str) -> str:
        return redact_secrets(text)

    def redact_mapping(self, data: dict[str, object]) -> dict[str, object]:
        return redact_mapping(data)


class _EnvironmentAdapter:
    def __init__(self, env: EnvironmentStatus) -> None:
        self._env = env

    def status_summary(self) -> dict[str, object]:
        return {
            "app_version": __version__,
            "app_data_dir": str(self._env.app_data_dir),
            "database_path": str(self._env.database_path),
            "default_download_dir": str(self._env.default_download_dir),
            "tools": {
                "ffmpeg": {
                    "available": self._env.ffmpeg.available,
                    "path": self._env.ffmpeg.path,
                    "version": self._env.ffmpeg.version,
                    "error": self._env.ffmpeg.error,
                },
                "ffprobe": {
                    "available": self._env.ffprobe.available,
                    "path": self._env.ffprobe.path,
                    "version": self._env.ffprobe.version,
                    "error": self._env.ffprobe.error,
                },
            },
        }


@dataclass
class AppContainer:
    environment: EnvironmentStatus
    db: SqliteDatabase
    registry: ComponentRegistry
    event_bus: EventBus
    settings_repo: SqliteSettingsRepository
    job_repo: SqliteJobRepository
    history_repo: SqliteHistoryRepository
    preset_repo: SqlitePresetRepository
    probe_service: ProbeService
    planning_service: PlanningService
    preset_service: PresetService
    history_service: HistoryService
    download_service: DownloadService
    queue_service: QueueService
    api_dispatcher: LocalCoreApiDispatcher

    def close(self) -> None:
        self.db.close()


def create_app(
    data_dir_override: Path | None = None,
    retry_backoff_seconds: float = 0.5,
) -> AppContainer:
    configure_logging()
    env = detect_environment(data_dir_override)
    db = SqliteDatabase(env.database_path)

    settings_repo = SqliteSettingsRepository(db, str(env.default_download_dir))
    job_repo = SqliteJobRepository(db)
    history_repo = SqliteHistoryRepository(db)
    preset_repo = SqlitePresetRepository(db)

    registry = ComponentRegistry()
    register_builtin_components(registry)

    event_bus = EventBus()
    emitter = ThrottledProgressEmitter(event_bus)
    fs_adapter = _FilesystemAdapter()
    cred_adapter = _CredentialAdapter()
    env_adapter = _EnvironmentAdapter(env)

    history_service = HistoryService(history_repo)
    preset_service = PresetService(preset_repo, settings_repo)
    probe_service = ProbeService(registry, settings_repo, cred_adapter, event_bus)
    planning_service = PlanningService(fs_adapter, history_service)

    pipeline = ProcessorPipeline(
        {p.manifest.processor_id: p for p in registry.list_processors()}
    )
    download_service = DownloadService(
        registry=registry,
        pipeline=pipeline,
        job_repo=job_repo,
        settings_repo=settings_repo,
        history_service=history_service,
        filesystem=fs_adapter,
        credentials=cred_adapter,
        event_bus=event_bus,
        progress_emitter=emitter,
    )
    queue_service = QueueService(
        job_repo=job_repo,
        settings_repo=settings_repo,
        download_service=download_service,
        filesystem=fs_adapter,
        credentials=cred_adapter,
        event_bus=event_bus,
        retry_backoff_seconds=retry_backoff_seconds,
    )
    api_dispatcher = LocalCoreApiDispatcher(
        registry=registry,
        environment=env_adapter,
        settings_repo=settings_repo,
        credentials=cred_adapter,
        probe_service=probe_service,
        planning_service=planning_service,
        queue_service=queue_service,
        preset_service=preset_service,
        history_service=history_service,
    )

    return AppContainer(
        environment=env,
        db=db,
        registry=registry,
        event_bus=event_bus,
        settings_repo=settings_repo,
        job_repo=job_repo,
        history_repo=history_repo,
        preset_repo=preset_repo,
        probe_service=probe_service,
        planning_service=planning_service,
        preset_service=preset_service,
        history_service=history_service,
        download_service=download_service,
        queue_service=queue_service,
        api_dispatcher=api_dispatcher,
    )

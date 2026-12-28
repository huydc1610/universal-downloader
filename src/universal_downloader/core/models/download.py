from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import (
    CollisionPolicy,
    ContentKind,
    DuplicateAction,
    JobState,
    OutputKind,
    SubtitleFormat,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.probe import DownloadableItem


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


ALLOWED_JOB_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset(
        {
            JobState.PROBING,
            JobState.DOWNLOADING,
            JobState.PAUSED,
            JobState.CANCELLED,
            JobState.SKIPPED,
        }
    ),
    JobState.PROBING: frozenset(
        {
            JobState.AWAITING_SELECTION,
            JobState.DOWNLOADING,
            JobState.PAUSED,
            JobState.FAILED,
            JobState.CANCELLED,
        }
    ),
    JobState.AWAITING_SELECTION: frozenset(
        {
            JobState.QUEUED,
            JobState.DOWNLOADING,
            JobState.CANCELLED,
            JobState.SKIPPED,
        }
    ),
    JobState.DOWNLOADING: frozenset(
        {
            JobState.POSTPROCESSING,
            JobState.PAUSED,
            JobState.FAILED,
            JobState.CANCELLED,
        }
    ),
    JobState.POSTPROCESSING: frozenset(
        {
            JobState.COMPLETED,
            JobState.PAUSED,
            JobState.FAILED,
            JobState.CANCELLED,
        }
    ),
    JobState.PAUSED: frozenset(
        {
            JobState.QUEUED,
            JobState.DOWNLOADING,
            JobState.CANCELLED,
        }
    ),
    JobState.FAILED: frozenset(
        {
            JobState.QUEUED,
            JobState.CANCELLED,
        }
    ),
    JobState.COMPLETED: frozenset(),
    JobState.CANCELLED: frozenset(),
    JobState.SKIPPED: frozenset(),
}


@dataclass(frozen=True)
class SelectionConfig:
    output_kind: OutputKind
    format_name: str
    quality: str = "best"
    codec_preference: str = "best"
    fps_preference: str = "best"
    audio_mode: str = "included"
    thumbnail_mode: ThumbnailMode = ThumbnailMode.EMBED
    crop_square_thumbnail: bool = False
    write_metadata: bool = True
    subtitle_mode: SubtitleMode = SubtitleMode.NONE
    subtitle_format: SubtitleFormat = SubtitleFormat.SRT
    subtitle_languages: tuple[str, ...] = ()
    destination_dir: str = "."
    filename_template: str | None = None
    collision_policy: CollisionPolicy = CollisionPolicy.RENAME
    provider_options: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Preset:
    preset_id: str
    name: str
    is_builtin: bool
    is_automatic: bool
    required_capabilities: frozenset[Capability]
    config: SelectionConfig

    def __post_init__(self) -> None:
        if not self.preset_id.strip():
            raise ValueError("Preset.preset_id cannot be empty")
        if not self.name.strip():
            raise ValueError("Preset.name cannot be empty")


@dataclass(frozen=True)
class ResolvedResource:
    url: str
    transport_id: str
    resource_role: Literal["primary", "video", "audio", "thumbnail", "subtitle"]
    format_id: str | None = None
    expected_size_bytes: int | None = None
    expected_checksum: str | None = None
    supports_resume: bool = False
    credential_profile_id: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessorStep:
    processor_id: str
    activity_label: str
    params: dict[str, object] = field(default_factory=dict)
    required: bool = True


@dataclass(frozen=True)
class ResolvedDownload:
    item_id: str
    resources: tuple[ResolvedResource, ...]
    processor_steps: tuple[ProcessorStep, ...]
    final_output_path: str
    warnings: tuple[str, ...] = ()
    fallback_applied: bool = False

    def __post_init__(self) -> None:
        if not self.resources:
            raise ValueError("ResolvedDownload.resources cannot be empty")


@dataclass(frozen=True)
class DownloadPlan:
    plan_id: str
    probe_provider_id: str
    selected_items: tuple[DownloadableItem, ...]
    config: SelectionConfig
    duplicate_decisions: dict[str, DuplicateAction] = field(default_factory=dict)
    destination_dir: str = "."
    estimated_total_bytes: int | None = None
    is_approximate_size: bool = False
    warnings: tuple[str, ...] = ()
    confirmed: bool = False


@dataclass
class DownloadJob:
    job_id: str
    provider_id: str
    item: DownloadableItem
    config: SelectionConfig
    final_path: str
    state: JobState = JobState.QUEUED
    batch_id: str | None = None
    current_activity_step: str | None = None
    progress_percent: float = 0.0
    bytes_downloaded: int = 0
    total_bytes: int | None = None
    speed_bytes_per_sec: float | None = None
    eta_seconds: float | None = None
    temp_path: str | None = None
    attempts: int = 0
    warnings: list[str] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def transition_to(self, new_state: JobState, activity_step: str | None = None) -> None:
        if new_state == self.state:
            if activity_step is not None:
                self.current_activity_step = activity_step
            self.updated_at = utc_now_iso()
            return
        allowed = ALLOWED_JOB_TRANSITIONS[self.state]
        if new_state not in allowed:
            raise ValueError(f"Invalid job transition from {self.state} to {new_state}")
        self.state = new_state
        self.current_activity_step = activity_step
        self.updated_at = utc_now_iso()


@dataclass(frozen=True)
class DownloadHistoryEntry:
    entry_id: str
    normalized_source_id: str
    output_kind: OutputKind
    format_name: str
    title: str
    final_path: str
    file_size_bytes: int | None = None
    completed_at: str = field(default_factory=utc_now_iso)

    def __post_init__(self) -> None:
        if not self.normalized_source_id.strip():
            raise ValueError("DownloadHistoryEntry.normalized_source_id cannot be empty")
        object.__setattr__(self, "format_name", self.format_name.strip().lower())


@dataclass
class AppSettings:
    default_download_dir: str
    max_concurrency: int = 2
    max_retries: int = 2
    collision_policy: CollisionPolicy = CollisionPolicy.RENAME
    auto_download_enabled: bool = False
    last_config_by_kind: dict[ContentKind, SelectionConfig] = field(default_factory=dict)
    active_cookie_profile_id: str | None = None
    cookie_file_path: str | None = None
    disabled_providers: tuple[str, ...] = ()
    provider_priorities: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.max_concurrency < 1:
            raise ValueError("AppSettings.max_concurrency must be >= 1")
        if self.max_retries < 0:
            raise ValueError("AppSettings.max_retries must be >= 0")

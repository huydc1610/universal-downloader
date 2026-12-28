from dataclasses import dataclass, field
from urllib.parse import urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import ContentKind, LivestreamStatus
from universal_downloader.core.models.options import (
    FormatOption,
    OptionDefinition,
    SubtitleOption,
)


@dataclass(frozen=True)
class InputRef:
    raw_url: str
    normalized_url: str
    credential_profile_id: str | None = None

    def __post_init__(self) -> None:
        if not self.raw_url.strip():
            raise ValueError("InputRef.raw_url cannot be empty")
        parsed = urlparse(self.normalized_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("InputRef.normalized_url must be a valid http/https URL")


@dataclass(frozen=True)
class ProviderManifest:
    provider_id: str
    display_name: str
    version: str
    capabilities: frozenset[Capability]
    priority: int = 100
    enabled: bool = True
    required_tools: tuple[str, ...] = ()
    plugin_api_version: str = "1.0"

    def __post_init__(self) -> None:
        if not self.provider_id.strip():
            raise ValueError("ProviderManifest.provider_id cannot be empty")
        if not self.display_name.strip():
            raise ValueError("ProviderManifest.display_name cannot be empty")
        if self.priority < 0:
            raise ValueError("ProviderManifest.priority must be >= 0")


@dataclass(frozen=True)
class MatchResult:
    provider_id: str
    matched: bool
    confidence: float
    reason: str

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError("MatchResult.confidence must be between 0.0 and 1.0")
        if not self.matched and self.confidence != 0.0:
            raise ValueError("MatchResult.confidence must be 0.0 when matched is False")


@dataclass(frozen=True)
class ProbeRequest:
    input_ref: InputRef
    include_entries: bool = True
    fast_preview: bool = False
    playlist_start: int = 1
    playlist_end: int | None = None


@dataclass(frozen=True)
class ProviderContext:
    credential_profile_id: str | None = None
    cookie_file_path: str | None = None
    browser_profile: str | None = None
    timeout_seconds: float = 30.0


@dataclass(frozen=True)
class DownloadableItem:
    item_id: str
    source_url: str
    normalized_source_id: str
    content_kind: ContentKind
    title: str = "Untitled"
    artist_or_uploader: str | None = None
    album: str | None = None
    release_year: int | None = None
    track_number: int | None = None
    playlist_index: int | None = None
    playlist_title: str | None = None
    duration_seconds: float | None = None
    thumbnail_url: str | None = None
    preview_thumbnail_url: str | None = None
    livestream_status: LivestreamStatus = LivestreamStatus.NOT_LIVE
    available: bool = True
    unavailable_reason: str | None = None
    formats: tuple[FormatOption, ...] = ()
    subtitles: tuple[SubtitleOption, ...] = ()
    extensions: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.title.strip():
            object.__setattr__(self, "title", "Untitled")
        if self.track_number is not None and self.track_number < 1:
            raise ValueError("DownloadableItem.track_number must be >= 1")
        if self.playlist_index is not None and self.playlist_index < 1:
            raise ValueError("DownloadableItem.playlist_index must be >= 1")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise ValueError("DownloadableItem.duration_seconds must be >= 0")


@dataclass(frozen=True)
class ProbeResult:
    provider_id: str
    source_url: str
    normalized_url: str
    platform: str
    content_kind: ContentKind
    title: str
    items: tuple[DownloadableItem, ...] = ()
    capabilities: frozenset[Capability] = frozenset()
    option_definitions: tuple[OptionDefinition, ...] = ()
    warnings: tuple[str, ...] = ()
    uncertain: bool = False
    has_video_and_playlist_ambiguity: bool = False
    login_required: bool = False
    restriction_reason: str | None = None
    estimated_total_bytes: int | None = None
    is_approximate_size: bool = False
    extensions: dict[str, object] = field(default_factory=dict)

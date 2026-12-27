from dataclasses import dataclass, field
from typing import Literal

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import OutputKind, SubtitleFormat


@dataclass(frozen=True)
class OptionDefinition:
    key: str
    label: str
    value_type: Literal["enum", "bool", "string", "int"]
    choices: tuple[str, ...] = ()
    default_value: str | bool | int | None = None
    required_capability: Capability | None = None
    visibility_rule: dict[str, str] | None = None
    advanced: bool = False

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("OptionDefinition.key cannot be empty")
        if not self.label.strip():
            raise ValueError("OptionDefinition.label cannot be empty")
        if self.value_type == "enum" and not self.choices:
            raise ValueError("OptionDefinition.choices must be non-empty for enum type")


@dataclass(frozen=True)
class FormatOption:
    format_id: str
    output_kind: OutputKind
    container: str
    video_codec: str | None = None
    audio_codec: str | None = None
    resolution: str | None = None
    bitrate_kbps: int | None = None
    fps: int | None = None
    language: str | None = None
    estimated_size_bytes: int | None = None
    is_approximate_size: bool = False
    is_lossy_source: bool = True

    def __post_init__(self) -> None:
        if not self.format_id.strip():
            raise ValueError("FormatOption.format_id cannot be empty")
        if self.bitrate_kbps is not None and self.bitrate_kbps <= 0:
            raise ValueError("FormatOption.bitrate_kbps must be > 0")
        if self.fps is not None and self.fps <= 0:
            raise ValueError("FormatOption.fps must be > 0")
        if self.estimated_size_bytes is not None and self.estimated_size_bytes < 0:
            raise ValueError("FormatOption.estimated_size_bytes must be >= 0")


@dataclass(frozen=True)
class SubtitleOption:
    language: str
    is_automatic: bool = False
    formats: tuple[SubtitleFormat, ...] = field(
        default_factory=lambda: (SubtitleFormat.SRT, SubtitleFormat.VTT)
    )

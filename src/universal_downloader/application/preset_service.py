from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import (
    CollisionPolicy,
    ContentKind,
    OutputKind,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.download import Preset, SelectionConfig
from universal_downloader.core.models.probe import ProbeResult
from universal_downloader.core.ports.persistence import (
    PresetRepository,
    SettingsRepository,
)


def build_builtin_presets(default_download_dir: str) -> list[Preset]:
    return [
        Preset(
            preset_id="music",
            name="Music",
            is_builtin=True,
            is_automatic=False,
            required_capabilities=frozenset(
                {Capability.AUDIO, Capability.THUMBNAIL, Capability.METADATA}
            ),
            config=SelectionConfig(
                output_kind=OutputKind.AUDIO,
                format_name="mp3",
                quality="320k",
                thumbnail_mode=ThumbnailMode.EMBED,
                write_metadata=True,
                destination_dir=default_download_dir,
            ),
        ),
        Preset(
            preset_id="video",
            name="Video",
            is_builtin=True,
            is_automatic=False,
            required_capabilities=frozenset({Capability.VIDEO, Capability.AUDIO}),
            config=SelectionConfig(
                output_kind=OutputKind.VIDEO,
                format_name="mp4",
                quality="1080p",
                audio_mode="included",
                thumbnail_mode=ThumbnailMode.NONE,
                subtitle_mode=SubtitleMode.MANUAL,
                destination_dir=default_download_dir,
            ),
        ),
        Preset(
            preset_id="archive",
            name="Archive",
            is_builtin=True,
            is_automatic=False,
            required_capabilities=frozenset(
                {Capability.VIDEO, Capability.AUDIO, Capability.THUMBNAIL, Capability.METADATA}
            ),
            config=SelectionConfig(
                output_kind=OutputKind.VIDEO,
                format_name="original",
                quality="best",
                audio_mode="included",
                thumbnail_mode=ThumbnailMode.SEPARATE,
                write_metadata=True,
                subtitle_mode=SubtitleMode.BOTH,
                destination_dir=default_download_dir,
            ),
        ),
        Preset(
            preset_id="ask_every_time",
            name="Ask Every Time",
            is_builtin=True,
            is_automatic=False,
            required_capabilities=frozenset(),
            config=SelectionConfig(
                output_kind=OutputKind.AUDIO,
                format_name="mp3",
                quality="320k",
                thumbnail_mode=ThumbnailMode.EMBED,
                write_metadata=True,
                collision_policy=CollisionPolicy.RENAME,
                destination_dir=default_download_dir,
            ),
        ),
    ]


class PresetService:
    def __init__(
        self,
        preset_repo: PresetRepository,
        settings_repo: SettingsRepository,
    ) -> None:
        self._preset_repo = preset_repo
        self._settings_repo = settings_repo
        self.ensure_builtins()

    def ensure_builtins(self) -> None:
        settings = self._settings_repo.load()
        existing = {p.preset_id for p in self._preset_repo.list_all()}
        for preset in build_builtin_presets(settings.default_download_dir):
            if preset.preset_id not in existing:
                self._preset_repo.save(preset)

    def list_presets(self) -> list[Preset]:
        return self._preset_repo.list_all()

    def get_preset(self, preset_id: str) -> Preset | None:
        return self._preset_repo.get(preset_id)

    def save_custom_preset(
        self,
        preset_id: str,
        name: str,
        config: SelectionConfig,
        required_capabilities: frozenset[Capability] = frozenset(),
        is_automatic: bool = False,
    ) -> Preset:
        preset = Preset(
            preset_id=preset_id,
            name=name,
            is_builtin=False,
            is_automatic=is_automatic,
            required_capabilities=required_capabilities,
            config=config,
        )
        self._preset_repo.save(preset)
        return preset

    def delete_custom_preset(self, preset_id: str) -> None:
        self._preset_repo.delete(preset_id)

    def check_capability_gaps(
        self, preset: Preset, probe_result: ProbeResult
    ) -> list[Capability]:
        missing = [
            cap
            for cap in preset.required_capabilities
            if cap not in probe_result.capabilities
        ]
        missing.sort(key=str)
        return missing

    def strip_unsupported_options(
        self, config: SelectionConfig, missing_capabilities: list[Capability]
    ) -> SelectionConfig:
        missing_set = set(missing_capabilities)
        thumbnail_mode = (
            ThumbnailMode.NONE
            if Capability.THUMBNAIL in missing_set
            else config.thumbnail_mode
        )
        write_metadata = (
            False if Capability.METADATA in missing_set else config.write_metadata
        )
        subtitle_mode = (
            SubtitleMode.NONE
            if Capability.SUBTITLES in missing_set
            else config.subtitle_mode
        )
        return SelectionConfig(
            output_kind=config.output_kind,
            format_name=config.format_name,
            quality=config.quality,
            codec_preference=config.codec_preference,
            fps_preference=config.fps_preference,
            audio_mode=config.audio_mode,
            thumbnail_mode=thumbnail_mode,
            crop_square_thumbnail=config.crop_square_thumbnail,
            write_metadata=write_metadata,
            subtitle_mode=subtitle_mode,
            subtitle_format=config.subtitle_format,
            subtitle_languages=config.subtitle_languages,
            destination_dir=config.destination_dir,
            filename_template=config.filename_template,
            collision_policy=config.collision_policy,
            provider_options=config.provider_options,
        )

    def remember_config(self, content_kind: ContentKind, config: SelectionConfig) -> None:
        settings = self._settings_repo.load()
        settings.last_config_by_kind[content_kind] = config
        self._settings_repo.save(settings)

    def get_remembered_config(self, content_kind: ContentKind) -> SelectionConfig | None:
        settings = self._settings_repo.load()
        return settings.last_config_by_kind.get(content_kind)

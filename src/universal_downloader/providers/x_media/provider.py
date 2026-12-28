import inspect
from pathlib import Path

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import UnsupportedSourceError
from universal_downloader.core.models.common import OutputKind
from universal_downloader.core.models.download import (
    ProcessorStep,
    ResolvedDownload,
    ResolvedResource,
    SelectionConfig,
)
from universal_downloader.core.models.probe import (
    DownloadableItem,
    InputRef,
    MatchResult,
    ProbeRequest,
    ProbeResult,
    ProviderContext,
    ProviderManifest,
)
from universal_downloader.infrastructure.filesystem import (
    render_output_path,
    resolve_collision_path,
)
from universal_downloader.providers.x_media.client import (
    HybridXClient,
    XExtractionClient,
)
from universal_downloader.providers.x_media.mapper import map_x_extraction
from universal_downloader.providers.ytdlp.provider import _select_video_streams
from universal_downloader.shared.gif import estimate_gif_warning
from universal_downloader.shared.x_url import is_x_host, parse_x_post_url

X_MEDIA_MANIFEST = ProviderManifest(
    provider_id="x_media",
    display_name="Social Post Media",
    version="1.0.0",
    capabilities=frozenset(
        {
            Capability.SINGLE_ITEM,
            Capability.COLLECTION,
            Capability.PHOTO,
            Capability.VIDEO,
            Capability.AUDIO,
            Capability.ANIMATED_GIF,
            Capability.THUMBNAIL,
            Capability.METADATA,
            Capability.LOGIN_REQUIRED,
        }
    ),
    priority=140,
    required_tools=("ffmpeg",),
)


class XMediaSourceProvider:
    manifest = X_MEDIA_MANIFEST

    def __init__(self, client: XExtractionClient | None = None) -> None:
        self._client = client or HybridXClient()

    def match(self, input_ref: InputRef) -> MatchResult:
        parsed = parse_x_post_url(input_ref.normalized_url)
        if parsed is not None:
            return MatchResult(
                provider_id=self.manifest.provider_id,
                matched=True,
                confidence=0.96,
                reason="Matched X post status URL.",
            )
        if is_x_host(input_ref.normalized_url):
            return MatchResult(
                provider_id=self.manifest.provider_id,
                matched=True,
                confidence=0.96,
                reason="Unsupported X non-post URL.",
            )
        return MatchResult(
            provider_id=self.manifest.provider_id,
            matched=False,
            confidence=0.0,
            reason="Not an X post URL.",
        )

    def probe(self, request: ProbeRequest, context: ProviderContext) -> ProbeResult:
        parsed = parse_x_post_url(request.input_ref.normalized_url)
        if parsed is None:
            raise UnsupportedSourceError(
                "Only individual post links are supported; profiles, timelines, bookmarks, and search pages are out of scope."
            )
        sig = inspect.signature(self._client.extract_post)
        if "fast_preview" in sig.parameters:
            extraction = self._client.extract_post(
                canonical_url=parsed.canonical_url,
                post_id=parsed.post_id,
                cookie_file_path=context.cookie_file_path,
                browser_profile=context.browser_profile,
                fast_preview=request.fast_preview,
            )
        else:
            extraction = self._client.extract_post(
                canonical_url=parsed.canonical_url,
                post_id=parsed.post_id,
                cookie_file_path=context.cookie_file_path,
                browser_profile=context.browser_profile,
            )
        return map_x_extraction(
            extraction=extraction,
            provider_id=self.manifest.provider_id,
            source_url=request.input_ref.raw_url,
            highlighted_item_index=parsed.media_index,
        )

    def resolve(
        self,
        item: DownloadableItem,
        selection: SelectionConfig,
        context: ProviderContext,
        destination_path: Path | None = None,
    ) -> ResolvedDownload:
        media_type = str(item.extensions.get("media_type") or "video")
        media_url = str(item.extensions.get("media_url") or item.source_url)
        requires_ytdlp = bool(item.extensions.get("requires_ytdlp_transport", False))

        effective_config = selection
        if media_type == "photo" and selection.output_kind != OutputKind.PHOTO:
            effective_config = SelectionConfig(
                output_kind=OutputKind.PHOTO,
                format_name="original",
                quality="best",
                write_metadata=False,
                destination_dir=selection.destination_dir,
                filename_template=selection.filename_template,
                collision_policy=selection.collision_policy,
                provider_options=selection.provider_options,
            )

        target_path = destination_path
        if target_path is None:
            rendered = render_output_path(item, effective_config)
            target_path, _ = resolve_collision_path(rendered, effective_config.collision_policy)

        warnings: list[str] = []
        steps: list[ProcessorStep] = []

        if media_type == "photo":
            resources = (
                ResolvedResource(
                    url=media_url,
                    transport_id="http",
                    resource_role="primary",
                    credential_profile_id=context.credential_profile_id,
                ),
            )
            steps.append(
                ProcessorStep(
                    processor_id="checksum",
                    activity_label="Verifying downloaded photo",
                    params={},
                    required=True,
                )
            )
        elif media_type == "animated_gif" or effective_config.output_kind == OutputKind.GIF:
            wants_mp4 = (
                media_type == "animated_gif"
                and effective_config.output_kind == OutputKind.VIDEO
            )
            if requires_ytdlp or not media_url.startswith("http"):
                resources = (
                    ResolvedResource(
                        url=item.source_url,
                        transport_id="ytdlp",
                        resource_role="primary",
                        format_id="best/bestvideo",
                        credential_profile_id=context.credential_profile_id,
                    ),
                )
            else:
                resources = (
                    ResolvedResource(
                        url=media_url,
                        transport_id="http",
                        resource_role="primary",
                        credential_profile_id=context.credential_profile_id,
                    ),
                )
            if not wants_mp4:
                raw_fps = effective_config.provider_options.get("gif_fps", 30)
                fps = int(raw_fps) if str(raw_fps).isdigit() else 30
                raw_width = effective_config.provider_options.get("gif_max_width", 720)
                max_width = int(raw_width) if str(raw_width).isdigit() else 720
                quality_preset = str(
                    effective_config.provider_options.get("gif_quality") or "balanced"
                )
                loop_raw = effective_config.provider_options.get("gif_loop", 0)
                loop = int(loop_raw) if str(loop_raw).isdigit() else 0
                gif_warn = estimate_gif_warning(
                    item.duration_seconds,
                    width=item.extensions.get("width")
                    if isinstance(item.extensions.get("width"), int)
                    else None,
                    height=item.extensions.get("height")
                    if isinstance(item.extensions.get("height"), int)
                    else None,
                    fps=fps,
                    max_width=max_width,
                )
                if gif_warn:
                    warnings.append(gif_warn)
                steps.append(
                    ProcessorStep(
                        processor_id="video_to_gif",
                        activity_label="Converting to animated GIF",
                        params={
                            "fps": fps,
                            "max_width": max_width,
                            "loop": loop,
                            "quality_preset": quality_preset,
                        },
                        required=True,
                    )
                )
        else:
            video_fmt, audio_fmt, _, fmt_warnings = _select_video_streams(
                item.formats, effective_config
            )
            warnings.extend(fmt_warnings)
            if not requires_ytdlp and media_url.startswith("http") and effective_config.quality in {"best", "original"}:
                resources = (
                    ResolvedResource(
                        url=media_url,
                        transport_id="http",
                        resource_role="primary",
                        credential_profile_id=context.credential_profile_id,
                    ),
                )
            else:
                if video_fmt and audio_fmt and effective_config.audio_mode == "included":
                    fmt_spec = f"{video_fmt.format_id}+{audio_fmt.format_id}"
                    needs_merge = True
                elif video_fmt:
                    fmt_spec = video_fmt.format_id
                    needs_merge = False
                else:
                    fmt_spec = "bestvideo+bestaudio/best"
                    needs_merge = True
                resources = (
                    ResolvedResource(
                        url=item.source_url,
                        transport_id="ytdlp",
                        resource_role="primary",
                        format_id=fmt_spec,
                        expected_size_bytes=video_fmt.estimated_size_bytes if video_fmt else None,
                        credential_profile_id=context.credential_profile_id,
                    ),
                )
                if needs_merge:
                    steps.append(
                        ProcessorStep(
                            processor_id="ffmpeg_merge",
                            activity_label="Merging video and audio",
                            params={"container": effective_config.format_name},
                            required=True,
                        )
                    )

        if bool(effective_config.provider_options.get("write_metadata_sidecar", False)):
            steps.append(
                ProcessorStep(
                    processor_id="metadata_sidecar",
                    activity_label="Writing metadata sidecar",
                    params={},
                    required=False,
                )
            )

        return ResolvedDownload(
            item_id=item.item_id,
            resources=resources,
            processor_steps=tuple(steps),
            final_output_path=str(target_path),
            warnings=tuple(warnings),
        )

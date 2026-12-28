from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

import httpx

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import (
    AccessDeniedError,
    NetworkError,
    NotFoundError,
    RateLimitedError,
)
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
from universal_downloader.providers.direct_http.mapper import map_direct_http_probe

DIRECT_HTTP_MANIFEST = ProviderManifest(
    provider_id="direct_http",
    display_name="Direct HTTP/HTTPS File",
    version="1.0.0",
    capabilities=frozenset(
        {
            Capability.SINGLE_ITEM,
            Capability.DIRECT_FILE,
            Capability.RESUME,
        }
    ),
    priority=120,
)

DIRECT_FILE_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".exe",
        ".msi",
        ".dmg",
        ".iso",
        ".bin",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".csv",
        ".json",
        ".xml",
        ".txt",
        ".mp3",
        ".m4a",
        ".opus",
        ".flac",
        ".wav",
        ".mp4",
        ".mkv",
        ".webm",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
    }
)


class HttpProbeClient(Protocol):
    def probe_headers(self, url: str, timeout_seconds: float) -> tuple[str, int, dict[str, str]]: ...


class DefaultHttpProbeClient:
    def probe_headers(
        self, url: str, timeout_seconds: float
    ) -> tuple[str, int, dict[str, str]]:
        try:
            with httpx.Client(follow_redirects=True, timeout=timeout_seconds) as client:
                response = client.head(url)
                if response.status_code in {405, 501}:
                    with client.stream("GET", url) as get_resp:
                        _check_status(get_resp.status_code)
                        return (
                            str(get_resp.url),
                            get_resp.status_code,
                            dict(get_resp.headers),
                        )
                _check_status(response.status_code)
                return str(response.url), response.status_code, dict(response.headers)
        except (AccessDeniedError, NotFoundError, RateLimitedError):
            raise
        except httpx.HTTPError as exc:
            raise NetworkError(f"HTTP probe failed: {exc}") from exc


def _check_status(status_code: int) -> None:
    if status_code in {401, 403}:
        raise AccessDeniedError(f"Server returned HTTP {status_code}.", status_code=status_code)
    if status_code in {404, 410}:
        raise NotFoundError(f"Resource returned HTTP {status_code}.", status_code=status_code)
    if status_code == 429:
        raise RateLimitedError()
    if status_code >= 500:
        raise NetworkError(f"Upstream server error HTTP {status_code}.")


class DirectHttpSourceProvider:
    manifest = DIRECT_HTTP_MANIFEST

    def __init__(self, client: HttpProbeClient | None = None) -> None:
        self._client = client or DefaultHttpProbeClient()

    def match(self, input_ref: InputRef) -> MatchResult:
        parsed = urlparse(input_ref.normalized_url)
        suffix = Path(parsed.path).suffix.lower()
        if suffix in DIRECT_FILE_EXTENSIONS:
            return MatchResult(
                provider_id=self.manifest.provider_id,
                matched=True,
                confidence=0.92,
                reason=f"Matched direct file extension '{suffix}'.",
            )
        return MatchResult(
            provider_id=self.manifest.provider_id,
            matched=True,
            confidence=0.45,
            reason="Direct HTTP/HTTPS header inspection candidate.",
        )

    def probe(self, request: ProbeRequest, context: ProviderContext) -> ProbeResult:
        final_url, status_code, headers = self._client.probe_headers(
            request.input_ref.normalized_url,
            context.timeout_seconds,
        )
        return map_direct_http_probe(
            provider_id=self.manifest.provider_id,
            source_url=request.input_ref.raw_url,
            final_url=final_url,
            status_code=status_code,
            headers=headers,
        )

    def resolve(
        self,
        item: DownloadableItem,
        selection: SelectionConfig,
        context: ProviderContext,
        destination_path: Path | None = None,
    ) -> ResolvedDownload:
        target_path = destination_path
        if target_path is None:
            rendered = render_output_path(item, selection)
            target_path, _ = resolve_collision_path(rendered, selection.collision_policy)

        expected_size = item.formats[0].estimated_size_bytes if item.formats else None
        supports_resume = bool(item.extensions.get("accept_ranges", False))
        resource = ResolvedResource(
            url=item.source_url,
            transport_id="http",
            resource_role="primary",
            expected_size_bytes=expected_size,
            supports_resume=supports_resume,
            credential_profile_id=context.credential_profile_id,
        )
        steps: list[ProcessorStep] = [
            ProcessorStep(
                processor_id="checksum",
                activity_label="Verifying downloaded file",
                params={"expected_size_bytes": expected_size},
                required=True,
            )
        ]
        if selection.output_kind in {OutputKind.AUDIO, OutputKind.VIDEO, OutputKind.GIF}:
            if not item.extensions.get("convertible_media", False):
                raise AccessDeniedError(
                    "Conversion is only allowed for supported media types."
                )
            if selection.output_kind == OutputKind.AUDIO:
                steps.append(
                    ProcessorStep(
                        processor_id="audio_convert",
                        activity_label=f"Converting media to {selection.format_name.upper()}",
                        params={
                            "target_format": selection.format_name,
                            "quality": selection.quality,
                        },
                        required=True,
                    )
                )
            elif selection.output_kind == OutputKind.GIF:
                steps.append(
                    ProcessorStep(
                        processor_id="video_to_gif",
                        activity_label="Converting video to GIF",
                        params={
                            "fps": selection.provider_options.get("gif_fps", 30),
                            "max_width": selection.provider_options.get("gif_max_width", 720),
                            "loop": selection.provider_options.get("gif_loop", 0),
                            "quality_preset": selection.provider_options.get("gif_quality", "balanced"),
                        },
                        required=True,
                    )
                )

        return ResolvedDownload(
            item_id=item.item_id,
            resources=(resource,),
            processor_steps=tuple(steps),
            final_output_path=str(target_path),
        )

import inspect
import re
import threading
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx
import yt_dlp
import yt_dlp.cookies

from universal_downloader.core.errors import (
    AccessDeniedError,
    LivestreamUnsupportedError,
    LoginRequiredError,
    NetworkError,
    NoCompatibleFormatError,
    NotFoundError,
    RateLimitedError,
    UnsupportedSourceError,
)
from universal_downloader.core.models.common import (
    LivestreamStatus,
    OutputKind,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.download import (
    ProcessorStep,
    ResolvedDownload,
    ResolvedResource,
    SelectionConfig,
)
from universal_downloader.core.models.options import FormatOption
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
from universal_downloader.providers.ytdlp.mapper import map_probe_info


class YtDlpClient(Protocol):
    def extract_info(
        self,
        url: str,
        include_entries: bool,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> dict[str, object]: ...


class DefaultYtDlpClient:
    def __init__(self) -> None:
        self._cookie_lock = threading.Lock()
        self._cookie_jars: dict[
            tuple[str | None, str | None], yt_dlp.cookies.YoutubeDLCookieJar
        ] = {}
        self.cookie_load_count = 0

    def _get_session_cookiejar(
        self,
        cookie_file_path: str | None,
        browser_profile: str | None,
    ) -> yt_dlp.cookies.YoutubeDLCookieJar | None:
        if not cookie_file_path and not browser_profile:
            return None
        key = (cookie_file_path, browser_profile)
        with self._cookie_lock:
            cached = self._cookie_jars.get(key)
            if cached is not None:
                return cached
            self.cookie_load_count += 1
            if cookie_file_path:
                jar = yt_dlp.cookies.YoutubeDLCookieJar(cookie_file_path)
                jar.load()
            else:
                assert browser_profile is not None
                jar = yt_dlp.cookies.extract_cookies_from_browser(browser_profile)
            self._cookie_jars[key] = jar
            return jar

    def _try_youtube_oembed(self, url: str) -> dict[str, object] | None:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if "youtube.com" not in host and "youtu.be" not in host:
            return None
        query = parse_qs(parsed.query)
        if "list" in query and "v" not in query:
            return None
        if "/playlist" in parsed.path:
            return None
        video_id = (
            parsed.path.strip("/").split("/")[0]
            if "youtu.be" in host
            else (query.get("v") or [None])[0]
        )
        if not video_id:
            return None
        watch_url = f"https://www.youtube.com/watch?v={video_id}"
        try:
            resp = httpx.get(
                "https://www.youtube.com/oembed",
                params={"url": watch_url, "format": "json"},
                timeout=4.0,
            )
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        try:
            data = resp.json()
        except ValueError:
            return None
        if not isinstance(data, dict) or not data.get("title"):
            return None
        thumb = data.get("thumbnail_url")
        return {
            "_udl_partial_preview": True,
            "id": video_id,
            "title": str(data.get("title") or "Untitled"),
            "uploader": str(data.get("author_name") or "").strip() or None,
            "webpage_url": url,
            "thumbnail": str(thumb) if isinstance(thumb, str) else None,
            "extractor_key": "Youtube",
            "formats": [],
        }

    def extract_info(
        self,
        url: str,
        include_entries: bool,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
        fast_preview: bool = False,
        playlist_start: int = 1,
        playlist_end: int | None = None,
    ) -> dict[str, object]:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        is_playlist_url = bool(include_entries and ("list" in query or "/playlist" in parsed.path))

        if fast_preview and not is_playlist_url and not cookie_file_path and not browser_profile:
            oembed = self._try_youtube_oembed(url)
            if oembed is not None:
                return oembed

        opts: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "skip_download": True,
            "noplaylist": not include_entries,
            "extract_flat": "in_playlist" if is_playlist_url else False,
            "socket_timeout": 15,
            "retries": 2,
            "extractor_retries": 1,
            "writesubtitles": False,
            "writeautomaticsub": False,
            "getcomments": False,
            "writethumbnail": False,
            "ignoreerrors": "only_download",
        }
        if is_playlist_url:
            opts["playliststart"] = max(1, playlist_start)
            effective_end = playlist_end if playlist_end is not None else (25 if fast_preview else None)
            if effective_end is not None:
                opts["playlistend"] = effective_end

        session_jar = self._get_session_cookiejar(cookie_file_path, browser_profile)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                if session_jar is not None:
                    for cookie in session_jar:
                        ydl.cookiejar.set_cookie(cookie)
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise _classify_ytdlp_error(str(exc)) from exc
        if not isinstance(info, dict):
            raise UnsupportedSourceError()
        if fast_preview and is_playlist_url:
            entries = info.get("entries")
            entry_count = len(entries) if isinstance(entries, list) else 0
            playlist_count = info.get("playlist_count")
            has_more = (
                isinstance(playlist_count, int) and playlist_count > entry_count
            ) or (effective_end is not None and entry_count >= effective_end)
            if has_more:
                info["_udl_partial_preview"] = True
        return info


def _classify_ytdlp_error(message: str) -> Exception:
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", message).strip()
    lower = cleaned.lower()
    if "429" in lower or "too many requests" in lower:
        return RateLimitedError(cleaned)
    if any(tok in lower for tok in ("sign in", "login", "cookies", "members-only", "private video")):
        return LoginRequiredError(cleaned)
    if any(tok in lower for tok in ("403", "401", "age-restricted", "geo", "country", "blocked")):
        return AccessDeniedError(cleaned)
    if any(tok in lower for tok in ("404", "410", "unavailable", "removed", "deleted")):
        return NotFoundError(cleaned)
    if any(tok in lower for tok in ("timed out", "timeout", "dns", "connection", "network", "temporary failure")):
        return NetworkError(cleaned)
    if "unsupported url" in lower:
        return UnsupportedSourceError(cleaned)
    return UnsupportedSourceError(cleaned)


def _strip_list_param(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if "list" in query and "v" in query:
        query.pop("list", None)
        query.pop("index", None)
        return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
    return url


def _resolution_height(res: str | None) -> int:
    if not res:
        return 0
    digits = "".join(ch for ch in res if ch.isdigit())
    return int(digits) if digits else 0


def _select_audio_format(
    formats: tuple[FormatOption, ...], selection: SelectionConfig
) -> tuple[FormatOption | None, bool, list[str]]:
    warnings: list[str] = []
    audio_candidates = [
        f for f in formats if f.output_kind in {OutputKind.AUDIO, OutputKind.AUDIO_AND_VIDEO}
    ]
    if not audio_candidates:
        return None, False, warnings

    target_fmt = selection.format_name.lower()
    target_kbps = 0
    if selection.quality.endswith("k") and selection.quality[:-1].isdigit():
        target_kbps = int(selection.quality[:-1])

    exact = [
        f
        for f in audio_candidates
        if (target_fmt in {"original", "best"} or f.container.lower() == target_fmt)
        and (target_kbps == 0 or (f.bitrate_kbps or 0) >= target_kbps)
    ]
    if exact:
        best = max(exact, key=lambda f: (f.output_kind == OutputKind.AUDIO, f.bitrate_kbps or 0))
        return best, False, warnings

    fallback_pool = sorted(
        audio_candidates,
        key=lambda f: (
            f.output_kind == OutputKind.AUDIO,
            -(abs((f.bitrate_kbps or 0) - target_kbps) if target_kbps else 0),
            f.bitrate_kbps or 0,
        ),
        reverse=True,
    )
    chosen = fallback_pool[0]
    if target_fmt not in {"mp3", "m4a", "opus", "flac", "wav", "original", "best"}:
        warnings.append(
            f"Requested audio format '{selection.format_name}' was unavailable; using closest compatible stream '{chosen.container}'."
        )
        return chosen, True, warnings
    if target_kbps > 0 and (chosen.bitrate_kbps or 0) < target_kbps:
        warnings.append(
            f"Requested bitrate {selection.quality} was unavailable; resolved closest stream at {chosen.bitrate_kbps or 'best'} kbps."
        )
        return chosen, True, warnings
    return chosen, False, warnings


def _select_video_streams(
    formats: tuple[FormatOption, ...], selection: SelectionConfig
) -> tuple[FormatOption | None, FormatOption | None, bool, list[str]]:
    warnings: list[str] = []
    video_candidates = [
        f for f in formats if f.output_kind in {OutputKind.VIDEO, OutputKind.AUDIO_AND_VIDEO}
    ]
    if not video_candidates:
        return None, None, False, warnings

    target_height = _resolution_height(selection.quality)
    target_container = selection.format_name.lower()
    target_codec = selection.codec_preference.lower()

    def score_video(f: FormatOption) -> tuple[int, int, int, int, int]:
        h = _resolution_height(f.resolution)
        within_cap = 1 if (target_height == 0 or h <= target_height) else 0
        exact_res = 1 if (target_height > 0 and h == target_height) else 0
        container_match = 1 if (target_container in {"best", "original"} or f.container.lower() == target_container) else 0
        codec_match = 1 if (target_codec == "best" or (f.video_codec and target_codec in f.video_codec.lower())) else 0
        return (within_cap, exact_res, container_match, codec_match, h)

    best_video = max(video_candidates, key=score_video)
    fallback = False
    if target_height > 0 and _resolution_height(best_video.resolution) != target_height:
        fallback = True
        warnings.append(
            f"Requested resolution '{selection.quality}' was unavailable; selected closest stream '{best_video.resolution or 'best'}'."
        )

    best_audio: FormatOption | None = None
    if selection.audio_mode != "none" and best_video.output_kind == OutputKind.VIDEO:
        audio_only = [f for f in formats if f.output_kind == OutputKind.AUDIO]
        if audio_only:
            best_audio = max(audio_only, key=lambda f: f.bitrate_kbps or 0)
    return best_video, best_audio, fallback, warnings


class YtDlpSourceProvider:
    def __init__(
        self,
        manifest: ProviderManifest,
        matcher,
        client: YtDlpClient | None = None,
    ) -> None:
        self.manifest = manifest
        self._matcher = matcher
        self._client = client or DefaultYtDlpClient()

    def match(self, input_ref: InputRef) -> MatchResult:
        return self._matcher(input_ref)

    def probe(self, request: ProbeRequest, context: ProviderContext) -> ProbeResult:
        target_url = (
            request.input_ref.normalized_url
            if request.include_entries
            else _strip_list_param(request.input_ref.normalized_url)
        )
        sig = inspect.signature(self._client.extract_info)
        if "fast_preview" in sig.parameters:
            info = self._client.extract_info(
                target_url,
                include_entries=request.include_entries,
                cookie_file_path=context.cookie_file_path,
                browser_profile=context.browser_profile,
                fast_preview=request.fast_preview,
                playlist_start=request.playlist_start,
                playlist_end=request.playlist_end,
            )
        else:
            info = self._client.extract_info(
                target_url,
                include_entries=request.include_entries,
                cookie_file_path=context.cookie_file_path,
                browser_profile=context.browser_profile,
            )
        return map_probe_info(
            info=info,
            provider_id=self.manifest.provider_id,
            source_url=request.input_ref.raw_url,
            normalized_url=request.input_ref.normalized_url,
            include_entries=request.include_entries,
        )

    def resolve(
        self,
        item: DownloadableItem,
        selection: SelectionConfig,
        context: ProviderContext,
        destination_path: Path | None = None,
    ) -> ResolvedDownload:
        if item.livestream_status in {LivestreamStatus.LIVE_ACTIVE, LivestreamStatus.SCHEDULED}:
            raise LivestreamUnsupportedError(str(item.livestream_status))

        target_path = destination_path
        if target_path is None:
            rendered = render_output_path(item, selection)
            target_path, _ = resolve_collision_path(rendered, selection.collision_policy)

        warnings: list[str] = []
        resources: list[ResolvedResource] = []
        steps: list[ProcessorStep] = []
        fallback_applied = False

        if selection.output_kind == OutputKind.THUMBNAIL_ONLY:
            if not item.thumbnail_url:
                raise NoCompatibleFormatError("No thumbnail URL is available for this item.")
            resources.append(
                ResolvedResource(
                    url=item.thumbnail_url,
                    transport_id="http",
                    resource_role="thumbnail",
                    credential_profile_id=context.credential_profile_id,
                )
            )
            steps.append(
                ProcessorStep(
                    processor_id="thumbnails",
                    activity_label="Saving thumbnail",
                    params={
                        "format": selection.format_name,
                        "crop_square": selection.crop_square_thumbnail,
                        "save_separate": True,
                    },
                    required=True,
                )
            )
            return ResolvedDownload(
                item_id=item.item_id,
                resources=tuple(resources),
                processor_steps=tuple(steps),
                final_output_path=str(target_path),
                warnings=tuple(warnings),
                fallback_applied=False,
            )

        if selection.output_kind == OutputKind.AUDIO:
            chosen, fallback_applied, fmt_warnings = _select_audio_format(item.formats, selection)
            warnings.extend(fmt_warnings)
            if chosen is None and item.formats:
                raise NoCompatibleFormatError("No compatible audio stream is available.")
            format_id = chosen.format_id if chosen else "bestaudio/best"
            if chosen and chosen.is_lossy_source and selection.format_name.lower() in {"flac", "wav"}:
                warnings.append(
                    f"Converting lossy source audio ({chosen.audio_codec or chosen.container}) to {selection.format_name.upper()} increases file size without increasing source quality."
                )
            resources.append(
                ResolvedResource(
                    url=item.source_url,
                    transport_id="ytdlp",
                    resource_role="primary",
                    format_id=format_id,
                    expected_size_bytes=chosen.estimated_size_bytes if chosen else None,
                    credential_profile_id=context.credential_profile_id,
                )
            )
            target_ext = selection.format_name.lower()
            if target_ext not in {"original", "best"} and (chosen is None or chosen.container.lower() != target_ext):
                steps.append(
                    ProcessorStep(
                        processor_id="audio_convert",
                        activity_label=f"Converting audio to {target_ext.upper()}",
                        params={"target_format": target_ext, "quality": selection.quality},
                        required=True,
                    )
                )
            if selection.write_metadata:
                steps.append(
                    ProcessorStep(
                        processor_id="write_metadata",
                        activity_label="Writing audio metadata",
                        params={},
                        required=False,
                    )
                )
            if item.thumbnail_url and selection.thumbnail_mode in {
                ThumbnailMode.EMBED,
                ThumbnailMode.SEPARATE,
                ThumbnailMode.BOTH,
            }:
                resources.append(
                    ResolvedResource(
                        url=item.thumbnail_url,
                        transport_id="http",
                        resource_role="thumbnail",
                        credential_profile_id=context.credential_profile_id,
                    )
                )
                if selection.thumbnail_mode in {ThumbnailMode.EMBED, ThumbnailMode.BOTH}:
                    steps.append(
                        ProcessorStep(
                            processor_id="embed_artwork",
                            activity_label="Embedding thumbnail",
                            params={"crop_square": selection.crop_square_thumbnail},
                            required=False,
                        )
                    )
                if selection.thumbnail_mode in {ThumbnailMode.SEPARATE, ThumbnailMode.BOTH}:
                    steps.append(
                        ProcessorStep(
                            processor_id="thumbnails",
                            activity_label="Saving separate thumbnail",
                            params={
                                "format": "original",
                                "crop_square": selection.crop_square_thumbnail,
                                "save_separate": True,
                            },
                            required=False,
                        )
                    )
        else:
            video_fmt, audio_fmt, fallback_applied, fmt_warnings = _select_video_streams(
                item.formats, selection
            )
            warnings.extend(fmt_warnings)
            if video_fmt is None and item.formats:
                raise NoCompatibleFormatError("No compatible video stream is available.")
            if video_fmt and audio_fmt and selection.audio_mode == "included":
                format_spec = f"{video_fmt.format_id}+{audio_fmt.format_id}"
                needs_merge = True
            elif video_fmt:
                format_spec = video_fmt.format_id
                needs_merge = False
            else:
                target_h = _resolution_height(selection.quality)
                if selection.audio_mode == "none":
                    format_spec = (
                        f"bestvideo[height<={target_h}]/bestvideo"
                        if target_h > 0
                        else "bestvideo/best"
                    )
                    needs_merge = False
                else:
                    format_spec = (
                        f"bestvideo[height<={target_h}]+bestaudio/best[height<={target_h}]/best"
                        if target_h > 0
                        else "bestvideo+bestaudio/best"
                    )
                    needs_merge = True
            resources.append(
                ResolvedResource(
                    url=item.source_url,
                    transport_id="ytdlp",
                    resource_role="primary",
                    format_id=format_spec,
                    expected_size_bytes=video_fmt.estimated_size_bytes if video_fmt else None,
                    credential_profile_id=context.credential_profile_id,
                )
            )
            if needs_merge and selection.output_kind != OutputKind.GIF:
                steps.append(
                    ProcessorStep(
                        processor_id="ffmpeg_merge",
                        activity_label="Merging video and audio",
                        params={"container": selection.format_name},
                        required=True,
                    )
                )
            if selection.output_kind == OutputKind.GIF:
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
            if selection.subtitle_mode != SubtitleMode.NONE:
                steps.append(
                    ProcessorStep(
                        processor_id="subtitles",
                        activity_label="Processing subtitles",
                        params={
                            "mode": str(selection.subtitle_mode),
                            "format": str(selection.subtitle_format),
                            "languages": list(selection.subtitle_languages),
                        },
                        required=False,
                    )
                )
            if item.thumbnail_url and selection.thumbnail_mode in {
                ThumbnailMode.SEPARATE,
                ThumbnailMode.BOTH,
            }:
                resources.append(
                    ResolvedResource(
                        url=item.thumbnail_url,
                        transport_id="http",
                        resource_role="thumbnail",
                        credential_profile_id=context.credential_profile_id,
                    )
                )
                steps.append(
                    ProcessorStep(
                        processor_id="thumbnails",
                        activity_label="Saving separate thumbnail",
                        params={
                            "format": "original",
                            "crop_square": selection.crop_square_thumbnail,
                            "save_separate": True,
                        },
                        required=False,
                    )
                )

        return ResolvedDownload(
            item_id=item.item_id,
            resources=tuple(resources),
            processor_steps=tuple(steps),
            final_output_path=str(target_path),
            warnings=tuple(warnings),
            fallback_applied=fallback_applied,
        )

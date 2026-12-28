import time
from urllib.parse import parse_qs, urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import (
    ContentKind,
    LivestreamStatus,
    OutputKind,
    SubtitleFormat,
)
from universal_downloader.core.models.options import (
    FormatOption,
    OptionDefinition,
    SubtitleOption,
)
from universal_downloader.core.models.probe import DownloadableItem, ProbeResult

DEFAULT_MEDIA_OPTIONS: tuple[OptionDefinition, ...] = (
    OptionDefinition(
        key="output_kind",
        label="Download Mode",
        value_type="enum",
        choices=("audio", "video", "audio_and_video", "thumbnail_only"),
        default_value="audio",
    ),
    OptionDefinition(
        key="audio_format",
        label="Audio Format",
        value_type="enum",
        choices=("mp3", "m4a", "opus", "flac", "wav", "original"),
        default_value="mp3",
        required_capability=Capability.AUDIO,
        visibility_rule={"output_kind": "audio"},
    ),
    OptionDefinition(
        key="audio_quality",
        label="Audio Quality",
        value_type="enum",
        choices=("best", "320k", "256k", "192k", "128k"),
        default_value="320k",
        required_capability=Capability.AUDIO,
        visibility_rule={"output_kind": "audio"},
    ),
    OptionDefinition(
        key="video_container",
        label="Video Container",
        value_type="enum",
        choices=("mp4", "mkv", "webm", "original"),
        default_value="mp4",
        required_capability=Capability.VIDEO,
        visibility_rule={"output_kind": "video"},
    ),
    OptionDefinition(
        key="video_resolution",
        label="Resolution",
        value_type="enum",
        choices=("best", "2160p", "1440p", "1080p", "720p", "480p", "360p"),
        default_value="1080p",
        required_capability=Capability.VIDEO,
        visibility_rule={"output_kind": "video"},
    ),
    OptionDefinition(
        key="codec_preference",
        label="Preferred Codec",
        value_type="enum",
        choices=("best", "h264", "vp9", "av1"),
        default_value="best",
        required_capability=Capability.VIDEO,
        visibility_rule={"output_kind": "video"},
        advanced=True,
    ),
    OptionDefinition(
        key="fps_preference",
        label="Frame Rate",
        value_type="enum",
        choices=("best", "60", "30"),
        default_value="best",
        required_capability=Capability.VIDEO,
        visibility_rule={"output_kind": "video"},
        advanced=True,
    ),
    OptionDefinition(
        key="thumbnail_mode",
        label="Thumbnail",
        value_type="enum",
        choices=("embed", "separate", "both", "none"),
        default_value="embed",
        required_capability=Capability.THUMBNAIL,
    ),
    OptionDefinition(
        key="crop_square_thumbnail",
        label="Crop Square Artwork",
        value_type="bool",
        default_value=False,
        required_capability=Capability.THUMBNAIL,
        advanced=True,
    ),
    OptionDefinition(
        key="subtitle_mode",
        label="Subtitles",
        value_type="enum",
        choices=("none", "manual", "automatic", "both"),
        default_value="none",
        required_capability=Capability.SUBTITLES,
        advanced=True,
    ),
)

UNAVAILABLE_TITLES = frozenset({"[private video]", "[deleted video]", "[unavailable video]"})


def detect_video_playlist_ambiguity(url: str) -> bool:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    has_video = bool(query.get("v"))
    has_list = bool(query.get("list"))
    return has_video and has_list


def _infer_livestream_status(info: dict[str, object]) -> LivestreamStatus:
    live_status = str(info.get("live_status") or "").lower()
    if live_status in {"is_live", "live"} or info.get("is_live") is True:
        return LivestreamStatus.LIVE_ACTIVE
    if live_status in {"is_upcoming", "upcoming"}:
        return LivestreamStatus.SCHEDULED
    if live_status in {"was_live", "post_live"} or info.get("was_live") is True:
        return LivestreamStatus.FINISHED_REPLAY
    return LivestreamStatus.NOT_LIVE


def _preview_thumbnail_url(info: dict[str, object]) -> str | None:
    thumbs = info.get("thumbnails")
    if isinstance(thumbs, list) and thumbs:
        preferred: list[tuple[int, str]] = []
        fallback_urls: list[str] = []
        for entry in thumbs:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url")
            if not isinstance(url, str) or not url:
                continue
            fallback_urls.append(url)
            width = int(entry.get("width") or 0)
            if 180 <= width <= 640:
                preferred.append((abs(width - 360), url))
        if preferred:
            preferred.sort(key=lambda pair: pair[0])
            return preferred[0][1]
        if fallback_urls:
            return fallback_urls[min(1, len(fallback_urls) - 1)]
    raw_thumb = info.get("thumbnail")
    return str(raw_thumb) if isinstance(raw_thumb, str) and raw_thumb else None


def _best_thumbnail_url(info: dict[str, object]) -> str | None:
    thumbs = info.get("thumbnails")
    if isinstance(thumbs, list) and thumbs:
        best_url: str | None = None
        best_score: tuple[int, int] = (-1, -1)
        for entry in thumbs:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url")
            if not isinstance(url, str) or not url:
                continue
            width = int(entry.get("width") or 0)
            height = int(entry.get("height") or 0)
            pixels = width * height if width and height else int(entry.get("preference") or 0)
            lower_url = url.lower().split("?", 1)[0]
            non_webp = 0 if lower_url.endswith(".webp") else 1
            score = (pixels, non_webp)
            if score >= best_score:
                best_score = score
                best_url = url
        if best_url:
            return best_url
    raw_thumb = info.get("thumbnail")
    return str(raw_thumb) if isinstance(raw_thumb, str) and raw_thumb else None


def _map_formats(raw_formats: object) -> tuple[FormatOption, ...]:
    if not isinstance(raw_formats, list):
        return ()
    mapped: list[FormatOption] = []
    for fmt in raw_formats:
        if not isinstance(fmt, dict):
            continue
        fmt_id = str(fmt.get("format_id") or "").strip()
        if not fmt_id:
            continue
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        has_video = isinstance(vcodec, str) and vcodec not in {"", "none"}
        has_audio = isinstance(acodec, str) and acodec not in {"", "none"}
        if has_video and has_audio:
            kind = OutputKind.AUDIO_AND_VIDEO
        elif has_video:
            kind = OutputKind.VIDEO
        elif has_audio:
            kind = OutputKind.AUDIO
        else:
            continue
        height = fmt.get("height")
        resolution = f"{int(height)}p" if isinstance(height, (int, float)) and height > 0 else None
        abr = fmt.get("abr") or fmt.get("tbr")
        bitrate = round(float(abr)) if isinstance(abr, (int, float)) and abr > 0 else None
        fps_raw = fmt.get("fps")
        fps = round(float(fps_raw)) if isinstance(fps_raw, (int, float)) and fps_raw > 0 else None
        exact_size = fmt.get("filesize")
        approx_size = fmt.get("filesize_approx")
        size_val = exact_size if isinstance(exact_size, int) and exact_size >= 0 else (
            approx_size if isinstance(approx_size, int) and approx_size >= 0 else None
        )
        is_approx = exact_size is None and size_val is not None
        acodec_str = str(acodec) if has_audio else None
        is_lossy = True
        if acodec_str and acodec_str.lower() in {"flac", "pcm_s16le", "pcm_s24le", "alac", "wav"}:
            is_lossy = False
        mapped.append(
            FormatOption(
                format_id=fmt_id,
                output_kind=kind,
                container=str(fmt.get("ext") or "mp4").lower(),
                video_codec=str(vcodec) if has_video else None,
                audio_codec=acodec_str,
                resolution=resolution,
                bitrate_kbps=bitrate,
                fps=fps,
                language=str(fmt["language"]) if fmt.get("language") else None,
                estimated_size_bytes=size_val,
                is_approximate_size=is_approx,
                is_lossy_source=is_lossy,
            )
        )
    return tuple(mapped)


def _map_subtitles(info: dict[str, object]) -> tuple[SubtitleOption, ...]:
    results: list[SubtitleOption] = []
    for key, is_auto in (("subtitles", False), ("automatic_captions", True)):
        raw = info.get(key)
        if not isinstance(raw, dict):
            continue
        for lang, tracks in raw.items():
            if not isinstance(tracks, list):
                continue
            formats: list[SubtitleFormat] = []
            for tr in tracks:
                if not isinstance(tr, dict):
                    continue
                ext = str(tr.get("ext") or "").lower()
                if ext == "srt" and SubtitleFormat.SRT not in formats:
                    formats.append(SubtitleFormat.SRT)
                elif ext == "vtt" and SubtitleFormat.VTT not in formats:
                    formats.append(SubtitleFormat.VTT)
            if not formats:
                formats = [SubtitleFormat.SRT, SubtitleFormat.VTT]
            results.append(
                SubtitleOption(
                    language=str(lang),
                    is_automatic=is_auto,
                    formats=tuple(formats),
                )
            )
    return tuple(results)


def _infer_single_kind(
    info: dict[str, object], provider_id: str, live_status: LivestreamStatus
) -> ContentKind:
    if live_status != LivestreamStatus.NOT_LIVE:
        return ContentKind.LIVESTREAM
    if provider_id == "ytdlp.youtube_music":
        return ContentKind.SINGLE_SONG
    categories = [str(c).lower() for c in (info.get("categories") or []) if c]
    if info.get("track") or info.get("album") or "music" in categories:
        return ContentKind.SINGLE_SONG
    formats = _map_formats(info.get("formats"))
    if formats and all(f.output_kind == OutputKind.AUDIO for f in formats):
        return ContentKind.SINGLE_SONG
    return ContentKind.SINGLE_VIDEO


def _map_item(
    info: dict[str, object],
    provider_id: str,
    fallback_url: str,
    playlist_title: str | None = None,
    playlist_index: int | None = None,
    parent_extractor: str | None = None,
) -> DownloadableItem:
    raw_title = str(info.get("title") or "").strip()
    availability = str(info.get("availability") or "").lower()
    is_unavailable = (
        not info
        or raw_title.lower() in UNAVAILABLE_TITLES
        or availability in {"private", "needs_auth", "subscriber_only", "unavailable"}
    )
    reason = None
    if is_unavailable:
        reason = str(info.get("unavailable_reason") or availability or "Item is private or deleted.")
    item_id = str(info.get("id") or f"item_{playlist_index or 1}")
    extractor = str(
        info.get("extractor_key") or info.get("extractor") or parent_extractor or provider_id
    ).lower()
    raw_url = str(info.get("webpage_url") or info.get("url") or "").strip()
    if raw_url.startswith("http"):
        source_url = raw_url
    elif item_id and "youtube" in extractor:
        source_url = f"https://www.youtube.com/watch?v={item_id}"
    else:
        source_url = fallback_url
    live_status = _infer_livestream_status(info)
    kind = _infer_single_kind(info, provider_id, live_status)
    year_raw = info.get("release_year")
    if year_raw is None and isinstance(info.get("upload_date"), str) and len(str(info["upload_date"])) >= 4:
        year_str = str(info["upload_date"])[:4]
        if year_str.isdigit():
            year_raw = int(year_str)
    track_num = info.get("track_number")
    if track_num is None and playlist_index is not None:
        track_num = playlist_index
    duration = info.get("duration")
    best_thumb = _best_thumbnail_url(info)
    if best_thumb is None and "youtube" in extractor and len(item_id) == 11:
        best_thumb = f"https://i.ytimg.com/vi/{item_id}/hqdefault.jpg"
    preview_thumb = _preview_thumbnail_url(info) or best_thumb
    return DownloadableItem(
        item_id=item_id,
        source_url=source_url,
        normalized_source_id=f"{extractor}:{item_id}",
        content_kind=kind,
        title=raw_title or "Untitled",
        artist_or_uploader=(
            str(info.get("artist") or info.get("uploader") or info.get("channel") or "").strip()
            or None
        ),
        album=str(info.get("album")).strip() if info.get("album") else None,
        release_year=int(year_raw) if isinstance(year_raw, int) else None,
        track_number=int(track_num) if isinstance(track_num, int) and track_num >= 1 else None,
        playlist_index=playlist_index,
        playlist_title=playlist_title,
        duration_seconds=float(duration) if isinstance(duration, (int, float)) and duration >= 0 else None,
        thumbnail_url=best_thumb,
        preview_thumbnail_url=preview_thumb,
        livestream_status=live_status,
        available=not is_unavailable,
        unavailable_reason=reason,
        formats=_map_formats(info.get("formats")),
        subtitles=_map_subtitles(info),
        extensions={"extractor": extractor},
    )


def map_probe_info(
    info: dict[str, object],
    provider_id: str,
    source_url: str,
    normalized_url: str,
    include_entries: bool = True,
) -> ProbeResult:
    norm_start = time.perf_counter()
    info_type = str(info.get("_type") or "video").lower()
    ambiguity = include_entries and detect_video_playlist_ambiguity(normalized_url)
    extractor = str(info.get("extractor_key") or info.get("extractor") or "media")
    warnings: list[str] = []
    is_partial_preview = bool(info.get("_udl_partial_preview", False))

    if info_type in {"playlist", "multi_video"}:
        raw_entries = info.get("entries") or []
        entries_list = list(raw_entries) if isinstance(raw_entries, list) else []
        title = str(info.get("title") or "Untitled Collection").strip()
        is_album = (
            provider_id == "ytdlp.youtube_music"
            or str(info.get("playlist_type") or "").lower() == "album"
            or "album" in title.lower()
        )
        content_kind = ContentKind.ALBUM if is_album else ContentKind.PLAYLIST
        items: list[DownloadableItem] = []
        for idx, entry in enumerate(entries_list, start=1):
            entry_dict = entry if isinstance(entry, dict) else {}
            mapped_entry = _map_item(
                entry_dict,
                provider_id=provider_id,
                fallback_url=source_url,
                playlist_title=title,
                playlist_index=idx,
                parent_extractor=extractor,
            )
            items.append(mapped_entry)
        est_sizes = [
            max((f.estimated_size_bytes or 0) for f in item.formats)
            for item in items
            if item.available and item.formats
        ]
        total_est = sum(est_sizes) if est_sizes else None
        is_approx = total_est is not None
        norm_ms = round((time.perf_counter() - norm_start) * 1000, 2)
        return ProbeResult(
            provider_id=provider_id,
            source_url=source_url,
            normalized_url=normalized_url,
            platform=extractor,
            content_kind=content_kind,
            title=title,
            items=tuple(items),
            capabilities=frozenset(
                {
                    Capability.COLLECTION,
                    Capability.AUDIO,
                    Capability.VIDEO,
                    Capability.THUMBNAIL,
                    Capability.SUBTITLES,
                    Capability.METADATA,
                }
            ),
            option_definitions=DEFAULT_MEDIA_OPTIONS,
            warnings=tuple(warnings),
            has_video_and_playlist_ambiguity=ambiguity,
            estimated_total_bytes=total_est,
            is_approximate_size=is_approx,
            extensions={
                "is_partial_preview": is_partial_preview,
                "metadata_normalization_ms": norm_ms,
                "total_playlist_count": info.get("playlist_count") or len(items),
            },
        )

    item = _map_item(info, provider_id=provider_id, fallback_url=source_url)
    est_bytes: int | None = None
    is_approx = False
    if item.formats:
        sizes = [f.estimated_size_bytes for f in item.formats if f.estimated_size_bytes is not None]
        if sizes:
            est_bytes = max(sizes)
            is_approx = any(f.is_approximate_size for f in item.formats)
    caps = {
        Capability.SINGLE_ITEM,
        Capability.AUDIO,
        Capability.VIDEO,
        Capability.THUMBNAIL,
        Capability.METADATA,
    }
    if item.subtitles:
        caps.add(Capability.SUBTITLES)
    if item.livestream_status != LivestreamStatus.NOT_LIVE:
        caps.add(Capability.LIVESTREAM)
    if (
        item.content_kind == ContentKind.SINGLE_VIDEO
        and item.duration_seconds is not None
        and item.duration_seconds <= 60.0
    ):
        caps.add(Capability.ANIMATED_GIF)
    norm_ms = round((time.perf_counter() - norm_start) * 1000, 2)
    return ProbeResult(
        provider_id=provider_id,
        source_url=source_url,
        normalized_url=normalized_url,
        platform=extractor,
        content_kind=item.content_kind,
        title=item.title,
        items=(item,),
        capabilities=frozenset(caps),
        option_definitions=DEFAULT_MEDIA_OPTIONS,
        warnings=tuple(warnings),
        has_video_and_playlist_ambiguity=ambiguity,
        estimated_total_bytes=est_bytes,
        is_approximate_size=is_approx,
        extensions={
            "is_partial_preview": is_partial_preview,
            "metadata_normalization_ms": norm_ms,
        },
    )

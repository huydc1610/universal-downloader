import time

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import NoMediaInPostError
from universal_downloader.core.models.common import ContentKind, OutputKind
from universal_downloader.core.models.options import FormatOption, OptionDefinition
from universal_downloader.core.models.probe import DownloadableItem, ProbeResult
from universal_downloader.providers.x_media.client import XRawExtraction, XRawMediaItem
from universal_downloader.providers.ytdlp.mapper import _map_formats

X_GIF_ADVANCED_OPTIONS: tuple[OptionDefinition, ...] = (
    OptionDefinition(
        key="gif_fps",
        label="GIF Frame Rate",
        value_type="enum",
        choices=("30", "20", "15", "10"),
        default_value="30",
        required_capability=Capability.ANIMATED_GIF,
        visibility_rule={"output_kind": "gif"},
        advanced=True,
    ),
    OptionDefinition(
        key="gif_max_width",
        label="GIF Max Width",
        value_type="enum",
        choices=("720", "480", "360", "original"),
        default_value="720",
        required_capability=Capability.ANIMATED_GIF,
        visibility_rule={"output_kind": "gif"},
        advanced=True,
    ),
    OptionDefinition(
        key="gif_quality",
        label="GIF Quality",
        value_type="enum",
        choices=("balanced", "high", "compact"),
        default_value="balanced",
        required_capability=Capability.ANIMATED_GIF,
        visibility_rule={"output_kind": "gif"},
        advanced=True,
    ),
    OptionDefinition(
        key="write_metadata_sidecar",
        label="Save Metadata Sidecar (.json)",
        value_type="bool",
        default_value=False,
        required_capability=Capability.METADATA,
        advanced=True,
    ),
)


def _post_title_excerpt(extraction: XRawExtraction) -> str:
    text = " ".join(extraction.post_text.split())
    if text:
        return text[:110] + ("..." if len(text) > 110 else "")
    if extraction.author_handle:
        return f"@{extraction.author_handle} ({extraction.post_id})"
    return f"Post {extraction.post_id}"


def _map_single_x_item(
    raw: XRawMediaItem,
    extraction: XRawExtraction,
    index: int,
    total_count: int,
) -> DownloadableItem:
    if raw.media_type == "photo":
        kind = ContentKind.PHOTO
        formats: tuple[FormatOption, ...] = (
            FormatOption(
                format_id="orig",
                output_kind=OutputKind.PHOTO,
                container=raw.original_ext or "jpg",
                resolution=f"{raw.width}x{raw.height}" if raw.width and raw.height else None,
                is_approximate_size=False,
                is_lossy_source=False,
            ),
        )
    elif raw.media_type == "animated_gif":
        kind = ContentKind.ANIMATED_GIF
        formats = (
            FormatOption(
                format_id="gif",
                output_kind=OutputKind.GIF,
                container="gif",
                resolution=f"{raw.width}x{raw.height}" if raw.width and raw.height else None,
                fps=30,
                is_approximate_size=True,
                is_lossy_source=True,
            ),
            FormatOption(
                format_id="mp4_orig",
                output_kind=OutputKind.VIDEO,
                container="mp4",
                video_codec="h264",
                resolution=f"{raw.height}p" if raw.height else None,
                is_approximate_size=False,
                is_lossy_source=True,
            ),
        )
    else:
        kind = ContentKind.SINGLE_VIDEO
        mapped_fmts = _map_formats(list(raw.formats)) if raw.formats else ()
        if not mapped_fmts:
            mapped_fmts = (
                FormatOption(
                    format_id="orig",
                    output_kind=OutputKind.AUDIO_AND_VIDEO,
                    container=raw.original_ext or "mp4",
                    video_codec="h264",
                    audio_codec="aac",
                    resolution=f"{raw.height}p" if raw.height else None,
                ),
            )
        formats = mapped_fmts

    base_title = _post_title_excerpt(extraction)
    item_title = base_title if total_count == 1 else f"{base_title} ({index}/{total_count})"
    preview_thumb = raw.preview_url or (raw.media_url if raw.media_type == "photo" else None)

    return DownloadableItem(
        item_id=raw.media_id,
        source_url=extraction.canonical_url,
        normalized_source_id=f"x:{extraction.post_id}:{raw.media_id}",
        content_kind=kind,
        title=item_title,
        artist_or_uploader=extraction.author_name or extraction.author_handle,
        playlist_index=index,
        duration_seconds=raw.duration_seconds,
        thumbnail_url=preview_thumb,
        preview_thumbnail_url=preview_thumb,
        formats=formats,
        extensions={
            "media_type": raw.media_type,
            "media_url": raw.media_url,
            "preview_media_url": raw.media_url if raw.media_type == "animated_gif" else None,
            "width": raw.width,
            "height": raw.height,
            "original_ext": raw.original_ext,
            "mime_type": raw.mime_type,
            "alt_text": raw.alt_text,
            "author_handle": extraction.author_handle,
            "source_post_id": extraction.post_id,
            "post_date": extraction.post_date,
            "post_text": extraction.post_text,
            "requires_ytdlp_transport": raw.requires_ytdlp_transport,
        },
    )


def map_x_extraction(
    extraction: XRawExtraction,
    provider_id: str,
    source_url: str,
    highlighted_item_index: int | None = None,
) -> ProbeResult:
    norm_start = time.perf_counter()
    if not extraction.media_items:
        raise NoMediaInPostError()

    total = len(extraction.media_items)
    items = tuple(
        _map_single_x_item(raw, extraction, idx, total)
        for idx, raw in enumerate(extraction.media_items, start=1)
    )

    caps: set[Capability] = {Capability.METADATA}
    if total > 1:
        caps.add(Capability.COLLECTION)
    else:
        caps.add(Capability.SINGLE_ITEM)

    for item in items:
        mtype = str(item.extensions.get("media_type") or "")
        if mtype == "photo":
            caps.add(Capability.PHOTO)
        elif mtype == "animated_gif":
            caps.add(Capability.ANIMATED_GIF)
            caps.add(Capability.VIDEO)
        elif mtype == "video":
            caps.add(Capability.VIDEO)
            if any(f.output_kind in {OutputKind.AUDIO, OutputKind.AUDIO_AND_VIDEO} for f in item.formats):
                caps.add(Capability.AUDIO)
            if item.duration_seconds is not None and item.duration_seconds <= 60.0:
                caps.add(Capability.ANIMATED_GIF)

    if total > 1:
        content_kind = ContentKind.MEDIA_COLLECTION
    else:
        content_kind = items[0].content_kind

    options: list[OptionDefinition] = []
    for opt in X_GIF_ADVANCED_OPTIONS:
        if opt.required_capability is None or opt.required_capability in caps:
            options.append(opt)

    is_partial = bool(extraction.extensions.get("is_partial_preview", False))
    stage_timings = extraction.extensions.get("stage_timings")
    norm_ms = round((time.perf_counter() - norm_start) * 1000, 2)
    ext: dict[str, object] = {
        "is_partial_preview": is_partial,
        "post_id": extraction.post_id,
        "author_handle": extraction.author_handle,
        "metadata_normalization_ms": norm_ms,
    }
    if isinstance(stage_timings, dict):
        ext["stage_timings"] = dict(stage_timings)
    if highlighted_item_index is not None and 1 <= highlighted_item_index <= total:
        ext["highlighted_item_index"] = highlighted_item_index

    return ProbeResult(
        provider_id=provider_id,
        source_url=source_url,
        normalized_url=extraction.canonical_url,
        platform="x",
        content_kind=content_kind,
        title=_post_title_excerpt(extraction),
        items=items,
        capabilities=frozenset(caps),
        option_definitions=tuple(options),
        warnings=extraction.warnings,
        extensions=ext,
    )

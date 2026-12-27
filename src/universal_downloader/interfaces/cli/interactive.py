from collections.abc import Callable

from universal_downloader.application.planning_service import DuplicateMatch
from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import (
    CollisionPolicy,
    ContentKind,
    DuplicateAction,
    OutputKind,
    SubtitleFormat,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.download import DownloadPlan, SelectionConfig
from universal_downloader.core.models.probe import ProbeResult
from universal_downloader.shared.formatting import format_bytes, format_duration

InputFn = Callable[[str], str]
OutputFn = Callable[[str], None]


def print_probe_preview(probe: ProbeResult, out: OutputFn = print) -> None:
    out(f"Detected: {probe.content_kind.value}")
    out(f"Provider: {probe.provider_id}")
    out(f"Title: {probe.title}")
    if len(probe.items) == 1:
        item = probe.items[0]
        if item.artist_or_uploader:
            out(f"Artist/Uploader: {item.artist_or_uploader}")
        if item.album:
            out(f"Album: {item.album}")
        if item.duration_seconds is not None:
            out(f"Duration: {format_duration(item.duration_seconds)}")
        if item.thumbnail_url:
            out("Thumbnail: Available")
    else:
        out(f"Items: {len(probe.items)}")
        total_dur = sum((i.duration_seconds or 0.0) for i in probe.items if i.available)
        if total_dur > 0:
            out(f"Total duration: {format_duration(total_dur)}")
        for idx, item in enumerate(probe.items[:25], start=1):
            status = "" if item.available else f" [UNAVAILABLE: {item.unavailable_reason}]"
            out(f"  [{idx:02d}] {item.title} ({format_duration(item.duration_seconds)}){status}")
        if len(probe.items) > 25:
            out(f"  ... and {len(probe.items) - 25} more items")

    if probe.estimated_total_bytes is not None:
        out(
            f"Estimated size: {format_bytes(probe.estimated_total_bytes, probe.is_approximate_size)}"
        )
    for warning in probe.warnings:
        out(f"Warning: {warning}")


def prompt_video_or_playlist(ask: InputFn = input, out: OutputFn = print) -> bool:
    out("This link contains one item inside a playlist.")
    out("[1] Download only this item")
    out("[2] Download the playlist")
    choice = ask("Select [1/2] (default 1): ").strip()
    return choice == "2"


def prompt_capability_gap(
    missing: list[Capability],
    ask: InputFn = input,
    out: OutputFn = print,
) -> str:
    caps = ", ".join(str(c) for c in missing)
    out(f"Selected preset requires capabilities not supported by this source: {caps}")
    out("[1] Proceed without unsupported options")
    out("[2] Edit configuration manually")
    out("[3] Cancel")
    choice = ask("Select [1/2/3] (default 1): ").strip()
    if choice == "2":
        return "edit"
    if choice == "3":
        return "cancel"
    return "strip"


def prompt_selection_config(
    probe: ProbeResult,
    default_config: SelectionConfig,
    ask: InputFn = input,
    out: OutputFn = print,
) -> SelectionConfig:
    if probe.content_kind == ContentKind.DIRECT_FILE:
        out("Direct file options: [1] Download original file, [2] Download and convert (media only)")
        choice = ask("Select [1/2] (default 1): ").strip()
        if choice == "2":
            fmt = ask("Target media format [mp3/mp4] (default mp4): ").strip().lower() or "mp4"
            kind = OutputKind.AUDIO if fmt in {"mp3", "m4a", "opus", "flac", "wav"} else OutputKind.VIDEO
            return SelectionConfig(
                output_kind=kind,
                format_name=fmt,
                destination_dir=default_config.destination_dir,
            )
        return SelectionConfig(
            output_kind=OutputKind.ORIGINAL_FILE,
            format_name="original",
            destination_dir=default_config.destination_dir,
        )

    out("Download as:")
    out("[1] Audio only")
    out("[2] Video")
    out("[3] Audio and video")
    out("[4] Thumbnail only")
    default_idx = "1" if default_config.output_kind == OutputKind.AUDIO else "2"
    mode_choice = ask(f"Select [1-4] (default {default_idx}): ").strip() or default_idx

    if mode_choice == "4":
        fmt = ask("Thumbnail format [original/jpg/png/webp] (default original): ").strip().lower() or "original"
        crop = ask("Crop square? [y/N]: ").strip().lower() == "y"
        return SelectionConfig(
            output_kind=OutputKind.THUMBNAIL_ONLY,
            format_name=fmt,
            crop_square_thumbnail=crop,
            thumbnail_mode=ThumbnailMode.SEPARATE,
            destination_dir=default_config.destination_dir,
        )

    if mode_choice == "1":
        fmt = (
            ask(f"Audio format [mp3/m4a/opus/flac/wav/original] (default {default_config.format_name}): ")
            .strip()
            .lower()
            or default_config.format_name
        )
        qual = (
            ask(f"Audio quality [best/320k/256k/192k/128k] (default {default_config.quality}): ")
            .strip()
            .lower()
            or default_config.quality
        )
        thumb = (
            ask(f"Thumbnail [embed/separate/both/none] (default {default_config.thumbnail_mode.value}): ")
            .strip()
            .lower()
            or default_config.thumbnail_mode.value
        )
        dest = (
            ask(f"Destination folder (default {default_config.destination_dir}): ").strip()
            or default_config.destination_dir
        )
        return SelectionConfig(
            output_kind=OutputKind.AUDIO,
            format_name=fmt,
            quality=qual,
            thumbnail_mode=ThumbnailMode(thumb),
            write_metadata=True,
            collision_policy=CollisionPolicy.RENAME,
            destination_dir=dest,
        )

    kind = OutputKind.AUDIO_AND_VIDEO if mode_choice == "3" else OutputKind.VIDEO
    fmt = ask("Video container [mp4/mkv/webm/original] (default mp4): ").strip().lower() or "mp4"
    res = ask("Resolution [best/2160p/1440p/1080p/720p/480p/360p] (default 1080p): ").strip().lower() or "1080p"
    sub = ask("Subtitles [none/manual/automatic/both] (default none): ").strip().lower() or "none"
    dest = (
        ask(f"Destination folder (default {default_config.destination_dir}): ").strip()
        or default_config.destination_dir
    )
    return SelectionConfig(
        output_kind=kind,
        format_name=fmt,
        quality=res,
        subtitle_mode=SubtitleMode(sub),
        subtitle_format=SubtitleFormat.SRT,
        thumbnail_mode=ThumbnailMode.NONE,
        destination_dir=dest,
    )


def prompt_duplicate_decisions(
    duplicates: list[DuplicateMatch],
    ask: InputFn = input,
    out: OutputFn = print,
) -> dict[str, DuplicateAction]:
    decisions: dict[str, DuplicateAction] = {}
    if not duplicates:
        return decisions
    out(f"Detected {len(duplicates)} duplicate item(s):")
    for d in duplicates:
        out(f"  - {d.title} ({d.target_path})")
    choice = ask("Action for duplicates [skip/redownload/overwrite] (default skip): ").strip().lower()
    action = DuplicateAction(choice) if choice in {"skip", "redownload", "overwrite"} else DuplicateAction.SKIP
    for d in duplicates:
        decisions[d.item_id] = action
    return decisions


def print_confirmation_summary(plan: DownloadPlan, out: OutputFn = print) -> None:
    out("--- Confirmation Summary ---")
    out(f"Items: {len(plan.selected_items)}")
    out(f"Mode: {plan.config.output_kind.value} ({plan.config.format_name}, {plan.config.quality})")
    out(f"Thumbnail: {plan.config.thumbnail_mode.value} | Metadata: {plan.config.write_metadata}")
    out(f"Destination: {plan.destination_dir}")
    out(
        f"Estimated size: {format_bytes(plan.estimated_total_bytes, plan.is_approximate_size)}"
    )
    for warning in plan.warnings:
        out(f"Warning: {warning}")

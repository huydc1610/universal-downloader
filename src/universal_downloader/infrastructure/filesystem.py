import os
import re
import shutil
from pathlib import Path, PurePosixPath

from universal_downloader.core.errors import DiskSpaceError, PermissionDeniedError
from universal_downloader.core.models.common import (
    CollisionPolicy,
    ContentKind,
    OutputKind,
)
from universal_downloader.core.models.download import SelectionConfig
from universal_downloader.core.models.probe import DownloadableItem

INVALID_WINDOWS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WHITESPACE_RE = re.compile(r"\s+")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def sanitize_filename_segment(raw_name: str | None, fallback: str = "item") -> str:
    if not raw_name:
        return fallback
    cleaned = raw_name.replace("\\", "/")
    cleaned = PurePosixPath(cleaned).name
    cleaned = re.sub(r"^[A-Za-z]:", "", cleaned)
    cleaned = INVALID_WINDOWS_CHARS_RE.sub("_", cleaned)
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = fallback
    stem, dot, ext = cleaned.partition(".")
    if stem.upper() in WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"
        cleaned = f"{stem}{dot}{ext}" if dot else stem
    if len(cleaned) > 180:
        if dot and len(ext) <= 16:
            cleaned = f"{stem[: 180 - len(ext) - 1].rstrip(' .')}.{ext}"
        else:
            cleaned = cleaned[:180].rstrip(" .")
    return cleaned or fallback


def sanitize_relative_path(raw_path: str, fallback: str = "item") -> Path:
    parts: list[str] = []
    normalized = raw_path.replace("\\", "/")
    for segment in normalized.split("/"):
        seg = segment.strip()
        if not seg or seg in {".", ".."}:
            continue
        if re.fullmatch(r"[A-Za-z]:", seg):
            continue
        parts.append(sanitize_filename_segment(seg, fallback=fallback))
    if not parts:
        return Path(fallback)
    return Path(*parts)


def default_template_for(item: DownloadableItem, config: SelectionConfig) -> str:
    if config.filename_template:
        return config.filename_template
    if config.output_kind == OutputKind.THUMBNAIL_ONLY:
        return "{title} - thumbnail.{ext}"
    if item.extensions.get("author_handle") and item.extensions.get("source_post_id"):
        return "{author_handle}-{post_id}-{index:02d}.{ext}"
    if item.content_kind == ContentKind.DIRECT_FILE or config.output_kind == OutputKind.ORIGINAL_FILE:
        return "{title}.{ext}"
    if item.content_kind == ContentKind.ALBUM:
        album_dir = "{album}" if item.album else "{playlist_title}"
        return f"{album_dir}/{{track_number:02d}} - {{title}}.{{ext}}"
    if item.content_kind == ContentKind.PLAYLIST or item.playlist_title:
        return "{playlist_title}/{index:02d} - {title}.{ext}"
    if item.content_kind == ContentKind.SINGLE_SONG:
        if item.artist_or_uploader:
            return "{artist} - {title}.{ext}"
        return "{title}.{ext}"
    if item.content_kind == ContentKind.SINGLE_VIDEO:
        return "{title} [{resolution}].{ext}"
    return "{title}.{ext}"


def _resolved_extension(item: DownloadableItem, config: SelectionConfig) -> str:
    if config.output_kind == OutputKind.THUMBNAIL_ONLY:
        ext = config.format_name.lower().lstrip(".")
        return "jpg" if ext in {"", "best", "original"} else ext
    if config.output_kind == OutputKind.GIF:
        return "gif"
    if config.output_kind == OutputKind.PHOTO:
        ext = config.format_name.lower().lstrip(".")
        if ext in {"", "best", "original"}:
            orig = str(item.extensions.get("original_ext", "")).lower().lstrip(".")
            return orig or "jpg"
        return ext
    if config.output_kind == OutputKind.ORIGINAL_FILE:
        orig = str(item.extensions.get("original_ext", "")).lower().lstrip(".")
        return orig or "bin"
    ext = config.format_name.lower().lstrip(".")
    if ext in {"", "best", "original"}:
        return "m4a" if config.output_kind == OutputKind.AUDIO else "mp4"
    return ext


def render_output_path(item: DownloadableItem, config: SelectionConfig) -> Path:
    dest_root = Path(config.destination_dir).expanduser().resolve()
    template = default_template_for(item, config)
    ext = _resolved_extension(item, config)
    artist = sanitize_filename_segment(item.artist_or_uploader, fallback="Unknown Artist")
    raw_handle = str(item.extensions.get("author_handle") or "").lstrip("@")
    author_handle = sanitize_filename_segment(raw_handle, fallback="author")
    post_id = sanitize_filename_segment(
        str(item.extensions.get("source_post_id") or item.item_id), fallback="post"
    )
    title = sanitize_filename_segment(item.title, fallback="Untitled")
    album = sanitize_filename_segment(item.album or item.playlist_title, fallback="Album")
    playlist_title = sanitize_filename_segment(
        item.playlist_title or item.album, fallback="Playlist"
    )
    resolution = sanitize_filename_segment(config.quality, fallback="best")
    track_number = item.track_number or item.playlist_index or 1
    index = item.playlist_index or item.track_number or 1

    replacements = {
        "artist": artist,
        "author_handle": author_handle,
        "post_id": post_id,
        "title": title,
        "album": album,
        "playlist_title": playlist_title,
        "resolution": resolution,
        "ext": sanitize_filename_segment(ext, fallback="bin"),
        "track_number": track_number,
        "index": index,
    }
    try:
        rendered = template.format(**replacements)
    except (KeyError, ValueError):
        rendered = f"{title}.{replacements['ext']}"

    rel_path = sanitize_relative_path(rendered, fallback=f"{title}.{replacements['ext']}")
    candidate = (dest_root / rel_path).resolve()
    try:
        candidate.relative_to(dest_root)
    except ValueError:
        candidate = dest_root / sanitize_filename_segment(rel_path.name)
    return candidate


def resolve_collision_path(
    target_path: Path, policy: CollisionPolicy
) -> tuple[Path, bool]:
    if not target_path.exists():
        return target_path, False
    if policy == CollisionPolicy.SKIP:
        return target_path, True
    if policy == CollisionPolicy.OVERWRITE:
        return target_path, False
    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate, False
        counter += 1


def temp_part_path(final_path: Path) -> Path:
    return final_path.with_name(f"{final_path.name}.part")


def finalize_temp_file(part_path: Path, final_path: Path) -> Path:
    final_path.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part_path, final_path)
    return final_path


def ensure_writable_and_space(directory: Path, required_bytes: int | None = None) -> None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PermissionDeniedError(str(directory)) from exc

    probe_file = directory / ".udl_write_check.tmp"
    try:
        probe_file.write_bytes(b"")
        probe_file.unlink(missing_ok=True)
    except OSError as exc:
        raise PermissionDeniedError(str(directory)) from exc

    if required_bytes is not None and required_bytes > 0:
        usage = shutil.disk_usage(directory)
        if usage.free < required_bytes:
            raise DiskSpaceError(
                f"Insufficient disk space in {directory}: need {required_bytes} bytes, have {usage.free} bytes."
            )

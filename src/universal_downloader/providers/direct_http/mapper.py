import mimetypes
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import ContentKind, OutputKind
from universal_downloader.core.models.options import FormatOption, OptionDefinition
from universal_downloader.core.models.probe import DownloadableItem, ProbeResult
from universal_downloader.infrastructure.filesystem import sanitize_filename_segment

CONTENT_DISPOSITION_FILENAME_RE = re.compile(
    r"""filename\*=(?:UTF-8''|utf-8'')([^;\r\n]+)|filename="?([^";\r\n]+)"?"""
)

DIRECT_FILE_OPTIONS: tuple[OptionDefinition, ...] = (
    OptionDefinition(
        key="output_kind",
        label="Action",
        value_type="enum",
        choices=("original_file", "audio", "video"),
        default_value="original_file",
    ),
    OptionDefinition(
        key="convert_format",
        label="Target Media Format",
        value_type="enum",
        choices=("mp3", "m4a", "mp4", "mkv"),
        default_value="mp4",
        visibility_rule={"output_kind": "video"},
        advanced=True,
    ),
)

CONVERTIBLE_MIME_PREFIXES = ("audio/", "video/")


def parse_content_disposition_filename(header_value: str | None) -> str | None:
    if not header_value:
        return None
    match = CONTENT_DISPOSITION_FILENAME_RE.search(header_value)
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    if not raw:
        return None
    decoded = unquote(raw.strip().strip('"'))
    return sanitize_filename_segment(decoded, fallback="download.bin")


def infer_filename_from_url(url: str) -> str:
    path = urlparse(url).path
    name = PurePosixPath(unquote(path)).name
    if not name:
        return "download.bin"
    return sanitize_filename_segment(name, fallback="download.bin")


def map_direct_http_probe(
    provider_id: str,
    source_url: str,
    final_url: str,
    status_code: int,
    headers: dict[str, str],
) -> ProbeResult:
    norm_headers = {k.lower(): v for k, v in headers.items()}
    content_type = norm_headers.get("content-type", "application/octet-stream").split(";")[0].strip().lower()
    disp_name = parse_content_disposition_filename(norm_headers.get("content-disposition"))
    url_name = infer_filename_from_url(final_url)
    filename = disp_name or url_name

    content_len_raw = norm_headers.get("content-length")
    size_bytes = int(content_len_raw) if content_len_raw and content_len_raw.isdigit() else None
    accept_ranges = norm_headers.get("accept-ranges", "").lower() == "bytes"

    warnings: list[str] = []
    url_ext = Path(url_name).suffix.lower()
    guessed_ext = mimetypes.guess_extension(content_type) or ""
    if content_type == "text/html" and not disp_name and not url_ext:
        return ProbeResult(
            provider_id=provider_id,
            source_url=source_url,
            normalized_url=final_url,
            platform="direct_http",
            content_kind=ContentKind.UNKNOWN,
            title=filename,
            items=(),
            capabilities=frozenset(),
            warnings=("URL returned an HTML page without downloadable direct media.",),
            uncertain=True,
        )

    if (
        url_ext
        and guessed_ext
        and url_ext != guessed_ext
        and content_type != "application/octet-stream"
        and not ({url_ext, guessed_ext} <= {".jpg", ".jpeg"})
    ):
        warnings.append(
            f"Server reported content type '{content_type}' which differs from URL extension '{url_ext}'."
        )

    ext = Path(filename).suffix.lstrip(".").lower() or guessed_ext.lstrip(".") or "bin"
    stem = Path(filename).stem or "download"
    is_gif = content_type == "image/gif" or ext == "gif"
    is_photo = content_type.startswith("image/") and not is_gif
    convertible = content_type.startswith(CONVERTIBLE_MIME_PREFIXES)

    fmt_option = FormatOption(
        format_id="original",
        output_kind=OutputKind.ORIGINAL_FILE,
        container=ext,
        estimated_size_bytes=size_bytes,
        is_approximate_size=False,
        is_lossy_source=False,
    )
    caps = {Capability.DIRECT_FILE, Capability.SINGLE_ITEM}
    if accept_ranges:
        caps.add(Capability.RESUME)
    if convertible and content_type.startswith("audio/"):
        caps.add(Capability.AUDIO)
    if convertible and content_type.startswith("video/"):
        caps.add(Capability.VIDEO)
        caps.add(Capability.ANIMATED_GIF)
    if is_gif:
        caps.add(Capability.ANIMATED_GIF)
    if is_photo:
        caps.add(Capability.PHOTO)

    item_kind = (
        ContentKind.ANIMATED_GIF
        if is_gif
        else (ContentKind.PHOTO if is_photo else ContentKind.DIRECT_FILE)
    )
    media_type = "animated_gif" if is_gif else ("photo" if is_photo else None)
    preview_url = final_url if (is_gif or is_photo) else None

    item = DownloadableItem(
        item_id=filename,
        source_url=final_url,
        normalized_source_id=f"direct_http:{final_url}",
        content_kind=item_kind,
        title=stem,
        thumbnail_url=preview_url,
        preview_thumbnail_url=preview_url,
        formats=(fmt_option,),
        extensions={
            "original_filename": filename,
            "original_ext": "gif" if is_gif else ext,
            "content_type": content_type,
            "mime_type": content_type,
            "media_type": media_type,
            "preview_media_url": preview_url if is_gif else None,
            "accept_ranges": accept_ranges,
            "convertible_media": convertible,
            "status_code": status_code,
        },
    )

    options = tuple(
        opt
        for opt in DIRECT_FILE_OPTIONS
        if opt.key == "output_kind" or convertible
    )

    return ProbeResult(
        provider_id=provider_id,
        source_url=source_url,
        normalized_url=final_url,
        platform="direct_http",
        content_kind=item_kind,
        title=filename,
        items=(item,),
        capabilities=frozenset(caps),
        option_definitions=options,
        warnings=tuple(warnings),
        estimated_total_bytes=size_bytes,
        is_approximate_size=False,
    )

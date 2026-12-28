import base64
import shutil
import subprocess
from pathlib import Path

from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


def _detect_mime(image_bytes: bytes) -> str | None:
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def _normalize_artwork_bytes(
    thumb_path: Path, crop_square: bool
) -> tuple[bytes, str] | None:
    raw = thumb_path.read_bytes()
    detected = _detect_mime(raw)
    if detected is not None and not crop_square:
        return raw, detected

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return (raw, detected) if detected is not None else None

    tmp_jpg = thumb_path.with_name(f"{thumb_path.name}.art.part.jpg")
    cmd = [ffmpeg_bin, "-y", "-nostdin", "-loglevel", "error", "-i", str(thumb_path)]
    if crop_square:
        cmd.extend(["-vf", "crop='min(iw,ih)':'min(iw,ih)'"])
    cmd.extend(["-frames:v", "1", "-q:v", "2", str(tmp_jpg)])
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        if completed.returncode == 0 and tmp_jpg.exists():
            converted = tmp_jpg.read_bytes()
            if _detect_mime(converted) == "image/jpeg":
                return converted, "image/jpeg"
    finally:
        tmp_jpg.unlink(missing_ok=True)
    return (raw, detected) if detected is not None else None


class EmbedArtworkProcessor:
    manifest = ProcessorManifest(
        processor_id="embed_artwork",
        display_name="Artwork Embedder",
        version="1.0.0",
        capabilities=frozenset({Capability.THUMBNAIL, Capability.METADATA}),
    )

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool:
        return step.processor_id == self.manifest.processor_id

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        primary = next((f for f in files if f.resource_role == "primary"), None)
        thumb = next((f for f in files if f.resource_role == "thumbnail"), None)
        if primary is None or thumb is None or not thumb.path.exists():
            return files

        crop_square = bool(step.params.get("crop_square", False))
        normalized = _normalize_artwork_bytes(thumb.path, crop_square)
        if normalized is None:
            context.warnings.append(
                "Thumbnail image format could not be converted for embedding."
            )
            return files

        image_bytes, mime = normalized
        ext = context.final_output_path.suffix.lower() or primary.path.suffix.lower()

        if ext == ".mp3":
            try:
                id3 = ID3(str(primary.path))
            except ID3NoHeaderError:
                id3 = ID3()
            id3.delall("APIC")
            id3.add(
                APIC(
                    encoding=3,
                    mime=mime,
                    type=3,
                    desc="Cover",
                    data=image_bytes,
                )
            )
            id3.save(str(primary.path), v2_version=3)
        elif ext in {".m4a", ".mp4"}:
            mp4 = MP4(str(primary.path))
            cover_fmt = (
                MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
            )
            mp4["covr"] = [MP4Cover(image_bytes, imageformat=cover_fmt)]
            mp4.save()
        elif ext == ".flac":
            flac = FLAC(str(primary.path))
            pic = Picture()
            pic.type = 3
            pic.mime = mime
            pic.data = image_bytes
            flac.clear_pictures()
            flac.add_picture(pic)
            flac.save()
        elif ext == ".opus":
            opus = OggOpus(str(primary.path))
            pic = Picture()
            pic.type = 3
            pic.mime = mime
            pic.data = image_bytes
            encoded = base64.b64encode(pic.write()).decode("ascii")
            opus["metadata_block_picture"] = [encoded]
            opus.save()
        else:
            context.warnings.append(
                f"Embedded artwork is not supported for '{ext}' container."
            )
        return files

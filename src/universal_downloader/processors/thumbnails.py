import shutil
import subprocess
from pathlib import Path

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import OutputKind
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile
from universal_downloader.infrastructure.filesystem import sanitize_filename_segment


class ThumbnailsProcessor:
    manifest = ProcessorManifest(
        processor_id="thumbnails",
        display_name="Thumbnail Saver",
        version="1.0.0",
        capabilities=frozenset({Capability.THUMBNAIL}),
    )

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool:
        return step.processor_id == self.manifest.processor_id

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        thumb = next((f for f in files if f.resource_role == "thumbnail"), None)
        if thumb is None or not thumb.path.exists():
            if step.required:
                raise RuntimeError("Thumbnail file could not be downloaded.")
            return files

        target_fmt = str(step.params.get("format") or "original").lower()
        crop_square = bool(step.params.get("crop_square", False))

        if context.selection.output_kind == OutputKind.THUMBNAIL_ONLY:
            out_path = context.final_output_path
        else:
            stem = sanitize_filename_segment(context.item.title, fallback="thumbnail")
            ext = thumb.path.suffix.lstrip(".") or "jpg"
            if target_fmt not in {"original", "best"}:
                ext = target_fmt
            out_path = context.final_output_path.parent / f"{stem} - thumbnail.{ext}"

        out_path.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_bin = shutil.which("ffmpeg")
        needs_ffmpeg = crop_square or (
            target_fmt not in {"original", "best"}
            and thumb.path.suffix.lower().lstrip(".") != target_fmt
        )
        if needs_ffmpeg and ffmpeg_bin:
            tmp_out = Path(f"{out_path}.thumb.part{out_path.suffix}")
            cmd = [ffmpeg_bin, "-y", "-nostdin", "-loglevel", "error", "-i", str(thumb.path)]
            if crop_square:
                cmd.extend(["-vf", "crop='min(iw,ih)':'min(iw,ih)'"])
            cmd.append(str(tmp_out))
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if completed.returncode == 0 and tmp_out.exists():
                if context.selection.output_kind == OutputKind.THUMBNAIL_ONLY:
                    return [
                        DownloadedFile(
                            path=tmp_out,
                            resource_role="primary",
                            size_bytes=tmp_out.stat().st_size,
                        )
                    ]
                shutil.move(str(tmp_out), str(out_path))
                return files

        if context.selection.output_kind == OutputKind.THUMBNAIL_ONLY:
            return [
                DownloadedFile(
                    path=thumb.path,
                    resource_role="primary",
                    size_bytes=thumb.path.stat().st_size,
                )
            ]
        shutil.copy2(thumb.path, out_path)
        return files

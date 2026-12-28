import shutil
import subprocess

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import MissingToolError
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


class FfmpegMergeProcessor:
    manifest = ProcessorManifest(
        processor_id="ffmpeg_merge",
        display_name="FFmpeg Stream Merger",
        version="1.0.0",
        capabilities=frozenset({Capability.VIDEO, Capability.AUDIO}),
        required_tools=("ffmpeg",),
    )

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool:
        return step.processor_id == self.manifest.processor_id

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        video_files = [f for f in files if f.resource_role in {"primary", "video"}]
        audio_files = [f for f in files if f.resource_role == "audio"]
        if len(video_files) == 1 and not audio_files:
            return files

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise MissingToolError("ffmpeg")

        primary_in = video_files[0].path
        secondary_in = audio_files[0].path if audio_files else video_files[1].path
        container = str(step.params.get("container") or context.selection.format_name or "mp4").lower()
        if container in {"best", "original"}:
            container = "mp4"
        merged_tmp = context.final_output_path.with_name(
            f"{context.final_output_path.stem}.merged.part.{container}"
        )
        merged_tmp.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(primary_in),
            "-i",
            str(secondary_in),
            "-c",
            "copy",
            str(merged_tmp),
        ]
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or "FFmpeg stream merge failed.")

        merged = DownloadedFile(
            path=merged_tmp,
            resource_role="primary",
            size_bytes=merged_tmp.stat().st_size,
        )
        preserved = [f for f in files if f.resource_role not in {"primary", "video", "audio"}]
        return [merged, *preserved]

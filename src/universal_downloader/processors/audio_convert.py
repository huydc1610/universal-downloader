import shutil
import subprocess
from pathlib import Path

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import MissingToolError
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


class AudioConvertProcessor:
    manifest = ProcessorManifest(
        processor_id="audio_convert",
        display_name="FFmpeg Audio Converter",
        version="1.0.0",
        capabilities=frozenset({Capability.AUDIO}),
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
        primary = next((f for f in files if f.resource_role == "primary"), None)
        if primary is None:
            return files
        target_format = str(step.params.get("target_format") or "mp3").lower()
        quality = str(step.params.get("quality") or "320k").lower()
        if primary.path.suffix.lower().lstrip(".") == target_format:
            return files

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise MissingToolError("ffmpeg")

        converted_tmp = Path(f"{context.final_output_path}.conv.{target_format}.part")
        converted_tmp.parent.mkdir(parents=True, exist_ok=True)
        cmd = [ffmpeg_bin, "-y", "-i", str(primary.path), "-vn"]
        if target_format in {"mp3", "m4a", "opus"} and quality.endswith("k") and quality[:-1].isdigit():
            cmd.extend(["-b:a", quality])
        cmd.append(str(converted_tmp))
        completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or "FFmpeg audio conversion failed.")

        primary.path.unlink(missing_ok=True)
        converted = DownloadedFile(
            path=converted_tmp,
            resource_role="primary",
            size_bytes=converted_tmp.stat().st_size,
        )
        others = [f for f in files if f is not primary]
        return [converted, *others]

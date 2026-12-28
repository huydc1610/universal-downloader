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
from universal_downloader.shared.gif import estimate_gif_warning

GIF_QUALITY_PRESETS: dict[str, tuple[int, str, str]] = {
    "compact": (128, "diff", "bayer:bayer_scale=3"),
    "balanced": (256, "diff", "bayer:bayer_scale=5"),
    "high": (256, "full", "floyd_steinberg"),
}


def build_video_to_gif_command(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    fps: int = 30,
    max_width: int = 720,
    loop: int = 0,
    quality_preset: str = "balanced",
    preserve_transparency: bool = True,
) -> list[str]:
    clamped_fps = max(1, min(int(fps), 30))
    clamped_width = max(64, int(max_width)) if max_width > 0 else 720
    colors, stats_mode, dither = GIF_QUALITY_PRESETS.get(
        quality_preset.lower(), GIF_QUALITY_PRESETS["balanced"]
    )
    reserve = "1" if preserve_transparency else "0"
    filter_complex = (
        f"fps={clamped_fps},"
        f"scale='min({clamped_width},iw)':-1:flags=lanczos,"
        f"split[s0][s1];"
        f"[s0]palettegen=max_colors={colors}:stats_mode={stats_mode}:reserve_transparent={reserve}[p];"
        f"[s1][p]paletteuse=dither={dither}"
    )
    return [
        ffmpeg_bin,
        "-y",
        "-nostdin",
        "-loglevel",
        "error",
        "-threads",
        "0",
        "-i",
        str(input_path),
        "-filter_complex",
        filter_complex,
        "-loop",
        str(max(0, int(loop))),
        str(output_path),
    ]


class VideoToGifProcessor:
    manifest = ProcessorManifest(
        processor_id="video_to_gif",
        display_name="FFmpeg Video to GIF Converter",
        version="1.0.0",
        capabilities=frozenset({Capability.ANIMATED_GIF, Capability.VIDEO}),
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
        if primary is None or not primary.path.exists():
            return files

        if primary.path.suffix.lower() == ".gif":
            return files

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise MissingToolError("ffmpeg")

        raw_fps = step.params.get("fps", 30)
        fps = int(raw_fps) if str(raw_fps).isdigit() else 30
        raw_width = step.params.get("max_width", 720)
        max_width = int(raw_width) if str(raw_width).isdigit() else 720
        raw_loop = step.params.get("loop", 0)
        loop = int(raw_loop) if str(raw_loop).isdigit() else 0
        quality_preset = str(step.params.get("quality_preset") or "balanced").lower()
        preserve_transparency = bool(step.params.get("preserve_transparency", True))

        gif_warning = estimate_gif_warning(
            context.item.duration_seconds,
            width=context.item.extensions.get("width")
            if isinstance(context.item.extensions.get("width"), int)
            else None,
            height=context.item.extensions.get("height")
            if isinstance(context.item.extensions.get("height"), int)
            else None,
            fps=fps,
            max_width=max_width,
        )
        if gif_warning and gif_warning not in context.warnings:
            context.warnings.append(gif_warning)

        gif_tmp = context.final_output_path.with_name(
            f"{context.final_output_path.stem}.gif.part.gif"
        )
        gif_tmp.parent.mkdir(parents=True, exist_ok=True)
        cmd = build_video_to_gif_command(
            ffmpeg_bin=ffmpeg_bin,
            input_path=primary.path,
            output_path=gif_tmp,
            fps=fps,
            max_width=max_width,
            loop=loop,
            quality_preset=quality_preset,
            preserve_transparency=preserve_transparency,
        )
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0:
            gif_tmp.unlink(missing_ok=True)
            raise RuntimeError(completed.stderr.strip() or "FFmpeg video-to-GIF conversion failed.")

        primary.path.unlink(missing_ok=True)
        converted = DownloadedFile(
            path=gif_tmp,
            resource_role="primary",
            mime_type="image/gif",
            size_bytes=gif_tmp.stat().st_size if gif_tmp.exists() else None,
            metadata=primary.metadata,
        )
        others = [f for f in files if f is not primary]
        return [converted, *others]

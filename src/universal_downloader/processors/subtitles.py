import shutil
from pathlib import Path

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


class SubtitlesProcessor:
    manifest = ProcessorManifest(
        processor_id="subtitles",
        display_name="Subtitles Handler",
        version="1.0.0",
        capabilities=frozenset({Capability.SUBTITLES}),
    )

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool:
        return step.processor_id == self.manifest.processor_id

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        sub_files = [f for f in files if f.resource_role == "subtitle"]
        if not sub_files:
            if context.item.subtitles:
                context.warnings.append("Requested subtitles were unavailable at download time.")
            return files
        ext = str(step.params.get("format") or "srt").lower()
        if ext == "embedded":
            ext = "srt"
        for idx, sub in enumerate(sub_files):
            lang = str(sub.metadata.get("language") or f"sub{idx + 1}")
            target = Path(f"{context.final_output_path.with_suffix('')}.{lang}.{ext}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sub.path, target)
        return files

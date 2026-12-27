from pathlib import Path

from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import Processor, ProcessorContext
from universal_downloader.core.ports.transport import DownloadedFile
from universal_downloader.infrastructure.filesystem import finalize_temp_file


class ProcessorPipeline:
    def __init__(self, processors: dict[str, Processor]) -> None:
        self._processors = processors

    def run(
        self,
        initial_files: list[DownloadedFile],
        steps: tuple[ProcessorStep, ...],
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        current_files = list(initial_files)
        for step in steps:
            processor = self._processors.get(step.processor_id)
            if processor is None:
                msg = f"Processor '{step.processor_id}' is not registered."
                if step.required:
                    raise RuntimeError(msg)
                context.warnings.append(msg)
                continue
            if not processor.supports(step, context):
                continue
            if context.activity_callback is not None:
                context.activity_callback(step.activity_label)
            try:
                current_files = processor.process(current_files, step, context)
            except Exception as exc:
                if step.required:
                    raise
                context.warnings.append(f"{step.activity_label} skipped: {exc}")

        if current_files:
            primary = next(
                (f for f in current_files if f.resource_role == "primary"),
                current_files[0],
            )
            if primary.path != context.final_output_path:
                finalized = finalize_temp_file(primary.path, context.final_output_path)
                updated: list[DownloadedFile] = []
                for file in current_files:
                    if file is primary:
                        updated.append(
                            DownloadedFile(
                                path=finalized,
                                resource_role=file.resource_role,
                                mime_type=file.mime_type,
                                size_bytes=finalized.stat().st_size
                                if finalized.exists()
                                else file.size_bytes,
                                metadata=file.metadata,
                            )
                        )
                    else:
                        updated.append(file)
                current_files = updated
        return current_files


def ensure_part_cleanup(part_path: Path) -> None:
    if part_path.exists():
        part_path.unlink(missing_ok=True)

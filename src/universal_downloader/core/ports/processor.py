from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep, SelectionConfig
from universal_downloader.core.models.probe import DownloadableItem
from universal_downloader.core.ports.transport import DownloadedFile


@dataclass(frozen=True)
class ProcessorManifest:
    processor_id: str
    display_name: str
    version: str
    capabilities: frozenset[Capability]
    required_tools: tuple[str, ...] = ()
    plugin_api_version: str = "1.0"


@dataclass
class ProcessorContext:
    item: DownloadableItem
    selection: SelectionConfig
    final_output_path: Path
    warnings: list[str] = field(default_factory=list)
    activity_callback: Callable[[str], None] | None = None


class Processor(Protocol):
    manifest: ProcessorManifest

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool: ...

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]: ...

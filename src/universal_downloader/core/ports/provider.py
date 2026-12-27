from pathlib import Path
from typing import Protocol

from universal_downloader.core.models.download import (
    DownloadableItem,
    ResolvedDownload,
    SelectionConfig,
)
from universal_downloader.core.models.probe import (
    InputRef,
    MatchResult,
    ProbeRequest,
    ProbeResult,
    ProviderContext,
    ProviderManifest,
)


class SourceProvider(Protocol):
    manifest: ProviderManifest

    def match(self, input_ref: InputRef) -> MatchResult: ...

    def probe(self, request: ProbeRequest, context: ProviderContext) -> ProbeResult: ...

    def resolve(
        self,
        item: DownloadableItem,
        selection: SelectionConfig,
        context: ProviderContext,
        destination_path: Path | None = None,
    ) -> ResolvedDownload: ...

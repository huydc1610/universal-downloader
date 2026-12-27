from universal_downloader.core.ports.environment import (
    CredentialPort,
    EnvironmentPort,
    FilesystemPort,
)
from universal_downloader.core.ports.persistence import (
    HistoryRepository,
    JobRepository,
    PresetRepository,
    SettingsRepository,
)
from universal_downloader.core.ports.processor import (
    Processor,
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.provider import SourceProvider
from universal_downloader.core.ports.transport import (
    CancelToken,
    DownloadedFile,
    ProgressReporter,
    Transport,
    TransportManifest,
)

__all__ = [
    "CancelToken",
    "CredentialPort",
    "DownloadedFile",
    "EnvironmentPort",
    "FilesystemPort",
    "HistoryRepository",
    "JobRepository",
    "PresetRepository",
    "Processor",
    "ProcessorContext",
    "ProcessorManifest",
    "ProgressReporter",
    "SettingsRepository",
    "SourceProvider",
    "Transport",
    "TransportManifest",
]

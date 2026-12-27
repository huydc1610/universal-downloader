from pathlib import Path
from typing import Protocol

from universal_downloader.core.models.common import CollisionPolicy
from universal_downloader.core.models.download import SelectionConfig
from universal_downloader.core.models.probe import DownloadableItem


class FilesystemPort(Protocol):
    def render_output_path(
        self, item: DownloadableItem, config: SelectionConfig
    ) -> Path: ...

    def resolve_collision_path(
        self, target_path: Path, policy: CollisionPolicy
    ) -> tuple[Path, bool]: ...

    def temp_part_path(self, final_path: Path) -> Path: ...

    def ensure_writable_and_space(
        self, directory: Path, required_bytes: int | None = None
    ) -> None: ...


class CredentialPort(Protocol):
    def resolve(
        self,
        credential_profile_id: str | None,
        cookie_file_path: str | None,
        active_browser_profile: str | None,
    ) -> tuple[str | None, str | None, str | None]: ...

    def redact_secrets(self, text: str) -> str: ...

    def redact_mapping(self, data: dict[str, object]) -> dict[str, object]: ...


class EnvironmentPort(Protocol):
    def status_summary(self) -> dict[str, object]: ...

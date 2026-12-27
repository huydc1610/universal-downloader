import hashlib

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


class ChecksumProcessor:
    manifest = ProcessorManifest(
        processor_id="checksum",
        display_name="File Verification",
        version="1.0.0",
        capabilities=frozenset({Capability.DIRECT_FILE}),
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
            raise RuntimeError("Downloaded file is missing for verification.")

        expected_size = step.params.get("expected_size_bytes")
        actual_size = primary.path.stat().st_size
        if isinstance(expected_size, int) and expected_size > 0 and actual_size != expected_size:
            raise RuntimeError(
                f"Downloaded size {actual_size} does not match expected {expected_size} bytes."
            )

        expected_sha256 = step.params.get("expected_sha256")
        if isinstance(expected_sha256, str) and expected_sha256:
            digest = hashlib.sha256(primary.path.read_bytes()).hexdigest()
            if digest.lower() != expected_sha256.lower():
                raise RuntimeError("Downloaded file checksum mismatch.")
        return files

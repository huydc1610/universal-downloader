import json

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile
from universal_downloader.infrastructure.cookies import redact_mapping, redact_secrets


class MetadataSidecarProcessor:
    manifest = ProcessorManifest(
        processor_id="metadata_sidecar",
        display_name="Metadata Sidecar Writer",
        version="1.0.0",
        capabilities=frozenset({Capability.METADATA}),
    )

    def supports(self, step: ProcessorStep, context: ProcessorContext) -> bool:
        return step.processor_id == self.manifest.processor_id

    def process(
        self,
        files: list[DownloadedFile],
        step: ProcessorStep,
        context: ProcessorContext,
    ) -> list[DownloadedFile]:
        item = context.item
        ext = item.extensions
        payload: dict[str, object] = {
            "source_url": redact_secrets(item.source_url),
            "source_post_id": ext.get("source_post_id"),
            "item_id": item.item_id,
            "media_type": ext.get("media_type"),
            "author": item.artist_or_uploader,
            "author_handle": ext.get("author_handle"),
            "post_date": ext.get("post_date"),
            "post_text": redact_secrets(str(ext.get("post_text") or item.title)),
            "alt_text": redact_secrets(str(ext["alt_text"])) if ext.get("alt_text") else None,
            "width": ext.get("width"),
            "height": ext.get("height"),
        }
        sanitized = redact_mapping(payload)
        sidecar_path = context.final_output_path.with_suffix(".metadata.json")
        sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        sidecar_path.write_text(json.dumps(sanitized, indent=2, ensure_ascii=False), encoding="utf-8")
        return files

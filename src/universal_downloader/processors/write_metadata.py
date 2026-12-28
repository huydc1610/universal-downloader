from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC
from mutagen.id3 import ID3NoHeaderError
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.download import ProcessorStep
from universal_downloader.core.ports.processor import (
    ProcessorContext,
    ProcessorManifest,
)
from universal_downloader.core.ports.transport import DownloadedFile


class WriteMetadataProcessor:
    manifest = ProcessorManifest(
        processor_id="write_metadata",
        display_name="Audio Metadata Writer",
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
        primary = next((f for f in files if f.resource_role == "primary"), None)
        if primary is None or not primary.path.exists():
            return files

        ext = context.final_output_path.suffix.lower() or primary.path.suffix.lower()
        item = context.item
        if ext == ".mp3":
            try:
                tags = EasyID3(str(primary.path))
            except ID3NoHeaderError:
                tags = EasyID3()
            tags["title"] = item.title
            if item.artist_or_uploader:
                tags["artist"] = item.artist_or_uploader
            if item.album:
                tags["album"] = item.album
            if item.release_year:
                tags["date"] = str(item.release_year)
            if item.track_number:
                tags["tracknumber"] = str(item.track_number)
            tags.save(str(primary.path), v2_version=3)
        elif ext in {".m4a", ".mp4"}:
            mp4 = MP4(str(primary.path))
            mp4["\xa9nam"] = [item.title]
            if item.artist_or_uploader:
                mp4["\xa9ART"] = [item.artist_or_uploader]
            if item.album:
                mp4["\xa9alb"] = [item.album]
            if item.release_year:
                mp4["\xa9day"] = [str(item.release_year)]
            if item.track_number:
                mp4["trkn"] = [(item.track_number, 0)]
            mp4.save()
        elif ext == ".flac":
            flac = FLAC(str(primary.path))
            flac["title"] = item.title
            if item.artist_or_uploader:
                flac["artist"] = item.artist_or_uploader
            if item.album:
                flac["album"] = item.album
            if item.release_year:
                flac["date"] = str(item.release_year)
            if item.track_number:
                flac["tracknumber"] = str(item.track_number)
            flac.save()
        elif ext == ".opus":
            opus = OggOpus(str(primary.path))
            opus["title"] = item.title
            if item.artist_or_uploader:
                opus["artist"] = item.artist_or_uploader
            if item.album:
                opus["album"] = item.album
            if item.release_year:
                opus["date"] = str(item.release_year)
            if item.track_number:
                opus["tracknumber"] = str(item.track_number)
            opus.save()
        return files

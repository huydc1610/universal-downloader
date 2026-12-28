from universal_downloader.core.registry import ComponentRegistry
from universal_downloader.processors.audio_convert import AudioConvertProcessor
from universal_downloader.processors.checksum import ChecksumProcessor
from universal_downloader.processors.embed_artwork import EmbedArtworkProcessor
from universal_downloader.processors.ffmpeg_merge import FfmpegMergeProcessor
from universal_downloader.processors.metadata_sidecar import MetadataSidecarProcessor
from universal_downloader.processors.subtitles import SubtitlesProcessor
from universal_downloader.processors.thumbnails import ThumbnailsProcessor
from universal_downloader.processors.video_to_gif import VideoToGifProcessor
from universal_downloader.processors.write_metadata import WriteMetadataProcessor
from universal_downloader.providers.direct_http.provider import DirectHttpSourceProvider
from universal_downloader.providers.x_media.provider import XMediaSourceProvider
from universal_downloader.providers.ytdlp.profiles.generic import (
    GENERIC_YTDLP_MANIFEST,
    match_generic_ytdlp,
)
from universal_downloader.providers.ytdlp.profiles.youtube import (
    YOUTUBE_MANIFEST,
    match_youtube,
)
from universal_downloader.providers.ytdlp.profiles.youtube_music import (
    YOUTUBE_MUSIC_MANIFEST,
    match_youtube_music,
)
from universal_downloader.providers.ytdlp.provider import YtDlpSourceProvider
from universal_downloader.transports.http import HttpTransport
from universal_downloader.transports.ytdlp import YtDlpTransport


def register_builtin_components(registry: ComponentRegistry) -> None:
    registry.register_provider(XMediaSourceProvider())
    registry.register_provider(
        YtDlpSourceProvider(YOUTUBE_MUSIC_MANIFEST, match_youtube_music)
    )
    registry.register_provider(YtDlpSourceProvider(YOUTUBE_MANIFEST, match_youtube))
    registry.register_provider(
        YtDlpSourceProvider(GENERIC_YTDLP_MANIFEST, match_generic_ytdlp)
    )
    registry.register_provider(DirectHttpSourceProvider())

    registry.register_transport(HttpTransport())
    registry.register_transport(YtDlpTransport())

    registry.register_processor(FfmpegMergeProcessor())
    registry.register_processor(AudioConvertProcessor())
    registry.register_processor(VideoToGifProcessor())
    registry.register_processor(WriteMetadataProcessor())
    registry.register_processor(MetadataSidecarProcessor())
    registry.register_processor(EmbedArtworkProcessor())
    registry.register_processor(SubtitlesProcessor())
    registry.register_processor(ThumbnailsProcessor())
    registry.register_processor(ChecksumProcessor())

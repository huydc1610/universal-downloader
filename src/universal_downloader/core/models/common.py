from enum import StrEnum


class ContentKind(StrEnum):
    SINGLE_SONG = "single_song"
    SINGLE_VIDEO = "single_video"
    PHOTO = "photo"
    ANIMATED_GIF = "animated_gif"
    MEDIA_COLLECTION = "media_collection"
    PLAYLIST = "playlist"
    ALBUM = "album"
    CHANNEL_OR_ARTIST_PAGE = "channel_or_artist_page"
    LIVESTREAM = "livestream"
    DIRECT_FILE = "direct_file"
    WEB_PAGE_WITH_MEDIA = "web_page_with_media"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


class LivestreamStatus(StrEnum):
    NOT_LIVE = "not_live"
    LIVE_ACTIVE = "live_active"
    SCHEDULED = "scheduled"
    FINISHED_REPLAY = "finished_replay"


class OutputKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"
    AUDIO_AND_VIDEO = "audio_and_video"
    THUMBNAIL_ONLY = "thumbnail_only"
    ORIGINAL_FILE = "original_file"
    PHOTO = "photo"
    GIF = "gif"


class ThumbnailMode(StrEnum):
    EMBED = "embed"
    SEPARATE = "separate"
    BOTH = "both"
    NONE = "none"


class SubtitleMode(StrEnum):
    NONE = "none"
    MANUAL = "manual"
    AUTOMATIC = "automatic"
    BOTH = "both"


class SubtitleFormat(StrEnum):
    SRT = "srt"
    VTT = "vtt"
    EMBEDDED = "embedded"


class CollisionPolicy(StrEnum):
    SKIP = "skip"
    OVERWRITE = "overwrite"
    RENAME = "rename"


class DuplicateAction(StrEnum):
    SKIP = "skip"
    REDOWNLOAD = "redownload"
    OVERWRITE = "overwrite"


class JobState(StrEnum):
    QUEUED = "queued"
    PROBING = "probing"
    AWAITING_SELECTION = "awaiting_selection"
    DOWNLOADING = "downloading"
    POSTPROCESSING = "postprocessing"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"

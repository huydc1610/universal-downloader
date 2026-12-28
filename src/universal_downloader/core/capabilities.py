from enum import StrEnum


class Capability(StrEnum):
    SINGLE_ITEM = "single_item"
    COLLECTION = "collection"
    AUDIO = "audio"
    VIDEO = "video"
    PHOTO = "photo"
    ANIMATED_GIF = "animated_gif"
    THUMBNAIL = "thumbnail"
    SUBTITLES = "subtitles"
    METADATA = "metadata"
    CHAPTERS = "chapters"
    LIVESTREAM = "livestream"
    DIRECT_FILE = "direct_file"
    RESUME = "resume"
    LOGIN_REQUIRED = "login_required"

import contextlib
import io
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlparse

import yt_dlp
import yt_dlp.cookies

from universal_downloader.core.errors import (
    AppError,
    DeletedOrUnavailableError,
    ExtractorOutdatedError,
    LoginRequiredError,
    MissingToolError,
    NetworkError,
    NoMediaInPostError,
    ProtectedOrPrivateError,
    RateLimitedError,
    SensitiveMediaRestrictedError,
    UnsupportedSourceError,
)


@dataclass(frozen=True)
class XRawMediaItem:
    media_id: str
    media_type: str
    media_url: str
    preview_url: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    original_ext: str = "jpg"
    mime_type: str = "image/jpeg"
    alt_text: str | None = None
    formats: tuple[dict[str, object], ...] = ()
    requires_ytdlp_transport: bool = False


@dataclass(frozen=True)
class XRawExtraction:
    post_id: str
    canonical_url: str
    author_name: str | None = None
    author_handle: str | None = None
    post_text: str = ""
    post_date: str | None = None
    media_items: tuple[XRawMediaItem, ...] = ()
    warnings: tuple[str, ...] = ()
    extensions: dict[str, object] = field(default_factory=dict)


class XExtractionClient(Protocol):
    def extract_post(
        self,
        canonical_url: str,
        post_id: str,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> XRawExtraction: ...


_MEDIA_ID_RE = re.compile(r"/media/([A-Za-z0-9_-]+)|/(?:ext_tw_video|amplify_video|tweet_video)/(\d+)/")


def extract_stable_media_id(url: str, fallback_id: str) -> str:
    match = _MEDIA_ID_RE.search(url)
    if match:
        return match.group(1) or match.group(2) or fallback_id
    parsed = urlparse(url)
    path_key = parsed.path.strip("/")
    return path_key or fallback_id


def canonical_media_dedupe_key(url: str, media_id: str | None = None) -> str:
    if media_id and not media_id.startswith("item_"):
        extracted = extract_stable_media_id(url, media_id)
        if extracted:
            return extracted
    parsed = urlparse(url)
    return f"{parsed.netloc.lower()}{parsed.path}"


def classify_x_error(message: str) -> Exception:
    cleaned = re.sub(r"\x1b\[[0-9;]*m", "", message).strip()
    lower = cleaned.lower()
    if "429" in lower or "rate limit" in lower or "too many requests" in lower:
        return RateLimitedError("X rate limit reached. Wait a moment before retrying.")
    if any(tok in lower for tok in ("nsfw", "sensitive", "age-restricted", "age_restricted", "adult")):
        return SensitiveMediaRestrictedError()
    if any(tok in lower for tok in ("protected", "private", "you are not allowed", "not authorized", "follow")):
        return ProtectedOrPrivateError()
    if any(tok in lower for tok in ("login", "sign in", "authenticate", "cookies", "401", "guest token")):
        return LoginRequiredError("This X post requires signed-in cookies. Configure your browser profile or cookies.txt in Settings.")
    if any(tok in lower for tok in ("deleted", "unavailable", "not found", "404", "410", "no status found", "suspended", "does not exist")):
        return DeletedOrUnavailableError()
    if any(tok in lower for tok in ("timed out", "timeout", "dns", "connection", "network", "temporary failure", "ssl")):
        return NetworkError(cleaned)
    if any(tok in lower for tok in ("no video could be found", "no media")):
        return NoMediaInPostError()
    if any(tok in lower for tok in ("parse", "extractor", "graphql", "keyerror", "attributeerror")):
        return ExtractorOutdatedError(cleaned)
    if "unsupported url" in lower:
        return UnsupportedSourceError(cleaned)
    return UnsupportedSourceError(cleaned)


def _guess_mime(media_type: str, ext: str) -> str:
    ext_l = ext.lower().lstrip(".")
    if media_type == "photo":
        if ext_l in {"jpg", "jpeg"}:
            return "image/jpeg"
        if ext_l == "png":
            return "image/png"
        if ext_l == "webp":
            return "image/webp"
        return "image/jpeg"
    if media_type == "animated_gif":
        return "video/mp4" if ext_l == "mp4" else "image/gif"
    return "video/mp4"


def _ensure_orig_photo_url(url: str) -> str:
    if "pbs.twimg.com/media/" in url and "name=" in url:
        return re.sub(r"name=[A-Za-z0-9_]+", "name=orig", url)
    if "pbs.twimg.com/media/" in url and "?" in url and "name=" not in url:
        return f"{url}&name=orig"
    if "pbs.twimg.com/media/" in url and "?" not in url:
        return f"{url}?name=orig"
    return url


def _map_gallery_dl_entries(
    entries: list[object],
    post_id: str,
    canonical_url: str,
) -> XRawExtraction:
    post_meta: dict[str, object] = {}
    media_items: list[XRawMediaItem] = []
    errors: list[str] = []

    for row in entries:
        if not isinstance(row, list) or len(row) < 2:
            continue
        tag = row[0]
        if tag == -1 and isinstance(row[1], dict):
            err_msg = str(row[1].get("message") or row[1].get("error") or "")
            if err_msg:
                errors.append(err_msg)
        elif tag == 2 and isinstance(row[1], dict):
            if str(row[1].get("tweet_id") or "") == post_id or not post_meta:
                post_meta = row[1]
        elif tag == 3 and len(row) >= 3:
            media_url = str(row[1] or "").strip()
            meta = row[2] if isinstance(row[2], dict) else {}
            tweet_id = str(meta.get("tweet_id") or post_id)
            if tweet_id != post_id:
                continue
            if not post_meta:
                post_meta = meta
            raw_type = str(meta.get("type") or "").lower()
            ext = str(meta.get("extension") or "").lower().lstrip(".")
            if raw_type == "animated_gif":
                media_type = "animated_gif"
                ext = ext or "mp4"
            elif raw_type == "video":
                media_type = "video"
                ext = ext or "mp4"
            else:
                media_type = "photo"
                ext = ext or "jpg"
                media_url = _ensure_orig_photo_url(media_url)

            width = meta.get("width")
            height = meta.get("height")
            duration = meta.get("duration")
            dur_val = float(duration) if isinstance(duration, (int, float)) and duration >= 0 else None
            if media_type == "animated_gif" and dur_val is None:
                dur_val = None
            media_id = extract_stable_media_id(media_url, f"{post_id}_{len(media_items) + 1}")
            alt_text = str(meta.get("description") or "").strip() or None
            preview_url = media_url
            if media_type == "video":
                preview_url = str(meta.get("thumbnail") or "") or None
            media_items.append(
                XRawMediaItem(
                    media_id=media_id,
                    media_type=media_type,
                    media_url=media_url,
                    preview_url=preview_url,
                    width=int(width) if isinstance(width, int) and width > 0 else None,
                    height=int(height) if isinstance(height, int) and height > 0 else None,
                    duration_seconds=dur_val,
                    original_ext=ext,
                    mime_type=_guess_mime(media_type, ext),
                    alt_text=alt_text,
                    formats=(
                        (
                            {
                                "format_id": "orig",
                                "ext": ext,
                                "vcodec": "h264",
                                "acodec": "none" if media_type == "animated_gif" else "aac",
                                "height": int(height) if isinstance(height, int) and height > 0 else None,
                                "url": media_url,
                            },
                        )
                        if media_type in {"video", "animated_gif"}
                        else ()
                    ),
                )
            )

    if not post_meta and not media_items and errors:
        raise classify_x_error(errors[0])

    if not post_meta and not media_items:
        raise DeletedOrUnavailableError()

    author = post_meta.get("author") if isinstance(post_meta.get("author"), dict) else {}
    author_handle = str(author.get("name") or "").strip() or None
    author_name = str(author.get("nick") or author_handle or "").strip() or None
    post_text = str(post_meta.get("content") or "").strip()
    post_date = str(post_meta.get("date") or "").strip() or None

    return XRawExtraction(
        post_id=post_id,
        canonical_url=canonical_url,
        author_name=author_name,
        author_handle=author_handle,
        post_text=post_text,
        post_date=post_date,
        media_items=tuple(media_items),
        extensions={"has_card": bool(post_meta.get("card"))},
    )


class GalleryDlXClient:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    def extract_post(
        self,
        canonical_url: str,
        post_id: str,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> XRawExtraction:
        try:
            import gallery_dl.config as gcfg
            import gallery_dl.job as gjob
        except ImportError as exc:
            raise MissingToolError("gallery-dl") from exc
        buf = io.StringIO()
        with self._lock:
            gcfg.clear()
            gcfg.set(("extractor", "twitter"), "text-tweets", True)
            gcfg.set(("extractor", "twitter"), "quoted", False)
            gcfg.set(("extractor", "twitter"), "replies", False)
            gcfg.set(("extractor", "twitter"), "retweets", False)
            gcfg.set(("extractor", "twitter"), "videos", True)
            gcfg.set(("extractor", "twitter"), "cards", True)
            gcfg.set(("extractor",), "retries", 2)
            gcfg.set(("extractor",), "timeout", 15.0)
            if cookie_file_path:
                gcfg.set(("extractor", "twitter"), "cookies", cookie_file_path)
            elif browser_profile:
                gcfg.set(("extractor", "twitter"), "cookies-from-browser", [browser_profile])
            try:
                with contextlib.redirect_stdout(buf):
                    job = gjob.DataJob(canonical_url, file=buf)
                    job.run()
            except Exception as exc:
                raise classify_x_error(str(exc)) from exc

        raw_text = buf.getvalue().strip()
        if not raw_text:
            raise DeletedOrUnavailableError()
        try:
            entries = json.loads(raw_text)
        except ValueError as exc:
            raise ExtractorOutdatedError(f"Failed to parse X metadata output: {exc}") from exc
        if not isinstance(entries, list):
            raise ExtractorOutdatedError("Unexpected metadata structure from X extractor.")
        return _map_gallery_dl_entries(entries, post_id=post_id, canonical_url=canonical_url)


class YtDlpXFallbackClient:
    def __init__(self) -> None:
        self._cookie_lock = threading.Lock()
        self._cookie_jars: dict[
            tuple[str | None, str | None], yt_dlp.cookies.YoutubeDLCookieJar
        ] = {}
        self.cookie_load_count = 0

    def _get_session_cookiejar(
        self,
        cookie_file_path: str | None,
        browser_profile: str | None,
    ) -> tuple[yt_dlp.cookies.YoutubeDLCookieJar | None, float]:
        if not cookie_file_path and not browser_profile:
            return None, 0.0
        t0 = time.perf_counter()
        key = (cookie_file_path, browser_profile)
        with self._cookie_lock:
            cached = self._cookie_jars.get(key)
            if cached is not None:
                return cached, round((time.perf_counter() - t0) * 1000, 2)
            self.cookie_load_count += 1
            if cookie_file_path:
                jar = yt_dlp.cookies.YoutubeDLCookieJar(cookie_file_path)
                jar.load()
            else:
                assert browser_profile is not None
                jar = yt_dlp.cookies.extract_cookies_from_browser(browser_profile)
            self._cookie_jars[key] = jar
            return jar, round((time.perf_counter() - t0) * 1000, 2)

    def extract_post(
        self,
        canonical_url: str,
        post_id: str,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> XRawExtraction:
        opts: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "skip_download": True,
            "noplaylist": False,
            "socket_timeout": 15,
            "retries": 2,
            "extractor_retries": 1,
        }
        session_jar, cookie_ms = self._get_session_cookiejar(cookie_file_path, browser_profile)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                if session_jar is not None:
                    for cookie in session_jar:
                        ydl.cookiejar.set_cookie(cookie)
                info = ydl.extract_info(canonical_url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise classify_x_error(str(exc)) from exc
        if not isinstance(info, dict):
            raise DeletedOrUnavailableError()

        raw_entries = info.get("entries") if info.get("_type") in {"playlist", "multi_video"} else [info]
        entries = [e for e in (raw_entries or []) if isinstance(e, dict)]
        media_items: list[XRawMediaItem] = []
        for idx, entry in enumerate(entries, start=1):
            fmts = [f for f in (entry.get("formats") or []) if isinstance(f, dict)]
            best_url = ""
            if fmts:
                best_url = str(fmts[-1].get("url") or "")
            if not best_url:
                best_url = str(entry.get("url") or canonical_url)
            media_id = extract_stable_media_id(best_url, str(entry.get("id") or f"{post_id}_{idx}"))
            dur = entry.get("duration")
            width = entry.get("width")
            height = entry.get("height")
            thumb = str(entry.get("thumbnail") or "") or None
            media_type = "video"
            media_items.append(
                XRawMediaItem(
                    media_id=media_id,
                    media_type=media_type,
                    media_url=best_url,
                    preview_url=thumb,
                    width=int(width) if isinstance(width, int) and width > 0 else None,
                    height=int(height) if isinstance(height, int) and height > 0 else None,
                    duration_seconds=float(dur) if isinstance(dur, (int, float)) and dur >= 0 else None,
                    original_ext=str(entry.get("ext") or "mp4").lower(),
                    mime_type="video/mp4",
                    formats=tuple(fmts),
                    requires_ytdlp_transport=True,
                )
            )

        return XRawExtraction(
            post_id=post_id,
            canonical_url=canonical_url,
            author_name=str(info.get("uploader") or "").strip() or None,
            author_handle=str(info.get("uploader_id") or "").strip() or None,
            post_text=str(info.get("description") or info.get("title") or "").strip(),
            post_date=str(info.get("upload_date") or "").strip() or None,
            media_items=tuple(media_items),
            extensions={"cookie_loading_ms": cookie_ms},
        )


def merge_and_dedupe_extractions(
    primary: XRawExtraction,
    secondary: XRawExtraction | None,
) -> XRawExtraction:
    if secondary is None or not secondary.media_items:
        return primary
    merged: list[XRawMediaItem] = list(primary.media_items)
    by_key: dict[str, int] = {
        canonical_media_dedupe_key(item.media_url, item.media_id): idx
        for idx, item in enumerate(merged)
    }
    for sec in secondary.media_items:
        key = canonical_media_dedupe_key(sec.media_url, sec.media_id)
        if key in by_key:
            existing_idx = by_key[key]
            existing = merged[existing_idx]
            if sec.formats and len(sec.formats) > len(existing.formats):
                merged[existing_idx] = XRawMediaItem(
                    media_id=existing.media_id,
                    media_type=existing.media_type,
                    media_url=existing.media_url,
                    preview_url=existing.preview_url or sec.preview_url,
                    width=existing.width or sec.width,
                    height=existing.height or sec.height,
                    duration_seconds=existing.duration_seconds if existing.duration_seconds is not None else sec.duration_seconds,
                    original_ext=existing.original_ext,
                    mime_type=existing.mime_type,
                    alt_text=existing.alt_text or sec.alt_text,
                    formats=sec.formats,
                    requires_ytdlp_transport=existing.requires_ytdlp_transport,
                )
        else:
            by_key[key] = len(merged)
            merged.append(sec)

    return XRawExtraction(
        post_id=primary.post_id,
        canonical_url=primary.canonical_url,
        author_name=primary.author_name or secondary.author_name,
        author_handle=primary.author_handle or secondary.author_handle,
        post_text=primary.post_text or secondary.post_text,
        post_date=primary.post_date or secondary.post_date,
        media_items=tuple(merged),
        warnings=primary.warnings,
        extensions=primary.extensions,
    )


def _with_probe_metadata(
    extraction: XRawExtraction,
    is_partial_preview: bool,
    stage_timings: dict[str, object],
) -> XRawExtraction:
    ext = dict(extraction.extensions)
    ext["is_partial_preview"] = is_partial_preview
    ext["stage_timings"] = stage_timings
    return XRawExtraction(
        post_id=extraction.post_id,
        canonical_url=extraction.canonical_url,
        author_name=extraction.author_name,
        author_handle=extraction.author_handle,
        post_text=extraction.post_text,
        post_date=extraction.post_date,
        media_items=extraction.media_items,
        warnings=extraction.warnings,
        extensions=ext,
    )


class HybridXClient:
    def __init__(
        self,
        primary: XExtractionClient | None = None,
        secondary: XExtractionClient | None = None,
        primary_cache_ttl_seconds: float = 120.0,
    ) -> None:
        self._primary = primary or GalleryDlXClient()
        self._secondary = secondary or YtDlpXFallbackClient()
        self._primary_cache_ttl = primary_cache_ttl_seconds
        self._primary_cache_lock = threading.Lock()
        self._primary_cache: dict[
            tuple[str, str | None, str | None], tuple[float, XRawExtraction]
        ] = {}

    def _get_cached_primary(
        self,
        post_id: str,
        cookie_file_path: str | None,
        browser_profile: str | None,
    ) -> XRawExtraction | None:
        key = (post_id, cookie_file_path, browser_profile)
        now = time.monotonic()
        with self._primary_cache_lock:
            hit = self._primary_cache.get(key)
            if hit and (now - hit[0]) <= self._primary_cache_ttl:
                return hit[1]
        return None

    def _set_cached_primary(
        self,
        post_id: str,
        cookie_file_path: str | None,
        browser_profile: str | None,
        extraction: XRawExtraction,
    ) -> None:
        key = (post_id, cookie_file_path, browser_profile)
        with self._primary_cache_lock:
            self._primary_cache[key] = (time.monotonic(), extraction)

    def extract_post(
        self,
        canonical_url: str,
        post_id: str,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
        fast_preview: bool = False,
    ) -> XRawExtraction:
        primary_err: Exception | None = None
        primary_res: XRawExtraction | None = None
        gallery_dl_ms = 0.0
        yt_dlp_ms = 0.0
        merge_dedupe_ms = 0.0
        cookie_loading_ms = 0.0
        primary_cache_hit = False

        if not fast_preview:
            cached = self._get_cached_primary(post_id, cookie_file_path, browser_profile)
            if cached is not None:
                primary_res = cached
                primary_cache_hit = True

        if primary_res is None:
            t_gdl = time.perf_counter()
            try:
                primary_res = self._primary.extract_post(
                    canonical_url,
                    post_id,
                    cookie_file_path=cookie_file_path,
                    browser_profile=browser_profile,
                )
            except (LoginRequiredError, ProtectedOrPrivateError, SensitiveMediaRestrictedError, RateLimitedError):
                raise
            except (AppError, OSError, RuntimeError, ValueError) as exc:
                primary_err = exc
            finally:
                gallery_dl_ms = round((time.perf_counter() - t_gdl) * 1000, 2)

        if primary_res is not None:
            has_video = any(m.media_type == "video" for m in primary_res.media_items)
            has_card = bool(primary_res.extensions.get("has_card"))
            if primary_res.media_items and not has_video:
                return _with_probe_metadata(
                    primary_res,
                    is_partial_preview=False,
                    stage_timings={
                        "gallery_dl_ms": gallery_dl_ms,
                        "yt_dlp_ms": 0.0,
                        "merge_dedupe_ms": 0.0,
                        "cookie_loading_ms": 0.0,
                        "primary_cache_hit": primary_cache_hit,
                    },
                )
            if not primary_res.media_items and not has_card:
                return _with_probe_metadata(
                    primary_res,
                    is_partial_preview=False,
                    stage_timings={
                        "gallery_dl_ms": gallery_dl_ms,
                        "yt_dlp_ms": 0.0,
                        "merge_dedupe_ms": 0.0,
                        "cookie_loading_ms": 0.0,
                        "primary_cache_hit": primary_cache_hit,
                    },
                )
            if fast_preview and primary_res.media_items and has_video:
                self._set_cached_primary(post_id, cookie_file_path, browser_profile, primary_res)
                return _with_probe_metadata(
                    primary_res,
                    is_partial_preview=True,
                    stage_timings={
                        "gallery_dl_ms": gallery_dl_ms,
                        "yt_dlp_ms": 0.0,
                        "merge_dedupe_ms": 0.0,
                        "cookie_loading_ms": 0.0,
                        "primary_cache_hit": primary_cache_hit,
                    },
                )
            t_ydl = time.perf_counter()
            try:
                sec_res = self._secondary.extract_post(
                    canonical_url,
                    post_id,
                    cookie_file_path=cookie_file_path,
                    browser_profile=browser_profile,
                )
                yt_dlp_ms = round((time.perf_counter() - t_ydl) * 1000, 2)
                cookie_loading_ms = float(sec_res.extensions.get("cookie_loading_ms") or 0.0)
                t_merge = time.perf_counter()
                merged = merge_and_dedupe_extractions(primary_res, sec_res)
                merge_dedupe_ms = round((time.perf_counter() - t_merge) * 1000, 2)
                return _with_probe_metadata(
                    merged,
                    is_partial_preview=False,
                    stage_timings={
                        "gallery_dl_ms": gallery_dl_ms,
                        "yt_dlp_ms": yt_dlp_ms,
                        "merge_dedupe_ms": merge_dedupe_ms,
                        "cookie_loading_ms": cookie_loading_ms,
                        "primary_cache_hit": primary_cache_hit,
                    },
                )
            except (AppError, OSError, RuntimeError, ValueError):
                yt_dlp_ms = round((time.perf_counter() - t_ydl) * 1000, 2)
                return _with_probe_metadata(
                    primary_res,
                    is_partial_preview=False,
                    stage_timings={
                        "gallery_dl_ms": gallery_dl_ms,
                        "yt_dlp_ms": yt_dlp_ms,
                        "merge_dedupe_ms": 0.0,
                        "cookie_loading_ms": cookie_loading_ms,
                        "primary_cache_hit": primary_cache_hit,
                    },
                )

        t_ydl = time.perf_counter()
        try:
            sec_res = self._secondary.extract_post(
                canonical_url,
                post_id,
                cookie_file_path=cookie_file_path,
                browser_profile=browser_profile,
            )
            yt_dlp_ms = round((time.perf_counter() - t_ydl) * 1000, 2)
            cookie_loading_ms = float(sec_res.extensions.get("cookie_loading_ms") or 0.0)
            return _with_probe_metadata(
                sec_res,
                is_partial_preview=False,
                stage_timings={
                    "gallery_dl_ms": gallery_dl_ms,
                    "yt_dlp_ms": yt_dlp_ms,
                    "merge_dedupe_ms": 0.0,
                    "cookie_loading_ms": cookie_loading_ms,
                    "primary_cache_hit": primary_cache_hit,
                },
            )
        except (AppError, OSError, RuntimeError, ValueError):
            if primary_err is not None and not isinstance(primary_err, DeletedOrUnavailableError):
                raise primary_err from None
            raise

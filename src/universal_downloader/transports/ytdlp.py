import re
import threading
from pathlib import Path

import yt_dlp
import yt_dlp.cookies

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import (
    AccessDeniedError,
    JobCancelledError,
    JobPausedError,
    LoginRequiredError,
    NetworkError,
    NotFoundError,
    RateLimitedError,
)
from universal_downloader.core.models.download import ResolvedResource
from universal_downloader.core.ports.transport import (
    CancelToken,
    DownloadedFile,
    ProgressReporter,
    TransportManifest,
)

YTDLP_TRANSPORT_MANIFEST = TransportManifest(
    transport_id="ytdlp",
    display_name="Media Stream Transport",
    version="1.0.0",
    capabilities=frozenset({Capability.AUDIO, Capability.VIDEO, Capability.LOGIN_REQUIRED}),
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean_error_message(message: str) -> str:
    return _ANSI_RE.sub("", message).strip()


def _is_youtube_url(url: str) -> bool:
    lower = url.lower()
    return "youtube.com" in lower or "youtu.be" in lower


def _fallback_format_spec(format_id: str | None) -> str | None:
    if not format_id:
        return None
    if "+" in format_id:
        return f"{format_id}/bestvideo+bestaudio/best"
    return f"{format_id}/best"


def _classify_download_error(message: str) -> Exception:
    lower = message.lower()
    if "429" in lower:
        return RateLimitedError(message)
    if any(tok in lower for tok in ("login", "sign in", "cookies")):
        return LoginRequiredError(message)
    if any(tok in lower for tok in ("401", "403", "blocked", "age", "forbidden")):
        return AccessDeniedError(message)
    if any(tok in lower for tok in ("404", "410", "unavailable")):
        return NotFoundError(message)
    return NetworkError(message)


class YtDlpTransport:
    manifest = YTDLP_TRANSPORT_MANIFEST

    def __init__(self) -> None:
        self._cookie_lock = threading.Lock()
        self._cookie_jars: dict[
            tuple[str | None, str | None], yt_dlp.cookies.YoutubeDLCookieJar
        ] = {}

    def _get_session_cookiejar(
        self,
        cookie_file_path: str | None,
        browser_profile: str | None,
    ) -> yt_dlp.cookies.YoutubeDLCookieJar | None:
        if not cookie_file_path and not browser_profile:
            return None
        key = (cookie_file_path, browser_profile)
        with self._cookie_lock:
            cached = self._cookie_jars.get(key)
            if cached is not None:
                return cached
            if cookie_file_path:
                jar = yt_dlp.cookies.YoutubeDLCookieJar(cookie_file_path)
                jar.load()
            else:
                assert browser_profile is not None
                jar = yt_dlp.cookies.extract_cookies_from_browser(browser_profile)
            self._cookie_jars[key] = jar
            return jar

    def supports(self, resource: ResolvedResource) -> bool:
        return resource.transport_id == "ytdlp"

    def download(
        self,
        resource: ResolvedResource,
        destination: Path,
        progress: ProgressReporter,
        cancel_token: CancelToken,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> DownloadedFile:
        destination.parent.mkdir(parents=True, exist_ok=True)
        escaped_dest = str(destination).replace("%", "%%")
        outtmpl = f"{escaped_dest}.%(ext)s"
        downloaded_paths: list[Path] = []

        def hook(data: dict[str, object]) -> None:
            if cancel_token.is_cancelled:
                raise JobCancelledError(str(destination))
            if cancel_token.is_paused:
                raise JobPausedError(str(destination))
            filename = data.get("filename")
            if isinstance(filename, str) and filename:
                downloaded_paths.append(Path(filename))
            downloaded = int(data.get("downloaded_bytes") or 0)
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            total_int = int(total) if isinstance(total, (int, float)) else None
            speed = data.get("speed")
            eta = data.get("eta")
            progress.update(
                bytes_downloaded=downloaded,
                total_bytes=total_int,
                speed_bytes_per_sec=float(speed) if isinstance(speed, (int, float)) else None,
                eta_seconds=float(eta) if isinstance(eta, (int, float)) else None,
            )

        opts: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "noprogress": True,
            "noplaylist": True,
            "outtmpl": outtmpl,
            "nopart": True,
            "overwrites": True,
            "concurrent_fragment_downloads": 8,
            "socket_timeout": 15,
            "retries": 3,
            "fragment_retries": 3,
            "writesubtitles": False,
            "writeautomaticsub": False,
            "getcomments": False,
            "progress_hooks": [hook],
        }
        if resource.format_id:
            opts["format"] = resource.format_id

        if cancel_token.is_cancelled:
            raise JobCancelledError(str(destination))
        if cancel_token.is_paused:
            raise JobPausedError(str(destination))

        session_jar = self._get_session_cookiejar(cookie_file_path, browser_profile)

        def _run_download(run_opts: dict[str, object]) -> object:
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                if session_jar is not None:
                    for cookie in session_jar:
                        ydl.cookiejar.set_cookie(cookie)
                return ydl.extract_info(resource.url, download=True)

        try:
            info = _run_download(opts)
        except (JobCancelledError, JobPausedError):
            raise
        except yt_dlp.utils.DownloadError as exc:
            if cancel_token.is_cancelled:
                raise JobCancelledError(str(destination)) from exc
            if cancel_token.is_paused:
                raise JobPausedError(str(destination)) from exc
            clean_msg = _clean_error_message(str(exc))
            lower = clean_msg.lower()
            if _is_youtube_url(resource.url) and ("403" in lower or "forbidden" in lower):
                fallback_opts: dict[str, object] = dict(opts)
                fallback_opts["extractor_args"] = {
                    "youtube": {"player_client": ["android_vr", "tv", "web_safari"]}
                }
                fallback_fmt = _fallback_format_spec(resource.format_id)
                if fallback_fmt is not None:
                    fallback_opts["format"] = fallback_fmt
                try:
                    info = _run_download(fallback_opts)
                except (JobCancelledError, JobPausedError):
                    raise
                except yt_dlp.utils.DownloadError as retry_exc:
                    if cancel_token.is_cancelled:
                        raise JobCancelledError(str(destination)) from retry_exc
                    if cancel_token.is_paused:
                        raise JobPausedError(str(destination)) from retry_exc
                    raise _classify_download_error(
                        _clean_error_message(str(retry_exc))
                    ) from retry_exc
            else:
                raise _classify_download_error(clean_msg) from exc

        if cancel_token.is_cancelled:
            raise JobCancelledError(str(destination))
        if cancel_token.is_paused:
            raise JobPausedError(str(destination))

        actual_path = self._resolve_downloaded_path(info, downloaded_paths, destination)
        if actual_path is None:
            raise NetworkError(
                f"Media stream did not produce an output file at '{destination}'."
            )

        return DownloadedFile(
            path=actual_path,
            resource_role=resource.resource_role,
            size_bytes=actual_path.stat().st_size,
        )

    def _resolve_downloaded_path(
        self,
        info: object,
        downloaded_paths: list[Path],
        destination: Path,
    ) -> Path | None:
        if isinstance(info, dict):
            req_dls = info.get("requested_downloads")
            if isinstance(req_dls, list):
                for entry in req_dls:
                    if isinstance(entry, dict):
                        fp = entry.get("filepath")
                        if isinstance(fp, str) and fp and Path(fp).exists():
                            return Path(fp)
            top_fp = info.get("_filename")
            if isinstance(top_fp, str) and top_fp and Path(top_fp).exists():
                return Path(top_fp)

        for candidate in reversed(downloaded_paths):
            if candidate.exists():
                return candidate

        if destination.exists():
            return destination

        for candidate in sorted(destination.parent.glob(f"{destination.name}.*")):
            if candidate.is_file():
                return candidate
        return None

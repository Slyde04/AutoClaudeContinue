"""Automatic update checks against the official GitHub releases.

The desktop app only reads release metadata automatically.  Downloading and
installing an update requires a click on the in-app update button.  Downloads
are restricted to the official repository, checked against the release asset's
size and SHA-256 digest, and stored under the app data folder.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from . import __version__
from .config import default_data_dir

log = logging.getLogger(__name__)

REPOSITORY = "Slyde04/AutoClaudeContinue"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASE_URL_PREFIX = f"https://github.com/{REPOSITORY}/releases/tag/"
DOWNLOAD_PATH_PREFIX = f"/{REPOSITORY}/releases/download/"
ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
MAX_RELEASE_BYTES = 512 * 1024
MAX_INSTALLER_BYTES = 150 * 1024 * 1024
CHECK_TIMEOUT_SECONDS = 6.0
DOWNLOAD_TIMEOUT_SECONDS = 20.0
UPDATE_INITIAL_DELAY_SECONDS = 2.0
UPDATE_INTERVAL_SECONDS = 6 * 60 * 60
USER_AGENT = f"AutoClaudeContinue/{__version__}"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class UpdateError(ValueError):
    """A user-safe update failure (never includes local paths or secrets)."""


def parse_version(value: str) -> tuple[int, int, int] | None:
    match = _VERSION_RE.match(str(value or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def is_newer_version(candidate: str, current: str) -> bool:
    candidate_parts = parse_version(candidate)
    current_parts = parse_version(current)
    if candidate_parts is None or current_parts is None:
        return False
    return candidate_parts > current_parts


def installer_asset_name(version: str) -> str:
    clean = str(version or "").strip().lstrip("v")
    if parse_version(clean) is None:
        raise UpdateError("The update version is not valid.")
    return f"AutoClaudeContinue_{clean}_x64-setup.exe"


def _clean_text(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _valid_https_url(url: str, allowed_hosts: frozenset[str]) -> bool:
    try:
        parsed = urlsplit(str(url))
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    if host not in allowed_hosts:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    return port in (None, 443)


def _validated_download_url(url: str, asset_name: str) -> str:
    if not _valid_https_url(url, frozenset({"github.com"})):
        raise UpdateError("The update download address is not trusted.")
    parsed = urlsplit(url)
    path = unquote(parsed.path)
    if not path.startswith(DOWNLOAD_PATH_PREFIX):
        raise UpdateError("The update download address is not trusted.")
    if not path.endswith("/" + asset_name):
        raise UpdateError("The update download address is not trusted.")
    return url


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    name: str
    published_at: str
    release_url: str
    notes: str
    asset_name: str
    asset_url: str
    asset_size: int
    asset_digest: str


def parse_release(payload: Any) -> ReleaseInfo:
    if not isinstance(payload, dict):
        raise UpdateError("The update service sent an unreadable release.")
    if payload.get("draft") or payload.get("prerelease"):
        raise UpdateError("The latest release is not a stable update.")
    tag = str(payload.get("tag_name") or "").strip()
    parsed = parse_version(tag)
    if parsed is None:
        raise UpdateError("The latest release version could not be read.")
    version = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    wanted = installer_asset_name(version)
    assets = payload.get("assets")
    if not isinstance(assets, list):
        assets = []
    asset: dict[str, Any] | None = None
    for item in assets:
        if isinstance(item, dict) and str(item.get("name") or "") == wanted:
            asset = item
            break
    if asset is None:
        raise UpdateError(
            f"The latest release does not include a Windows installer for v{version}."
        )
    asset_url = _validated_download_url(
        str(asset.get("browser_download_url") or ""), wanted
    )
    digest = str(asset.get("digest") or "").strip().lower()
    if not _DIGEST_RE.match(digest):
        raise UpdateError(
            f"The v{version} installer has no verified SHA-256 digest."
        )
    raw_size = asset.get("size")
    if (
        not isinstance(raw_size, int)
        or isinstance(raw_size, bool)
        or raw_size <= 0
        or raw_size > MAX_INSTALLER_BYTES
    ):
        raise UpdateError(f"The v{version} installer size is not valid.")
    release_url = str(payload.get("html_url") or "").strip()
    if not _valid_https_url(release_url, frozenset({"github.com"})):
        release_url = RELEASE_URL_PREFIX + tag
    return ReleaseInfo(
        version=version,
        tag=tag[:64],
        name=_clean_text(payload.get("name") or tag, 120),
        published_at=_clean_text(payload.get("published_at"), 40),
        release_url=release_url,
        notes=_clean_text(payload.get("body"), 600),
        asset_name=wanted,
        asset_url=asset_url,
        asset_size=raw_size,
        asset_digest=digest,
    )


def idle_update_state(current_version: str = __version__) -> dict[str, Any]:
    return {
        "status": "idle",
        "current_version": current_version,
        "latest_version": "",
        "available": False,
        "can_install": False,
        "downloaded": False,
        "asset_name": "",
        "asset_size": 0,
        "asset_digest": "",
        "published_at": "",
        "release_name": "",
        "release_notes": "",
        "release_url": "",
        "error": "",
        "checked_at": "",
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UpdateChecker:
    """Tracks update availability and downloads verified installers."""

    def __init__(
        self,
        current_version: str = __version__,
        data_dir: Path | str | None = None,
        *,
        fetch_json: Callable[[str], Any] | None = None,
        open_url: Callable[..., Any] | None = None,
        on_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.current_version = str(current_version)
        self.data_dir = Path(data_dir) if data_dir is not None else default_data_dir()
        self._fetch_json = fetch_json or self._default_fetch_json
        self._open_url = open_url or urllib.request.urlopen
        self._listener = on_change
        self._lock = threading.RLock()
        self._state = idle_update_state(self.current_version)
        self._release: ReleaseInfo | None = None

    # -- listeners / snapshots ----------------------------------------

    def set_listener(
        self, callback: Callable[[dict[str, Any]], None] | None
    ) -> None:
        with self._lock:
            self._listener = callback

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _emit(self) -> None:
        with self._lock:
            listener = self._listener
            state = dict(self._state)
        if listener is None:
            return
        try:
            listener(state)
        except Exception:
            log.debug("Update listener failed", exc_info=True)

    # -- network defaults ---------------------------------------------

    @staticmethod
    def _default_fetch_json(url: str) -> Any:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(request, timeout=CHECK_TIMEOUT_SECONDS) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise OSError(f"HTTP {status}")
            raw = response.read(MAX_RELEASE_BYTES + 1)
        if len(raw) > MAX_RELEASE_BYTES:
            raise UpdateError("The update service response was too large.")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise UpdateError("The update service sent an unreadable response.") from error

    @staticmethod
    def _safe_error(error: Exception) -> str:
        if isinstance(error, UpdateError):
            return str(error)
        if isinstance(error, urllib.error.HTTPError):
            return f"The update service returned HTTP {error.code}."
        if isinstance(error, (urllib.error.URLError, TimeoutError, OSError)):
            return "Couldn't reach the update service."
        if isinstance(error, (UnicodeDecodeError, json.JSONDecodeError)):
            return "The update service sent an unreadable response."
        return "Couldn't check for updates."

    # -- paths / verification -----------------------------------------

    def _target(self, release: ReleaseInfo) -> Path:
        return self.data_dir / "updates" / release.asset_name

    def _manifest_path(self) -> Path:
        return self.data_dir / "updates" / "verified_update.json"

    def _write_manifest(self, release: ReleaseInfo) -> None:
        """Describe the verified installer for the shell's own re-check.

        The shell never accepts an installer path from the UI.  It reads this
        manifest, rebuilds the expected file name from the version, and hashes
        the file again before launching it.
        """

        manifest = {
            "version": release.version,
            "asset_name": release.asset_name,
            "asset_size": release.asset_size,
            "asset_digest": release.asset_digest,
            "release_url": release.release_url,
        }
        path = self._manifest_path()
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.replace(temp, path)

    def _file_verified(self, target: Path, release: ReleaseInfo) -> bool:
        try:
            if not target.is_file() or target.stat().st_size != release.asset_size:
                return False
            digest = hashlib.sha256()
            with target.open("rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
            expected = release.asset_digest.split(":", 1)[1]
            return hmac.compare_digest(digest.hexdigest(), expected)
        except OSError:
            return False

    # -- checks / downloads -------------------------------------------

    def check(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] in ("checking", "downloading"):
                return dict(self._state)
            self._state = {
                **self._state,
                "status": "checking",
                "error": "",
            }
        self._emit()
        try:
            payload = self._fetch_json(RELEASES_API)
            info = parse_release(payload)
            available = is_newer_version(info.version, self.current_version)
            checked_at = _utc_now()
            with self._lock:
                if available:
                    self._release = info
                    downloaded = self._file_verified(self._target(info), info)
                    self._state = {
                        **idle_update_state(self.current_version),
                        "status": "available",
                        "latest_version": info.version,
                        "available": True,
                        "can_install": True,
                        "downloaded": downloaded,
                        "asset_name": info.asset_name,
                        "asset_size": info.asset_size,
                        "asset_digest": info.asset_digest,
                        "published_at": info.published_at,
                        "release_name": info.name,
                        "release_notes": info.notes,
                        "release_url": info.release_url,
                        "checked_at": checked_at,
                    }
                    log.info(
                        "Update available: v%s (current v%s)",
                        info.version,
                        self.current_version,
                    )
                else:
                    self._release = None
                    self._state = {
                        **idle_update_state(self.current_version),
                        "status": "up_to_date",
                        "latest_version": info.version,
                        "checked_at": checked_at,
                    }
        except Exception as error:
            message = self._safe_error(error)
            with self._lock:
                self._release = None
                self._state = {
                    **idle_update_state(self.current_version),
                    "status": "error",
                    "error": message,
                    "checked_at": _utc_now(),
                }
            log.warning("Update check failed: %s", message)
        self._emit()
        return self.snapshot()

    def download(self) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] == "downloading":
                return dict(self._state)
            release = self._release
            if release is None or not self._state.get("available"):
                self._state = {
                    **idle_update_state(self.current_version),
                    "status": "error",
                    "error": "No update is available to install.",
                }
                self._emit()
                return self.snapshot()
            self._state = {
                **self._state,
                "status": "downloading",
                "downloaded": False,
                "error": "",
            }
        self._emit()
        try:
            manifest = self._manifest_path()
            try:
                manifest.unlink(missing_ok=True)
            except OSError:
                pass
            target = self._target(release)
            if not self._file_verified(target, release):
                self._download_verified(release, target)
            try:
                self._write_manifest(release)
            except OSError as error:
                raise UpdateError(
                    "The update could not be recorded for installation."
                ) from error
            with self._lock:
                self._state = {
                    **self._state,
                    "status": "ready",
                    "available": True,
                    "downloaded": True,
                    "error": "",
                }
        except Exception as error:
            if isinstance(error, UpdateError):
                message = str(error)
            elif isinstance(error, urllib.error.HTTPError):
                message = f"The update download returned HTTP {error.code}."
            elif isinstance(error, (urllib.error.URLError, TimeoutError, OSError)):
                message = "Couldn't download the update."
            else:
                message = "The update could not be downloaded."
            with self._lock:
                self._state = {
                    **self._state,
                    "status": "available",
                    "available": True,
                    "downloaded": False,
                    "error": message,
                }
            log.warning("Update download failed: %s", message)
        self._emit()
        return self.snapshot()

    def _download_verified(self, release: ReleaseInfo, target: Path) -> None:
        url = _validated_download_url(release.asset_url, release.asset_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            try:
                target.unlink()
            except OSError:
                pass
        part = target.with_name(target.name + ".part")
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/octet-stream",
            },
        )
        digest = hashlib.sha256()
        total = 0
        try:
            with self._open_url(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise UpdateError(f"The update download returned HTTP {status}.")
                final_url = url
                if hasattr(response, "geturl"):
                    try:
                        final_url = str(response.geturl() or url)
                    except Exception:
                        final_url = url
                if not _valid_https_url(final_url, ALLOWED_DOWNLOAD_HOSTS):
                    raise UpdateError("The update download was redirected to an untrusted host.")
                with part.open("wb") as handle:
                    while True:
                        chunk = response.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > release.asset_size or total > MAX_INSTALLER_BYTES:
                            raise UpdateError("The update download was larger than expected.")
                        digest.update(chunk)
                        handle.write(chunk)
            if total != release.asset_size:
                raise UpdateError("The update download was incomplete.")
            expected = release.asset_digest.split(":", 1)[1]
            if not hmac.compare_digest(digest.hexdigest(), expected):
                raise UpdateError("The update download failed verification.")
            os.replace(part, target)
        except Exception:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        log.info("Update v%s downloaded and verified.", release.version)

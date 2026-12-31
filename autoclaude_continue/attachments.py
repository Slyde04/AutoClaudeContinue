"""Attachment validation, metadata, clipboard capture, and thumbnails.

Images keep their existing clipboard/dedup workflow.  Documents and source
files are described safely without parsing or executing them; providers only
receive attachments through workflows that can verify the upload, otherwise
the task pauses for the user.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .resources import data_dir

log = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".xlsx"}
CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".html", ".css", ".scss", ".sh",
    ".ps1", ".sql", ".yaml", ".yml", ".toml", ".xml", ".ini",
}
ALL_EXTENSIONS = IMAGE_EXTENSIONS | DOCUMENT_EXTENSIONS | CODE_EXTENSIONS

MAX_ATTACHMENTS = 8
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_IMAGE_THUMB_BYTES = 40 * 1024 * 1024
MAX_PATH_LENGTH = 1024

# Native attachment support that has been verified in the adapter.  Images are
# handled by the existing guarded clipboard paste; documents are rejected for
# automatic sending until a provider-specific UIA workflow is verified.
PROVIDER_CAPABILITIES = {
    "claude": {
        "label": "Claude",
        "images": True,
        "documents": False,
        "extensions": IMAGE_EXTENSIONS,
        "note": "Images can be attached automatically. Documents and code files "
        "must be attached manually in Claude before sending.",
    },
    "chatgpt": {
        "label": "ChatGPT",
        "images": True,
        "documents": False,
        "extensions": IMAGE_EXTENSIONS,
        "note": "Images can be attached automatically. Documents and code files "
        "must be attached manually in ChatGPT before sending.",
    },
    "terminal": {
        "label": "Terminal",
        "images": False,
        "documents": False,
        "extensions": set(),
        "note": "Terminal agents cannot receive attachments. Enable 'Include "
        "file paths in prompt' to reference files by path instead.",
    },
    "auto": {
        "label": "Automatic",
        "images": True,
        "documents": False,
        "extensions": IMAGE_EXTENSIONS,
        "note": "Only images are attached automatically. Other files pause "
        "the task for manual attaching.",
    },
}


@dataclass(frozen=True)
class AttachmentInfo:
    path: str
    name: str
    extension: str
    kind: str
    size: int
    supported: bool

    def public(self) -> dict:
        data = asdict(self)
        data.pop("path", None)
        return data


def attachment_dir() -> Path:
    path = data_dir() / "attachments"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def attachment_kind(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in DOCUMENT_EXTENSIONS:
        return "document"
    if suffix in CODE_EXTENSIONS:
        return "code"
    return "unsupported"


def format_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def provider_capability(provider: str) -> dict:
    key = (provider or "claude").strip().lower()
    info = PROVIDER_CAPABILITIES.get(key, PROVIDER_CAPABILITIES["claude"])
    return {
        "provider": key,
        "label": info["label"],
        "images": info["images"],
        "documents": info["documents"],
        "extensions": sorted(info["extensions"]),
        "note": info["note"],
    }


def _normalize_path(raw: str | Path) -> Path | None:
    try:
        text = str(raw).strip()
    except Exception:
        return None
    if not text or "\x00" in text or len(text) > MAX_PATH_LENGTH:
        return None
    if any(ord(ch) < 32 for ch in text):
        return None
    try:
        path = Path(text).expanduser()
        # normalize without requiring existence first so error handling is
        # uniform; resolve(strict=True) below rejects broken links/traversal.
        return path
    except (OSError, ValueError):
        return None


def _is_link_like(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    junction = getattr(path, "is_junction", None)
    if callable(junction):
        try:
            if junction():
                return True
        except OSError:
            pass
    return False


def is_safe_attachment_file(path: str | Path) -> Path | None:
    """Return the canonical path when it is a safe regular file."""

    candidate = _normalize_path(path)
    if candidate is None:
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if resolved != candidate.absolute():
        # Symlinks, junctions, and `..` tricks are rejected for attachments.
        return None
    if _is_link_like(candidate) or _is_link_like(resolved):
        return None
    try:
        if not resolved.is_file():
            return None
    except OSError:
        return None
    return resolved


def validate_attachment(
    path: str | Path,
    *,
    provider: str = "claude",
    max_bytes: int = MAX_ATTACHMENT_BYTES,
    require_provider_support: bool = True,
) -> tuple[AttachmentInfo | None, str]:
    """Validate one attachment path.  Returns ``(info, reason)``."""

    canonical = is_safe_attachment_file(path)
    if canonical is None:
        return None, "File is missing, is not a regular file, or uses an unsafe path."
    suffix = canonical.suffix.lower()
    if suffix not in ALL_EXTENSIONS:
        return None, f"Unsupported file type: {suffix or 'no extension'}."
    try:
        size = canonical.stat().st_size
    except OSError:
        return None, "File could not be read."
    if size > max_bytes:
        return None, f"File is larger than {format_size(max_bytes)}."
    capability = provider_capability(provider)
    supported = suffix in set(capability["extensions"])
    if require_provider_support and not supported:
        return None, capability["note"]
    info = AttachmentInfo(
        path=str(canonical),
        name=canonical.name,
        extension=suffix,
        kind=attachment_kind(canonical),
        size=size,
        supported=supported,
    )
    return info, ""


def describe_attachment(
    path: str | Path,
    *,
    provider: str = "auto",
) -> dict:
    """UI-safe metadata for a configured attachment (no file contents)."""

    canonical = is_safe_attachment_file(path)
    raw_path = str(path)
    name = Path(raw_path).name
    suffix = Path(name).suffix.lower()
    size = 0
    exists = canonical is not None
    if canonical is not None:
        try:
            size = canonical.stat().st_size
        except OSError:
            size = 0
    capability = provider_capability(provider)
    supported = bool(
        exists
        and suffix in ALL_EXTENSIONS
        and suffix in set(capability["extensions"])
    )
    return {
        "path": raw_path,
        "name": name,
        "extension": suffix,
        "kind": attachment_kind(raw_path),
        "size": size,
        "size_label": format_size(size),
        "exists": exists,
        "supported": supported,
    }


def attachment_metadata(paths, provider: str = "auto") -> list[dict]:
    return [describe_attachment(path, provider=provider) for path in paths or ()]


def manifest_hash(paths) -> str:
    """Stable hash of attachment names/sizes (paths are not persisted)."""

    entries = []
    for raw in paths or ():
        canonical = is_safe_attachment_file(raw)
        if canonical is None:
            entries.append(f"{Path(str(raw)).name}|0|missing")
            continue
        try:
            size = canonical.stat().st_size
        except OSError:
            size = 0
        entries.append(f"{canonical.name}|{size}")
    payload = json.dumps(sorted(entries), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def quote_paths_for_prompt(paths) -> str:
    """Quote file paths for an explicit terminal prompt reference."""

    lines = ["Attached file references (paths only, not uploaded):"]
    for raw in paths or ():
        canonical = is_safe_attachment_file(raw)
        if canonical is None:
            continue
        text = str(canonical)
        if any(ch in text for ch in ('"', "\r", "\n", "\x00")):
            safe = text.replace('"', "'")
        else:
            safe = text
        lines.append(f'- "{safe}"')
    return "\n".join(lines)


def build_terminal_message(message: str, paths, include_paths: bool) -> tuple[str, str]:
    """Return ``(final_message, error)`` for terminal explicit path mode.

    Terminal clients have no attachment concept, so paths are only added when
    the user explicitly enables the option and every path validates.
    """

    if not paths:
        return message, ""
    if not include_paths:
        return "", (
            "Terminal cannot attach files. Remove the attachments or enable "
            "'Include file paths in prompt'."
        )
    valid: list[str] = []
    for raw in paths:
        info, reason = validate_attachment(
            raw, provider="terminal", require_provider_support=False
        )
        if info is None:
            return "", reason
        valid.append(info.path)
    return f"{message}\n\n{quote_paths_for_prompt(valid)}", ""


def save_clipboard_images() -> list[str]:
    """Save images from the clipboard and return their paths.

    Explorer file copies are used directly; a bitmap on the clipboard is saved
    as a PNG in the app's attachment folder.
    """

    destination = attachment_dir()
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "Add-Type -AssemblyName System.Drawing;"
        "$files = [System.Windows.Forms.Clipboard]::GetFileDropList();"
        "if ($files -and $files.Count -gt 0) {"
        "  foreach ($file in $files) { Write-Output (\"FILE`t\" + $file) };"
        "  exit 0"
        "};"
        "$img = [System.Windows.Forms.Clipboard]::GetImage();"
        "if ($img -ne $null) {"
        "  $name = 'pasted-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.png';"
        "  $path = Join-Path $env:ACC_DEST $name;"
        "  $img.Save($path, [System.Drawing.Imaging.ImageFormat]::Png);"
        "  $img.Dispose();"
        "  Write-Output (\"FILE`t\" + $path)"
        "};"
    )
    env = dict(os.environ)
    env["ACC_DEST"] = str(destination)
    try:
        result = subprocess.run(
            ["powershell", "-STA", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=25,
            creationflags=0x08000000,
            env=env,
        )
        if result.returncode != 0:
            log.debug("Clipboard read failed")
            return []
    except Exception:
        log.debug("Could not read the clipboard", exc_info=True)
        return []

    paths: list[str] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line.startswith("FILE\t"):
            continue
        raw = line[5:].strip()
        if not raw:
            continue
        path = Path(raw)
        if path.is_file() and is_image(path):
            paths.append(str(path))
    return paths


def unique_copy(path: str) -> str:
    """Return a non-conflicting path for a pasted image."""

    source = Path(path)
    if not source.is_file():
        return path
    if source.parent == attachment_dir():
        return path
    target = attachment_dir() / f"{datetime.now():%Y%m%d-%H%M%S}-{source.name}"
    try:
        target.write_bytes(source.read_bytes())
        return str(target)
    except OSError:
        return path

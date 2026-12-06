"""Shared Windows-safe atomic file I/O, locking, and shop-slug validation."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
_VALID_SLUG_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")

_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


def path_lock(path: Path) -> threading.RLock:
    """Return a per-file re-entrant threading.RLock keyed by resolved absolute path."""
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def validate_shop_slug(slug: str) -> str:
    """Validate shop slug strictly to prevent path traversal."""
    cleaned = (slug or "").strip()
    if not cleaned or not _VALID_SLUG_RE.match(cleaned):
        raise ValueError(f"ชื่อร้านไม่ถูกต้อง: {slug!r}")
    return cleaned


def get_shops_dir() -> Path:
    override = os.environ.get("TABLEDECK_SHOPS_DIR", "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "shops"


def resolve_shop_file(slug: str, shops_dir: Optional[Path] = None) -> Path:
    """Resolve `shops/<slug>.json` safely and assert containment inside `shops_dir`."""
    safe_slug = validate_shop_slug(slug)
    base = (shops_dir or get_shops_dir()).resolve()
    target = (base / f"{safe_slug}.json").resolve()
    if target.parent != base:
        raise ValueError(f"ชื่อร้านไม่ถูกต้อง: {slug!r}")
    return target


def write_text_atomic(
    path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    retries: int = 6,
    base_delay: float = 0.025,
) -> None:
    """Atomically write text using a unique sibling temp file + Windows lock retries."""
    lock = path_lock(path)
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp.write_text(text, encoding=encoding)
            last_err: Optional[OSError] = None
            for attempt in range(max(1, retries)):
                try:
                    tmp.replace(path)
                    last_err = None
                    break
                except PermissionError as err:
                    last_err = err
                    if attempt + 1 < retries:
                        time.sleep(base_delay * (attempt + 1))
                except OSError as err:
                    # WinError 5 (access denied) / WinError 32 (sharing violation)
                    winerr = getattr(err, "winerror", None)
                    if winerr in (5, 32) and attempt + 1 < retries:
                        last_err = err
                        time.sleep(base_delay * (attempt + 1))
                    else:
                        raise
            if last_err is not None:
                raise last_err
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass


def write_json_atomic(
    path: Path,
    data: Any,
    *,
    indent: int = 2,
    trailing_newline: bool = True,
) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    if trailing_newline:
        payload += "\n"
    write_text_atomic(path, payload)


def copy_file_atomic(
    src: Path,
    dst: Path,
    *,
    retries: int = 6,
    base_delay: float = 0.025,
) -> None:
    """Atomically copy `src` to `dst` via unique sibling temp file."""
    lock = path_lock(dst)
    with lock:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.parent / f".{dst.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            shutil.copy2(src, tmp)
            last_err: Optional[OSError] = None
            for attempt in range(max(1, retries)):
                try:
                    tmp.replace(dst)
                    last_err = None
                    break
                except PermissionError as err:
                    last_err = err
                    if attempt + 1 < retries:
                        time.sleep(base_delay * (attempt + 1))
                except OSError as err:
                    winerr = getattr(err, "winerror", None)
                    if winerr in (5, 32) and attempt + 1 < retries:
                        last_err = err
                        time.sleep(base_delay * (attempt + 1))
                    else:
                        raise
            if last_err is not None:
                raise last_err
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass


def read_json_file(
    path: Path,
    *,
    default_factory: Callable[[], Any],
    strict: bool = False,
) -> Any:
    """Read JSON under the file's lock.

    When `strict=True`, existing files that cannot be read or parsed raise
    instead of returning `default_factory()`, preventing silent data wipes
    during read-modify-write cycles.
    """
    lock = path_lock(path)
    with lock:
        if not path.exists():
            return default_factory()
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            if strict:
                raise
            return default_factory()

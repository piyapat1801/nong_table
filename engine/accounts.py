"""Multi-account management per shop — sessions/<shop>/<account_id>.json + metadata.

Provides safe non-destructive migration from legacy flat files:
  - sessions/<shop>.json  -> copied to sessions/<shop>/default.json
  - session.json          -> copied to sessions/ratchhour/default.json (legacy fallback)
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .profile import TZ_THAI
from .storage import copy_file_atomic, read_json_file, validate_shop_slug, write_json_atomic

ROOT_DIR = Path(__file__).resolve().parent.parent
LEGACY_ROOT_SESSION = ROOT_DIR / "session.json"

DEFAULT_ACCOUNT_ID = "default"
DEFAULT_ACCOUNT_LABEL = "บัญชีหลัก"
_VALID_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")


def get_sessions_dir() -> Path:
    override = os.environ.get("TABLEDECK_SESSIONS_DIR", "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "sessions"


def _slug_of(profile_or_slug: Any) -> str:
    if profile_or_slug is None:
        return "ratchhour"
    if isinstance(profile_or_slug, str):
        return validate_shop_slug(profile_or_slug)
    raw = getattr(profile_or_slug, "slug", None) or "ratchhour"
    return validate_shop_slug(raw)


def normalize_account_id(account_id: Optional[str]) -> str:
    acc = (account_id or "").strip() or DEFAULT_ACCOUNT_ID
    if not _VALID_ID_RE.match(acc):
        raise ValueError(f"รหัสบัญชีไม่ถูกต้อง: {acc!r}")
    return acc


def _shop_dir(slug: str) -> Path:
    safe_slug = validate_shop_slug(slug)
    base = get_sessions_dir().resolve()
    target = (base / safe_slug).resolve()
    if target.parent != base:
        raise ValueError(f"ชื่อร้านไม่ถูกต้อง: {slug!r}")
    return target


def _accounts_meta_file(slug: str) -> Path:
    return _shop_dir(slug) / "accounts.json"


def _write_json_atomic(path: Path, data: Any) -> None:
    write_json_atomic(path, data)


def _legacy_session_candidates(slug: str) -> List[Path]:
    safe_slug = validate_shop_slug(slug)
    sdir = get_sessions_dir()
    cands = [sdir / f"{safe_slug}.json"]
    if safe_slug == "ratchhour" and sdir.resolve() == (ROOT_DIR / "sessions").resolve():
        cands.append(LEGACY_ROOT_SESSION)
    return cands


def _migrate_legacy_session(slug: str) -> None:
    """Copy legacy sessions/<slug>.json into sessions/<slug>/default.json if missing (non-destructive)."""
    target = _shop_dir(slug) / f"{DEFAULT_ACCOUNT_ID}.json"
    if target.exists():
        return
    for legacy in _legacy_session_candidates(slug):
        if legacy.exists() and legacy.is_file():
            copy_file_atomic(legacy, target)
            return


def _read_accounts_raw(slug: str, *, strict: bool = False) -> Optional[List[Dict[str, Any]]]:
    """Read account metadata. Returns None (non-strict) if an existing file is unreadable/corrupt."""
    meta = _accounts_meta_file(slug)
    if not meta.exists():
        return []
    try:
        data = read_json_file(meta, default_factory=list, strict=True)
    except Exception:
        if strict:
            raise
        return None
    if not isinstance(data, list):
        if strict:
            raise ValueError(f"ไฟล์ {meta.name} ผิดรูปแบบ (ต้องเป็น JSON list)")
        return None
    out = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("id") or "").strip()
        if not aid or not _VALID_ID_RE.match(aid) or aid in seen:
            continue
        seen.add(aid)
        out.append({
            "id": aid,
            "label": str(item.get("label") or (DEFAULT_ACCOUNT_LABEL if aid == DEFAULT_ACCOUNT_ID else aid)).strip(),
            "default_phone": str(item.get("default_phone") or "").strip(),
            "created_at": str(item.get("created_at") or datetime.now(TZ_THAI).isoformat()),
        })
    return out


def ensure_shop_accounts(slug: str, *, strict: bool = False) -> List[Dict[str, Any]]:
    """Ensure legacy session is migrated and at least the default account metadata exists."""
    slug = validate_shop_slug(slug)
    _migrate_legacy_session(slug)
    accounts = _read_accounts_raw(slug, strict=strict)
    if accounts is None:
        # Existing accounts.json failed to read/parse — return in-memory default WITHOUT wiping disk!
        return [{
            "id": DEFAULT_ACCOUNT_ID,
            "label": DEFAULT_ACCOUNT_LABEL,
            "default_phone": "",
            "created_at": datetime.now(TZ_THAI).isoformat(),
        }]
    has_default = any(a["id"] == DEFAULT_ACCOUNT_ID for a in accounts)
    if not has_default:
        default_entry = {
            "id": DEFAULT_ACCOUNT_ID,
            "label": DEFAULT_ACCOUNT_LABEL,
            "default_phone": "",
            "created_at": datetime.now(TZ_THAI).isoformat(),
        }
        accounts.insert(0, default_entry)
        _write_json_atomic(_accounts_meta_file(slug), accounts)
    return accounts


def list_accounts(profile_or_slug: Any) -> List[Dict[str, Any]]:
    slug = _slug_of(profile_or_slug)
    return ensure_shop_accounts(slug)


def get_account(profile_or_slug: Any, account_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    slug = _slug_of(profile_or_slug)
    acc_id = normalize_account_id(account_id)
    for item in ensure_shop_accounts(slug):
        if item["id"] == acc_id:
            return item
    return None


def get_account_session_file(
    profile_or_slug: Any,
    account_id: Optional[str] = None,
    *,
    for_write: bool = False,
) -> Path:
    slug = _slug_of(profile_or_slug)
    acc_id = normalize_account_id(account_id)
    if acc_id == DEFAULT_ACCOUNT_ID:
        _migrate_legacy_session(slug)
    target = _shop_dir(slug) / f"{acc_id}.json"
    if for_write:
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    if target.exists():
        return target
    if acc_id == DEFAULT_ACCOUNT_ID:
        for legacy in _legacy_session_candidates(slug):
            if legacy.exists():
                return legacy
    return target


def create_account(
    profile_or_slug: Any,
    label: str,
    default_phone: str = "",
) -> Dict[str, Any]:
    slug = _slug_of(profile_or_slug)
    cleaned_label = (label or "").strip()
    if not cleaned_label:
        raise ValueError("กรุณาระบุชื่อเรียกบัญชี")
    if len(cleaned_label) > 40:
        raise ValueError("ชื่อเรียกบัญชีต้องไม่เกิน 40 ตัวอักษร")

    accounts = ensure_shop_accounts(slug, strict=True)
    existing_ids = {a["id"] for a in accounts}
    acc_id = f"acc_{uuid.uuid4().hex[:6]}"
    while acc_id in existing_ids:
        acc_id = f"acc_{uuid.uuid4().hex[:6]}"

    entry = {
        "id": acc_id,
        "label": cleaned_label,
        "default_phone": (default_phone or "").strip(),
        "created_at": datetime.now(TZ_THAI).isoformat(),
    }
    accounts.append(entry)
    _write_json_atomic(_accounts_meta_file(slug), accounts)
    return entry


def update_account(
    profile_or_slug: Any,
    account_id: str,
    *,
    label: Optional[str] = None,
    default_phone: Optional[str] = None,
) -> Dict[str, Any]:
    slug = _slug_of(profile_or_slug)
    acc_id = normalize_account_id(account_id)
    accounts = ensure_shop_accounts(slug, strict=True)
    target = None
    for item in accounts:
        if item["id"] == acc_id:
            target = item
            break
    if target is None:
        raise KeyError(f"ไม่พบบัญชี '{acc_id}' ในร้าน '{slug}'")

    if label is not None:
        cleaned = label.strip()
        if not cleaned:
            raise ValueError("ชื่อเรียกบัญชีต้องไม่ว่าง")
        if len(cleaned) > 40:
            raise ValueError("ชื่อเรียกบัญชีต้องไม่เกิน 40 ตัวอักษร")
        target["label"] = cleaned
    if default_phone is not None:
        target["default_phone"] = default_phone.strip()

    _write_json_atomic(_accounts_meta_file(slug), accounts)
    return target


def delete_account(profile_or_slug: Any, account_id: str) -> bool:
    slug = _slug_of(profile_or_slug)
    acc_id = normalize_account_id(account_id)
    if acc_id == DEFAULT_ACCOUNT_ID:
        raise ValueError("ไม่สามารถลบบัญชีหลัก (default) ได้")
    accounts = ensure_shop_accounts(slug, strict=True)
    new_accounts = [a for a in accounts if a["id"] != acc_id]
    if len(new_accounts) == len(accounts):
        raise KeyError(f"ไม่พบบัญชี '{acc_id}' ในร้าน '{slug}'")
    _write_json_atomic(_accounts_meta_file(slug), new_accounts)
    sess_file = _shop_dir(slug) / f"{acc_id}.json"
    if sess_file.exists():
        try:
            sess_file.unlink()
        except Exception:
            pass
    return True


def resolve_phone(
    profile: Any,
    account_meta: Optional[Dict[str, Any]],
    override_phone: Optional[str] = None,
) -> str:
    """Priority: explicit override > account default_phone > shop default phone."""
    for cand in (
        override_phone,
        (account_meta or {}).get("default_phone"),
        (getattr(profile, "defaults", None) or {}).get("phone"),
    ):
        val = (cand or "").strip()
        if val:
            return val
    return ""


def pick_distinct_random_names(pool: Sequence[str], count: int) -> List[str]:
    """Pick `count` distinct guest names from `pool` (used for multi-account batch jobs)."""
    if count <= 0:
        return []
    clean_pool = [n.strip() for n in pool if n and n.strip()]
    if not clean_pool:
        return [f"แขก{i + 1}" for i in range(count)]
    if count <= len(clean_pool):
        return random.sample(clean_pool, count)
    picked = list(clean_pool)
    random.shuffle(picked)
    extra_idx = 2
    while len(picked) < count:
        for base in clean_pool:
            if len(picked) >= count:
                break
            picked.append(f"{base}{extra_idx}")
        extra_idx += 1
    return picked[:count]

"""Pure PRAAO seat capacity & Smart Conflict Cascade ranking rules."""
from __future__ import annotations

import math
from datetime import date
from typing import Dict, List, Optional, Set, Tuple


def is_big_seat(name: str) -> bool:
    u = (name or "").upper()
    return u.startswith("LL") or u.startswith("RR") or u.startswith("VV")


def is_sofa_seat(name: str) -> bool:
    u = (name or "").upper()
    return u.startswith("V")


def seats_capacity(seat_names: list) -> int:
    """คำนวณจำนวนคนสูงสุดตามเงื่อนไขร้าน PRAAO:
    - โต๊ะเล็ก (L/R/V) = 4 คน, โต๊ะใหญ่ (LL/RR/VV) = 6 คน
    - โต๊ะเล็กชนโต๊ะเล็ก (2 โต๊ะ) = 6 คน
    - โต๊ะใหญ่ชนโต๊ะเล็ก = 9 คน
    - โต๊ะใหญ่ชนโต๊ะใหญ่ = 12 คน (เพิ่มใหญ่ +6, เพิ่มเล็ก +3)
    """
    if not seat_names:
        return 0
    n_big = sum(1 for n in seat_names if is_big_seat(n))
    n_small = len(seat_names) - n_big
    if n_big == 0:
        if n_small == 1:
            return 4
        return 6 + 3 * (n_small - 2)
    return 6 * n_big + 3 * n_small


def _safe_num(val, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _dist_to_stage(seat_list: list, stage_center) -> float:
    cx, cy = stage_center
    xs = [_safe_num(s.get("positionX"), cx) for s in seat_list]
    ys = [_safe_num(s.get("positionY"), cy) for s in seat_list]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    return math.hypot(mx - cx, my - cy)


def rank_seat_candidates(
    seats: list,
    forbidden_ids: set,
    groups: list,
    person: int,
    target_date: date,
    seat_rules: dict,
    seat_override: Optional[list] = None,
    strict_seats: bool = False,
    limit: int = 24,
) -> list:
    """จัดอันดับชุดโต๊ะติดกันทั้งหมดที่ว่างและรองรับ >= person (สำหรับ Smart Conflict Cascade)

    Returns: list of {"seats": [seat_dict, ...], "seat_ids": [...], "names": [...], "capacity": int, "tier": str}
    """
    is_weekend = target_date.weekday() in (4, 5)  # ศุกร์-เสาร์
    max_tables = (
        seat_rules.get("max_tables_weekend", 3)
        if is_weekend
        else seat_rules.get("max_tables_weekday", 5)
    )
    stage_center = seat_rules.get("stage_center", [520, 380])

    seat_by_id = {s["id"]: s for s in seats if isinstance(s, dict) and s.get("id")}
    seat_by_name = {
        str(s.get("name") or "").upper(): s
        for s in seat_by_id.values()
        if s.get("name")
    }
    avail_ids: Set[str] = {
        sid for sid, s in seat_by_id.items()
        if sid not in forbidden_ids and not s.get("isDisableSeat")
    }

    # Build canonical group order maps from zoneGroups (fallback to seat.groupId/groupOrder)
    group_ordered: Dict[str, List[dict]] = {}
    # seat_id -> (gid, index_in_ordered)
    seat_group_pos: Dict[str, Tuple[str, int]] = {}

    for g in (groups or []):
        if not isinstance(g, dict) or not g.get("id"):
            continue
        gid = g["id"]
        ordered_refs = sorted(
            g.get("seats") or [],
            key=lambda x: _safe_num((x or {}).get("groupOrder"), 0),
        )
        ordered_seats = [
            seat_by_id[r["id"]]
            for r in ordered_refs
            if isinstance(r, dict) and r.get("id") in seat_by_id
        ]
        if ordered_seats:
            group_ordered[gid] = ordered_seats
            for idx, s in enumerate(ordered_seats):
                seat_group_pos[s["id"]] = (gid, idx)

    for s in seat_by_id.values():
        gid = s.get("groupId")
        if gid and gid not in group_ordered:
            grp_seats = [x for x in seat_by_id.values() if x.get("groupId") == gid]
            grp_seats.sort(key=lambda x: _safe_num(x.get("groupOrder"), 0))
            group_ordered[gid] = grp_seats
            for idx, x in enumerate(grp_seats):
                seat_group_pos[x["id"]] = (gid, idx)

    ranked = []
    seen_sets = set()

    def add_candidate(sl, names, cap, tier):
        key = frozenset(s["id"] for s in sl)
        if key in seen_sets:
            return
        seen_sets.add(key)
        ranked.append({
            "seats": sl,
            "seat_ids": [s["id"] for s in sl],
            "names": names,
            "capacity": cap,
            "tier": tier,
        })

    # ── กรณีผู้ใช้ระบุเลขโต๊ะเอง: ใส่ไว้เป็นอันดับ #1 ─────────────────────────
    override_err = None
    if seat_override:
        chosen = []
        seen_override_names = set()
        for raw_name in seat_override:
            key = str(raw_name or "").strip().upper()
            if not key or key in seen_override_names:
                continue
            seen_override_names.add(key)
            s = seat_by_name.get(key)
            if not s:
                override_err = f"ไม่พบโต๊ะ '{raw_name}' ในแผนผังร้าน PRAAO"
                break
            if s["id"] not in avail_ids:
                override_err = f"โต๊ะ '{s['name']}' ถูกจองแล้วหรือไม่เปิดให้จอง"
                break
            chosen.append(s)

        if override_err:
            if strict_seats:
                raise RuntimeError(override_err)
        elif not chosen:
            if strict_seats:
                raise RuntimeError("ยังไม่ได้ระบุเลขโต๊ะ")
        else:
            if len(chosen) > max_tables:
                raise RuntimeError(f"วันดังกล่าวจองได้สูงสุด {max_tables} โต๊ะ/ครั้ง (เลือกมา {len(chosen)})")
            if len(chosen) > 1:
                gids = {seat_group_pos.get(s["id"], (None, -1))[0] for s in chosen}
                if len(gids) != 1 or None in gids:
                    raise RuntimeError("โต๊ะที่ระบุไม่ได้อยู่กลุ่มเดียวกัน — ร้านไม่อนุญาตให้จองข้ามกลุ่ม")
                positions = sorted(seat_group_pos[s["id"]][1] for s in chosen)
                if positions[-1] - positions[0] + 1 != len(positions) or len(set(positions)) != len(positions):
                    raise RuntimeError("ต้องเลือกโต๊ะเรียงติดกันในกลุ่ม ห้ามเว้น")
            names = [s["name"] for s in chosen]
            cap = seats_capacity(names)
            if cap < person:
                cap_err = f"โต๊ะที่เลือก ({', '.join(names)}) รองรับได้สูงสุด {cap} คน แต่ระบุไว้ {person} คน"
                if strict_seats:
                    raise RuntimeError(cap_err)
                override_err = cap_err
            else:
                add_candidate(chosen, names, cap, "ระบุเอง")
                if strict_seats:
                    return ranked

    # ── ฟังก์ชันหาชุดโต๊ะติดกันทั้งหมดใน 1 กลุ่มที่รองรับ >= person ───────────────
    def valid_slices(ordered_seats):
        found = []
        n = len(ordered_seats)
        for i in range(n):
            for length in range(1, min(max_tables, n - i) + 1):
                sl = ordered_seats[i:i + length]
                if not all(s["id"] in avail_ids for s in sl):
                    break
                names = [s["name"] for s in sl]
                cap = seats_capacity(names)
                if cap >= person:
                    found.append((sl, names, cap))
        return found

    # ── Tier 1: โซนหน้าเวที/กลุ่มโปรดตามรูป ────────────────────────────────────
    preferred_groups = seat_rules.get("preferred_groups", [])
    pref_candidates = []
    seen_gids = set()

    for pref_idx, name_list in enumerate(preferred_groups):
        want = {str(nm).upper() for nm in name_list}
        matched_gid = None
        for nm in name_list:
            s = seat_by_name.get(str(nm).upper())
            if s and s["id"] in seat_group_pos:
                matched_gid = seat_group_pos[s["id"]][0]
                break
        if matched_gid and matched_gid in group_ordered:
            seen_gids.add(matched_gid)
            ordered = group_ordered[matched_gid]
            for sl, names, cap in valid_slices(ordered):
                in_want = sum(1 for nm in names if nm.upper() in want)
                if in_want == 0:
                    continue
                excess = cap - person
                price = sum(_safe_num(s.get("price"), 0) for s in sl)
                dist = _dist_to_stage(sl, stage_center)
                pref_candidates.append(((excess, len(sl), pref_idx, price, dist), sl, names, cap))
        else:
            for nm in name_list:
                s = seat_by_name.get(str(nm).upper())
                if s and s["id"] in avail_ids:
                    cap = seats_capacity([s["name"]])
                    if cap >= person:
                        excess = cap - person
                        dist = _dist_to_stage([s], stage_center)
                        pref_candidates.append(
                            ((excess, 1, pref_idx, _safe_num(s.get("price"), 0), dist), [s], [s["name"]], cap)
                        )

    pref_candidates.sort(key=lambda x: x[0])
    for _, sl, names, cap in pref_candidates:
        add_candidate(sl, names, cap, "โซนหน้าเวที (โปรด)")
        if len(ranked) >= limit:
            return ranked

    # ── Tier 2: ขยายไปหาโซนใกล้เคียง (ฝั่งซ้าย/ฝั่งขวา) ────────────────────────
    if seat_rules.get("fallback_any_group", True):
        exclude_sofa = seat_rules.get("exclude_sofa_in_fallback", True)
        fb_candidates = []

        for gid, ordered in group_ordered.items():
            if gid in seen_gids:
                continue
            if exclude_sofa and any(is_sofa_seat(s["name"]) for s in ordered):
                continue
            for sl, names, cap in valid_slices(ordered):
                excess = cap - person
                dist = _dist_to_stage(sl, stage_center)
                price = sum(_safe_num(s.get("price"), 0) for s in sl)
                fb_candidates.append(((excess, len(sl), dist, price), sl, names, cap))

        for s in seat_by_id.values():
            if s["id"] in seat_group_pos or s["id"] not in avail_ids:
                continue
            if exclude_sofa and is_sofa_seat(s["name"]):
                continue
            cap = seats_capacity([s["name"]])
            if cap >= person:
                dist = _dist_to_stage([s], stage_center)
                fb_candidates.append(
                    ((cap - person, 1, dist, _safe_num(s.get("price"), 0)), [s], [s["name"]], cap)
                )

        fb_candidates.sort(key=lambda x: x[0])
        for _, sl, names, cap in fb_candidates:
            add_candidate(sl, names, cap, "โซนใกล้เคียง (สำรอง)")
            if len(ranked) >= limit:
                return ranked

    if not ranked:
        if override_err:
            raise RuntimeError(override_err)
        raise RuntimeError(
            f"ไม่พบชุดโต๊ะติดกันที่ว่างสำหรับ {person} คน (จำกัดสูงสุด {max_tables} โต๊ะ/ครั้ง)"
        )
    return ranked


def pick_best_seats(
    seats: list,
    forbidden_ids: set,
    groups: list,
    person: int,
    target_date: date,
    seat_rules: dict,
    seat_override: Optional[list] = None,
    strict_seats: bool = False,
) -> dict:
    """เลือกชุดโต๊ะที่ดีที่สุดอันดับ #1 (backwards-compatible สำหรับ server.py)"""
    ranked = rank_seat_candidates(
        seats=seats,
        forbidden_ids=forbidden_ids,
        groups=groups,
        person=person,
        target_date=target_date,
        seat_rules=seat_rules,
        seat_override=seat_override,
        strict_seats=strict_seats,
        limit=1,
    )
    return ranked[0]

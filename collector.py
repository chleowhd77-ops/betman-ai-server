#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — 15s Real-Time Live Poller, Smart Collector & 90m Auto-Grader.

Clean modular replacement (File 5 of 8):
- Dedicated 15-second non-blocking Live Score Thread (`LIVE_INTERVAL_SEC = 15`):
  * Polls `/fixtures?live=all` (1 single API call) + finishing matches every 15 seconds independently
    of `master` analysis cycles, updating `live_scores.json` atomically only when score/minute/status changes.
  * Covers both Proto LIVE and Soccer Toto 14 matches, and triggers instant 90m DB settlement the moment
    a live match hits full-time (`FT` / `AET` / `PEN`).
- 60-second Pre-Kickoff Official Lineup & Late-Odds Watcher (`T-70m ~ T-1m`):
  * Detects official starting XI (`confirmed_xi` / `partial_confirmed`) and immediately re-runs causal
    analysis so lineup rotations or missing aces revise pre-kickoff Proto & Manager picks in real time.
- Clean Smart Lock Lifecycle (`locked_initial_picks.json`):
  * Never locks `DATA_PENDING` or `MARKET_WAIT`.
  * Automatically upgrades unstarted (`kickoff > now`) legacy locks from older engine versions and purges
    superseded pre-kickoff Manager/TOP3 locks so discarded picks never leak into `채점 노트`.
  * Freezes started (`kickoff <= now`) picks 100% immutably for transparent 90-minute regulation grading,
    while stripping any legacy `%` badge strings from older pre-upgrade locks.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import requests

from config import (
    AI_PREDICTIONS_DB,
    API_RUNTIME_DB,
    DATA_DIR,
    GITHUB_REPO,
    GITHUB_TOKEN,
    KST,
    WORK_DIR,
    connect_sqlite,
    init_cache_db,
    load_clean_smart_mapping,
)
from logic_brain import ENGINE_VERSION, analyze_full_round
from market_collector import (
    BETMAN_DATA_PATH,
    atomic_write_json,
    collect_and_save_betman_data,
    load_betman_data,
    parse_kst_kickoff,
    parse_kst_timestamp,
    read_json_safe,
)
from stats_extractor import (
    ApiSportsClient,
    RuntimeCacheStore,
    extract_match_dossier,
    fetch_live_and_finished_scores,
)

DASHBOARD_JSON_PATH: Path = WORK_DIR / "dashboard_data.json"
HYBRID_DASHBOARD_JSON_PATH: Path = WORK_DIR / "hybrid_latest_dashboard.json"
MANAGER_JSON_PATH: Path = WORK_DIR / "manager_investment_picks.json"
HYBRID_MANAGER_JSON_PATH: Path = WORK_DIR / "hybrid_latest_manager_picks.json"
HYBRID_TOTO14_JSON_PATH: Path = WORK_DIR / "hybrid_latest_toto14.json"
LOCKED_PICKS_PATH: Path = WORK_DIR / "locked_initial_picks.json"
LIVE_SCORES_PATH: Path = WORK_DIR / "live_scores.json"
COLLECTOR_STATUS_PATH: Path = WORK_DIR / "collector_status.json"

MASTER_INTERVAL_SEC: int = max(180, int(os.getenv("DJ_MASTER_INTERVAL_SEC", "600")))   # 10 min full sync
LIVE_INTERVAL_SEC: int = max(10, int(os.getenv("DJ_LIVE_INTERVAL_SEC", "15")))         # 15 sec real-time live score!
LINEUP_INTERVAL_SEC: int = max(30, int(os.getenv("DJ_LINEUP_INTERVAL_SEC", "60")))     # 60 sec pre-kickoff XI watcher
SCORE_INTERVAL_SEC: int = max(60, int(os.getenv("DJ_SCORE_INTERVAL_SEC", "120")))      # 2 min settlement sweep

_STATUS_WRITE_LOCK = threading.Lock()
_LIVE_SCORES_WRITE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# 1. Process File-Lock & Thread-Safe Collector Status Heartbeat
# ---------------------------------------------------------------------------
@contextmanager
def job_file_lock(name: str) -> Iterator[bool]:
    lock_path = WORK_DIR / f".collector-{name}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="utf-8")
    acquired = False
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()}\n")
            fh.flush()
        except BlockingIOError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def update_collector_status(job_name: str, state: str, **extra: Any) -> None:
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _STATUS_WRITE_LOCK:
        doc = read_json_safe(COLLECTOR_STATUS_PATH, {})
        if not isinstance(doc, dict):
            doc = {}
        jobs = doc.setdefault("jobs", {})
        cur = jobs.get(job_name) if isinstance(jobs.get(job_name), dict) else {}
        cur.update({
            "state": state,
            "pid": os.getpid(),
            "heartbeat_at": now_iso,
            **extra,
        })
        if state == "running":
            cur["last_started_at"] = now_iso
        elif state == "success":
            cur["last_success_at"] = now_iso
        elif state == "failed":
            cur["last_failure_at"] = now_iso
        jobs[job_name] = cur
        atomic_write_json(COLLECTOR_STATUS_PATH, doc)


def _strip_percent_tokens(text: Any) -> str:
    """Sanitize any legacy `%` badge or note string preserved from pre-v21 locked picks."""
    s = str(text or "").strip()
    if "%" not in s:
        return s
    s = re.sub(r"\s*·?\s*(?:적중확률|실전확률|확률)\s*\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\(\s*\d+(?:\.\d+)?%\s*\)", "", s)
    s = re.sub(r"\b\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\s*·\s*·\s*", " · ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" ·")


# ---------------------------------------------------------------------------
# 2. Pick Grader (Supports 1X2, 3-Way ±1/±2, 2-Way Fractional ±3.5, U/O, Toto14)
# ---------------------------------------------------------------------------
def grade_pick_label(pick_text: Optional[str], home_goals: int, away_goals: int) -> Optional[int]:
    """Return `1` (hit), `0` (miss), or `None` (void/push/ungradable) on 90-minute regulation score."""
    s = str(pick_text or "").strip()
    if not s or s.upper() in ("PASS", "PENDING", "NONE", "-"):
        return None
    hg, ag = int(home_goals), int(away_goals)

    # 1) Totals (`2.5 오버`, `3.5 언더`, etc.)
    m_tot = re.search(r"(\d+(?:\.\d+)?)\s*(오버|언더)", s)
    if m_tot:
        ln = float(m_tot.group(1))
        side = m_tot.group(2)
        tot = hg + ag
        if abs(tot - ln) < 1e-9:
            return None
        return 1 if (tot > ln if side == "오버" else tot < ln) else 0

    # 2) Handicap (`홈 -1 핸디승`, `홈 -3.5 핸디승`, `홈 +1 핸디패`, `[-1.0] ... 핸디무`)
    m_hc = re.search(r"(?:\[([+-]?\d+(?:\.\d+)?)\]|([+-]?\d+(?:\.\d+)?))\s*핸디\s*(승|무|패)", s)
    if m_hc:
        hc = float(m_hc.group(1) if m_hc.group(1) is not None else m_hc.group(2))
        oc = m_hc.group(3)
        diff = (hg + hc) - ag
        is_frac = abs(hc - round(hc)) > 1e-9
        if is_frac:
            if oc == "승":
                return 1 if diff > 0 else 0
            if oc == "패":
                return 1 if diff < 0 else 0
            return 0
        actual_hc = "승" if diff > 1e-9 else ("패" if diff < -1e-9 else "무")
        return 1 if oc == actual_hc else 0

    # 3) Toto14 Double-Mark (`승+무`, `무+패`, `승+패`)
    actual_wdl = "승" if hg > ag else ("무" if hg == ag else "패")
    if ("+" in s or "/" in s) and "핸디" not in s:
        marks = [mk for mk in ("승", "무", "패") if mk in s]
        if marks:
            return 1 if actual_wdl in marks else 0

    # 4) Standard 1X2 (`일반 승`, `일반 무`, `일반 패`, `승`, `무`, `패`)
    for mk in ("승", "무", "패"):
        if f"일반 {mk}" in s or f"단통 {mk}" in s or s == mk:
            return 1 if actual_wdl == mk else 0
    return None


# ---------------------------------------------------------------------------
# 3. Smart Pre-Kickoff Lock Manager (`locked_initial_picks.json`)
# ---------------------------------------------------------------------------
def _load_locks(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or LOCKED_PICKS_PATH
    doc = read_json_safe(target, {})
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("schema_version", "v5.1_pure_logic_locks")
    doc.setdefault("proto_locks", {})
    doc.setdefault("manager_locks", {})
    doc.setdefault("top3_locks", {})
    doc.setdefault("toto14_locks", {})
    return doc


def _form_wdl_ko(form_en: str) -> str:
    tr = {"W": "승", "D": "무", "L": "패"}
    chars = [tr[c] for c in str(form_en or "") if c in tr]
    return "-".join(chars[-5:])


def _is_lock_started(lock_obj: Dict[str, Any], ref_now: float) -> bool:
    kts = lock_obj.get("kickoff_timestamp") or lock_obj.get("kickoff_ts")
    if kts is not None:
        try:
            return float(kts) <= ref_now
        except (TypeError, ValueError):
            pass
    parsed = parse_kst_timestamp(lock_obj.get("match_time") or lock_obj.get("kickoff_at"))
    if parsed is not None:
        return parsed <= ref_now
    return True


def apply_smart_locks_and_build_payloads(
    betman_doc: Dict[str, Any],
    proto_dossiers: Dict[str, Dict[str, Any]],
    round_result: Dict[str, Any],
    *,
    locks_path: Optional[Path] = None,
    live_scores: Optional[Dict[str, Any]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Apply smart pre-kickoff locks (revising on confirmed XI / full market open / engine upgrade,
    freezing immutably at kickoff) and build clean zero-`%` payloads."""
    ref_now = now_ts if now_ts is not None else time.time()
    now_iso = datetime.fromtimestamp(ref_now, tz=timezone.utc).isoformat()
    locks = _load_locks(locks_path)
    proto_locks: Dict[str, Dict[str, Any]] = locks["proto_locks"]
    mgr_locks: Dict[str, Dict[str, Any]] = locks["manager_locks"]
    top3_locks: Dict[str, Dict[str, Any]] = locks["top3_locks"]
    ls_map = live_scores if isinstance(live_scores, dict) else read_json_safe(LIVE_SCORES_PATH, {}) or {}

    top3_rank_by_mid = {str(t["match_id"]): int(t["top_rank"]) for t in (round_result.get("proto_top3") or [])}
    toto_by_pair = {
        (str(t.get("home") or ""), str(t.get("away") or "")): t
        for t in (round_result.get("toto14_slate") or [])
    }
    pm_by_id = {str(m.get("id") or ""): m for m in (betman_doc.get("proto_matches") or []) if isinstance(m, dict)}

    proto_cards: List[Dict[str, Any]] = []
    top3_cards: List[Dict[str, Any]] = []

    for res in (round_result.get("proto_results") or []):
        mid = str(res["match_id"])
        pm = pm_by_id.get(mid) or {}
        dos = proto_dossiers.get(mid) or {}
        h_prof = dos.get("home") or {}
        a_prof = dos.get("away") or {}
        kts = res.get("kickoff_ts")
        started = bool(kts is not None and float(kts) <= ref_now)
        lu_confirmed = bool(dos.get("lineup_confirmed"))
        part_lu_confirmed = bool(dos.get("partial_lineup_confirmed"))
        gate_state = str(res.get("gate_state") or "PENDING")

        sudden_alert: Optional[str] = None
        if (lu_confirmed or part_lu_confirmed) and (
            h_prof.get("heavy_rotation")
            or a_prof.get("heavy_rotation")
            or h_prof.get("moderate_rotation")
            or a_prof.get("moderate_rotation")
            or h_prof.get("ace_missing")
            or a_prof.get("ace_missing")
        ):
            notes = []
            if h_prof.get("heavy_rotation") or h_prof.get("moderate_rotation"):
                notes.append(f"{res['home']} 선발 {h_prof.get('rotation_count')}명 교체")
            if a_prof.get("heavy_rotation") or a_prof.get("moderate_rotation"):
                notes.append(f"{res['away']} 선발 {a_prof.get('rotation_count')}명 교체")
            if h_prof.get("ace_missing"):
                notes.append(f"{res['home']} 핵심 주포 제외")
            if a_prof.get("ace_missing"):
                notes.append(f"{res['away']} 핵심 주포 제외")
            if notes:
                sudden_alert = "🚨 확정 선발 변동 반영: " + " · ".join(notes)

        cur_pp = res.get("proto_pick")
        prev_lock = proto_locks.get(mid) if isinstance(proto_locks.get(mid), dict) else None
        use_pp: Optional[Dict[str, Any]] = None
        is_locked = False
        locked_at: Optional[str] = None

        if started and prev_lock:
            # Match already kicked off -> keep pick 100% immutable, sanitize any legacy % text
            use_pp = {
                **prev_lock,
                "stat_badge": _strip_percent_tokens(prev_lock.get("stat_badge")),
                "reason_ko": _strip_percent_tokens(prev_lock.get("reason_ko")),
            }
            is_locked = True
            locked_at = prev_lock.get("locked_at")
        elif cur_pp and gate_state in ("READY", "T3H_1X2_ONLY"):
            needs_pre_ko_revision = (
                prev_lock is None
                or prev_lock.get("engine_version") != ENGINE_VERSION
                or (lu_confirmed and not prev_lock.get("lineup_confirmed"))
                or (part_lu_confirmed and not prev_lock.get("partial_lineup_confirmed"))
                or (gate_state == "READY" and prev_lock.get("gate_state") == "T3H_1X2_ONLY")
                or (
                    not started
                    and cur_pp.get("raw_pick") != prev_lock.get("raw_pick")
                    and int(cur_pp.get("support_count") or 0) >= int(prev_lock.get("support_count") or 0) + 2
                )
            )
            if not needs_pre_ko_revision and prev_lock is not None:
                use_pp = prev_lock
                is_locked = True
                locked_at = prev_lock.get("locked_at")
            else:
                lock_entry = {
                    **cur_pp,
                    "match_id": mid,
                    "fixture_id": res.get("fixture_id"),
                    "home": res["home"],
                    "away": res["away"],
                    "competition": res["league"],
                    "match_time": res.get("match_time") or pm.get("match_time") or "",
                    "kickoff_ts": kts,
                    "gate_state": gate_state,
                    "lineup_confirmed": lu_confirmed,
                    "partial_lineup_confirmed": part_lu_confirmed,
                    "engine_version": ENGINE_VERSION,
                    "locked_at": now_iso,
                }
                proto_locks[mid] = lock_entry
                use_pp = lock_entry
                is_locked = True
                locked_at = now_iso
        elif not started and prev_lock and prev_lock.get("engine_version") != ENGINE_VERSION:
            # Drop stale pre-upgrade lock if match is unstarted and currently waiting for markets/data
            proto_locks.pop(mid, None)

        synth = res.get("synth") or {}
        p1x2 = ((synth.get("summary") or {}).get("prob_1x2") or {"home": 0.36, "draw": 0.28, "away": 0.36})
        max_1x2_pct = round(max(p1x2.values()) * 100.0, 1)
        t14_match = toto_by_pair.get((res["home"], res["away"]))

        ui_meta = {
            "proto_match_id": mid,
            "home_logo": res.get("home_logo") or dos.get("home_logo"),
            "away_logo": res.get("away_logo") or dos.get("away_logo"),
            "home_form": _form_wdl_ko(h_prof.get("form_str") or ""),
            "away_form": _form_wdl_ko(a_prof.get("form_str") or ""),
            "h_rank_html": f"{h_prof['rank']}위" if h_prof.get("rank") else "",
            "a_rank_html": f"{a_prof['rank']}위" if a_prof.get("rank") else "",
            "odd_h": pm.get("odd_h"),
            "odd_d": pm.get("odd_d"),
            "odd_a": pm.get("odd_a"),
            "handi_h": pm.get("handi_h"),
            "handi_d": pm.get("handi_d"),
            "handi_a": pm.get("handi_a"),
            "handi_base": pm.get("handi_base"),
            "handicap_markets": pm.get("handicap_markets") or [],
            "uo_under": pm.get("uo_under"),
            "uo_over": pm.get("uo_over"),
            "uo_base": pm.get("uo_base"),
            "totals_markets": pm.get("totals_markets") or [],
        }

        ko_iso = (
            datetime.fromtimestamp(float(kts), tz=KST).isoformat()
            if kts is not None
            else str(res.get("match_time") or "")
        )
        live_entry = ls_map.get(mid) or (ls_map.get(str(res.get("fixture_id"))) if res.get("fixture_id") else None)

        raw_pick_str = use_pp.get("raw_pick") if use_pp else None
        prob_pct = round(float(use_pp.get("model_prob") or 0.0) * 100.0, 1) if use_pp else 0.0
        odd_val = use_pp.get("decimal_odds") if use_pp else None
        reason_str = _strip_percent_tokens((use_pp.get("reason_ko") if use_pp else res.get("gate_reason")) or "")
        badge_str = _strip_percent_tokens((use_pp.get("stat_badge") if use_pp else res.get("lineup_badge")) or "")

        card = {
            "id": mid,
            "match_id": mid,
            "sample_id": int(res.get("fixture_id") or (int(mid) if mid.isdigit() else 0)),
            "api_fixture_id": res.get("fixture_id"),
            "fixture_id": res.get("fixture_id"),
            "league": res["league"],
            "home": res["home"],
            "away": res["away"],
            "time": ko_iso,
            "match_time": res.get("match_time") or pm.get("match_time") or "",
            "kickoff_ts": kts,
            "odds": {"h": pm.get("odd_h"), "d": pm.get("odd_d"), "a": pm.get("odd_a")},
            "handicap_markets": pm.get("handicap_markets") or [],
            "totals_markets": pm.get("totals_markets") or [],
            "prob_pick": raw_pick_str,
            "pick": raw_pick_str,
            "official_pick": raw_pick_str,
            "recommended_pick": raw_pick_str,
            "raw_pick": raw_pick_str,
            "prob": prob_pct,
            "prob_odd": odd_val,
            "odd": odd_val,
            "market_key": use_pp.get("market_key") if use_pp else None,
            "selection_side": use_pp.get("selection_side") if use_pp else None,
            "line": use_pp.get("line") if use_pp else None,
            "max_1x2_prob": max_1x2_pct,
            "prob_1x2": {k: round(v * 100.0, 1) for k, v in p1x2.items()},
            "lambda_home": synth.get("lambda_home"),
            "mu_away": synth.get("mu_away"),
            "expected_score": (synth.get("summary") or {}).get("expected_score"),
            "status": "SELECTED" if use_pp else gate_state,
            "pick_gate_state": gate_state,
            "pick_gate_reason": res.get("gate_reason"),
            "stat_badge": badge_str,
            "reason": reason_str,
            "analysis_reason": reason_str,
            "board_intent_ko": (res.get("board") or {}).get("intent_ko", ""),
            "domain_badges": synth.get("domain_badges") or [],
            "top3_rank": top3_rank_by_mid.get(mid),
            "toto14_pick": t14_match.get("pick") if t14_match else None,
            "toto14_prob": t14_match.get("prob") if t14_match else None,
            "locked_initial_pick": is_locked,
            "initial_pick_locked_at": locked_at,
            "lineup_verification_state": "CONFIRMED_XI" if lu_confirmed else "PREDICTED_XI",
            "lineup_verification_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
            "official_lineup_confirmed": lu_confirmed,
            "partial_lineup_confirmed": part_lu_confirmed,
            "sudden_lineup_alert": sudden_alert,
            "ui_display_meta": ui_meta,
            "home_team_id": h_prof.get("team_id"),
            "home_logo": ui_meta["home_logo"],
            "home_form": ui_meta["home_form"],
            "away_team_id": a_prof.get("team_id"),
            "away_logo": ui_meta["away_logo"],
            "away_form": ui_meta["away_form"],
            "live": live_entry,
            "tactical_summary": {
                "home_sot": h_prof.get("sot_for_pg"),
                "away_sot": a_prof.get("sot_for_pg"),
                "home_sot_against": h_prof.get("sot_against_pg"),
                "away_sot_against": a_prof.get("sot_against_pg"),
                "home_insidebox": h_prof.get("insidebox_for_pg"),
                "away_insidebox": a_prof.get("insidebox_for_pg"),
                "home_xg": h_prof.get("xg_for_pg"),
                "away_xg": a_prof.get("xg_for_pg"),
                "home_xga": h_prof.get("xg_against_pg"),
                "away_xga": a_prof.get("xg_against_pg"),
                "home_formation": h_prof.get("recent_formation"),
                "away_formation": a_prof.get("recent_formation"),
                "home_style": h_prof.get("tactical_style"),
                "away_style": a_prof.get("tactical_style"),
                "home_shift": h_prof.get("tactical_shift_note"),
                "away_shift": a_prof.get("tactical_shift_note"),
                "home_rest_days": h_prof.get("rest_days"),
                "away_rest_days": a_prof.get("rest_days"),
                "home_rotation": h_prof.get("rotation_count"),
                "away_rotation": a_prof.get("rotation_count"),
            },
        }
        proto_cards.append(card)
        if mid in top3_rank_by_mid and use_pp:
            t3_card = {**card, "top3_rank": top3_rank_by_mid[mid], "engine_version": ENGINE_VERSION, "locked_at": now_iso}
            top3_cards.append(t3_card)

    top3_cards.sort(key=lambda c: int(c.get("top3_rank") or 99))

    # Sync `top3_locks`: purge unstarted stale entries, preserve started entries for scorecard
    active_top3_mids = {str(c["id"]) for c in top3_cards}
    for k_t3 in list(top3_locks.keys()):
        v_t3 = top3_locks.get(k_t3)
        if not isinstance(v_t3, dict):
            top3_locks.pop(k_t3, None)
            continue
        if not _is_lock_started(v_t3, ref_now) and (k_t3 not in active_top3_mids or v_t3.get("engine_version") != ENGINE_VERSION):
            top3_locks.pop(k_t3, None)
    for tc in top3_cards:
        top3_locks[str(tc["id"])] = {
            "id": tc["id"],
            "match_id": tc["id"],
            "fixture_id": tc.get("fixture_id"),
            "home": tc["home"],
            "away": tc["away"],
            "league": tc["league"],
            "match_time": tc.get("match_time"),
            "kickoff_ts": tc.get("kickoff_ts"),
            "raw_pick": tc.get("raw_pick"),
            "decimal_odds": tc.get("odd"),
            "top3_rank": tc.get("top3_rank"),
            "stat_badge": tc.get("stat_badge"),
            "reason": tc.get("reason"),
            "engine_version": ENGINE_VERSION,
            "locked_at": now_iso,
        }

    # Smart Lock & Live Retention for Standalone Manager Picks (1~10, ZERO mesh, ZERO secondary sub-picks)
    upcoming_mgr_raw = list(round_result.get("owner_private_slate") or [])
    upcoming_mgr_mids = {str(mp["match_id"]) for mp in upcoming_mgr_raw}

    # Purge unstarted (`kickoff > ref_now`) locks that came from legacy engines or were superseded pre-kickoff
    for k_mg in list(mgr_locks.keys()):
        v_mg = mgr_locks.get(k_mg)
        if not isinstance(v_mg, dict):
            mgr_locks.pop(k_mg, None)
            continue
        if not _is_lock_started(v_mg, ref_now) and (
            k_mg not in upcoming_mgr_mids or v_mg.get("engine_version") != ENGINE_VERSION
        ):
            mgr_locks.pop(k_mg, None)

    owner_slate: List[Dict[str, Any]] = []
    picks_dict: Dict[str, Dict[str, Any]] = {}

    for mp in upcoming_mgr_raw:
        mid = str(mp["match_id"])
        dos = proto_dossiers.get(mid) or {}
        kts = mp.get("kickoff_ts")
        ko_iso = datetime.fromtimestamp(float(kts), tz=timezone.utc).isoformat() if kts else ""
        lu_confirmed = bool(dos.get("lineup_confirmed"))
        live_entry = ls_map.get(mid) or (ls_map.get(str(mp.get("fixture_id"))) if mp.get("fixture_id") else None)

        mgr_item = {
            "match_id": mid,
            "sample_id": int(mp.get("fixture_id") or (int(mid) if mid.isdigit() else 0)),
            "fixture_id": mp.get("fixture_id"),
            "home": mp["home"],
            "away": mp["away"],
            "match": f"{mp['home']} vs {mp['away']}",
            "league": mp["league"],
            "competition": mp["league"],
            "kickoff_at": ko_iso,
            "kickoff_timestamp": kts,
            "match_time": mp.get("match_time") or "",
            "home_logo": mp.get("home_logo"),
            "away_logo": mp.get("away_logo"),
            "market_key": mp["market_key"],
            "raw_pick": mp["raw_pick"],
            "label": mp["raw_pick"],
            "selection_side": mp["selection_side"],
            "line": mp.get("line"),
            "odd": mp["decimal_odds"],
            "decimal_odds": mp["decimal_odds"],
            "probability": 0.0,
            "calibrated_probability": mp.get("model_prob"),
            "market_reference_probability": mp.get("betman_fair_prob"),
            "market_edge": mp.get("edge_fair"),
            "conservative_ev": 1.0,
            "expected_roi_pct": 0.0,
            "overseas_value_verified": bool((dos.get("overseas") or {}).get("available")),
            "sniper_triggers": mp.get("triggers") or [],
            "sniper_effective_prob": mp.get("model_prob"),
            "conviction_score": mp.get("conviction_score"),
            "role_ko": mp.get("role_ko"),
            "secondary_honeypot": None,
            "locked_initial_pick": True,
            "initial_pick_locked_at": now_iso,
            "lineup_verification_state": "CONFIRMED_XI" if lu_confirmed else "PREDICTED_XI",
            "lineup_verification_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
            "official_lineup_confirmed": lu_confirmed,
            "rank": mp["owner_rank"],
            "owner_rank": mp["owner_rank"],
            "member_rank": mp["member_rank"],
            "stat_badge": _strip_percent_tokens(mp.get("stat_badge")),
            "reason": _strip_percent_tokens(mp.get("reason_ko")),
            "precision_reason_ko": _strip_percent_tokens(mp.get("reason_ko")),
            "domain_badges": ((dos.get("synth") or {}).get("domain_badges")) or [],
            "live": live_entry,
            "tier": "VIP_TOP2" if mp["owner_rank"] <= 2 else "OWNER_HONEYPOT",
            "status": "SELECTED",
            "engine_version": ENGINE_VERSION,
            "frozen_at": now_iso,
        }
        owner_slate.append(mgr_item)
        mgr_locks[mid] = mgr_item

    # Retain active IN-PLAY (live) Manager Picks locked under current engine so they don't vanish at kickoff!
    if len(owner_slate) < 10:
        inplay_locked: List[Dict[str, Any]] = []
        for mid_lk, v_lk in mgr_locks.items():
            if mid_lk in upcoming_mgr_mids or not isinstance(v_lk, dict):
                continue
            if v_lk.get("engine_version") != ENGINE_VERSION or mid_lk not in pm_by_id:
                continue
            kts_lk = v_lk.get("kickoff_timestamp") or parse_kst_timestamp(v_lk.get("match_time"))
            if kts_lk is None or not (0.0 <= (ref_now - float(kts_lk)) <= 4 * 3600):
                continue
            lv_lk = ls_map.get(mid_lk) or (ls_map.get(str(v_lk.get("fixture_id"))) if v_lk.get("fixture_id") else None)
            if lv_lk and lv_lk.get("final"):
                continue  # Finished matches move cleanly to Scorecard
            inplay_locked.append({**v_lk, "live": lv_lk, "secondary_honeypot": None})
        inplay_locked.sort(key=lambda x: float(x.get("conviction_score") or 0.0), reverse=True)
        for ip_it in inplay_locked:
            if len(owner_slate) >= 10:
                break
            owner_slate.append(ip_it)

    # Re-index ranks cleanly 1..N
    for idx_rk, item_m in enumerate(owner_slate, start=1):
        item_m["rank"] = idx_rk
        item_m["owner_rank"] = idx_rk
        item_m["member_rank"] = idx_rk
        item_m["tier"] = "VIP_TOP2" if idx_rk <= 2 else "OWNER_HONEYPOT"
        m_id_s = str(item_m["match_id"])
        picks_dict[f"owner_{m_id_s}"] = item_m
        picks_dict[m_id_s] = item_m

    locks["updated_at"] = now_iso

    # Toto14 Ticket Meta & Live Attachment
    t14_slate = []
    for r in (round_result.get("toto14_slate") or []):
        r_copy = dict(r)
        r_copy["reason_ko"] = _strip_percent_tokens(r_copy.get("reason_ko"))
        lv_t = ls_map.get(str(r_copy.get("id") or "")) or (
            ls_map.get(str(r_copy.get("fixture_id"))) if r_copy.get("fixture_id") else None
        )
        if lv_t:
            r_copy["live"] = lv_t
        t14_slate.append(r_copy)

    active_doubles = sum(1 for r in t14_slate if len(r.get("ticket_marks") or []) >= 2)
    comb_cnt = 1
    for r in t14_slate:
        comb_cnt *= max(1, len(r.get("ticket_marks") or ["승"]))
    t14_round_id = (
        t14_slate[0].get("round_id")
        if t14_slate
        else None
    )
    toto14_meta = {
        "total_games": len(t14_slate),
        "round_id": t14_round_id,
        "max_combinations": 16,
        "unit_price": 1000,
        "max_budget": 16000,
        "active_double_count": active_doubles if t14_slate else 0,
        "draw_quota_count": sum(1 for r in t14_slate if r.get("primary_mark") == "무"),
        "combination_count": comb_cnt if t14_slate else 0,
        "estimated_cost": (comb_cnt * 1000) if t14_slate else 0,
    }

    manager_payload = {
        "generated_at": now_iso,
        "engine_version": ENGINE_VERSION,
        "decision_source": ENGINE_VERSION,
        "owner_private_count": len(owner_slate),
        "paid_member_status": "SELECTED" if owner_slate else "PASS",
        "premium_member_count": len(owner_slate[:2]),
        "initial_picks_locked": True,
        "owner_private_slate": owner_slate,
        "paid_member_top1": owner_slate[0] if owner_slate else None,
        "premium_member_top2": owner_slate[:2],
        "six_ticket_guide": [],
        "picks": picks_dict,
    }

    dashboard_payload = {
        "source_meta": {
            "generated_at": now_iso,
            "engine_version": ENGINE_VERSION,
            "decision_source": ENGINE_VERSION,
            "betman_proto_count": len(betman_doc.get("proto_matches") or []),
            "display_proto_count": len(proto_cards),
            "proto_parity_ok": len(betman_doc.get("proto_matches") or []) == len(proto_cards),
            "betman_toto14_count": len(betman_doc.get("toto_14_matches") or []),
            "display_toto14_count": len(t14_slate),
            "toto14_parity_ok": len(betman_doc.get("toto_14_matches") or []) == len(t14_slate),
            "match_count": len(proto_cards),
            "toto14_round_id": t14_round_id,
            "initial_picks_locked": True,
        },
        "proto": proto_cards,
        "top3": top3_cards,
        "toto14": t14_slate,
        "toto14_meta": toto14_meta,
        "manager_product_mode": "DJ_PURE_FOOTBALL_LOGIC_V21",
        "manager_analyst_picks": owner_slate,
        "six_ticket_guide": [],
        "hybrid_tiers": {
            "owner_private": owner_slate,
            "paid_member_1": owner_slate[0] if owner_slate else None,
            "premium_member_2": owner_slate[:2],
            "proto_top3": top3_cards,
        },
    }
    return dashboard_payload, manager_payload, locks


# ---------------------------------------------------------------------------
# 4. SQLite Predictions Ledger Sync & Optional GitHub JSON Push
# ---------------------------------------------------------------------------
def sync_predictions_to_db(
    dashboard_payload: Dict[str, Any],
    manager_payload: Dict[str, Any],
    *,
    db_path: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> int:
    """Upsert active pre-kickoff Proto, Manager (`ev_pick`), and Toto14 picks into `ai_predictions.db`
    without EVER overwriting settled (`actual_result == 'FINISHED'`) records."""
    target_db = Path(db_path) if db_path else AI_PREDICTIONS_DB
    init_cache_db(target_db)
    ref_now = now_ts if now_ts is not None else time.time()
    mgr_by_mid = {str(x["match_id"]): x for x in (manager_payload.get("owner_private_slate") or [])}
    upserted = 0

    with connect_sqlite(target_db, readonly=False) as conn:
        settled_ids = {
            str(r["match_id"])
            for r in conn.execute(
                "SELECT match_id FROM predictions WHERE UPPER(COALESCE(actual_result, '')) = 'FINISHED'"
            ).fetchall()
        }
        existing_ids = {
            str(r["match_id"])
            for r in conn.execute("SELECT match_id FROM predictions").fetchall()
        }

        for card in (dashboard_payload.get("proto") or []):
            mid = str(card.get("id") or "").strip()
            prob_pick = card.get("prob_pick")
            if not mid or not prob_pick or mid in settled_ids:
                continue
            kts = card.get("kickoff_ts") or parse_kst_timestamp(card.get("match_time") or card.get("time"))
            if kts is not None and float(kts) <= ref_now and mid in existing_ids:
                # Match already kicked off and exists in DB -> keep pre-kickoff record frozen!
                continue

            mp = mgr_by_mid.get(mid)
            ev_pick = mp["raw_pick"] if mp else prob_pick
            ev_prob = float(mp.get("calibrated_probability") or 0.0) * 100.0 if mp else float(card.get("prob") or 0.0)
            odds = card.get("odds") or {}

            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    odd_h, odd_d, odd_a, ai_note, is_toto14,
                    api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    league = excluded.league,
                    prob_pick = excluded.prob_pick,
                    prob_pick_prob = excluded.prob_pick_prob,
                    ev_pick = excluded.ev_pick,
                    ev_pick_prob = excluded.ev_pick_prob,
                    odd_h = COALESCE(excluded.odd_h, predictions.odd_h),
                    odd_d = COALESCE(excluded.odd_d, predictions.odd_d),
                    odd_a = COALESCE(excluded.odd_a, predictions.odd_a),
                    ai_note = excluded.ai_note,
                    api_fixture_id = COALESCE(excluded.api_fixture_id, predictions.api_fixture_id),
                    match_time = excluded.match_time,
                    analysis_version = excluded.analysis_version
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) != 'FINISHED'
                """,
                (
                    mid,
                    card.get("league") or "축구",
                    card.get("home") or "",
                    card.get("away") or "",
                    prob_pick,
                    float(card.get("prob") or 0.0),
                    ev_pick,
                    ev_prob,
                    odds.get("h"),
                    odds.get("d"),
                    odds.get("a"),
                    _strip_percent_tokens(card.get("reason") or "")[:1000],
                    int(card.get("api_fixture_id") or 0),
                    str(card.get("match_time") or card.get("time") or ""),
                    ENGINE_VERSION,
                ),
            )
            upserted += 1

        for t_row in (dashboard_payload.get("toto14") or []):
            t_mid = str(t_row.get("id") or "").strip()
            if not t_mid or t_mid in settled_ids:
                continue
            if not t_mid.startswith("TOTO14_") and not t_mid.startswith("G011_"):
                t_mid = f"TOTO14_{t_mid}"
            kts_t = parse_kst_timestamp(t_row.get("time"))
            if kts_t is not None and kts_t <= ref_now and t_mid in existing_ids:
                continue
            t_pick = t_row.get("multi_pick_label") or t_row.get("primary_mark") or t_row.get("pick")
            if not t_pick:
                continue
            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    ai_note, is_toto14, api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    prob_pick = excluded.prob_pick,
                    prob_pick_prob = excluded.prob_pick_prob,
                    ev_pick = excluded.ev_pick,
                    ev_pick_prob = excluded.ev_pick_prob,
                    ai_note = excluded.ai_note,
                    api_fixture_id = COALESCE(excluded.api_fixture_id, predictions.api_fixture_id),
                    analysis_version = excluded.analysis_version
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) != 'FINISHED'
                """,
                (
                    t_mid,
                    t_row.get("league") or "축구 승무패",
                    t_row.get("home") or "",
                    t_row.get("away") or "",
                    str(t_row.get("pick") or f"일반 {t_row.get('primary_mark')}"),
                    float(t_row.get("prob") or 0.0),
                    str(t_pick),
                    float(t_row.get("multi_prob") or t_row.get("prob") or 0.0),
                    _strip_percent_tokens(t_row.get("reason_ko") or "")[:1000],
                    int(t_row.get("fixture_id") or 0),
                    str(t_row.get("time") or ""),
                    ENGINE_VERSION,
                ),
            )
            upserted += 1

        conn.commit()
    return upserted


def push_json_feeds_to_github_if_enabled() -> None:
    """Push `dashboard_data.json` & `manager_investment_picks.json` via GitHub Contents API only if enabled."""
    if os.getenv("DJ_DISABLE_GITHUB_PUSH", "1") == "1" or not GITHUB_TOKEN or not GITHUB_REPO:
        return
    headers_gh = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    for fp in (DASHBOARD_JSON_PATH, MANAGER_JSON_PATH):
        if not fp.is_file():
            continue
        api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{fp.name}"
        try:
            sha = None
            r_get = requests.get(api_url, headers=headers_gh, timeout=8)
            if r_get.status_code == 200:
                sha = r_get.json().get("sha")
            b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
            body: Dict[str, Any] = {
                "message": f"auto-sync {fp.name} ({datetime.now(KST).strftime('%m-%d %H:%M')})",
                "content": b64,
            }
            if sha:
                body["sha"] = sha
            requests.put(api_url, headers=headers_gh, json=body, timeout=12)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 5. Core Pipeline Cycles (`master`, 15s `live_score_tick`, `lineup_watch`, `score`)
# ---------------------------------------------------------------------------
def run_master_cycle(
    *,
    allow_network: bool = True,
    skip_betman_scrape: bool = False,
    betman_path: Optional[Path] = None,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Full Master Cycle: Scrape Betman -> Extract Full Evidence -> Run Pure Logic Brain -> Atomic Publish."""
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    bm_file = Path(betman_path) if betman_path else (base_dir / "betman_data.json")
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")

    if allow_network and not skip_betman_scrape and betman_path is None:
        betman_doc = collect_and_save_betman_data(bm_file)
    else:
        betman_doc = load_betman_data(bm_file)

    proto_matches = betman_doc.get("proto_matches") or []
    toto_matches = betman_doc.get("toto_14_matches") or []
    smap = load_clean_smart_mapping(
        base_dir / "smart_mapping.json" if (base_dir / "smart_mapping.json").is_file() else None
    )

    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    proto_dossiers: Dict[str, Dict[str, Any]] = {}
    toto_dossiers: Dict[str, Dict[str, Any]] = {}
    dossier_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}

    try:
        with RuntimeCacheStore(rt_file, pr_file) as store:
            for pm in proto_matches:
                mid = str(pm.get("id") or "")
                dos = extract_match_dossier(pm, store=store, client=client, smart_map=smap)
                proto_dossiers[mid] = dos
                dossier_by_pair[(str(pm.get("home") or ""), str(pm.get("away") or ""))] = dos

            for tm in toto_matches:
                tid = str(tm.get("id") or "")
                pair_k = (str(tm.get("home") or ""), str(tm.get("away") or ""))
                if pair_k in dossier_by_pair:
                    toto_dossiers[tid] = dossier_by_pair[pair_k]
                else:
                    toto_dossiers[tid] = extract_match_dossier(tm, store=store, client=client, smart_map=smap)
        quota_stat = client.get_quota_status()
    finally:
        client.close()

    round_res = analyze_full_round(
        proto_matches,
        proto_dossiers,
        toto_matches=toto_matches,
        toto_dossiers=toto_dossiers,
        now_ts=now_ts,
    )

    ls_path = base_dir / "live_scores.json"
    lk_path = base_dir / "locked_initial_picks.json"
    dash_payload, mgr_payload, updated_locks = apply_smart_locks_and_build_payloads(
        betman_doc,
        proto_dossiers,
        round_res,
        locks_path=lk_path,
        live_scores=read_json_safe(ls_path, {}),
        now_ts=now_ts,
    )
    dash_payload["source_meta"]["api_usage"] = quota_stat

    # Single atomic publish across all UI JSON targets
    atomic_write_json(lk_path, updated_locks)
    atomic_write_json(base_dir / "dashboard_data.json", dash_payload)
    atomic_write_json(base_dir / "hybrid_latest_dashboard.json", dash_payload)
    atomic_write_json(base_dir / "manager_investment_picks.json", mgr_payload)
    atomic_write_json(base_dir / "hybrid_latest_manager_picks.json", mgr_payload)
    atomic_write_json(base_dir / "hybrid_latest_toto14.json", dash_payload["toto14"])

    db_rows = sync_predictions_to_db(dash_payload, mgr_payload, db_path=pr_file, now_ts=now_ts)
    if out_dir is None:
        push_json_feeds_to_github_if_enabled()

    return {
        "proto_count": len(dash_payload["proto"]),
        "top3_count": len(dash_payload["top3"]),
        "manager_count": len(mgr_payload["owner_private_slate"]),
        "toto14_count": len(dash_payload["toto14"]),
        "db_upserted": db_rows,
        "api_usage": quota_stat,
    }


def _format_live_status_ko(status_short: str, elapsed: Optional[int], reg_score: Optional[str]) -> str:
    st_u = str(status_short or "").upper()
    if st_u in ("FT", "AET", "PEN"):
        return f"종료 ({reg_score or ''})".strip()
    if st_u == "HT":
        return "하프타임 (HT)"
    if st_u == "1H":
        return f"전반 {elapsed or 1}분 진행 중"
    if st_u == "2H":
        return f"후반 {elapsed or 46}분 진행 중"
    if st_u in ("ET", "BT", "P"):
        return f"연장/승부차기 ({st_u})"
    return f"{elapsed or 0}분 진행 중 ({st_u})"


def run_live_score_tick(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Ultra-lightweight 15-second live score poller covering Proto LIVE + Toto 14.

    - Skips matches already settled (`final == True`) in `live_scores.json` so zero API calls are wasted
      when no match is currently live.
    - Writes `live_scores.json` ONLY when a score, elapsed minute, or status actually changed.
    - Triggers immediate DB settlement (`run_score_cycle`) the instant any live match finishes!
    """
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")
    dash = read_json_safe(base_dir / "dashboard_data.json", {}) or {}
    ls_path = base_dir / "live_scores.json"
    prev_ls = read_json_safe(ls_path, {})
    if not isinstance(prev_ls, dict):
        prev_ls = {}

    now_ts = time.time()
    active_fids: List[int] = []
    fid_to_mids: Dict[int, List[str]] = {}

    all_tracked_cards = list(dash.get("proto") or []) + list(dash.get("toto14") or [])
    for c in all_tracked_cards:
        if not isinstance(c, dict):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        mid = str(c.get("id") or c.get("match_id") or "")
        if fid <= 0 or not mid:
            continue
        existing_s = prev_ls.get(mid) or prev_ls.get(str(fid))
        if isinstance(existing_s, dict) and existing_s.get("final") is True and existing_s.get("regulation_score"):
            if mid not in prev_ls:
                prev_ls[mid] = existing_s
            continue

        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        if kts is not None:
            mins_to_ko = (float(kts) - now_ts) / 60.0
            # Poll from 3 minutes before kickoff through 4.5 hours after kickoff until `final == True`
            if -270.0 <= mins_to_ko <= 3.0:
                if fid not in fid_to_mids:
                    active_fids.append(fid)
                if mid not in fid_to_mids.setdefault(fid, []):
                    fid_to_mids[fid].append(mid)

    if not active_fids:
        return {"polled_fixtures": 0, "changed_matches": 0, "newly_finished": 0}

    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    try:
        score_map = fetch_live_and_finished_scores(
            client,
            active_fids,
            ttl_override=12,
            use_live_feed_first=True,
        )
    finally:
        client.close()

    if not score_map:
        return {"polled_fixtures": len(active_fids), "changed_matches": 0, "newly_finished": 0}

    changed_matches = 0
    newly_finished = 0
    with _LIVE_SCORES_WRITE_LOCK:
        ls_doc = read_json_safe(ls_path, {})
        if not isinstance(ls_doc, dict):
            ls_doc = {}

        for fid, s_info in score_map.items():
            sc_fmt = (s_info.get("live_score") or "0:0").replace(":", " : ")
            ev_txt = _format_live_status_ko(
                s_info.get("status") or "",
                s_info.get("elapsed"),
                s_info.get("regulation_score"),
            )
            payload_s = {
                "fixture_id": fid,
                "score": sc_fmt,
                "status": s_info.get("status"),
                "elapsed": s_info.get("elapsed"),
                "is_live": bool(s_info.get("is_live")),
                "final": bool(s_info.get("final")),
                "regulation_home": s_info.get("regulation_home"),
                "regulation_away": s_info.get("regulation_away"),
                "regulation_score": s_info.get("regulation_score"),
                "event": ev_txt,
            }
            old_fid_entry = ls_doc.get(str(fid))
            was_final = bool(isinstance(old_fid_entry, dict) and old_fid_entry.get("final"))
            if payload_s["final"] and not was_final:
                newly_finished += 1
            if old_fid_entry != payload_s:
                ls_doc[str(fid)] = payload_s
            for m_id in fid_to_mids.get(fid, []):
                if ls_doc.get(m_id) != payload_s:
                    ls_doc[m_id] = payload_s
                    changed_matches += 1

        if changed_matches > 0 or newly_finished > 0:
            atomic_write_json(ls_path, ls_doc)

    # Settle DB immediately when any match finishes so Scorecard updates within 15 seconds!
    if newly_finished > 0:
        try:
            run_score_cycle(allow_network=False, runtime_db=rt_file, predictions_db=pr_file, out_dir=base_dir)
        except Exception:
            pass

    return {
        "polled_fixtures": len(active_fids),
        "changed_matches": changed_matches,
        "newly_finished": newly_finished,
    }


def run_lineup_window_check(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> int:
    """Check pre-kickoff matches (`T-70m ~ T-1m`) for newly released starting XIs & refresh analysis."""
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")
    dash = read_json_safe(base_dir / "dashboard_data.json", {}) or {}
    cards = dash.get("proto") or []

    now_ts = time.time()
    lineup_window_matches: List[Dict[str, Any]] = []
    for c in cards:
        if not isinstance(c, dict) or c.get("official_lineup_confirmed"):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        if fid > 0 and kts is not None:
            mins_to_ko = (float(kts) - now_ts) / 60.0
            if 1.0 <= mins_to_ko <= 70.0:
                lineup_window_matches.append(c)

    if not lineup_window_matches:
        return 0

    newly_confirmed = 0
    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    try:
        with RuntimeCacheStore(rt_file, pr_file) as store:
            for mc in lineup_window_matches:
                was_partial = bool(mc.get("partial_lineup_confirmed"))
                dos = extract_match_dossier(mc, store=store, client=client)
                if dos.get("lineup_confirmed") or (dos.get("partial_lineup_confirmed") and not was_partial):
                    newly_confirmed += 1
    finally:
        client.close()

    if newly_confirmed > 0:
        # Re-run master analysis with network allowed (skipping Betman HTML scrape for speed) so post-XI odds & rotation take effect!
        run_master_cycle(
            allow_network=allow_network,
            skip_betman_scrape=True,
            runtime_db=rt_file,
            predictions_db=pr_file,
            out_dir=base_dir,
        )
    return newly_confirmed


def run_live_cycle(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Combined CLI live cycle: runs 15s live score tick + pre-kickoff starting XI watcher."""
    tick_res = run_live_score_tick(
        allow_network=allow_network,
        runtime_db=runtime_db,
        predictions_db=predictions_db,
        out_dir=out_dir,
    )
    newly_confirmed = run_lineup_window_check(
        allow_network=allow_network,
        runtime_db=runtime_db,
        predictions_db=predictions_db,
        out_dir=out_dir,
    )
    return {
        "updated_scores": tick_res["changed_matches"],
        "polled_fixtures": tick_res["polled_fixtures"],
        "newly_finished": tick_res["newly_finished"],
        "newly_confirmed_lineups": newly_confirmed,
    }


def run_score_cycle(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Auto-Settle `PENDING` rows in `ai_predictions.db:predictions` strictly on 90m regulation scores."""
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")
    if not pr_file.is_file():
        return {"settled": 0, "checked": 0}

    ls_doc = read_json_safe(base_dir / "live_scores.json", {}) or {}
    now_ts = time.time()
    pending_rows: List[Dict[str, Any]] = []

    with connect_sqlite(pr_file, readonly=True) as conn:
        for r in conn.execute(
            """
            SELECT id, match_id, home_team, away_team, prob_pick, ev_pick,
                   api_fixture_id, match_time, is_toto14
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 160
            """
        ).fetchall():
            fid = int(r["api_fixture_id"] or 0)
            mid = str(r["match_id"] or "")
            ls_hit = ls_doc.get(mid) or (ls_doc.get(str(fid)) if fid > 0 else None)
            already_final_local = bool(isinstance(ls_hit, dict) and ls_hit.get("final") and ls_hit.get("regulation_score"))
            kts = parse_kst_timestamp(r["match_time"])
            if not already_final_local and kts is not None and (now_ts - kts) < 98 * 60:
                continue
            if fid > 0 or already_final_local:
                pending_rows.append(dict(r))

    if not pending_rows:
        return {"settled": 0, "checked": 0}

    scores_by_fid: Dict[int, Dict[str, Any]] = {}
    need_api_fids: List[int] = []

    for row in pending_rows:
        fid = int(row["api_fixture_id"] or 0)
        mid = str(row["match_id"] or "")
        ls_hit = ls_doc.get(mid) or (ls_doc.get(str(fid)) if fid > 0 else None)
        if isinstance(ls_hit, dict) and ls_hit.get("final") and ls_hit.get("regulation_score"):
            m_sc = re.match(r"^(\d+):(\d+)$", str(ls_hit["regulation_score"]).strip())
            if m_sc and fid > 0:
                scores_by_fid[fid] = {
                    "final": True,
                    "regulation_home": int(m_sc.group(1)),
                    "regulation_away": int(m_sc.group(2)),
                }
                continue
        if fid > 0:
            need_api_fids.append(fid)

    if need_api_fids and allow_network:
        client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
        try:
            fetched_map = fetch_live_and_finished_scores(
                client,
                need_api_fids,
                ttl_override=30,
                use_live_feed_first=False,
            )
            scores_by_fid.update(fetched_map)
        finally:
            client.close()

    settled_count = 0
    with connect_sqlite(pr_file, readonly=False) as wconn:
        for row in pending_rows:
            fid = int(row["api_fixture_id"] or 0)
            s_info = scores_by_fid.get(fid)
            if not s_info or not s_info.get("final"):
                continue
            rh = s_info.get("regulation_home")
            ra = s_info.get("regulation_away")
            if rh is None or ra is None:
                continue

            g_prob = grade_pick_label(row.get("prob_pick"), rh, ra)
            g_ev = grade_pick_label(row.get("ev_pick"), rh, ra)
            act_wdl = "HOME" if rh > ra else ("DRAW" if rh == ra else "AWAY")
            sc_str = f"{rh}:{ra}"
            pm_json = json.dumps(
                {
                    "settled_at": datetime.now(KST).isoformat(timespec="seconds"),
                    "regulation_score": sc_str,
                    "outcome_1x2": act_wdl,
                    "prob_pick_hit": g_prob,
                    "ev_pick_hit": g_ev,
                },
                ensure_ascii=False,
            )
            wconn.execute(
                """
                UPDATE predictions
                SET actual_score = ?,
                    actual_result = 'FINISHED',
                    is_correct_prob = ?,
                    is_correct_ev = ?,
                    postmortem_json = ?
                WHERE id = ?
                """,
                (sc_str, int(g_prob or 0), int(g_ev or 0), pm_json, int(row["id"])),
            )
            settled_count += 1
        wconn.commit()

    return {"settled": settled_count, "checked": len(pending_rows)}


# ---------------------------------------------------------------------------
# 6. Persistent 24h Multi-Threaded Scheduler (15s Live Thread + Master Loop)
# ---------------------------------------------------------------------------
def _live_score_daemon_loop(stop_event: threading.Event) -> None:
    """Dedicated background thread polling live scores every 15 seconds without ever blocking on Master."""
    while not stop_event.is_set():
        t0 = time.monotonic()
        try:
            res_t = run_live_score_tick(allow_network=True)
            update_collector_status(
                "live",
                "success",
                interval_sec=LIVE_INTERVAL_SEC,
                duration_seconds=round(time.monotonic() - t0, 2),
                summary=res_t,
            )
        except Exception as err:
            update_collector_status("live", "failed", last_error=f"{type(err).__name__}: {err}"[:300])
        elapsed = time.monotonic() - t0
        stop_event.wait(max(2.0, LIVE_INTERVAL_SEC - elapsed))


def run_scheduler() -> int:
    print(
        f"🚀 [D.J Collector v21] 24시간 실시간 스케줄러 가동 "
        f"(LIVE스코어={LIVE_INTERVAL_SEC}초 독립스레드 · 선발감시={LINEUP_INTERVAL_SEC}초 · "
        f"마스터분석={MASTER_INTERVAL_SEC//60}분 · 자동채점={SCORE_INTERVAL_SEC//60}분)",
        flush=True,
    )
    init_cache_db()
    stop_event = threading.Event()
    live_thread = threading.Thread(
        target=_live_score_daemon_loop,
        args=(stop_event,),
        name="dj-live-15s-poller",
        daemon=True,
    )
    live_thread.start()

    next_master = 0.0
    next_lineup = time.monotonic() + 20.0
    next_score = 0.0

    try:
        while True:
            now_m = time.monotonic()
            try:
                if not live_thread.is_alive():
                    live_thread = threading.Thread(
                        target=_live_score_daemon_loop,
                        args=(stop_event,),
                        name="dj-live-15s-poller",
                        daemon=True,
                    )
                    live_thread.start()

                if now_m >= next_master:
                    t0 = time.monotonic()
                    update_collector_status("master", "running")
                    res_m = run_master_cycle(allow_network=True)
                    dur = round(time.monotonic() - t0, 2)
                    update_collector_status("master", "success", duration_seconds=dur, summary=res_m)
                    print(
                        f"✅ [MASTER 완료 {dur}s] 프로토 {res_m['proto_count']} · TOP3 {res_m['top3_count']} · "
                        f"관리자픽 {res_m['manager_count']} · 승무패 {res_m['toto14_count']}",
                        flush=True,
                    )
                    next_master = time.monotonic() + MASTER_INTERVAL_SEC
                    next_lineup = time.monotonic() + LINEUP_INTERVAL_SEC

                if time.monotonic() >= next_lineup:
                    t0 = time.monotonic()
                    n_xi = run_lineup_window_check(allow_network=True)
                    update_collector_status(
                        "lineup",
                        "success",
                        duration_seconds=round(time.monotonic() - t0, 2),
                        newly_confirmed_lineups=n_xi,
                    )
                    if n_xi > 0:
                        print(f"⚡ [확정선발 즉시반영] {n_xi}경기 라인업 변동 재분석 완료", flush=True)
                    next_lineup = time.monotonic() + LINEUP_INTERVAL_SEC

                if time.monotonic() >= next_score:
                    t0 = time.monotonic()
                    res_s = run_score_cycle(allow_network=True)
                    update_collector_status(
                        "score",
                        "success",
                        duration_seconds=round(time.monotonic() - t0, 2),
                        summary=res_s,
                    )
                    if res_s["settled"] > 0:
                        print(f"🎯 [자동채점 완료] {res_s['settled']}경기 정규 90분 정산 반영", flush=True)
                    next_score = time.monotonic() + SCORE_INTERVAL_SEC

                update_collector_status("scheduler", "running")
                time.sleep(3)
            except KeyboardInterrupt:
                raise
            except Exception as err:
                err_msg = f"{type(err).__name__}: {err}"
                print(f"⚠️ 스케줄러 주기 오류(자동 복구 계속 실행): {err_msg}", flush=True)
                traceback.print_exc()
                update_collector_status("scheduler", "running", last_error=err_msg[:500])
                time.sleep(8)
    except KeyboardInterrupt:
        stop_event.set()
        update_collector_status("scheduler", "stopped")
        print("⏹️ 수집기 종료 신호 수신", flush=True)
        return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="D.J SPORTS ANALYTICS Collector v21 (15s Live)")
    parser.add_argument(
        "--mode",
        choices=(
            "scheduler", "master", "live", "score", "once",
            "team", "products", "recovery", "world", "backup", "learning",
        ),
        default="scheduler",
    )
    parser.add_argument("--offline", action="store_true", help="Run from local DB/JSON caches without HTTP calls.")
    args = parser.parse_args(argv)
    os.chdir(WORK_DIR)
    allow_net = not args.offline

    if args.mode == "scheduler":
        with job_file_lock("scheduler") as ok:
            if not ok:
                print("⏭️ 수집기 스케줄러가 이미 실행 중입니다.", flush=True)
                return 0
            return run_scheduler()

    if args.mode in ("master", "once", "team", "products", "world"):
        with job_file_lock("master") as ok:
            if not ok:
                return 0
            res = run_master_cycle(allow_network=allow_net)
            print(json.dumps(res, ensure_ascii=False))
            return 0

    if args.mode == "live":
        with job_file_lock("live") as ok:
            if not ok:
                return 0
            res = run_live_cycle(allow_network=allow_net)
            print(json.dumps(res, ensure_ascii=False))
            return 0

    if args.mode == "score":
        with job_file_lock("score") as ok:
            if not ok:
                return 0
            res = run_score_cycle(allow_network=allow_net)
            print(json.dumps(res, ensure_ascii=False))
            return 0

    if args.mode == "backup":
        sync_sh = Path("/opt/betman_ai/sync_to_persistent_data.sh")
        if sync_sh.is_file():
            subprocess.run(["bash", str(sync_sh)], check=False)
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

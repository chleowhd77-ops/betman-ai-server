#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Lightweight 24h Smart Collector, Single Publisher & Auto-Grader.

Clean modular replacement (File 5 of 8):
- Replaces the legacy 19,170-line `collector.py` + 4 overlapping sync scripts (`homepage_auto_sync.py`,
  `dj_ui_sync_v2.py`, `run_oneclick_analysis.py`, `fast_live_poller.py`) with ONE deterministic pipeline.
- Drop-in CLI compatibility with `betman-collector.service`:
  `python3 collector.py --mode scheduler` (also supports `master`, `live`, `score`, `once`).
- Smart Lock & Pre-Kickoff Lineup Revision:
  * NEVER locks a match while `gate_state` is `DATA_PENDING` or `MARKET_WAIT`.
  * Updates picks pre-kickoff if official starting XI (`confirmed_xi`) reveals heavy rotation or ace absence,
    then freezes 100% immutably at kickoff for transparent grading.
- Auto-Settlement Engine:
  * Settles finished matches strictly on 90-minute regulation time (`score.fulltime`), accurately grading
    `일반 승/무/패`, 3-way integer handicaps (`±1, ±2`), 2-way fractional handicaps (`±1.5, ±2.5, ±3.5`),
    Under/Over (`1.5~4.5`), and Toto14 double marks (`승+무`).
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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

MASTER_INTERVAL_SEC: int = max(300, int(os.getenv("DJ_MASTER_INTERVAL_SEC", "900")))   # 15 min
LIVE_INTERVAL_SEC: int = max(120, int(os.getenv("DJ_LIVE_INTERVAL_SEC", "240")))       # 4 min
SCORE_INTERVAL_SEC: int = max(180, int(os.getenv("DJ_SCORE_INTERVAL_SEC", "300")))     # 5 min


# ---------------------------------------------------------------------------
# 1. Process File-Lock & Collector Status Heartbeat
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


# ---------------------------------------------------------------------------
# 2. Pick Grader (Supports 1X2, 3-Way ±1/±2, 2-Way Fractional ±3.5, U/O, Toto14)
# ---------------------------------------------------------------------------
def grade_pick_label(pick_text: Optional[str], home_goals: int, away_goals: int) -> Optional[int]:
    """Return `1` (hit), `0` (miss), or `None` (void/ungradable) on 90-minute regulation score."""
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
    doc.setdefault("schema_version", "v5.0_clean_smart_locks")
    doc.setdefault("proto_locks", {})
    doc.setdefault("manager_locks", {})
    doc.setdefault("toto14_locks", {})
    return doc


def _form_wdl_ko(form_en: str) -> str:
    tr = {"W": "승", "D": "무", "L": "패"}
    chars = [tr[c] for c in str(form_en or "") if c in tr]
    return "-".join(chars[-5:])


def apply_smart_locks_and_build_payloads(
    betman_doc: Dict[str, Any],
    proto_dossiers: Dict[str, Dict[str, Any]],
    round_result: Dict[str, Any],
    *,
    locks_path: Optional[Path] = None,
    live_scores: Optional[Dict[str, Any]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Apply non-premature locks (allowing confirmed-XI rotation revisions pre-kickoff)
    and build homepage-ready `dashboard_payload`, `manager_payload`, and `updated_locks`."""
    ref_now = now_ts if now_ts is not None else time.time()
    now_iso = datetime.fromtimestamp(ref_now, tz=timezone.utc).isoformat()
    locks = _load_locks(locks_path)
    proto_locks: Dict[str, Dict[str, Any]] = locks["proto_locks"]
    mgr_locks: Dict[str, Dict[str, Any]] = locks["manager_locks"]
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

        sudden_alert: Optional[str] = None
        if lu_confirmed and (h_prof.get("heavy_rotation") or a_prof.get("heavy_rotation") or h_prof.get("ace_missing") or a_prof.get("ace_missing")):
            notes = []
            if h_prof.get("heavy_rotation"):
                notes.append(f"{res['home']} 선발 {h_prof.get('rotation_count')}명 로테이션")
            if a_prof.get("heavy_rotation"):
                notes.append(f"{res['away']} 선발 {a_prof.get('rotation_count')}명 로테이션")
            if h_prof.get("ace_missing"):
                notes.append(f"{res['home']} 핵심 주포 선발 제외")
            if a_prof.get("ace_missing"):
                notes.append(f"{res['away']} 핵심 주포 선발 제외")
            sudden_alert = "🚨 확정 선발 변동 감지: " + " · ".join(notes)

        # Smart Lock Rule for Proto Pick:
        # 1) Match already started -> keep locked pick frozen!
        # 2) Pre-kickoff + already locked -> keep locked UNLESS official lineup just confirmed!
        # 3) Never lock `DATA_PENDING` or `MARKET_WAIT`!
        cur_pp = res.get("proto_pick")
        prev_lock = proto_locks.get(mid)
        use_pp: Optional[Dict[str, Any]] = None
        is_locked = False
        locked_at: Optional[str] = None

        if started and prev_lock:
            use_pp = prev_lock
            is_locked = True
            locked_at = prev_lock.get("locked_at")
        elif cur_pp and res.get("gate_state") in ("READY", "T3H_1X2_ONLY"):
            if prev_lock and not (lu_confirmed and not prev_lock.get("lineup_confirmed")):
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
                    "lineup_confirmed": lu_confirmed,
                    "locked_at": now_iso,
                }
                proto_locks[mid] = lock_entry
                use_pp = lock_entry
                is_locked = True
                locked_at = now_iso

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
        reason_str = (use_pp.get("reason_ko") if use_pp else res.get("gate_reason")) or ""
        badge_str = (use_pp.get("stat_badge") if use_pp else res.get("lineup_badge")) or ""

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
            "status": "SELECTED" if use_pp else res.get("gate_state", "PENDING"),
            "pick_gate_state": res.get("gate_state"),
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
            "sudden_lineup_alert": sudden_alert,
            "ui_display_meta": ui_meta,
            "home_team_id": h_prof.get("team_id"),
            "home_logo": ui_meta["home_logo"],
            "home_form": ui_meta["home_form"],
            "away_team_id": a_prof.get("team_id"),
            "away_logo": ui_meta["away_logo"],
            "away_form": ui_meta["away_form"],
            "live": live_entry,
            # Real tactical & shooting summary for UI expander cards
            "tactical_summary": {
                "home_sot": h_prof.get("sot_for_pg"),
                "away_sot": a_prof.get("sot_for_pg"),
                "home_insidebox": h_prof.get("insidebox_for_pg"),
                "away_insidebox": a_prof.get("insidebox_for_pg"),
                "home_xg": h_prof.get("xg_for_pg"),
                "away_xg": a_prof.get("xg_for_pg"),
                "home_formation": h_prof.get("recent_formation"),
                "away_formation": a_prof.get("recent_formation"),
                "home_style": h_prof.get("tactical_style"),
                "away_style": a_prof.get("tactical_style"),
                "home_shift": h_prof.get("tactical_shift_note"),
                "away_shift": a_prof.get("tactical_shift_note"),
            },
        }
        proto_cards.append(card)
        if mid in top3_rank_by_mid and use_pp:
            top3_cards.append({**card, "top3_rank": top3_rank_by_mid[mid]})

    top3_cards.sort(key=lambda c: int(c.get("top3_rank") or 99))

    # Smart Lock & Formatting for Manager Honey-Pot Picks
    owner_slate: List[Dict[str, Any]] = []
    picks_dict: Dict[str, Dict[str, Any]] = {}
    for mp in (round_result.get("owner_private_slate") or []):
        mid = str(mp["match_id"])
        dos = proto_dossiers.get(mid) or {}
        kts = mp.get("kickoff_ts")
        ko_iso = datetime.fromtimestamp(float(kts), tz=timezone.utc).isoformat() if kts else ""
        lu_confirmed = bool(dos.get("lineup_confirmed"))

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
            "probability": round(float(mp["model_prob"]) * 100.0, 1),
            "calibrated_probability": mp["model_prob"],
            "market_reference_probability": mp.get("betman_fair_prob"),
            "market_edge": mp.get("edge_fair"),
            "conservative_ev": mp.get("true_ev"),
            "expected_roi_pct": round((float(mp.get("true_ev") or 1.0) - 1.0) * 100.0, 1),
            "overseas_value_verified": bool((dos.get("overseas") or {}).get("available")),
            "sniper_triggers": mp.get("triggers") or [],
            "sniper_effective_prob": mp["model_prob"],
            "conviction_score": mp.get("conviction_score"),
            "role_ko": mp.get("role_ko"),
            "secondary_honeypot": mp.get("secondary_honeypot"),
            "locked_initial_pick": True,
            "initial_pick_locked_at": now_iso,
            "lineup_verification_state": "CONFIRMED_XI" if lu_confirmed else "PREDICTED_XI",
            "lineup_verification_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
            "official_lineup_confirmed": lu_confirmed,
            "rank": mp["owner_rank"],
            "owner_rank": mp["owner_rank"],
            "member_rank": mp["member_rank"],
            "stat_badge": mp.get("stat_badge"),
            "reason": mp.get("reason_ko"),
            "precision_reason_ko": mp.get("reason_ko"),
            "domain_badges": ((dos.get("synth") or {}).get("domain_badges")) or [],
            "tier": "VIP_TOP2" if mp["owner_rank"] <= 2 else "OWNER_HONEYPOT",
            "status": "SELECTED",
            "engine_version": ENGINE_VERSION,
            "frozen_at": now_iso,
        }
        owner_slate.append(mgr_item)
        picks_dict[f"owner_{mid}"] = mgr_item
        picks_dict[mid] = mgr_item
        mgr_locks[mid] = mgr_item

    locks["updated_at"] = now_iso

    # Toto14 Ticket Meta
    t14_slate = round_result.get("toto14_slate") or []
    active_doubles = sum(1 for r in t14_slate if len(r.get("ticket_marks") or []) >= 2)
    comb_cnt = 1
    for r in t14_slate:
        comb_cnt *= max(1, len(r.get("ticket_marks") or ["승"]))
    t14_round_id = (
        t14_slate[0].get("round_id")
        if t14_slate
        else ((betman_doc.get("source_status") or {}).get("toto14") or {}).get("round_id")
    )
    toto14_meta = {
        "total_games": len(t14_slate),
        "round_id": t14_round_id,
        "max_combinations": 16,
        "unit_price": 1000,
        "max_budget": 16000,
        "active_double_count": active_doubles,
        "draw_quota_count": sum(1 for r in t14_slate if r.get("primary_mark") == "무"),
        "combination_count": comb_cnt,
        "estimated_cost": comb_cnt * 1000,
    }

    six_tickets = round_result.get("six_ticket_guide") or []
    manager_payload = {
        "generated_at": now_iso,
        "engine_version": ENGINE_VERSION,
        "decision_source": "dj_clean_logic_brain_v20",
        "owner_private_count": len(owner_slate),
        "paid_member_status": "SELECTED" if owner_slate else "PASS",
        "premium_member_count": len(owner_slate[:2]),
        "initial_picks_locked": True,
        "owner_private_slate": owner_slate,
        "paid_member_top1": owner_slate[0] if owner_slate else None,
        "premium_member_top2": owner_slate[:2],
        "six_ticket_guide": six_tickets,
        "picks": picks_dict,
    }

    dashboard_payload = {
        "source_meta": {
            "generated_at": now_iso,
            "engine_version": ENGINE_VERSION,
            "decision_source": "dj_clean_logic_brain_v20",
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
        "manager_product_mode": "DJ_CLEAN_V20_UNSUPPRESSED",
        "manager_analyst_picks": owner_slate,
        "six_ticket_guide": six_tickets,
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

        for card in (dashboard_payload.get("proto") or []):
            mid = str(card.get("id") or "").strip()
            prob_pick = card.get("prob_pick")
            if not mid or not prob_pick or mid in settled_ids:
                continue
            kts = parse_kst_timestamp(card.get("match_time") or card.get("time"))
            if kts is not None and kts <= ref_now and mid in {
                str(r[0]) for r in conn.execute("SELECT match_id FROM predictions WHERE match_id=?", (mid,)).fetchall()
            }:
                # Match already kicked off and exists in DB -> keep pre-kickoff record frozen!
                continue

            mp = mgr_by_mid.get(mid)
            ev_pick = mp["raw_pick"] if mp else prob_pick
            ev_prob = float(mp["probability"]) if mp else float(card.get("prob") or 0.0)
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
                    str(card.get("reason") or "")[:1000],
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
                    str(t_row.get("reason_ko") or "")[:1000],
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
# 5. Core Pipeline Cycles (`master`, `live`, `score`)
# ---------------------------------------------------------------------------
def run_master_cycle(
    *,
    allow_network: bool = True,
    betman_path: Optional[Path] = None,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Full Master Cycle: Scrape Betman -> Extract Bilateral Stats -> Run Logic Brain -> Single Atomic Publish."""
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    bm_file = Path(betman_path) if betman_path else (base_dir / "betman_data.json")
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")

    if allow_network and betman_path is None:
        betman_doc = collect_and_save_betman_data(bm_file)
    else:
        betman_doc = load_betman_data(bm_file)

    proto_matches = betman_doc.get("proto_matches") or []
    toto_matches = betman_doc.get("toto_14_matches") or []
    smap = load_clean_smart_mapping(base_dir / "smart_mapping.json" if (base_dir / "smart_mapping.json").is_file() else None)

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


def run_live_cycle(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Fast Live Score & Pre-Kickoff Official Lineup Window Watcher (`T-65m ~ T-10m`)."""
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else (base_dir / "ai_predictions.db")
    dash = read_json_safe(base_dir / "dashboard_data.json", {}) or {}
    cards = dash.get("proto") or []

    now_ts = time.time()
    active_fids: List[int] = []
    fid_to_mids: Dict[int, List[str]] = {}
    lineup_window_matches: List[Dict[str, Any]] = []

    for c in cards:
        if not isinstance(c, dict):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        mid = str(c.get("id") or "")
        kts = parse_kst_timestamp(c.get("match_time") or c.get("time"))
        if fid <= 0 or not mid:
            continue
        if kts is not None:
            mins_to_ko = (kts - now_ts) / 60.0
            # Live or finished within last 6 hours
            if -360.0 <= mins_to_ko <= 5.0:
                active_fids.append(fid)
                fid_to_mids.setdefault(fid, []).append(mid)
            # Pre-kickoff Official Lineup Window (`T-65m ~ T-8m`) if not yet confirmed
            elif 8.0 <= mins_to_ko <= 65.0 and not c.get("official_lineup_confirmed"):
                lineup_window_matches.append(c)

    ls_path = base_dir / "live_scores.json"
    ls_doc = read_json_safe(ls_path, {})
    if not isinstance(ls_doc, dict):
        ls_doc = {}

    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    newly_confirmed_lineups = 0
    updated_scores = 0
    try:
        if active_fids:
            score_map = fetch_live_and_finished_scores(client, active_fids)
            for fid, s_info in score_map.items():
                sc_fmt = (s_info.get("live_score") or "0:0").replace(":", " : ")
                ev_txt = (
                    f"종료 ({s_info.get('regulation_score')})"
                    if s_info.get("final")
                    else f"{s_info.get('elapsed') or 0}분 진행 중 ({s_info.get('status')})"
                )
                payload_s = {
                    "fixture_id": fid,
                    "score": sc_fmt,
                    "status": s_info.get("status"),
                    "elapsed": s_info.get("elapsed"),
                    "is_live": s_info.get("is_live"),
                    "final": s_info.get("final"),
                    "regulation_score": s_info.get("regulation_score"),
                    "event": ev_txt,
                }
                ls_doc[str(fid)] = payload_s
                for m_id in fid_to_mids.get(fid, []):
                    ls_doc[m_id] = payload_s
                    updated_scores += 1
            atomic_write_json(ls_path, ls_doc)

        if lineup_window_matches:
            with RuntimeCacheStore(rt_file, pr_file) as store:
                for mc in lineup_window_matches:
                    dos = extract_match_dossier(mc, store=store, client=client)
                    if dos.get("lineup_confirmed"):
                        newly_confirmed_lineups += 1
    finally:
        client.close()

    # Immediately refresh master analysis if new official lineups arrived!
    if newly_confirmed_lineups > 0:
        run_master_cycle(
            allow_network=False,
            runtime_db=rt_file,
            predictions_db=pr_file,
            out_dir=base_dir,
        )

    return {"updated_scores": updated_scores, "newly_confirmed_lineups": newly_confirmed_lineups}


def run_score_cycle(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
) -> Dict[str, Any]:
    """Auto-Settle `PENDING` rows in `ai_predictions.db:predictions` strictly on 90m regulation scores."""
    rt_file = Path(runtime_db) if runtime_db else API_RUNTIME_DB
    pr_file = Path(predictions_db) if predictions_db else AI_PREDICTIONS_DB
    if not pr_file.is_file():
        return {"settled": 0, "checked": 0}

    now_ts = time.time()
    pending_rows: List[Dict[str, Any]] = []
    with connect_sqlite(pr_file, readonly=True) as conn:
        for r in conn.execute(
            """
            SELECT id, match_id, home_team, away_team, prob_pick, ev_pick,
                   api_fixture_id, match_time, is_toto14
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 120
            """
        ).fetchall():
            kts = parse_kst_timestamp(r["match_time"])
            # Only check matches whose kickoff was at least 105 minutes ago (or unknown time with fixture_id)
            if kts is not None and (now_ts - kts) < 105 * 60:
                continue
            fid = int(r["api_fixture_id"] or 0)
            if fid > 0:
                pending_rows.append(dict(r))

    if not pending_rows:
        return {"settled": 0, "checked": 0}

    fids = [int(r["api_fixture_id"]) for r in pending_rows]
    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    try:
        scores_by_fid = fetch_live_and_finished_scores(client, fids)
    finally:
        client.close()

    settled_count = 0
    with connect_sqlite(pr_file, readonly=False) as wconn:
        for row in pending_rows:
            fid = int(row["api_fixture_id"])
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
# 6. Persistent 24h Scheduler Loop & CLI Entrypoint
# ---------------------------------------------------------------------------
def run_scheduler() -> int:
    print(
        f"🚀 [D.J Clean Collector v20] 24시간 스마트 스케줄러 가동 "
        f"(master={MASTER_INTERVAL_SEC//60}분 · live={LIVE_INTERVAL_SEC//60}분 · score={SCORE_INTERVAL_SEC//60}분)",
        flush=True,
    )
    init_cache_db()
    next_master = 0.0
    next_live = 0.0
    next_score = 0.0

    while True:
        now_m = time.monotonic()
        try:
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

            if now_m >= next_live:
                t0 = time.monotonic()
                res_l = run_live_cycle(allow_network=True)
                update_collector_status(
                    "live", "success",
                    duration_seconds=round(time.monotonic() - t0, 2),
                    summary=res_l,
                )
                next_live = time.monotonic() + LIVE_INTERVAL_SEC

            if now_m >= next_score:
                t0 = time.monotonic()
                res_s = run_score_cycle(allow_network=True)
                update_collector_status(
                    "score", "success",
                    duration_seconds=round(time.monotonic() - t0, 2),
                    summary=res_s,
                )
                if res_s["settled"] > 0:
                    print(f"🎯 [자동채점 완료] {res_s['settled']}경기 정산 반영", flush=True)
                next_score = time.monotonic() + SCORE_INTERVAL_SEC

            update_collector_status("scheduler", "running")
            time.sleep(5)
        except KeyboardInterrupt:
            update_collector_status("scheduler", "stopped")
            print("⏹️ 수집기 종료 신호 수신", flush=True)
            return 0
        except Exception as err:
            err_msg = f"{type(err).__name__}: {err}"
            print(f"⚠️ 스케줄러 주기 오류(자동 복구 계속 실행): {err_msg}", flush=True)
            traceback.print_exc()
            update_collector_status("scheduler", "running", last_error=err_msg[:500])
            time.sleep(10)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="D.J SPORTS ANALYTICS Clean Collector v20")
    parser.add_argument(
        "--mode",
        choices=(
            "scheduler", "master", "live", "score", "once",
            # Legacy mode names accepted gracefully for backward compatibility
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

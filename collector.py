#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — 15s Real-Time Live Poller, Permanent Initial-Pick Lock & 90m Auto-Grader.

Clean modular replacement (File 5 of 8 — v22 Clean Slate):
- completely isolated on clean v22 databases (`dj_v22_predictions.db`, `dj_v22_cache.db`) with `ensure_clean_version_slate()`.
  Zero legacy prediction-DB hardcoding, zero legacy hybrid JSON duplicates, zero legacy smart-mapping JSON,
  and zero legacy shell script hooks.
- Dedicated 15-second non-blocking Live Score Thread (`LIVE_INTERVAL_SEC = 15`):
  * Polls `/fixtures?live=all` (1 single API call) + finishing matches every 15 seconds independently
    of `master` cycles, updating `live_scores.json` and active feed `live` blocks atomically when score/minute/status changes.
  * The instant any match hits full-time (`FT` / `AET` / `PEN`), triggers immediate 90-minute regulation
    settlement into `dj_v22_predictions.db` (`predictions` + `manager_predictions`) AND prunes the finished match
    out of `dashboard_data.json` and `manager_investment_picks.json` so `프로토 LIVE` & `관리자픽` show ONLY upcoming & live matches.
- 60-second Pre-Kickoff Official Lineup Watcher (`T-70m ~ T-1m`):
  * Detects official starting XI (`confirmed_xi` / `partial_confirmed`) and updates real-time lineup alert badges
    without mutating already-published official picks.
- Permanent Initial-Pick Lock Lifecycle (`locked_initial_picks.json`):
  * Never locks `DATA_PENDING` or `MARKET_WAIT`.
  * Once the first official pick is published (`READY` / `T3H_1X2_ONLY`), freezes the pick, expected score grain,
    and causal reason permanently through pre-kickoff, live play, and 90-minute regulation grading.
  * Retains active upcoming & in-play (`LIVE`) Manager TOP 10 and TOP 3 picks on screen until full-time settlement.
- ZERO percentage symbols, probability-percent multiplications, EV/ROI fields, 6-ticket mesh, or sub-picks.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import json
import os
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import requests

import config as _cfg
from config import (
    AI_PREDICTIONS_DB,
    API_RUNTIME_DB,
    BASKETBALL_FORCE_OVERRIDE_LOGOS,
    DEFAULT_LOGO,
    GITHUB_REPO,
    GITHUB_TOKEN,
    KST,
    WORK_DIR,
    connect_sqlite,
    ensure_clean_version_slate,
    init_cache_db,
    is_placeholder_or_suspect_logo_url,
    load_clean_smart_mapping,
    make_club_crest_data_uri,
    normalize_alias_key,
    resolve_basketball_team_logo,
    resolve_team_logo,
    shared_dossier_cache_key,
    translate_basketball_team_name,
)
from basketball_brain import BASKETBALL_ENGINE_VERSION, analyze_basketball_full_round
from basketball_stats import (
    BasketballApiCache,
    FINISHED_STATUSES as BK_FINISHED_STATUSES,
    LIVE_STATUSES as BK_LIVE_STATUSES,
    _extract_score_parts as _extract_bk_score_parts,
    _load_smart_map as _load_bk_smart_map,
    build_basketball_round_dossiers,
    fetch_basketball_live_scores_by_dates,
    match_betman_game_to_api,
)
from logic_brain import ENGINE_VERSION, analyze_full_round
from market_collector import (
    BASKETBALL_BETMAN_DATA_PATH,
    BETMAN_DATA_PATH,
    atomic_write_json,
    collect_and_save_basketball_betman_data,
    collect_and_save_betman_data,
    load_basketball_betman_data,
    load_betman_data,
    parse_kst_kickoff,
    parse_kst_timestamp,
    read_json_safe,
)
from stats_extractor import (
    ApiSportsClient,
    RuntimeCacheStore,
    _effective_live_reserve_vault,
    extract_match_dossier,
    fetch_live_and_finished_scores,
    resolve_fixture_identity,
)

DASHBOARD_JSON_PATH: Path = WORK_DIR / "dashboard_data.json"
MANAGER_JSON_PATH: Path = WORK_DIR / "manager_investment_picks.json"
LOCKED_PICKS_PATH: Path = WORK_DIR / "locked_initial_picks.json"
LIVE_SCORES_PATH: Path = WORK_DIR / "live_scores.json"
COLLECTOR_STATUS_PATH: Path = WORK_DIR / "collector_status.json"
ACTIVE_PLAY_WINDOW_HOURS: float = 3.25
MAX_ARCHIVED_MANAGER_LOCKS: int = 250

BASKETBALL_DASHBOARD_JSON_PATH: Path = WORK_DIR / "basketball_dashboard.json"
BASKETBALL_MANAGER_JSON_PATH: Path = WORK_DIR / "basketball_manager_picks.json"
BASKETBALL_LOCKED_PICKS_PATH: Path = WORK_DIR / "basketball_locks.json"
BASKETBALL_LIVE_SCORES_PATH: Path = WORK_DIR / "basketball_live_scores.json"
BASKETBALL_PREDICTIONS_DB_PATH: Path = WORK_DIR / "basketball_predictions.db"
BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS: float = 3.5

MASTER_INTERVAL_SEC: int = max(180, int(os.getenv("DJ_MASTER_INTERVAL_SEC", "600")))   # 10 min full sync
LIVE_INTERVAL_SEC: int = max(10, int(os.getenv("DJ_LIVE_INTERVAL_SEC", "15")))         # 15 sec real-time live score
LINEUP_INTERVAL_SEC: int = max(30, int(os.getenv("DJ_LINEUP_INTERVAL_SEC", "60")))     # 60 sec pre-kickoff XI watcher
SCORE_INTERVAL_SEC: int = max(60, int(os.getenv("DJ_SCORE_INTERVAL_SEC", "120")))      # 2 min settlement sweep

LOGO_HEALTH_CACHE_PATH: Path = WORK_DIR / "logo_health_cache.json"
LOGO_OK_TTL_SEC: float = 14 * 86400.0
LOGO_BAD_TTL_SEC: float = 24 * 3600.0

_SUPPLEMENTAL_SOCCER_TEAM_MAP: Dict[str, str] = {
    "알칼디야": "Al-Khaldiya",
    "알칼리디야": "Al-Khaldiya",
    "B알칼디": "Al-Khaldiya",
    "쿠웨이SC": "Kuwait SC",
    "쿠웨이트SC": "Kuwait SC",
    "K쿠웨이": "Kuwait SC",
    "톨루카": "Toluca",
    "D톨루카": "Toluca",
}
for _sup_ko, _sup_en in _SUPPLEMENTAL_SOCCER_TEAM_MAP.items():
    _cfg.TEAM_NAME_MAP.setdefault(_sup_ko, _sup_en)
    _cfg.MANUAL_TEAM_MAP.setdefault(_sup_ko, _sup_en)
    _sup_nk = normalize_alias_key(_sup_ko)
    if _sup_nk:
        _cfg._NORMALIZED_TEAM_MAP.setdefault(_sup_nk, _sup_en)

_STATUS_WRITE_LOCK = threading.Lock()
_LIVE_SCORES_WRITE_LOCK = threading.Lock()
_FEED_PRUNE_LOCK = threading.Lock()
_BK_LIVE_SCORES_WRITE_LOCK = threading.Lock()
_BK_FEED_PRUNE_LOCK = threading.Lock()
_LOGO_HEALTH_LOCK = threading.Lock()


LOGO_TRANSIENT_TTL_SEC: float = 300.0


def _probe_single_remote_logo(url: str) -> Tuple[str, str]:
    """Probe remote crest URL: returns `'ok'`, `'bad'` (definitive 404/410/non-image), or `'transient'` (timeout/5xx)."""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=2.8,
            stream=True,
        )
        try:
            code = int(resp.status_code)
            if code in (400, 403, 404, 410):
                return url, "bad"
            if code != 200:
                return url, "transient"
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            chunk = next(resp.iter_content(512), b"")
            if len(chunk) < 64:
                return url, "bad"
            if ctype.startswith("image/"):
                return url, "ok"
            if chunk.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF")) or b"<svg" in chunk[:256].lower():
                return url, "ok"
            return url, "bad"
        finally:
            resp.close()
    except Exception:
        return url, "transient"


def _verify_remote_logo_urls(
    candidate_urls: Sequence[Any],
    *,
    cache_path: Optional[Path] = None,
    allow_network: bool = True,
) -> Dict[str, bool]:
    """Validate remote club logo URLs without blacklisting valid crests for 24h on transient timeouts."""
    target_cache = Path(cache_path) if cache_path else LOGO_HEALTH_CACHE_PATH
    now_ep = time.time()
    with _LOGO_HEALTH_LOCK:
        raw_cache = read_json_safe(target_cache, {})
        if not isinstance(raw_cache, dict):
            raw_cache = {}

    out_health: Dict[str, bool] = {}
    to_probe: List[str] = []
    seen_probe: set[str] = set()

    for raw_u in candidate_urls:
        u = str(raw_u or "").strip()
        if not (u.startswith("http://") or u.startswith("https://")):
            continue
        if is_placeholder_or_suspect_logo_url(u):
            out_health[u] = False
            continue
        entry = raw_cache.get(u)
        if isinstance(entry, dict) and isinstance(entry.get("ok"), bool):
            age = now_ep - float(entry.get("ts") or 0.0)
            is_transient = bool(entry.get("transient"))
            ttl = LOGO_TRANSIENT_TTL_SEC if is_transient else (LOGO_OK_TTL_SEC if entry["ok"] else LOGO_BAD_TTL_SEC)
            if age <= ttl:
                out_health[u] = bool(entry["ok"])
                continue
        if allow_network:
            if u not in seen_probe:
                seen_probe.add(u)
                to_probe.append(u)
        else:
            out_health[u] = True

    if to_probe:
        probed_states: Dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=min(8, len(to_probe))) as pool:
            for u_done, st_code in pool.map(_probe_single_remote_logo, to_probe):
                probed_states[u_done] = st_code
                out_health[u_done] = (st_code != "bad")
        with _LOGO_HEALTH_LOCK:
            latest_cache = read_json_safe(target_cache, {})
            if not isinstance(latest_cache, dict):
                latest_cache = {}
            for u_done, st_code in probed_states.items():
                if st_code == "ok":
                    latest_cache[u_done] = {"ok": True, "ts": round(now_ep, 1)}
                elif st_code == "bad":
                    latest_cache[u_done] = {"ok": False, "ts": round(now_ep, 1)}
                else:
                    prev_e = latest_cache.get(u_done)
                    keep_ok = bool(prev_e.get("ok", True)) if isinstance(prev_e, dict) else True
                    latest_cache[u_done] = {"ok": keep_ok, "transient": True, "ts": round(now_ep, 1)}
            if len(latest_cache) > 2500:
                sorted_items = sorted(
                    latest_cache.items(),
                    key=lambda kv: float(kv[1].get("ts") or 0.0) if isinstance(kv[1], dict) else 0.0,
                )
                latest_cache = dict(sorted_items[-2000:])
            try:
                atomic_write_json(target_cache, latest_cache)
            except Exception:
                pass

    return out_health


def _resolve_clean_soccer_logo(
    team_name: Any,
    raw_logo: Any,
    league_name: Any,
    team_id: Any,
    health_map: Dict[str, bool],
) -> str:
    t_str = str(team_name or "").strip()
    lg_str = str(league_name or "축구").strip()
    u = str(raw_logo or "").strip()
    if u.startswith("data:image/"):
        return u

    valid_api_logo: Optional[str] = None
    if (u.startswith("http://") or u.startswith("https://")) and not is_placeholder_or_suspect_logo_url(u):
        if health_map.get(u, True):
            valid_api_logo = u

    tid = int(team_id or 0) if str(team_id or "").isdigit() else 0
    safe_tid: Optional[int] = tid if tid > 0 else None
    if safe_tid is not None:
        tid_url = f"https://media.api-sports.io/football/teams/{safe_tid}.png"
        if health_map.get(tid_url) is False:
            safe_tid = None

    resolved = resolve_team_logo(t_str, team_id=safe_tid, api_logo=valid_api_logo, league_name=lg_str)
    if resolved.startswith("data:image/"):
        return resolved
    if (
        (resolved.startswith("http://") or resolved.startswith("https://"))
        and not is_placeholder_or_suspect_logo_url(resolved)
        and health_map.get(resolved, True)
    ):
        return resolved

    return make_club_crest_data_uri(
        (t_str[:6] if t_str else "CLUB"),
        (lg_str[:10] if lg_str else "FOOTBALL"),
        bg_top="#162033",
        bg_bot="#0B111E",
        accent="#D4AF37",
    )


def _resolve_clean_basketball_logo(
    team_name: Any,
    raw_logo: Any,
    league_name: Any,
    team_id: Any,
    health_map: Dict[str, bool],
) -> str:
    t_str = str(team_name or "").strip()
    lg_str = str(league_name or "농구").strip()
    nk = normalize_alias_key(t_str)
    en_nk = normalize_alias_key(translate_basketball_team_name(t_str, lg_str))
    for ck in (nk, en_nk):
        if ck and ck in BASKETBALL_FORCE_OVERRIDE_LOGOS:
            return BASKETBALL_FORCE_OVERRIDE_LOGOS[ck]

    u = str(raw_logo or "").strip()
    valid_api_logo: Optional[str] = None
    if u.startswith("data:image/"):
        valid_api_logo = u
    elif (u.startswith("http://") or u.startswith("https://")) and not is_placeholder_or_suspect_logo_url(u):
        if health_map.get(u, True):
            valid_api_logo = u

    tid = int(team_id or 0) if str(team_id or "").isdigit() else None
    return resolve_basketball_team_logo(t_str, team_id=tid, api_logo=valid_api_logo, league_name=lg_str)


def _sanitize_soccer_payload_logos(
    dash_payload: Dict[str, Any],
    mgr_payload: Dict[str, Any],
    locks_doc: Dict[str, Any],
    all_proto_cards: List[Dict[str, Any]],
    *,
    base_dir: Path,
    allow_network: bool = True,
) -> None:
    """Guarantee valid, non-404, non-default club crests across all Soccer Proto, TOP3, Manager & Toto14 items."""
    candidates: List[str] = []

    def _collect_from_item(it: Dict[str, Any]) -> None:
        um = it.get("ui_display_meta") if isinstance(it.get("ui_display_meta"), dict) else {}
        lg = str(it.get("league") or it.get("competition") or "축구")
        for side_nm, raw_u, tid in (
            (it.get("home"), it.get("home_logo") or um.get("home_logo"), it.get("home_team_id")),
            (it.get("away"), it.get("away_logo") or um.get("away_logo"), it.get("away_team_id")),
        ):
            if raw_u:
                candidates.append(str(raw_u))
            t_id = int(tid or 0) if str(tid or "").isdigit() else None
            st_u = resolve_team_logo(str(side_nm or ""), team_id=t_id, api_logo=None, league_name=lg)
            if st_u and st_u != DEFAULT_LOGO:
                candidates.append(st_u)

    all_buckets: List[Dict[str, Any]] = []
    for seq in (
        all_proto_cards,
        dash_payload.get("proto") or [],
        dash_payload.get("top3") or [],
        dash_payload.get("toto14") or [],
        dash_payload.get("manager_analyst_picks") or [],
        mgr_payload.get("owner_private_slate") or [],
        list((locks_doc.get("top3_locks") or {}).values()),
        list((locks_doc.get("manager_locks") or {}).values()),
        list((locks_doc.get("toto14_locks") or {}).values()),
    ):
        for rec in seq:
            if isinstance(rec, dict):
                all_buckets.append(rec)
                _collect_from_item(rec)

    health_map = _verify_remote_logo_urls(
        candidates,
        cache_path=base_dir / "logo_health_cache.json",
        allow_network=allow_network,
    )

    for rec in all_buckets:
        lg = str(rec.get("league") or rec.get("competition") or "축구")
        um = rec.get("ui_display_meta") if isinstance(rec.get("ui_display_meta"), dict) else None
        h_clean = _resolve_clean_soccer_logo(
            rec.get("home"),
            rec.get("home_logo") or (um.get("home_logo") if um else None),
            lg,
            rec.get("home_team_id"),
            health_map,
        )
        a_clean = _resolve_clean_soccer_logo(
            rec.get("away"),
            rec.get("away_logo") or (um.get("away_logo") if um else None),
            lg,
            rec.get("away_team_id"),
            health_map,
        )
        rec["home_logo"] = h_clean
        rec["away_logo"] = a_clean
        if um is not None:
            um["home_logo"] = h_clean
            um["away_logo"] = a_clean


def _sanitize_basketball_payload_logos(
    dash_payload: Dict[str, Any],
    mgr_payload: Dict[str, Any],
    locks_doc: Dict[str, Any],
    all_proto_cards: List[Dict[str, Any]],
    *,
    base_dir: Path,
    allow_network: bool = True,
) -> None:
    """Apply official KBL/WKBL/EASL overrides (`서울삼성`, `고양소노`, `아브라위`) & eliminate 404 broken icons."""
    candidates: List[str] = []
    all_buckets: List[Dict[str, Any]] = []
    for seq in (
        all_proto_cards,
        dash_payload.get("proto") or [],
        dash_payload.get("top3") or [],
        dash_payload.get("w5l14") or [],
        dash_payload.get("toto14") or [],
        dash_payload.get("manager_analyst_picks") or [],
        mgr_payload.get("owner_private_slate") or [],
        list((locks_doc.get("top3_locks") or {}).values()),
        list((locks_doc.get("manager_locks") or {}).values()),
        list((locks_doc.get("w5l14_locks") or {}).values()),
    ):
        for rec in seq:
            if not isinstance(rec, dict):
                continue
            all_buckets.append(rec)
            um = rec.get("ui_display_meta") if isinstance(rec.get("ui_display_meta"), dict) else {}
            for side_nm, raw_u in (
                (rec.get("home"), rec.get("home_logo") or um.get("home_logo")),
                (rec.get("away"), rec.get("away_logo") or um.get("away_logo")),
            ):
                nk = normalize_alias_key(side_nm)
                if nk in BASKETBALL_FORCE_OVERRIDE_LOGOS:
                    continue
                if raw_u:
                    candidates.append(str(raw_u))

    health_map = _verify_remote_logo_urls(
        candidates,
        cache_path=base_dir / "logo_health_cache.json",
        allow_network=allow_network,
    )

    for rec in all_buckets:
        lg = str(rec.get("league") or rec.get("competition") or "농구")
        um = rec.get("ui_display_meta") if isinstance(rec.get("ui_display_meta"), dict) else None
        h_clean = _resolve_clean_basketball_logo(
            rec.get("home"),
            rec.get("home_logo") or (um.get("home_logo") if um else None),
            lg,
            rec.get("home_team_id"),
            health_map,
        )
        a_clean = _resolve_clean_basketball_logo(
            rec.get("away"),
            rec.get("away_logo") or (um.get("away_logo") if um else None),
            lg,
            rec.get("away_team_id"),
            health_map,
        )
        rec["home_logo"] = h_clean
        rec["away_logo"] = a_clean
        if um is not None:
            um["home_logo"] = h_clean
            um["away_logo"] = a_clean


def _evict_stale_pending_dossiers_for_supplemental_teams(
    rt_file: Path,
    pr_file: Path,
    matches: Sequence[Dict[str, Any]],
) -> None:
    """Evict cached `DATA_PENDING` / unresolved identity entries from BOTH `general_cache` (`dj_v22_cache.db`) and `api_cache`."""
    sup_norms = {normalize_alias_key(k) for k in _SUPPLEMENTAL_SOCCER_TEAM_MAP}
    keys_to_clear: List[str] = []
    for m in (matches or []):
        if not isinstance(m, dict):
            continue
        hm = str(m.get("home") or "").strip()
        aw = str(m.get("away") or "").strip()
        if normalize_alias_key(hm) in sup_norms or normalize_alias_key(aw) in sup_norms:
            raw_t = str(m.get("match_time") or m.get("time") or "").strip()
            kts = parse_kst_timestamp(raw_t)
            dkey = shared_dossier_cache_key(hm, aw, kts, raw_t)
            keys_to_clear.append(dkey)
            keys_to_clear.append(f"fixture_ident_v22_{dkey}")
    if not keys_to_clear:
        return
    for db_cand in (rt_file, pr_file):
        if not db_cand.is_file():
            continue
        try:
            with connect_sqlite(db_cand, readonly=False) as conn:
                tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                for tbl in ("general_cache", "api_cache"):
                    if tbl not in tables:
                        continue
                    for ck in keys_to_clear:
                        row = conn.execute(f"SELECT cache_value FROM {tbl} WHERE cache_key = ?", (ck,)).fetchone()
                        if row and row[0]:
                            txt = str(row[0])
                            if '"DATA_PENDING"' in txt or '"fixture_id": null' in txt or '"fixture_id": 0' in txt:
                                conn.execute(f"DELETE FROM {tbl} WHERE cache_key = ?", (ck,))
                conn.commit()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 1. Path Resolvers, DB Table Helper, File-Lock & Collector Status Heartbeat
# ---------------------------------------------------------------------------
def _resolve_db_paths(
    out_dir: Optional[Path],
    runtime_db: Optional[Path],
    predictions_db: Optional[Path],
) -> Tuple[Path, Path, Path]:
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    if out_dir is None and runtime_db is None and predictions_db is None:
        ensure_clean_version_slate()
    rt_file = Path(runtime_db) if runtime_db else (
        API_RUNTIME_DB if out_dir is None else (base_dir / API_RUNTIME_DB.name)
    )
    pr_file = Path(predictions_db) if predictions_db else (
        AI_PREDICTIONS_DB if out_dir is None else (base_dir / AI_PREDICTIONS_DB.name)
    )
    return base_dir, rt_file, pr_file


def _ensure_manager_predictions_table(conn: Any) -> None:
    """Ensure dedicated `manager_predictions` ledger table exists in `dj_v22_predictions.db`."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS manager_predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL UNIQUE,
            owner_rank INTEGER DEFAULT 0,
            league TEXT DEFAULT '축구',
            home_team TEXT NOT NULL,
            away_team TEXT NOT NULL,
            raw_pick TEXT NOT NULL,
            decimal_odds REAL DEFAULT 0,
            market_key TEXT DEFAULT '',
            selection_side TEXT DEFAULT '',
            line REAL,
            score_grain TEXT DEFAULT '',
            expected_score TEXT DEFAULT '',
            role_ko TEXT DEFAULT '',
            stat_badge TEXT DEFAULT '',
            ai_note TEXT DEFAULT '',
            api_fixture_id INTEGER DEFAULT 0,
            match_time TEXT DEFAULT '',
            kickoff_ts REAL,
            analysis_version TEXT DEFAULT '',
            locked_at TEXT DEFAULT '',
            actual_score TEXT,
            actual_result TEXT DEFAULT 'PENDING',
            is_correct INTEGER,
            postmortem_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_mgr_predictions_result_id ON manager_predictions(actual_result, id DESC)"
    )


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


# ---------------------------------------------------------------------------
# 2. Pick Grader (1X2, 3-Way ±1/±2, 2-Way Fractional ±3.5, Multi-Line U/O, Toto14)
# ---------------------------------------------------------------------------
def grade_pick_label(pick_text: Optional[str], home_goals: int, away_goals: int) -> Optional[int]:
    """Return `1` (hit), `0` (miss), or `None` (void/push/ungradable) strictly on 90m regulation score."""
    s = str(pick_text or "").strip()
    if not s or s.upper() in ("PASS", "PENDING", "NONE", "-", "VOID", "CANCELLED"):
        return None
    hg, ag = int(home_goals), int(away_goals)

    # 1) Totals (`2.5 오버`, `3.5 언더`, `2.0 오버` push -> None)
    m_tot = re.search(r"(\d+(?:\.\d+)?)\s*(오버|언더)", s)
    if m_tot:
        ln = float(m_tot.group(1))
        side = m_tot.group(2)
        tot = hg + ag
        if abs(tot - ln) < 1e-9:
            return None
        return 1 if (tot > ln if side == "오버" else tot < ln) else 0

    # 2) Handicap (`홈 -1 핸디승`, `홈 -1 핸승`, `홈 -3.5 핸디승`, `홈 +1 핸디패`, `[-1.0] 핸디무`, `핸디 -1.0 무`, `H -1 승`)
    hc_val: Optional[float] = None
    hc_oc: Optional[str] = None
    m_hc = re.search(r"(?:\[([+-]?\d+(?:\.\d+)?)\]|([+-]?\d+(?:\.\d+)?))\s*(?:핸디캡|핸디|핸)\s*(승|무|패)", s)
    if m_hc:
        hc_val = float(m_hc.group(1) if m_hc.group(1) is not None else m_hc.group(2))
        hc_oc = m_hc.group(3)
    else:
        m_hc_alt = re.search(r"(?:핸디캡|핸디|핸|H)\s*([+-]?\d+(?:\.\d+)?)\s*(?:핸디캡|핸디|핸)?\s*(승|무|패)", s, flags=re.IGNORECASE)
        if m_hc_alt:
            hc_val = float(m_hc_alt.group(1))
            hc_oc = m_hc_alt.group(2)

    if hc_val is not None and hc_oc is not None:
        diff = (hg + hc_val) - ag
        is_frac = abs(hc_val - round(hc_val)) > 1e-9
        if is_frac:
            if hc_oc == "승":
                return 1 if diff > 0 else 0
            if hc_oc == "패":
                return 1 if diff < 0 else 0
            return None
        actual_hc = "승" if diff > 1e-9 else ("패" if diff < -1e-9 else "무")
        return 1 if hc_oc == actual_hc else 0

    # 3) Toto14 Double-Mark (`승+무`, `무+패`, `승+패`, `복수 승+무`)
    actual_wdl = "승" if hg > ag else ("무" if hg == ag else "패")
    if ("+" in s or "/" in s) and "핸" not in s:
        s_clean = s.replace("무승부", "무")
        marks = [mk for mk in ("승", "무", "패") if mk in s_clean]
        if marks:
            return 1 if actual_wdl in marks else 0

    # 4) Standard 1X2 (`일반 승`, `일반 무`, `일반 패`, `단통 승`, `무승부`, `홈승`, `원정승`, `승`, `무`, `패`)
    if s in ("무승부", "일반 무승부", "단통 무승부"):
        return 1 if actual_wdl == "무" else 0
    if s in ("홈승", "홈 승", "일반 홈승"):
        return 1 if actual_wdl == "승" else 0
    if s in ("원정승", "원정 승", "원정패", "일반 원정승"):
        return 1 if actual_wdl == "패" else 0
    for mk in ("승", "무", "패"):
        if f"일반 {mk}" in s or f"일반{mk}" in s or f"단통 {mk}" in s or f"단통{mk}" in s or s == mk:
            return 1 if actual_wdl == mk else 0
    return None


# ---------------------------------------------------------------------------
# 3. Round-Isolated Ledger Identity, Pre-Kickoff XI Sync & Permanent Kickoff Lock
# ---------------------------------------------------------------------------
MAX_ARCHIVED_PROTO_LOCKS: int = 500


def _load_locks(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or LOCKED_PICKS_PATH
    doc = read_json_safe(target, {})
    if not isinstance(doc, dict) or doc.get("schema_version") not in ("v22_pure_logic_locks", "v43_pure_logic_locks"):
        doc = {}
    doc["schema_version"] = "v43_pure_logic_locks"
    doc.setdefault("proto_locks", {})
    doc.setdefault("manager_locks", {})
    doc.setdefault("top3_locks", {})
    doc.setdefault("toto14_locks", {})
    return doc


def _form_wdl_ko(form_en: str) -> str:
    tr = {"W": "승", "D": "무", "L": "패"}
    chars = [tr[c] for c in str(form_en or "") if c in tr]
    return "-".join(chars[-5:])


def _extract_kst_ymd(match_time: Any, kickoff_ts: Optional[float] = None) -> str:
    if kickoff_ts is not None:
        try:
            return datetime.fromtimestamp(float(kickoff_ts), tz=KST).strftime("%y%m%d")
        except (TypeError, ValueError, OSError):
            pass
    dt = parse_kst_kickoff(match_time)
    return dt.strftime("%y%m%d") if dt is not None else ""


def _match_pair_day_key(
    home: Any,
    away: Any,
    match_time: Any = "",
    kickoff_ts: Optional[float] = None,
) -> Tuple[str, str, str]:
    """Date-aware normalized `(YYMMDD, home_norm, away_norm)` key preventing midweek-vs-weekend rematch collisions."""
    ymd = _extract_kst_ymd(match_time, kickoff_ts)
    return (ymd, normalize_alias_key(home), normalize_alias_key(away))


def _build_proto_ledger_id(
    mid: Any,
    home: Any,
    away: Any,
    *,
    match_time: Any = "",
    kickoff_ts: Optional[float] = None,
    round_id: Optional[str] = None,
    retained: bool = False,
    sport: str = "soccer",
) -> str:
    """Build round-isolated DB/lock key (`G101_<round>_<mid>` or `G101_<yymmdd>_<pair4>_<mid>`) while keeping UI `id` as 3-digit `mid`."""
    m_s = str(mid or "").strip()
    if not m_s:
        return ""
    if m_s.startswith(("G101_", "BK101_", "G011_", "TOTO14_", "BK_W5L_")):
        return m_s
    prefix = "BK101" if sport == "basketball" else "G101"
    hm = normalize_alias_key(home)
    aw = normalize_alias_key(away)
    ptag = hashlib.sha1(f"{hm}|{aw}".encode("utf-8")).hexdigest()[:4] if (hm or aw) else "0000"
    r_s = str(round_id or "").strip()
    if r_s and not retained:
        return f"{prefix}_{r_s}_{ptag}_{m_s}"
    ymd = _extract_kst_ymd(match_time, kickoff_ts)
    if ymd:
        return f"{prefix}_{ymd}_{ptag}_{m_s}"
    if hm or aw:
        return f"{prefix}_{ptag}_{m_s}"
    return m_s


def _is_same_fixture_record(
    rec: Dict[str, Any],
    home: Any,
    away: Any,
    kickoff_ts: Optional[float] = None,
    match_time: Any = "",
) -> bool:
    """Verify two records refer to the exact same fixture (blocks cross-round 3-digit game number collisions)."""
    r_hm = normalize_alias_key(rec.get("home") or rec.get("home_team"))
    r_aw = normalize_alias_key(rec.get("away") or rec.get("away_team"))
    c_hm = normalize_alias_key(home)
    c_aw = normalize_alias_key(away)
    if r_hm and c_hm and r_hm != c_hm:
        return False
    if r_aw and c_aw and r_aw != c_aw:
        return False
    r_kts = rec.get("kickoff_ts") or rec.get("kickoff_timestamp") or parse_kst_timestamp(
        rec.get("match_time") or rec.get("time") or rec.get("kickoff_at")
    )
    c_kts = kickoff_ts if kickoff_ts is not None else parse_kst_timestamp(match_time)
    if r_kts is not None and c_kts is not None:
        if abs(float(r_kts) - float(c_kts)) > 36 * 3600.0:
            return False
    return True


def _find_matching_lock_entry(
    lock_bucket: Dict[str, Dict[str, Any]],
    ledger_id: str,
    raw_mid: str,
    home: Any,
    away: Any,
    kickoff_ts: Optional[float],
    match_time: Any = "",
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Locate existing lock for a fixture across round-retention or sub-market ID shifts without ever colliding across teams."""
    if ledger_id and isinstance(lock_bucket.get(ledger_id), dict):
        cand = lock_bucket[ledger_id]
        if _is_same_fixture_record(cand, home, away, kickoff_ts, match_time):
            return ledger_id, cand
    if raw_mid and isinstance(lock_bucket.get(raw_mid), dict):
        cand_raw = lock_bucket[raw_mid]
        if _is_same_fixture_record(cand_raw, home, away, kickoff_ts, match_time):
            return raw_mid, cand_raw
    for k_ex, v_ex in lock_bucket.items():
        if not isinstance(v_ex, dict):
            continue
        if _is_same_fixture_record(v_ex, home, away, kickoff_ts, match_time):
            return k_ex, v_ex
    return None, None


def _resolve_live_entry(
    ls_map: Dict[str, Any],
    *,
    ledger_id: str = "",
    raw_mid: str = "",
    fid: Any = None,
    kts: Optional[float] = None,
    ref_now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Lookup live score entry safely without letting yesterday's finished 3-digit `raw_mid` poison a new round's game."""
    if ledger_id and isinstance(ls_map.get(ledger_id), dict):
        return ls_map[ledger_id]
    fid_int = int(fid or 0) if str(fid or "").isdigit() else 0
    if fid_int > 0 and isinstance(ls_map.get(str(fid_int)), dict):
        return ls_map[str(fid_int)]
    if raw_mid and isinstance(ls_map.get(raw_mid), dict):
        lv_raw = ls_map[raw_mid]
        lv_fid = int(lv_raw.get("fixture_id") or 0) if str(lv_raw.get("fixture_id") or "").isdigit() else 0
        if fid_int > 0 and lv_fid > 0 and fid_int != lv_fid:
            return None
        now_v = ref_now if ref_now is not None else time.time()
        if kts is not None and float(kts) > now_v + 600.0 and (lv_raw.get("final") or lv_raw.get("is_live")):
            if fid_int <= 0 or lv_fid != fid_int:
                return None
        return lv_raw
    return None


def _is_lock_started(lock_obj: Dict[str, Any], ref_now: float, live_entry: Optional[Dict[str, Any]] = None) -> bool:
    if isinstance(live_entry, dict) and (live_entry.get("is_live") or live_entry.get("final")):
        return True
    kts = lock_obj.get("kickoff_timestamp") or lock_obj.get("kickoff_ts")
    if kts is not None:
        try:
            return float(kts) <= ref_now
        except (TypeError, ValueError):
            pass
    parsed = parse_kst_timestamp(lock_obj.get("match_time") or lock_obj.get("kickoff_at") or lock_obj.get("time"))
    if parsed is not None:
        return parsed <= ref_now
    return False


def _build_sudden_lineup_alert(home_name: str, away_name: str, dos: Dict[str, Any]) -> Optional[str]:
    lu_confirmed = bool(dos.get("lineup_confirmed"))
    part_lu_confirmed = bool(dos.get("partial_lineup_confirmed"))
    if not (lu_confirmed or part_lu_confirmed):
        return None
    h_prof = dos.get("home") or {}
    a_prof = dos.get("away") or {}
    notes: List[str] = []
    if h_prof.get("heavy_rotation") or h_prof.get("moderate_rotation"):
        notes.append(f"{home_name} 선발 {h_prof.get('rotation_count')}명 교체")
    if a_prof.get("heavy_rotation") or a_prof.get("moderate_rotation"):
        notes.append(f"{away_name} 선발 {a_prof.get('rotation_count')}명 교체")
    if h_prof.get("ace_missing"):
        notes.append(f"{home_name} 핵심 주포 제외")
    if a_prof.get("ace_missing"):
        notes.append(f"{away_name} 핵심 주포 제외")
    if not notes:
        return None
    return "🚨 확정 선발 변동 반영: " + " · ".join(notes)


def _is_match_finished(
    mid: str,
    fid: Any,
    kts: Optional[float],
    ls_map: Dict[str, Any],
    settled_ids: set[str],
    ref_now: float,
    *,
    ledger_id: str = "",
    home: Any = "",
    away: Any = "",
    active_window_hours: float = ACTIVE_PLAY_WINDOW_HOURS,
) -> bool:
    """Return True if this EXACT match hit full-time, is settled in DB, or passed active play window."""
    if ledger_id and ledger_id in settled_ids:
        return True
    if home or away:
        pair_token = f"PAIR|{normalize_alias_key(home)}|{normalize_alias_key(away)}|{_extract_kst_ymd('', kts)}"
        if pair_token in settled_ids:
            return True
    if mid and mid in settled_ids:
        # Only honor bare 3-digit `mid` if `mid` is already a prefixed ledger key or match window has already started
        if mid.startswith(("G101_", "BK101_", "G011_", "TOTO14_", "BK_W5L_")) or (
            kts is not None and float(kts) <= ref_now and f"RAW_GUARD|{mid}" not in settled_ids
        ):
            return True
    lv = _resolve_live_entry(ls_map, ledger_id=ledger_id, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
    if isinstance(lv, dict) and lv.get("final") is True:
        return True
    if kts is not None and (ref_now - float(kts)) > active_window_hours * 3600.0:
        return True
    return False


def _load_settled_match_ids(pr_file: Path, *, table_only: Optional[str] = None) -> set[str]:
    """Load settled ledger IDs + date-scoped team-pair tokens (prevents bare 3-digit IDs from killing new rounds)."""
    if not pr_file.is_file():
        return set()
    out: set[str] = set()
    try:
        with connect_sqlite(pr_file, readonly=True) as conn:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            queries: List[str] = []
            if table_only in (None, "predictions") and "predictions" in tables:
                queries.append(
                    "SELECT match_id, home_team, away_team, match_time FROM predictions "
                    "WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')"
                )
            if table_only in (None, "manager_predictions") and "manager_predictions" in tables:
                queries.append(
                    "SELECT match_id, home_team, away_team, match_time FROM manager_predictions "
                    "WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')"
                )
            for q in queries:
                for r in conn.execute(q).fetchall():
                    m_id = str(r["match_id"] or "").strip()
                    if not m_id:
                        continue
                    if m_id.startswith(("G101_", "BK101_", "G011_", "TOTO14_", "BK_W5L_")):
                        out.add(m_id)
                    else:
                        # Legacy bare 3-digit row: guard with `RAW_GUARD|` so only exact `(home, away, YYMMDD)` pair matches!
                        out.add(m_id)
                        out.add(f"RAW_GUARD|{m_id}")
                    ymd = _extract_kst_ymd(r["match_time"])
                    hm = normalize_alias_key(r["home_team"])
                    aw = normalize_alias_key(r["away_team"])
                    if ymd and (hm or aw):
                        out.add(f"PAIR|{hm}|{aw}|{ymd}")
    except Exception:
        return out
    return out


def apply_smart_locks_and_build_payloads(
    betman_doc: Dict[str, Any],
    proto_dossiers: Dict[str, Dict[str, Any]],
    round_result: Dict[str, Any],
    *,
    toto_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    locks_path: Optional[Path] = None,
    live_scores: Optional[Dict[str, Any]] = None,
    settled_ids: Optional[set[str]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Apply round-isolated pre-kickoff XI sync & permanent kickoff locks, building active zero-percent UI payloads.

    - Never locks `DATA_PENDING`, `MARKET_WAIT`, `SALE_BLOCKED`, or preliminary `T3H_1X2_ONLY` (>3h pre-market).
    - Reflects official starting XI (`PREDICTED_XI -> CONFIRMED_XI`) before kickoff so late heavy rotations or missing aces
      never contradict the recommended pick, then freezes permanently from kickoff through LIVE play and 90m FT grading.
    - Immediately purges `SALE_BLOCKED` or pre-kickoff cancelled fixtures from active feeds and locks.
    """
    ref_now = now_ts if now_ts is not None else time.time()
    now_iso = datetime.fromtimestamp(ref_now, tz=timezone.utc).isoformat()
    locks = _load_locks(locks_path)
    proto_locks: Dict[str, Dict[str, Any]] = locks["proto_locks"]
    mgr_locks: Dict[str, Dict[str, Any]] = locks["manager_locks"]
    top3_locks: Dict[str, Dict[str, Any]] = locks["top3_locks"]
    toto14_locks: Dict[str, Dict[str, Any]] = locks["toto14_locks"]
    invalidated_ledger_ids: List[str] = list(locks.get("_invalidated_ledger_ids") or [])
    ls_map = live_scores if isinstance(live_scores, dict) else (read_json_safe(LIVE_SCORES_PATH, {}) or {})
    done_ids = settled_ids if settled_ids is not None else set()

    proto_round_id = str(((betman_doc.get("source_status") or {}).get("proto") or {}).get("round_id") or "").strip() or None

    # Bootstrap `mgr_locks` & `toto14_locks` from existing feeds if matching `ENGINE_VERSION`
    mgr_disk_path = (locks_path.parent / "manager_investment_picks.json") if locks_path else MANAGER_JSON_PATH
    existing_mgr_doc = read_json_safe(mgr_disk_path, {})
    if isinstance(existing_mgr_doc, dict) and existing_mgr_doc.get("engine_version") == ENGINE_VERSION:
        for boot_mp in (existing_mgr_doc.get("owner_private_slate") or []):
            if not isinstance(boot_mp, dict) or not boot_mp.get("raw_pick"):
                continue
            b_mid = str(boot_mp.get("match_id") or "").strip()
            b_kts = boot_mp.get("kickoff_timestamp") or boot_mp.get("kickoff_ts")
            b_lkey = str(boot_mp.get("ledger_id") or "").strip() or _build_proto_ledger_id(
                b_mid,
                boot_mp.get("home"),
                boot_mp.get("away"),
                match_time=boot_mp.get("match_time") or boot_mp.get("kickoff_at"),
                kickoff_ts=b_kts,
                round_id=proto_round_id,
                retained=True,
                sport="soccer",
            )
            ex_k, _ = _find_matching_lock_entry(
                mgr_locks, b_lkey, b_mid, boot_mp.get("home"), boot_mp.get("away"), b_kts, boot_mp.get("match_time")
            )
            if not ex_k and b_lkey:
                mgr_locks[b_lkey] = {**boot_mp, "ledger_id": b_lkey, "engine_version": ENGINE_VERSION}

    dash_disk_path = (locks_path.parent / "dashboard_data.json") if locks_path else DASHBOARD_JSON_PATH
    existing_dash_doc = read_json_safe(dash_disk_path, {})
    if isinstance(existing_dash_doc, dict) and (existing_dash_doc.get("source_meta") or {}).get("engine_version") == ENGINE_VERSION:
        for boot_p in (existing_dash_doc.get("proto") or []):
            if not isinstance(boot_p, dict) or not boot_p.get("locked_initial_pick"):
                continue
            bp_pick = str(boot_p.get("raw_pick") or boot_p.get("prob_pick") or boot_p.get("pick") or "").strip()
            if not bp_pick:
                continue
            bp_mid = str(boot_p.get("id") or boot_p.get("match_id") or "").strip()
            bp_kts = boot_p.get("kickoff_ts") or parse_kst_timestamp(boot_p.get("match_time") or boot_p.get("time"))
            bp_lkey = str(boot_p.get("ledger_id") or "").strip() or _build_proto_ledger_id(
                bp_mid,
                boot_p.get("home"),
                boot_p.get("away"),
                match_time=boot_p.get("match_time") or boot_p.get("time"),
                kickoff_ts=bp_kts,
                round_id=proto_round_id,
                retained=True,
                sport="soccer",
            )
            ex_pk, _ = _find_matching_lock_entry(
                proto_locks, bp_lkey, bp_mid, boot_p.get("home"), boot_p.get("away"), bp_kts, boot_p.get("match_time")
            )
            if not ex_pk and bp_lkey:
                proto_locks[bp_lkey] = {
                    "match_id": bp_mid,
                    "ledger_id": bp_lkey,
                    "fixture_id": boot_p.get("api_fixture_id") or boot_p.get("fixture_id"),
                    "home": boot_p.get("home"),
                    "away": boot_p.get("away"),
                    "competition": boot_p.get("league"),
                    "match_time": boot_p.get("match_time") or boot_p.get("time") or "",
                    "kickoff_ts": bp_kts,
                    "raw_pick": bp_pick,
                    "decimal_odds": boot_p.get("odd") or boot_p.get("prob_odd"),
                    "market_key": boot_p.get("market_key"),
                    "selection_side": boot_p.get("selection_side"),
                    "line": boot_p.get("line"),
                    "odds": boot_p.get("odds") or {},
                    "gate_state": "READY",
                    "score_grain": boot_p.get("score_grain"),
                    "expected_score": boot_p.get("expected_score"),
                    "stat_badge": boot_p.get("stat_badge"),
                    "reason_ko": boot_p.get("reason") or boot_p.get("analysis_reason") or "",
                    "lineup_confirmed": bool(boot_p.get("official_lineup_confirmed")),
                    "partial_lineup_confirmed": bool(boot_p.get("partial_lineup_confirmed")),
                    "engine_version": ENGINE_VERSION,
                    "locked_at": boot_p.get("initial_pick_locked_at") or now_iso,
                }

        for boot_t3 in (existing_dash_doc.get("top3") or []):
            if not isinstance(boot_t3, dict) or boot_t3.get("locked_initial_pick") is False:
                continue
            bt3_pick = str(boot_t3.get("raw_pick") or boot_t3.get("prob_pick") or boot_t3.get("pick") or "").strip()
            if not bt3_pick:
                continue
            bt3_mid = str(boot_t3.get("id") or boot_t3.get("match_id") or "").strip()
            bt3_kts = boot_t3.get("kickoff_ts") or parse_kst_timestamp(boot_t3.get("match_time") or boot_t3.get("time"))
            bt3_lkey = str(boot_t3.get("ledger_id") or "").strip() or _build_proto_ledger_id(
                bt3_mid,
                boot_t3.get("home"),
                boot_t3.get("away"),
                match_time=boot_t3.get("match_time") or boot_t3.get("time"),
                kickoff_ts=bt3_kts,
                round_id=proto_round_id,
                retained=True,
                sport="soccer",
            )
            if bt3_lkey and bt3_lkey not in top3_locks:
                top3_locks[bt3_lkey] = {
                    "id": bt3_mid,
                    "match_id": bt3_mid,
                    "ledger_id": bt3_lkey,
                    "fixture_id": boot_t3.get("api_fixture_id") or boot_t3.get("fixture_id"),
                    "home": boot_t3.get("home"),
                    "away": boot_t3.get("away"),
                    "league": boot_t3.get("league"),
                    "time": boot_t3.get("time"),
                    "match_time": boot_t3.get("match_time") or boot_t3.get("time") or "",
                    "kickoff_ts": bt3_kts,
                    "raw_pick": bt3_pick,
                    "decimal_odds": boot_t3.get("odd") or boot_t3.get("prob_odd"),
                    "score_grain": boot_t3.get("score_grain"),
                    "expected_score": boot_t3.get("expected_score"),
                    "top3_rank": int(boot_t3.get("top3_rank") or 99),
                    "stat_badge": boot_t3.get("stat_badge"),
                    "reason": boot_t3.get("reason") or "",
                    "official_lineup_confirmed": bool(boot_t3.get("official_lineup_confirmed")),
                    "partial_lineup_confirmed": bool(boot_t3.get("partial_lineup_confirmed")),
                    "engine_version": ENGINE_VERSION,
                    "locked_at": boot_t3.get("initial_pick_locked_at") or now_iso,
                }

        for idx_bt, boot_t14 in enumerate((existing_dash_doc.get("toto14") or []), start=1):
            if not isinstance(boot_t14, dict) or boot_t14.get("locked_initial_pick") is False:
                continue
            bt_key = str(boot_t14.get("id") or f"T14_{boot_t14.get('round_id')}_{boot_t14.get('game_no') or idx_bt}").strip()
            if bt_key and bt_key not in toto14_locks and boot_t14.get("primary_mark"):
                toto14_locks[bt_key] = {
                    **boot_t14,
                    "engine_version": ENGINE_VERSION,
                    "locked_at": boot_t14.get("initial_pick_locked_at") or now_iso,
                }

    # Purge any legacy-version locks
    for lk_bucket in (proto_locks, mgr_locks, top3_locks, toto14_locks):
        for k_old in list(lk_bucket.keys()):
            v_old = lk_bucket.get(k_old)
            if not isinstance(v_old, dict) or v_old.get("engine_version") != ENGINE_VERSION:
                lk_bucket.pop(k_old, None)

    pm_by_id = {str(m.get("id") or ""): m for m in (betman_doc.get("proto_matches") or []) if isinstance(m, dict)}

    # Date-aware dossier index so midweek cup vs weekend league rematches NEVER cross-contaminate!
    proto_dos_by_day_pair: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    proto_dos_by_pair_only: Dict[Tuple[str, str], List[Tuple[Optional[float], Dict[str, Any]]]] = {}
    for mid_pd, d_pd in (proto_dossiers or {}).items():
        if not isinstance(d_pd, dict):
            continue
        pm_pd = pm_by_id.get(str(mid_pd)) or {}
        kts_pd = d_pd.get("kickoff_ts") or parse_kst_timestamp(pm_pd.get("match_time") or pm_pd.get("time"))
        dp_key = _match_pair_day_key(
            d_pd.get("home_ko") or pm_pd.get("home"),
            d_pd.get("away_ko") or pm_pd.get("away"),
            pm_pd.get("match_time") or pm_pd.get("time"),
            kts_pd,
        )
        proto_dos_by_day_pair[dp_key] = d_pd
        proto_dos_by_pair_only.setdefault((dp_key[1], dp_key[2]), []).append((kts_pd, d_pd))

    def _lookup_proto_dos_for_toto(t_row: Dict[str, Any]) -> Dict[str, Any]:
        t_kts = parse_kst_timestamp(t_row.get("match_time") or t_row.get("time"))
        dp_k = _match_pair_day_key(t_row.get("home"), t_row.get("away"), t_row.get("match_time") or t_row.get("time"), t_kts)
        if dp_k in proto_dos_by_day_pair:
            return proto_dos_by_day_pair[dp_k]
        cands = proto_dos_by_pair_only.get((dp_k[1], dp_k[2])) or []
        if len(cands) == 1:
            c_kts, c_dos = cands[0]
            if t_kts is None or c_kts is None or abs(float(t_kts) - float(c_kts)) <= 36 * 3600.0:
                return c_dos
        return {}

    # --- Toto 14 Lock (Never locks DATA_PENDING; refreshes unstarted Confirmed XI upgrade; freezes at kickoff!) ---
    t14_raw_rows = [r for r in (round_result.get("toto14_slate") or []) if isinstance(r, dict)]
    t14_round_id = t14_raw_rows[0].get("round_id") if t14_raw_rows else None
    if t14_round_id is not None:
        for k_tr in list(toto14_locks.keys()):
            v_tr = toto14_locks.get(k_tr)
            if isinstance(v_tr, dict) and v_tr.get("round_id") not in (None, "", t14_round_id):
                toto14_locks.pop(k_tr, None)

    # First determine which Toto 14 games are locked as-is vs newly locked/upgraded due to pre-kickoff Confirmed XI
    kept_t14_locks: Dict[str, Dict[str, Any]] = {}
    used_swing_ranks: set[int] = set()
    for idx_t, r_raw in enumerate(t14_raw_rows, start=1):
        tid_raw = str(r_raw.get("id") or "").strip()
        tid_k = tid_raw or f"T14_{t14_round_id}_{r_raw.get('game_no') or idx_t}"
        prev_tlk = toto14_locks.get(tid_k)
        if not (isinstance(prev_tlk, dict) and prev_tlk.get("primary_mark")):
            continue
        t_dos = (((toto_dossiers or {}).get(tid_raw) if tid_raw else None) or _lookup_proto_dos_for_toto(r_raw) or {})
        t_kts = parse_kst_timestamp(r_raw.get("match_time") or r_raw.get("time"))
        lv_t = _resolve_live_entry(ls_map, ledger_id=tid_k, raw_mid=tid_raw, fid=r_raw.get("fixture_id") or prev_tlk.get("fixture_id"), kts=t_kts, ref_now=ref_now)
        t_started = _is_lock_started({"kickoff_ts": t_kts, "match_time": r_raw.get("time")}, ref_now, lv_t)
        prev_lu_r = 2 if prev_tlk.get("lineup_confirmed") else (1 if prev_tlk.get("partial_lineup_confirmed") else 0)
        cur_lu_r = 2 if t_dos.get("lineup_confirmed") else (1 if t_dos.get("partial_lineup_confirmed") else 0)
        if not t_started and cur_lu_r > prev_lu_r and str(t_dos.get("data_state") or "READY") != "DATA_PENDING" and r_raw.get("primary_mark"):
            # Pre-kickoff official XI arrived: allow this unstarted game to refresh from latest 5-stage analysis!
            continue
        kept_t14_locks[tid_k] = prev_tlk
        srk_old = int(prev_tlk.get("swing_rank") or 0)
        if 1 <= srk_old <= 3:
            used_swing_ranks.add(srk_old)

    t14_slate: List[Dict[str, Any]] = []
    for idx_t, r in enumerate(t14_raw_rows, start=1):
        r_copy = dict(r)
        tid_raw = str(r_copy.get("id") or "").strip()
        tid_k = tid_raw or f"T14_{t14_round_id}_{r_copy.get('game_no') or idx_t}"
        t_dos = (((toto_dossiers or {}).get(tid_raw) if tid_raw else None) or _lookup_proto_dos_for_toto(r_copy) or {})
        t_data_state = str(t_dos.get("data_state") or "READY")
        prev_tlk = kept_t14_locks.get(tid_k)
        was_upgraded_xi = bool(tid_k in toto14_locks and tid_k not in kept_t14_locks)

        if prev_tlk and prev_tlk.get("primary_mark"):
            if not prev_tlk.get("fixture_id") and r_copy.get("fixture_id"):
                prev_tlk["fixture_id"] = r_copy["fixture_id"]
            for fk in (
                "primary_mark",
                "is_pillar",
                "swing_rank",
                "candidate_multi_marks",
                "candidate_multi_label",
                "ticket_marks",
                "pick",
                "multi_pick_label",
                "expected_score",
                "stat_badge",
                "reason_ko",
            ):
                if fk in prev_tlk:
                    r_copy[fk] = prev_tlk[fk]
            r_copy["fixture_id"] = r_copy.get("fixture_id") or prev_tlk.get("fixture_id")
            r_copy["home_logo"] = r_copy.get("home_logo") or prev_tlk.get("home_logo") or t_dos.get("home_logo")
            r_copy["away_logo"] = r_copy.get("away_logo") or prev_tlk.get("away_logo") or t_dos.get("away_logo")
            r_copy["lineup_badge"] = t_dos.get("lineup_badge") or r_copy.get("lineup_badge") or prev_tlk.get("lineup_badge")
            r_copy["locked_initial_pick"] = True
            r_copy["initial_pick_locked_at"] = prev_tlk.get("locked_at") or now_iso
            r_copy["_pre_ko_refreshed"] = False
        elif t_data_state != "DATA_PENDING" and r_copy.get("primary_mark"):
            srk_cur = int(r_copy.get("swing_rank") or 0)
            if srk_cur > 0:
                if srk_cur in used_swing_ranks or srk_cur > 3:
                    avail_slots = [s for s in (1, 2, 3) if s not in used_swing_ranks]
                    srk_cur = avail_slots[0] if avail_slots else 0
                if 1 <= srk_cur <= 3:
                    used_swing_ranks.add(srk_cur)
                    r_copy["swing_rank"] = srk_cur
                    c_marks = list(r_copy.get("candidate_multi_marks") or [r_copy["primary_mark"]])
                    c_lbl = "+".join(c_marks)
                    r_copy["candidate_multi_label"] = c_lbl
                    if srk_cur <= 2:
                        r_copy["ticket_marks"] = c_marks
                        r_copy["multi_pick_label"] = c_lbl
                    else:
                        r_copy["ticket_marks"] = [r_copy["primary_mark"]]
                        r_copy["multi_pick_label"] = r_copy["primary_mark"]
                else:
                    r_copy["swing_rank"] = 0
                    r_copy["candidate_multi_marks"] = [r_copy["primary_mark"]]
                    r_copy["candidate_multi_label"] = r_copy["primary_mark"]
                    r_copy["ticket_marks"] = [r_copy["primary_mark"]]
                    r_copy["multi_pick_label"] = r_copy["primary_mark"]

            r_copy["locked_initial_pick"] = True
            r_copy["initial_pick_locked_at"] = now_iso
            r_copy["_pre_ko_refreshed"] = was_upgraded_xi
            toto14_locks[tid_k] = {
                **{k: v for k, v in r_copy.items() if k not in ("live", "_pre_ko_refreshed")},
                "lineup_confirmed": bool(t_dos.get("lineup_confirmed")),
                "partial_lineup_confirmed": bool(t_dos.get("partial_lineup_confirmed")),
                "engine_version": ENGINE_VERSION,
                "locked_at": now_iso,
            }
        else:
            r_copy["locked_initial_pick"] = False
            r_copy["initial_pick_locked_at"] = None
            r_copy["_pre_ko_refreshed"] = False

        t_kts_lv = parse_kst_timestamp(r_copy.get("match_time") or r_copy.get("time"))
        lv_t = _resolve_live_entry(
            ls_map,
            ledger_id=tid_k,
            raw_mid=tid_raw,
            fid=r_copy.get("fixture_id"),
            kts=t_kts_lv,
            ref_now=ref_now,
        )
        if lv_t:
            r_copy["live"] = lv_t
        t14_slate.append(r_copy)

    toto_by_day_pair = {
        _match_pair_day_key(t.get("home"), t.get("away"), t.get("match_time") or t.get("time")): t
        for t in t14_slate
    }

    # Map each Proto result to its collision-free `ledger_id`
    lkey_by_mid: Dict[str, str] = {}
    res_by_lkey: Dict[str, Dict[str, Any]] = {}
    pm_by_lkey: Dict[str, Dict[str, Any]] = {}
    dos_by_lkey: Dict[str, Dict[str, Any]] = {}

    for res in (round_result.get("proto_results") or []):
        mid = str(res["match_id"])
        pm = pm_by_id.get(mid) or {}
        kts = res.get("kickoff_ts")
        mtime = res.get("match_time") or pm.get("match_time") or pm.get("time") or ""
        cand_lkey = _build_proto_ledger_id(
            mid,
            res["home"],
            res["away"],
            match_time=mtime,
            kickoff_ts=kts,
            round_id=proto_round_id,
            retained=bool(pm.get("retained_from_last_good")),
            sport="soccer",
        )
        ex_pk, ex_pv = _find_matching_lock_entry(proto_locks, cand_lkey, mid, res["home"], res["away"], kts, mtime)
        if ex_pk and ex_pv and str(ex_pv.get("ledger_id") or "").startswith("G101_"):
            lkey = str(ex_pv["ledger_id"])
            if ex_pk != lkey:
                proto_locks[lkey] = proto_locks.pop(ex_pk)
        elif ex_pk and ex_pk != cand_lkey:
            proto_locks[cand_lkey] = proto_locks.pop(ex_pk)
            proto_locks[cand_lkey]["ledger_id"] = cand_lkey
            lkey = cand_lkey
        else:
            lkey = cand_lkey

        lkey_by_mid[mid] = lkey
        res_by_lkey[lkey] = res
        pm_by_lkey[lkey] = pm
        dos_by_lkey[lkey] = proto_dossiers.get(mid) or {}

    top3_rank_by_lkey = {
        lkey_by_mid[str(t["match_id"])]: int(t["top_rank"])
        for t in (round_result.get("proto_top3") or [])
        if str(t.get("match_id") or "") in lkey_by_mid
    }

    all_proto_cards: List[Dict[str, Any]] = []
    active_proto_cards: List[Dict[str, Any]] = []
    active_card_by_lkey: Dict[str, Dict[str, Any]] = {}

    for res in (round_result.get("proto_results") or []):
        mid = str(res["match_id"])
        lkey = lkey_by_mid[mid]
        pm = pm_by_id.get(mid) or {}
        dos = proto_dossiers.get(mid) or {}
        h_prof = dos.get("home") or {}
        a_prof = dos.get("away") or {}
        kts = res.get("kickoff_ts")
        mtime = res.get("match_time") or pm.get("match_time") or ""
        lu_confirmed = bool(dos.get("lineup_confirmed"))
        part_lu_confirmed = bool(dos.get("partial_lineup_confirmed"))
        gate_state = str(res.get("gate_state") or "PENDING")
        is_sale_blocked = bool(pm.get("sale_blocked") or gate_state == "SALE_BLOCKED")
        sudden_alert = _build_sudden_lineup_alert(res["home"], res["away"], dos)

        synth = res.get("synth") or {}
        exp_sc = (synth.get("summary") or {}).get("expected_score")
        board_intent = (res.get("board") or {}).get("intent_ko", "")
        live_entry = _resolve_live_entry(
            ls_map, ledger_id=lkey, raw_mid=mid, fid=res.get("fixture_id"), kts=kts, ref_now=ref_now
        )
        match_started = _is_lock_started({"kickoff_ts": kts, "match_time": mtime}, ref_now, live_entry)

        cur_pp = res.get("proto_pick")
        prev_lock = proto_locks.get(lkey) if isinstance(proto_locks.get(lkey), dict) else None
        if prev_lock and not _is_same_fixture_record(prev_lock, res["home"], res["away"], kts, mtime):
            proto_locks.pop(lkey, None)
            prev_lock = None

        use_pp: Optional[Dict[str, Any]] = None
        is_locked = False
        locked_at: Optional[str] = None
        pre_ko_refreshed = False

        if is_sale_blocked and not match_started:
            # Rule 1.6: Sale-blocked pre-kickoff product must NEVER stay locked or exposed as bettable!
            if lkey in proto_locks:
                proto_locks.pop(lkey, None)
            if lkey not in invalidated_ledger_ids:
                invalidated_ledger_ids.append(lkey)
            gate_state = "SALE_BLOCKED"
        elif prev_lock and prev_lock.get("raw_pick"):
            prev_lu_rank = 2 if prev_lock.get("lineup_confirmed") else (1 if prev_lock.get("partial_lineup_confirmed") else 0)
            cur_lu_rank = 2 if lu_confirmed else (1 if part_lu_confirmed else 0)
            market_upgraded_pre_ko = bool(
                not match_started
                and prev_lock.get("gate_state") == "T3H_1X2_ONLY"
                and gate_state == "READY"
                and cur_pp
                and cur_pp.get("raw_pick")
            )
            lineup_upgraded_pre_ko = bool(
                not match_started
                and cur_lu_rank > prev_lu_rank
                and gate_state == "READY"
                and cur_pp
                and cur_pp.get("raw_pick")
            )
            if market_upgraded_pre_ko or lineup_upgraded_pre_ko:
                lock_entry = {
                    **cur_pp,
                    "match_id": mid,
                    "ledger_id": lkey,
                    "fixture_id": res.get("fixture_id") or prev_lock.get("fixture_id"),
                    "home": res["home"],
                    "away": res["away"],
                    "competition": res["league"],
                    "match_time": mtime,
                    "kickoff_ts": kts,
                    "odds": {"h": pm.get("odd_h"), "d": pm.get("odd_d"), "a": pm.get("odd_a")},
                    "gate_state": "READY",
                    "score_grain": cur_pp.get("score_grain") or synth.get("score_grain"),
                    "expected_score": cur_pp.get("expected_score") or exp_sc,
                    "lambda_home": synth.get("lambda_home"),
                    "mu_away": synth.get("mu_away"),
                    "domain_badges": list(synth.get("domain_badges") or []),
                    "board_intent_ko": board_intent,
                    "lineup_confirmed": lu_confirmed,
                    "partial_lineup_confirmed": part_lu_confirmed,
                    "engine_version": ENGINE_VERSION,
                    "locked_at": now_iso,
                }
                proto_locks[lkey] = lock_entry
                use_pp = lock_entry
                is_locked = True
                locked_at = now_iso
                pre_ko_refreshed = True
            else:
                if not prev_lock.get("fixture_id") and res.get("fixture_id"):
                    prev_lock["fixture_id"] = res.get("fixture_id")
                if kts is not None and not prev_lock.get("kickoff_ts"):
                    prev_lock["kickoff_ts"] = kts
                prev_lock["match_id"] = mid
                prev_lock["ledger_id"] = lkey
                prev_lock["lineup_confirmed"] = bool(prev_lock.get("lineup_confirmed") or lu_confirmed)
                prev_lock["partial_lineup_confirmed"] = bool(prev_lock.get("partial_lineup_confirmed") or part_lu_confirmed)
                use_pp = prev_lock
                is_locked = True
                locked_at = prev_lock.get("locked_at") or now_iso
        elif cur_pp and cur_pp.get("raw_pick") and gate_state == "READY":
            lock_entry = {
                **cur_pp,
                "match_id": mid,
                "ledger_id": lkey,
                "fixture_id": res.get("fixture_id"),
                "home": res["home"],
                "away": res["away"],
                "competition": res["league"],
                "match_time": mtime,
                "kickoff_ts": kts,
                "odds": {"h": pm.get("odd_h"), "d": pm.get("odd_d"), "a": pm.get("odd_a")},
                "gate_state": "READY",
                "score_grain": cur_pp.get("score_grain") or synth.get("score_grain"),
                "expected_score": cur_pp.get("expected_score") or exp_sc,
                "lambda_home": synth.get("lambda_home"),
                "mu_away": synth.get("mu_away"),
                "domain_badges": list(synth.get("domain_badges") or []),
                "board_intent_ko": board_intent,
                "lineup_confirmed": lu_confirmed,
                "partial_lineup_confirmed": part_lu_confirmed,
                "engine_version": ENGINE_VERSION,
                "locked_at": now_iso,
            }
            proto_locks[lkey] = lock_entry
            use_pp = lock_entry
            is_locked = True
            locked_at = now_iso
        elif cur_pp and cur_pp.get("raw_pick") and gate_state == "T3H_1X2_ONLY":
            # Preliminary >3h 1X2-only preview: display on card without premature lock so Handicap/Totals open upgrades cleanly!
            use_pp = cur_pp
            is_locked = False
            locked_at = None

        t14_match = toto_by_day_pair.get(_match_pair_day_key(res["home"], res["away"], mtime, kts))

        ui_meta = {
            "proto_match_id": mid,
            "ledger_id": lkey,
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
            else str(mtime)
        )

        raw_pick_str = use_pp.get("raw_pick") if use_pp else None
        odd_val = use_pp.get("decimal_odds") if use_pp else None
        reason_str = str((use_pp.get("reason_ko") if use_pp else res.get("gate_reason")) or "").strip()
        badge_str = str((use_pp.get("stat_badge") if use_pp else res.get("lineup_badge")) or "").strip()
        locked_grain = (use_pp.get("score_grain") if use_pp else None) or synth.get("score_grain")
        locked_exp_score = (use_pp.get("expected_score") if use_pp else None) or exp_sc
        locked_badges = (
            use_pp.get("domain_badges")
            if (use_pp and use_pp.get("domain_badges"))
            else (synth.get("domain_badges") or [])
        )
        locked_intent = (
            use_pp.get("board_intent_ko")
            if (use_pp and use_pp.get("board_intent_ko"))
            else board_intent
        )

        card = {
            "id": mid,
            "match_id": mid,
            "ledger_id": lkey,
            "sample_id": int(res.get("fixture_id") or (int(mid) if mid.isdigit() else 0)),
            "api_fixture_id": res.get("fixture_id"),
            "fixture_id": res.get("fixture_id"),
            "league": res["league"],
            "home": res["home"],
            "away": res["away"],
            "time": ko_iso,
            "match_time": mtime,
            "kickoff_ts": kts,
            "odds": {"h": pm.get("odd_h"), "d": pm.get("odd_d"), "a": pm.get("odd_a")},
            "handicap_markets": pm.get("handicap_markets") or [],
            "totals_markets": pm.get("totals_markets") or [],
            "prob_pick": raw_pick_str,
            "pick": raw_pick_str,
            "official_pick": raw_pick_str,
            "recommended_pick": raw_pick_str,
            "raw_pick": raw_pick_str,
            "prob_odd": odd_val,
            "odd": odd_val,
            "market_key": use_pp.get("market_key") if use_pp else None,
            "selection_side": use_pp.get("selection_side") if use_pp else None,
            "line": use_pp.get("line") if use_pp else None,
            "score_grain": locked_grain,
            "lambda_home": (use_pp.get("lambda_home") if (use_pp and use_pp.get("lambda_home") is not None) else synth.get("lambda_home")),
            "mu_away": (use_pp.get("mu_away") if (use_pp and use_pp.get("mu_away") is not None) else synth.get("mu_away")),
            "expected_score": locked_exp_score,
            "status": "SELECTED" if is_locked else ("PREVIEW_1X2" if (use_pp and gate_state == "T3H_1X2_ONLY") else gate_state),
            "pick_gate_state": "READY" if is_locked else gate_state,
            "pick_gate_reason": res.get("gate_reason"),
            "stat_badge": badge_str,
            "reason": reason_str,
            "analysis_reason": reason_str,
            "board_intent_ko": locked_intent,
            "domain_badges": locked_badges,
            "top3_rank": None,
            "toto14_pick": t14_match.get("pick") if t14_match else None,
            "locked_initial_pick": is_locked,
            "initial_pick_locked_at": locked_at,
            "_pre_ko_refreshed": pre_ko_refreshed,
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
                "home_saves": h_prof.get("saves_pg"),
                "away_saves": a_prof.get("saves_pg"),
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
        all_proto_cards.append(card)

        # Rule 5.2: Immediately exclude finished or sale-blocked matches from active Proto LIVE & TOP3!
        if is_sale_blocked:
            continue
        if _is_match_finished(
            mid,
            res.get("fixture_id"),
            kts,
            ls_map,
            done_ids,
            ref_now,
            ledger_id=lkey,
            home=res["home"],
            away=res["away"],
        ):
            continue

        active_proto_cards.append(card)
        active_card_by_lkey[lkey] = card

    # Compact `proto_locks` archive so finished locks don't grow without bound
    if len(proto_locks) > MAX_ARCHIVED_PROTO_LOCKS:
        finished_plks: List[Tuple[float, str]] = []
        for pk_i, pv_i in proto_locks.items():
            if not isinstance(pv_i, dict):
                continue
            kts_i = pv_i.get("kickoff_ts") or parse_kst_timestamp(pv_i.get("match_time"))
            if pk_i not in active_card_by_lkey and _is_match_finished(
                str(pv_i.get("match_id") or ""),
                pv_i.get("fixture_id"),
                kts_i,
                ls_map,
                done_ids,
                ref_now,
                ledger_id=pk_i,
                home=pv_i.get("home"),
                away=pv_i.get("away"),
            ):
                finished_plks.append((float(kts_i or 0.0), pk_i))
        if len(proto_locks) - len(finished_plks) < MAX_ARCHIVED_PROTO_LOCKS and finished_plks:
            finished_plks.sort(key=lambda x: x[0])
            drop_n = max(0, len(proto_locks) - MAX_ARCHIVED_PROTO_LOCKS)
            for _, old_pk in finished_plks[:drop_n]:
                proto_locks.pop(old_pk, None)

    # Migrate any legacy bare-ID keys in `top3_locks` / `mgr_locks` to `ledger_id`
    for bucket_m in (top3_locks, mgr_locks):
        for k_b in list(bucket_m.keys()):
            v_b = bucket_m.get(k_b)
            if not isinstance(v_b, dict):
                bucket_m.pop(k_b, None)
                continue
            if not str(k_b).startswith("G101_"):
                kts_b = v_b.get("kickoff_timestamp") or v_b.get("kickoff_ts") or parse_kst_timestamp(
                    v_b.get("match_time") or v_b.get("kickoff_at")
                )
                new_lk = _build_proto_ledger_id(
                    v_b.get("match_id") or v_b.get("id") or k_b,
                    v_b.get("home"),
                    v_b.get("away"),
                    match_time=v_b.get("match_time") or v_b.get("kickoff_at"),
                    kickoff_ts=kts_b,
                    round_id=proto_round_id,
                    retained=True,
                    sport="soccer",
                )
                if new_lk:
                    v_b["ledger_id"] = new_lk
                    bucket_m.pop(k_b, None)
                    bucket_m.setdefault(new_lk, v_b)

    has_live_betman_board = bool(betman_doc.get("proto_matches"))

    # --- TOP 3 Pre-Kickoff XI Sync & In-Play Retention (Upcoming + LIVE kept until 90m FT) ---
    top3_cards: List[Dict[str, Any]] = []
    for lkey_t3, v_t3 in list(top3_locks.items()):
        if not isinstance(v_t3, dict) or not v_t3.get("raw_pick"):
            top3_locks.pop(lkey_t3, None)
            continue
        mid_t3 = str(v_t3.get("match_id") or v_t3.get("id") or "")
        kts_t3 = v_t3.get("kickoff_ts") or parse_kst_timestamp(v_t3.get("match_time"))
        if _is_match_finished(
            mid_t3, v_t3.get("fixture_id"), kts_t3, ls_map, done_ids, ref_now,
            ledger_id=lkey_t3, home=v_t3.get("home"), away=v_t3.get("away"),
        ):
            top3_locks.pop(lkey_t3, None)
            continue

        lv_t3 = _resolve_live_entry(ls_map, ledger_id=lkey_t3, raw_mid=mid_t3, fid=v_t3.get("fixture_id"), kts=kts_t3, ref_now=ref_now)
        started_t3 = _is_lock_started(v_t3, ref_now, lv_t3)
        res_t3 = res_by_lkey.get(lkey_t3) or {}
        pm_t3 = pm_by_lkey.get(lkey_t3) or {}
        dos_t3 = dos_by_lkey.get(lkey_t3) or {}

        # Purge pre-kickoff sale-blocked or cancelled TOP3 locks
        if not started_t3 and (
            pm_t3.get("sale_blocked")
            or res_t3.get("gate_state") == "SALE_BLOCKED"
            or (has_live_betman_board and lkey_t3 not in res_by_lkey)
        ):
            top3_locks.pop(lkey_t3, None)
            continue

        base_c = active_card_by_lkey.get(lkey_t3)
        prev_t3_lu = 2 if v_t3.get("official_lineup_confirmed") else (1 if v_t3.get("partial_lineup_confirmed") else 0)
        cur_t3_lu = 2 if dos_t3.get("lineup_confirmed") else (1 if dos_t3.get("partial_lineup_confirmed") else 0)
        if not started_t3 and cur_t3_lu > prev_t3_lu:
            if not base_c or not base_c.get("locked_initial_pick") or lkey_t3 not in top3_rank_by_lkey:
                top3_locks.pop(lkey_t3, None)
                continue
            v_t3.update({
                "raw_pick": base_c.get("raw_pick"),
                "decimal_odds": base_c.get("odd"),
                "score_grain": base_c.get("score_grain"),
                "expected_score": base_c.get("expected_score"),
                "stat_badge": base_c.get("stat_badge"),
                "reason": base_c.get("reason"),
                "official_lineup_confirmed": bool(dos_t3.get("lineup_confirmed")),
                "partial_lineup_confirmed": bool(dos_t3.get("partial_lineup_confirmed")),
                "locked_at": now_iso,
            })

        if base_c:
            top3_cards.append({
                **base_c,
                "top3_rank": int(v_t3.get("top3_rank") or 99),
                "engine_version": ENGINE_VERSION,
                "locked_at": v_t3.get("locked_at") or now_iso,
            })
        else:
            top3_cards.append({
                **v_t3,
                "id": mid_t3,
                "match_id": mid_t3,
                "ledger_id": lkey_t3,
                "pick": v_t3.get("raw_pick"),
                "prob_pick": v_t3.get("raw_pick"),
                "official_pick": v_t3.get("raw_pick"),
                "recommended_pick": v_t3.get("raw_pick"),
                "odd": v_t3.get("decimal_odds"),
                "prob_odd": v_t3.get("decimal_odds"),
                "locked_initial_pick": True,
                "live": lv_t3,
            })

    existing_top3_lkeys = {str(c.get("ledger_id") or c["id"]) for c in top3_cards}
    if len(top3_cards) < 3:
        cand_t3 = sorted(top3_rank_by_lkey.items(), key=lambda kv: kv[1])
        for lkey_cand, rk_cand in cand_t3:
            if len(top3_cards) >= 3:
                break
            if lkey_cand in existing_top3_lkeys or lkey_cand in top3_locks:
                continue
            c_obj = active_card_by_lkey.get(lkey_cand)
            if not c_obj or not c_obj.get("raw_pick") or not c_obj.get("locked_initial_pick"):
                continue
            kts_c = c_obj.get("kickoff_ts")
            if kts_c is not None and float(kts_c) <= ref_now:
                continue
            t3_new = {
                **c_obj,
                "top3_rank": rk_cand,
                "engine_version": ENGINE_VERSION,
                "locked_at": now_iso,
            }
            top3_cards.append(t3_new)
            existing_top3_lkeys.add(lkey_cand)
            top3_locks[lkey_cand] = {
                "id": c_obj["id"],
                "match_id": c_obj["id"],
                "ledger_id": lkey_cand,
                "fixture_id": c_obj.get("fixture_id"),
                "home": c_obj["home"],
                "away": c_obj["away"],
                "league": c_obj["league"],
                "time": c_obj.get("time"),
                "match_time": c_obj.get("match_time"),
                "kickoff_ts": kts_c,
                "raw_pick": c_obj.get("raw_pick"),
                "decimal_odds": c_obj.get("odd"),
                "score_grain": c_obj.get("score_grain"),
                "expected_score": c_obj.get("expected_score"),
                "top3_rank": rk_cand,
                "stat_badge": c_obj.get("stat_badge"),
                "reason": c_obj.get("reason"),
                "home_logo": c_obj.get("home_logo"),
                "away_logo": c_obj.get("away_logo"),
                "official_lineup_confirmed": bool(c_obj.get("official_lineup_confirmed")),
                "partial_lineup_confirmed": bool(c_obj.get("partial_lineup_confirmed")),
                "engine_version": ENGINE_VERSION,
                "locked_at": now_iso,
            }

    top3_cards.sort(key=lambda c: int(c.get("top3_rank") or 99))
    for idx_t3, tc in enumerate(top3_cards, start=1):
        tc["top3_rank"] = idx_t3
        lk_tc = str(tc.get("ledger_id") or "")
        if lk_tc in active_card_by_lkey:
            active_card_by_lkey[lk_tc]["top3_rank"] = idx_t3

    # --- Manager Investment Picks TOP 10 (Pre-Kickoff XI Sync + Kickoff Freeze + LIVE Retention + FT Immediate Prune) ---
    fresh_mgr_by_lkey: Dict[str, Dict[str, Any]] = {}
    for mp_f in (round_result.get("owner_private_slate") or []):
        mid_f = str(mp_f.get("match_id") or "").strip()
        if mid_f in lkey_by_mid:
            fresh_mgr_by_lkey[lkey_by_mid[mid_f]] = mp_f

    owner_slate: List[Dict[str, Any]] = []
    archived_mgr_keys: List[Tuple[float, str]] = []

    for lkey_lk, v_lk in list(mgr_locks.items()):
        if not isinstance(v_lk, dict) or not v_lk.get("raw_pick"):
            mgr_locks.pop(lkey_lk, None)
            continue
        mid_lk = str(v_lk.get("match_id") or v_lk.get("proto_match_id") or "")
        kts_lk = v_lk.get("kickoff_timestamp") or v_lk.get("kickoff_ts") or parse_kst_timestamp(
            v_lk.get("match_time") or v_lk.get("kickoff_at")
        )
        fid_lk = v_lk.get("fixture_id")
        dos_lk = dos_by_lkey.get(lkey_lk) or {}
        res_lk = res_by_lkey.get(lkey_lk) or {}
        pm_lk = pm_by_lkey.get(lkey_lk) or {}
        if not fid_lk and res_lk.get("fixture_id"):
            fid_lk = res_lk.get("fixture_id")
            v_lk["fixture_id"] = fid_lk
            v_lk["sample_id"] = int(fid_lk)

        if _is_match_finished(
            mid_lk, fid_lk, kts_lk, ls_map, done_ids, ref_now,
            ledger_id=lkey_lk, home=v_lk.get("home"), away=v_lk.get("away"),
        ):
            archived_mgr_keys.append((float(kts_lk or 0.0), lkey_lk))
            continue

        lv_lk = _resolve_live_entry(ls_map, ledger_id=lkey_lk, raw_mid=mid_lk, fid=fid_lk, kts=kts_lk, ref_now=ref_now)
        started_lk = _is_lock_started(v_lk, ref_now, lv_lk)

        if not started_lk and (
            pm_lk.get("sale_blocked")
            or res_lk.get("gate_state") == "SALE_BLOCKED"
            or (has_live_betman_board and lkey_lk not in res_by_lkey)
        ):
            mgr_locks.pop(lkey_lk, None)
            if lkey_lk not in invalidated_ledger_ids:
                invalidated_ledger_ids.append(lkey_lk)
            continue

        prev_m_lu = 2 if v_lk.get("official_lineup_confirmed") else (1 if v_lk.get("partial_lineup_confirmed") else 0)
        cur_m_lu = 2 if dos_lk.get("lineup_confirmed") else (1 if dos_lk.get("partial_lineup_confirmed") else 0)
        pre_ko_mgr_refreshed = False

        if not started_lk and cur_m_lu > prev_m_lu and dos_lk:
            fresh_cand = fresh_mgr_by_lkey.get(lkey_lk) or res_lk.get("manager_candidate")
            if isinstance(fresh_cand, dict) and fresh_cand.get("raw_pick"):
                synth_lk = res_lk.get("synth") or {}
                exp_lk = (synth_lk.get("summary") or {}).get("expected_score")
                v_lk = {
                    **v_lk,
                    "market_key": fresh_cand["market_key"],
                    "raw_pick": fresh_cand["raw_pick"],
                    "label": fresh_cand["raw_pick"],
                    "selection_side": fresh_cand["selection_side"],
                    "line": fresh_cand.get("line"),
                    "odd": fresh_cand["decimal_odds"],
                    "decimal_odds": fresh_cand["decimal_odds"],
                    "score_grain": fresh_cand.get("score_grain") or synth_lk.get("score_grain"),
                    "expected_score": fresh_cand.get("expected_score") or exp_lk or fresh_cand.get("score_grain"),
                    "conviction_score": fresh_cand.get("conviction_score"),
                    "role_ko": fresh_cand.get("role_ko"),
                    "sniper_triggers": fresh_cand.get("triggers") or [],
                    "stat_badge": str(fresh_cand.get("stat_badge") or ""),
                    "reason": str(fresh_cand.get("reason_ko") or ""),
                    "precision_reason_ko": str(fresh_cand.get("reason_ko") or ""),
                    "domain_badges": list(synth_lk.get("domain_badges") or []),
                    "initial_pick_locked_at": now_iso,
                    "frozen_at": now_iso,
                }
                pre_ko_mgr_refreshed = True
            else:
                # Confirmed starting XI invalidated this pre-kickoff pick (e.g. heavy rotation / missing ace): withdraw before kickoff!
                mgr_locks.pop(lkey_lk, None)
                if lkey_lk not in invalidated_ledger_ids:
                    invalidated_ledger_ids.append(lkey_lk)
                continue

        lu_conf_lk = bool(dos_lk.get("lineup_confirmed") or v_lk.get("official_lineup_confirmed"))
        part_conf_lk = bool(dos_lk.get("partial_lineup_confirmed") or v_lk.get("partial_lineup_confirmed"))
        sudden_lk = _build_sudden_lineup_alert(
            str(v_lk.get("home") or ""),
            str(v_lk.get("away") or ""),
            dos_lk,
        ) if dos_lk else v_lk.get("sudden_lineup_alert")

        cur_mid_display = str((res_lk.get("match_id") if res_lk else None) or mid_lk)
        refreshed_lk = {
            **v_lk,
            "match_id": cur_mid_display,
            "proto_match_id": cur_mid_display,
            "ledger_id": lkey_lk,
            "fixture_id": fid_lk,
            "kickoff_timestamp": kts_lk,
            "home_logo": v_lk.get("home_logo") or res_lk.get("home_logo") or dos_lk.get("home_logo"),
            "away_logo": v_lk.get("away_logo") or res_lk.get("away_logo") or dos_lk.get("away_logo"),
            "locked_initial_pick": True,
            "initial_pick_locked_at": v_lk.get("initial_pick_locked_at") or v_lk.get("frozen_at") or now_iso,
            "_pre_ko_refreshed": pre_ko_mgr_refreshed,
            "lineup_verification_state": "CONFIRMED_XI" if lu_conf_lk else "PREDICTED_XI",
            "lineup_verification_badge": dos_lk.get("lineup_badge") or v_lk.get("lineup_verification_badge") or "🔮 예상 선발·전술 분석",
            "official_lineup_confirmed": lu_conf_lk,
            "partial_lineup_confirmed": part_conf_lk,
            "sudden_lineup_alert": sudden_lk,
            "live": lv_lk,
            "engine_version": ENGINE_VERSION,
        }
        mgr_locks[lkey_lk] = refreshed_lk
        owner_slate.append(refreshed_lk)

    if len(archived_mgr_keys) > MAX_ARCHIVED_MANAGER_LOCKS:
        archived_mgr_keys.sort(key=lambda x: x[0])
        for _, old_lkey in archived_mgr_keys[:-MAX_ARCHIVED_MANAGER_LOCKS]:
            mgr_locks.pop(old_lkey, None)

    # Fill remaining open TOP 10 slots (`len(owner_slate) < 10`) from newly analyzed `READY` upcoming candidates
    if len(owner_slate) < 10:
        for mp in (round_result.get("owner_private_slate") or []):
            if len(owner_slate) >= 10:
                break
            mid = str(mp.get("match_id") or "").strip()
            if not mid or mid not in lkey_by_mid:
                continue
            lkey = lkey_by_mid[mid]
            if lkey in mgr_locks:
                continue
            res_m = res_by_lkey.get(lkey) or {}
            pm_m = pm_by_lkey.get(lkey) or {}
            if str(res_m.get("gate_state") or "") != "READY" or pm_m.get("sale_blocked"):
                continue
            kts = mp.get("kickoff_ts")
            if _is_match_finished(
                mid, mp.get("fixture_id"), kts, ls_map, done_ids, ref_now,
                ledger_id=lkey, home=mp.get("home"), away=mp.get("away"),
            ):
                continue
            if kts is not None and float(kts) <= ref_now:
                continue

            dos = proto_dossiers.get(mid) or {}
            synth_m = res_m.get("synth") or {}
            exp_m = (synth_m.get("summary") or {}).get("expected_score")
            ko_iso = datetime.fromtimestamp(float(kts), tz=timezone.utc).isoformat() if kts else ""
            lu_confirmed = bool(dos.get("lineup_confirmed"))
            part_lu_confirmed = bool(dos.get("partial_lineup_confirmed"))
            sudden_m = _build_sudden_lineup_alert(mp["home"], mp["away"], dos)
            live_entry = _resolve_live_entry(ls_map, ledger_id=lkey, raw_mid=mid, fid=mp.get("fixture_id"), kts=kts, ref_now=ref_now)

            mgr_item = {
                "match_id": mid,
                "proto_match_id": mid,
                "ledger_id": lkey,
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
                "home_logo": mp.get("home_logo") or dos.get("home_logo"),
                "away_logo": mp.get("away_logo") or dos.get("away_logo"),
                "market_key": mp["market_key"],
                "raw_pick": mp["raw_pick"],
                "label": mp["raw_pick"],
                "selection_side": mp["selection_side"],
                "line": mp.get("line"),
                "odd": mp["decimal_odds"],
                "decimal_odds": mp["decimal_odds"],
                "score_grain": mp.get("score_grain"),
                "expected_score": mp.get("expected_score") or exp_m or mp.get("score_grain"),
                "conviction_score": mp.get("conviction_score"),
                "role_ko": mp.get("role_ko"),
                "sniper_triggers": mp.get("triggers") or [],
                "locked_initial_pick": True,
                "initial_pick_locked_at": now_iso,
                "_pre_ko_refreshed": False,
                "lineup_verification_state": "CONFIRMED_XI" if lu_confirmed else "PREDICTED_XI",
                "lineup_verification_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
                "official_lineup_confirmed": lu_confirmed,
                "partial_lineup_confirmed": part_lu_confirmed,
                "sudden_lineup_alert": sudden_m,
                "rank": mp["owner_rank"],
                "owner_rank": mp["owner_rank"],
                "member_rank": mp["member_rank"],
                "stat_badge": str(mp.get("stat_badge") or ""),
                "reason": str(mp.get("reason_ko") or ""),
                "precision_reason_ko": str(mp.get("reason_ko") or ""),
                "domain_badges": list(synth_m.get("domain_badges") or []),
                "live": live_entry,
                "tier": "VIP_TOP2" if mp["owner_rank"] <= 2 else "OWNER_PICK",
                "status": "SELECTED",
                "engine_version": ENGINE_VERSION,
                "frozen_at": now_iso,
            }
            mgr_locks[lkey] = mgr_item
            owner_slate.append(mgr_item)

    owner_slate.sort(
        key=lambda x: (
            -float(x.get("conviction_score") or 0.0),
            float(x.get("kickoff_timestamp") or 0.0),
        )
    )

    picks_dict: Dict[str, Dict[str, Any]] = {}
    for idx_rk, item_m in enumerate(owner_slate, start=1):
        item_m["rank"] = idx_rk
        item_m["owner_rank"] = idx_rk
        item_m["member_rank"] = idx_rk
        item_m["tier"] = "VIP_TOP2" if idx_rk <= 2 else "OWNER_PICK"
        m_id_s = str(item_m["match_id"])
        picks_dict[m_id_s] = item_m

    locks["_invalidated_ledger_ids"] = invalidated_ledger_ids[-100:]
    locks["updated_at"] = now_iso

    active_doubles = sum(1 for r in t14_slate if len(r.get("ticket_marks") or []) >= 2)
    comb_cnt = 1
    for r in t14_slate:
        comb_cnt *= max(1, len(r.get("ticket_marks") or ["승"]))
    toto14_meta = {
        "total_games": len(t14_slate),
        "round_id": t14_round_id,
        "unit_price": 1000,
        "active_double_count": active_doubles if t14_slate else 0,
        "primary_draw_count": sum(1 for r in t14_slate if r.get("primary_mark") == "무"),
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
        "picks": picks_dict,
    }

    dashboard_payload = {
        "source_meta": {
            "generated_at": now_iso,
            "engine_version": ENGINE_VERSION,
            "decision_source": ENGINE_VERSION,
            "betman_proto_count": len(active_proto_cards),
            "display_proto_count": len(active_proto_cards),
            "proto_parity_ok": True,
            "betman_toto14_count": len(betman_doc.get("toto_14_matches") or []),
            "display_toto14_count": len(t14_slate),
            "toto14_parity_ok": len(betman_doc.get("toto_14_matches") or []) == len(t14_slate),
            "match_count": len(active_proto_cards),
            "toto14_round_id": t14_round_id,
            "initial_picks_locked": True,
        },
        "proto": active_proto_cards,
        "top3": top3_cards,
        "toto14": t14_slate,
        "toto14_meta": toto14_meta,
        "manager_product_mode": ENGINE_VERSION,
        "manager_analyst_picks": owner_slate,
    }
    _sanitize_soccer_payload_logos(
        dashboard_payload,
        manager_payload,
        locks,
        all_proto_cards,
        base_dir=(locks_path.parent if locks_path else WORK_DIR),
        allow_network=False,
    )
    return dashboard_payload, manager_payload, locks, all_proto_cards


# ---------------------------------------------------------------------------
# 4. Clean SQLite Predictions Ledger Sync (`predictions` + `manager_predictions`)
# ---------------------------------------------------------------------------
def sync_predictions_to_db(
    proto_cards_for_db: Sequence[Dict[str, Any]],
    toto_rows_for_db: Sequence[Dict[str, Any]],
    locks_doc: Dict[str, Any],
    *,
    db_path: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> int:
    """Persist round-isolated Proto, Manager (`manager_predictions`), and Toto14 picks into `dj_v22_predictions.db`.

    - Uses collision-free `ledger_id` (`G101_...`) so 3-digit game numbers never collide across rounds.
    - Updates `PENDING` pre-kickoff rows ONLY when an official starting XI / full-market open (`_pre_ko_refreshed`)
      upgraded the pre-kickoff pick, and NEVER mutates started or `FINISHED` rows.
    - Purges unstarted `PENDING` rows that were withdrawn pre-kickoff due to `SALE_BLOCKED` or Confirmed XI invalidation.
    """
    target_db = Path(db_path) if db_path else AI_PREDICTIONS_DB
    init_cache_db(target_db)
    ref_now = now_ts if now_ts is not None else time.time()
    mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
    invalidated_ids = [str(x).strip() for x in (locks_doc.get("_invalidated_ledger_ids") or []) if str(x).strip()]
    upserted = 0

    with connect_sqlite(target_db, readonly=False) as conn:
        _ensure_manager_predictions_table(conn)

        for inv_id in invalidated_ids:
            if inv_id not in mgr_locks:
                conn.execute(
                    "DELETE FROM manager_predictions WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
                conn.execute(
                    "UPDATE predictions SET ev_pick = '' WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
            if inv_id not in (locks_doc.get("proto_locks") or {}):
                conn.execute(
                    "DELETE FROM predictions WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
        locks_doc["_invalidated_ledger_ids"] = []

        settled_ids = {
            str(r["match_id"])
            for r in conn.execute(
                "SELECT match_id FROM predictions WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')"
            ).fetchall()
        }
        existing_ids = {
            str(r["match_id"])
            for r in conn.execute("SELECT match_id FROM predictions").fetchall()
        }

        for card in proto_cards_for_db:
            if not card.get("locked_initial_pick"):
                continue
            lkey = str(card.get("ledger_id") or card.get("id") or "").strip()
            prob_pick = card.get("prob_pick")
            if not lkey or not prob_pick or lkey in settled_ids:
                continue

            mp = mgr_locks.get(lkey) if isinstance(mgr_locks.get(lkey), dict) else None
            ev_pick = str(mp.get("raw_pick") or "") if mp else ""
            odds = card.get("odds") or {}
            kts_c = card.get("kickoff_ts") or parse_kst_timestamp(card.get("match_time") or card.get("time"))
            allow_pre_ko_update = 1 if (
                (card.get("_pre_ko_refreshed") or (mp and mp.get("_pre_ko_refreshed")))
                and (kts_c is None or float(kts_c) > ref_now)
            ) else 0

            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    odd_h, odd_d, odd_a, ai_note, is_toto14,
                    api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    prob_pick = CASE
                        WHEN ? = 1 THEN excluded.prob_pick
                        ELSE predictions.prob_pick
                    END,
                    ai_note = CASE
                        WHEN ? = 1 THEN excluded.ai_note
                        ELSE predictions.ai_note
                    END,
                    ev_pick = CASE
                        WHEN ? = 1 THEN excluded.ev_pick
                        WHEN COALESCE(predictions.ev_pick, '') = '' AND excluded.ev_pick != '' THEN excluded.ev_pick
                        ELSE predictions.ev_pick
                    END,
                    odd_h = CASE WHEN ? = 1 THEN excluded.odd_h ELSE COALESCE(predictions.odd_h, excluded.odd_h) END,
                    odd_d = CASE WHEN ? = 1 THEN excluded.odd_d ELSE COALESCE(predictions.odd_d, excluded.odd_d) END,
                    odd_a = CASE WHEN ? = 1 THEN excluded.odd_a ELSE COALESCE(predictions.odd_a, excluded.odd_a) END,
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    lkey,
                    card.get("league") or "축구",
                    card.get("home") or "",
                    card.get("away") or "",
                    str(prob_pick),
                    ev_pick,
                    odds.get("h"),
                    odds.get("d"),
                    odds.get("a"),
                    str(card.get("reason") or "")[:1000],
                    int(card.get("api_fixture_id") or 0),
                    str(card.get("match_time") or card.get("time") or ""),
                    ENGINE_VERSION,
                    allow_pre_ko_update,
                    allow_pre_ko_update,
                    allow_pre_ko_update,
                    allow_pre_ko_update,
                    allow_pre_ko_update,
                    allow_pre_ko_update,
                ),
            )
            upserted += 1

        # Backfill any started/archived `proto_locks` & `top3_locks` that already left Betman's active sales board
        proto_locks_map = locks_doc.get("proto_locks") if isinstance(locks_doc.get("proto_locks"), dict) else {}
        top3_locks_map = locks_doc.get("top3_locks") if isinstance(locks_doc.get("top3_locks"), dict) else {}
        combined_proto_locks: List[Tuple[str, Dict[str, Any]]] = list(proto_locks_map.items()) + [
            (k_t3, v_t3) for k_t3, v_t3 in top3_locks_map.items() if k_t3 not in proto_locks_map
        ]
        for k_pl, plk in combined_proto_locks:
            if not isinstance(plk, dict):
                continue
            lkey_pl = str(plk.get("ledger_id") or k_pl or plk.get("match_id") or "").strip()
            pk_pl = str(plk.get("raw_pick") or plk.get("prob_pick") or plk.get("pick") or "").strip()
            if not lkey_pl or not pk_pl or lkey_pl in settled_ids:
                continue
            mp_pl = mgr_locks.get(lkey_pl) if isinstance(mgr_locks.get(lkey_pl), dict) else None
            ev_pl = str(mp_pl.get("raw_pick") or "") if mp_pl else ""
            odds_pl = plk.get("odds") if isinstance(plk.get("odds"), dict) else {}
            mtime_pl = str(plk.get("match_time") or plk.get("time") or "").strip()
            if not mtime_pl and plk.get("kickoff_ts"):
                try:
                    mtime_pl = datetime.fromtimestamp(float(plk["kickoff_ts"]), tz=KST).isoformat()
                except (TypeError, ValueError, OSError):
                    mtime_pl = ""
            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    odd_h, odd_d, odd_a, ai_note, is_toto14,
                    api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    ev_pick = CASE
                        WHEN COALESCE(predictions.ev_pick, '') = '' AND excluded.ev_pick != '' THEN excluded.ev_pick
                        ELSE predictions.ev_pick
                    END,
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END,
                    match_time = CASE
                        WHEN COALESCE(predictions.match_time, '') = '' THEN excluded.match_time
                        ELSE predictions.match_time
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    lkey_pl,
                    str(plk.get("competition") or plk.get("league") or "축구"),
                    str(plk.get("home") or ""),
                    str(plk.get("away") or ""),
                    pk_pl,
                    ev_pl,
                    odds_pl.get("h"),
                    odds_pl.get("d"),
                    odds_pl.get("a"),
                    str(plk.get("reason_ko") or plk.get("reason") or "")[:1000],
                    int(plk.get("fixture_id") or plk.get("api_fixture_id") or 0),
                    mtime_pl,
                    str(plk.get("engine_version") or ENGINE_VERSION),
                ),
            )

        # Sync dedicated `manager_predictions` ledger using round-isolated `ledger_id`
        for lkey_m, mp in mgr_locks.items():
            if not isinstance(mp, dict):
                continue
            m_id_clean = str(mp.get("ledger_id") or lkey_m or mp.get("match_id") or "").strip()
            raw_m_pick = str(mp.get("raw_pick") or mp.get("label") or "").strip()
            if not m_id_clean or not raw_m_pick:
                continue
            kts_m = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
                mp.get("match_time") or mp.get("kickoff_at")
            )
            allow_mgr_pre_ko = 1 if (mp.get("_pre_ko_refreshed") and (kts_m is None or float(kts_m) > ref_now)) else 0
            conn.execute(
                """
                INSERT INTO manager_predictions (
                    match_id, owner_rank, league, home_team, away_team,
                    raw_pick, decimal_odds, market_key, selection_side, line,
                    score_grain, expected_score, role_ko, stat_badge, ai_note,
                    api_fixture_id, match_time, kickoff_ts, analysis_version, locked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    raw_pick = CASE WHEN ? = 1 THEN excluded.raw_pick ELSE manager_predictions.raw_pick END,
                    decimal_odds = CASE WHEN ? = 1 THEN excluded.decimal_odds ELSE manager_predictions.decimal_odds END,
                    market_key = CASE WHEN ? = 1 THEN excluded.market_key ELSE manager_predictions.market_key END,
                    selection_side = CASE WHEN ? = 1 THEN excluded.selection_side ELSE manager_predictions.selection_side END,
                    line = CASE WHEN ? = 1 THEN excluded.line ELSE manager_predictions.line END,
                    score_grain = CASE WHEN ? = 1 THEN excluded.score_grain ELSE manager_predictions.score_grain END,
                    expected_score = CASE WHEN ? = 1 THEN excluded.expected_score ELSE manager_predictions.expected_score END,
                    role_ko = CASE WHEN ? = 1 THEN excluded.role_ko ELSE manager_predictions.role_ko END,
                    stat_badge = CASE WHEN ? = 1 THEN excluded.stat_badge ELSE manager_predictions.stat_badge END,
                    ai_note = CASE WHEN ? = 1 THEN excluded.ai_note ELSE manager_predictions.ai_note END,
                    api_fixture_id = CASE
                        WHEN COALESCE(manager_predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE manager_predictions.api_fixture_id
                    END,
                    kickoff_ts = COALESCE(manager_predictions.kickoff_ts, excluded.kickoff_ts),
                    match_time = CASE
                        WHEN COALESCE(manager_predictions.match_time, '') = '' THEN excluded.match_time
                        ELSE manager_predictions.match_time
                    END
                WHERE UPPER(COALESCE(manager_predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    m_id_clean,
                    int(mp.get("owner_rank") or mp.get("rank") or 0),
                    str(mp.get("league") or mp.get("competition") or "축구"),
                    str(mp.get("home") or ""),
                    str(mp.get("away") or ""),
                    raw_m_pick,
                    float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                    str(mp.get("market_key") or ""),
                    str(mp.get("selection_side") or ""),
                    mp.get("line"),
                    str(mp.get("score_grain") or ""),
                    str(mp.get("expected_score") or mp.get("score_grain") or ""),
                    str(mp.get("role_ko") or ""),
                    str(mp.get("stat_badge") or ""),
                    str(mp.get("reason") or mp.get("precision_reason_ko") or "")[:1000],
                    int(mp.get("fixture_id") or 0),
                    str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                    float(kts_m) if kts_m is not None else None,
                    str(mp.get("engine_version") or ENGINE_VERSION),
                    str(mp.get("initial_pick_locked_at") or mp.get("frozen_at") or ""),
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                    allow_mgr_pre_ko,
                ),
            )
            upserted += 1

        for t_row in toto_rows_for_db:
            if t_row.get("locked_initial_pick") is False:
                continue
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
            allow_t14_pre_ko = 1 if (t_row.get("_pre_ko_refreshed") and (kts_t is None or float(kts_t) > ref_now)) else 0
            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    ai_note, is_toto14, api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, 1, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    prob_pick = CASE
                        WHEN ? = 1 OR COALESCE(predictions.prob_pick, '') = '' THEN excluded.prob_pick
                        ELSE predictions.prob_pick
                    END,
                    ev_pick = CASE
                        WHEN ? = 1 OR COALESCE(predictions.ev_pick, '') = '' THEN excluded.ev_pick
                        ELSE predictions.ev_pick
                    END,
                    ai_note = CASE
                        WHEN ? = 1 THEN excluded.ai_note
                        ELSE predictions.ai_note
                    END,
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    t_mid,
                    t_row.get("league") or "축구 승무패",
                    t_row.get("home") or "",
                    t_row.get("away") or "",
                    str(t_row.get("pick") or f"일반 {t_row.get('primary_mark')}"),
                    str(t_pick),
                    str(t_row.get("reason_ko") or "")[:1000],
                    int(t_row.get("fixture_id") or 0),
                    str(t_row.get("time") or ""),
                    ENGINE_VERSION,
                    allow_t14_pre_ko,
                    allow_t14_pre_ko,
                    allow_t14_pre_ko,
                ),
            )
            upserted += 1

        conn.commit()
    return upserted

_VOID_TERMINAL_SOCCER_STATUSES = {"CANC", "ABD", "PST", "WO", "AWD"}
_VOID_TERMINAL_BK_STATUSES = {"CANC", "POST", "PST", "ABD", "SUSP", "AWD", "WO"}


def _strip_transient_payload_keys(
    dash_payload: Dict[str, Any],
    mgr_payload: Dict[str, Any],
    locks_doc: Dict[str, Any],
    all_proto_cards: List[Dict[str, Any]],
) -> None:
    for seq in (
        all_proto_cards,
        dash_payload.get("proto") or [],
        dash_payload.get("top3") or [],
        dash_payload.get("toto14") or [],
        dash_payload.get("w5l14") or [],
        dash_payload.get("manager_analyst_picks") or [],
        mgr_payload.get("owner_private_slate") or [],
        list((locks_doc.get("proto_locks") or {}).values()),
        list((locks_doc.get("top3_locks") or {}).values()),
        list((locks_doc.get("manager_locks") or {}).values()),
        list((locks_doc.get("toto14_locks") or {}).values()),
        list((locks_doc.get("w5l14_locks") or {}).values()),
    ):
        for rec in seq:
            if isinstance(rec, dict):
                rec.pop("_pre_ko_refreshed", None)


def _sync_latest_live_and_prune_soccer_payloads_in_memory(
    dash_payload: Dict[str, Any],
    mgr_payload: Dict[str, Any],
    ls_doc: Dict[str, Any],
    settled_proto: set[str],
    settled_mgr: set[str],
    ref_now: float,
) -> None:
    """Re-apply latest 15s `live_scores.json` & `settled_ids` inside `_FEED_PRUNE_LOCK` so Master NEVER resurrects FT games or rewinds scores!"""
    for t_item in (dash_payload.get("toto14") or []):
        if not isinstance(t_item, dict):
            continue
        t_mid = str(t_item.get("id") or "")
        t_kts = parse_kst_timestamp(t_item.get("match_time") or t_item.get("time"))
        lv_t = _resolve_live_entry(ls_doc, ledger_id=t_mid, raw_mid=t_mid, fid=t_item.get("fixture_id"), kts=t_kts, ref_now=ref_now)
        if lv_t is not None:
            t_item["live"] = lv_t

    fresh_proto: List[Dict[str, Any]] = []
    for c in (dash_payload.get("proto") or []):
        if not isinstance(c, dict):
            continue
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        fid = c.get("api_fixture_id") or c.get("fixture_id")
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            c["live"] = lv
        if _is_match_finished(mid, fid, kts, ls_doc, settled_proto, ref_now, ledger_id=lkey, home=c.get("home"), away=c.get("away")):
            continue
        fresh_proto.append(c)

    fresh_top3: List[Dict[str, Any]] = []
    for c in (dash_payload.get("top3") or []):
        if not isinstance(c, dict):
            continue
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        fid = c.get("api_fixture_id") or c.get("fixture_id")
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            c["live"] = lv
        if _is_match_finished(mid, fid, kts, ls_doc, settled_proto, ref_now, ledger_id=lkey, home=c.get("home"), away=c.get("away")):
            continue
        fresh_top3.append(c)
    for idx_t, tc in enumerate(fresh_top3, start=1):
        tc["top3_rank"] = idx_t

    fresh_mgr: List[Dict[str, Any]] = []
    for p in (mgr_payload.get("owner_private_slate") or []):
        if not isinstance(p, dict):
            continue
        mid = str(p.get("match_id") or p.get("id") or "")
        lkey = str(p.get("ledger_id") or "")
        fid = p.get("fixture_id")
        kts = p.get("kickoff_timestamp") or parse_kst_timestamp(p.get("match_time") or p.get("kickoff_at"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            p["live"] = lv
        if _is_match_finished(mid, fid, kts, ls_doc, settled_mgr, ref_now, ledger_id=lkey, home=p.get("home"), away=p.get("away")):
            continue
        fresh_mgr.append(p)

    for rk_i, item_p in enumerate(fresh_mgr, start=1):
        item_p["rank"] = rk_i
        item_p["owner_rank"] = rk_i
        item_p["member_rank"] = rk_i
        item_p["tier"] = "VIP_TOP2" if rk_i <= 2 else "OWNER_PICK"

    dash_payload["proto"] = fresh_proto
    dash_payload["top3"] = fresh_top3
    dash_payload["manager_analyst_picks"] = fresh_mgr
    smeta = dash_payload.setdefault("source_meta", {})
    smeta["betman_proto_count"] = len(fresh_proto)
    smeta["display_proto_count"] = len(fresh_proto)
    smeta["match_count"] = len(fresh_proto)

    mgr_payload["owner_private_slate"] = fresh_mgr
    mgr_payload["owner_private_count"] = len(fresh_mgr)
    mgr_payload["paid_member_status"] = "SELECTED" if fresh_mgr else "PASS"
    mgr_payload["paid_member_top1"] = fresh_mgr[0] if fresh_mgr else None
    mgr_payload["premium_member_top2"] = fresh_mgr[:2]
    mgr_payload["premium_member_count"] = len(fresh_mgr[:2])
    mgr_payload["picks"] = {str(x["match_id"]): x for x in fresh_mgr if x.get("match_id")}


def _refresh_live_entries_in_feeds(base_dir: Path, ls_doc: Dict[str, Any]) -> None:
    """Propagate 15-second live score updates directly into `dashboard_data.json` & `manager_investment_picks.json`."""
    dash_p = base_dir / "dashboard_data.json"
    mgr_p = base_dir / "manager_investment_picks.json"
    ref_now = time.time()

    with _FEED_PRUNE_LOCK:
        dash = read_json_safe(dash_p, None)
        if isinstance(dash, dict):
            dash_changed = False
            for list_key in ("proto", "top3", "toto14", "manager_analyst_picks"):
                for item in (dash.get(list_key) or []):
                    if not isinstance(item, dict):
                        continue
                    mid = str(item.get("id") or item.get("match_id") or "")
                    lkey = str(item.get("ledger_id") or "")
                    fid = item.get("api_fixture_id") or item.get("fixture_id")
                    kts = item.get("kickoff_ts") or item.get("kickoff_timestamp") or parse_kst_timestamp(
                        item.get("match_time") or item.get("time")
                    )
                    lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
                    if lv is not None and item.get("live") != lv:
                        item["live"] = lv
                        dash_changed = True
            if dash_changed:
                atomic_write_json(dash_p, dash)

        mgr = read_json_safe(mgr_p, None)
        if isinstance(mgr, dict):
            mgr_changed = False
            slate = list(mgr.get("owner_private_slate") or [])
            for item in slate:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("match_id") or item.get("id") or "")
                lkey = str(item.get("ledger_id") or "")
                fid = item.get("fixture_id")
                kts = item.get("kickoff_timestamp") or parse_kst_timestamp(item.get("match_time") or item.get("kickoff_at"))
                lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
                if lv is not None and item.get("live") != lv:
                    item["live"] = lv
                    mgr_changed = True
            if mgr_changed:
                mgr["paid_member_top1"] = slate[0] if slate else None
                mgr["premium_member_top2"] = slate[:2]
                mgr["picks"] = {str(x["match_id"]): x for x in slate if isinstance(x, dict) and x.get("match_id")}
                atomic_write_json(mgr_p, mgr)


def _prune_finished_matches_from_feeds(
    base_dir: Path,
    ls_doc: Dict[str, Any],
    pr_file: Path,
) -> int:
    """Immediately remove newly finished/cancelled matches from `dashboard_data.json` & `manager_investment_picks.json`."""
    dash_p = base_dir / "dashboard_data.json"
    mgr_p = base_dir / "manager_investment_picks.json"
    settled_proto = _load_settled_match_ids(pr_file, table_only="predictions")
    settled_mgr = _load_settled_match_ids(pr_file, table_only="manager_predictions") | settled_proto
    ref_now = time.time()
    pruned_count = 0

    with _FEED_PRUNE_LOCK:
        mgr = read_json_safe(mgr_p, None)
        new_mgr_slate: Optional[List[Dict[str, Any]]] = None
        if isinstance(mgr, dict):
            old_slate = list(mgr.get("owner_private_slate") or [])
            new_slate = [
                p for p in old_slate
                if isinstance(p, dict)
                and not _is_match_finished(
                    str(p.get("match_id") or p.get("id") or ""),
                    p.get("fixture_id"),
                    p.get("kickoff_timestamp") or parse_kst_timestamp(p.get("match_time") or p.get("kickoff_at")),
                    ls_doc,
                    settled_mgr,
                    ref_now,
                    ledger_id=str(p.get("ledger_id") or ""),
                    home=p.get("home"),
                    away=p.get("away"),
                )
            ]
            if len(new_slate) != len(old_slate):
                for rk_i, item_p in enumerate(new_slate, start=1):
                    item_p["rank"] = rk_i
                    item_p["owner_rank"] = rk_i
                    item_p["member_rank"] = rk_i
                    item_p["tier"] = "VIP_TOP2" if rk_i <= 2 else "OWNER_PICK"
                mgr["owner_private_slate"] = new_slate
                mgr["owner_private_count"] = len(new_slate)
                mgr["paid_member_status"] = "SELECTED" if new_slate else "PASS"
                mgr["paid_member_top1"] = new_slate[0] if new_slate else None
                mgr["premium_member_top2"] = new_slate[:2]
                mgr["premium_member_count"] = len(new_slate[:2])
                mgr["picks"] = {str(x["match_id"]): x for x in new_slate if x.get("match_id")}
                atomic_write_json(mgr_p, mgr)
                new_mgr_slate = new_slate

        dash = read_json_safe(dash_p, None)
        if isinstance(dash, dict):
            old_proto = list(dash.get("proto") or [])
            new_proto = [
                c for c in old_proto
                if isinstance(c, dict)
                and not _is_match_finished(
                    str(c.get("id") or c.get("match_id") or ""),
                    c.get("api_fixture_id") or c.get("fixture_id"),
                    c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time")),
                    ls_doc,
                    settled_proto,
                    ref_now,
                    ledger_id=str(c.get("ledger_id") or ""),
                    home=c.get("home"),
                    away=c.get("away"),
                )
            ]
            old_top3 = list(dash.get("top3") or [])
            new_top3 = [
                c for c in old_top3
                if isinstance(c, dict)
                and not _is_match_finished(
                    str(c.get("id") or c.get("match_id") or ""),
                    c.get("api_fixture_id") or c.get("fixture_id"),
                    c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time")),
                    ls_doc,
                    settled_proto,
                    ref_now,
                    ledger_id=str(c.get("ledger_id") or ""),
                    home=c.get("home"),
                    away=c.get("away"),
                )
            ]
            if len(new_proto) != len(old_proto) or len(new_top3) != len(old_top3) or new_mgr_slate is not None:
                pruned_count += len(old_proto) - len(new_proto)
                for idx_t, tc in enumerate(new_top3, start=1):
                    tc["top3_rank"] = idx_t
                dash["proto"] = new_proto
                dash["top3"] = new_top3
                if new_mgr_slate is not None:
                    dash["manager_analyst_picks"] = new_mgr_slate
                smeta = dash.setdefault("source_meta", {})
                smeta["display_proto_count"] = len(new_proto)
                smeta["match_count"] = len(new_proto)
                atomic_write_json(dash_p, dash)

    return pruned_count


def push_json_feeds_to_github_if_enabled() -> None:
    """Push `dashboard_data.json` & `manager_investment_picks.json` via GitHub Contents API only if enabled."""
    if os.getenv("DJ_DISABLE_GITHUB_PUSH", "1") == "1" or not GITHUB_TOKEN or not GITHUB_REPO:
        return
    headers_gh = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    for fp in (DASHBOARD_JSON_PATH, MANAGER_JSON_PATH, BASKETBALL_DASHBOARD_JSON_PATH, BASKETBALL_MANAGER_JSON_PATH):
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
                "message": f"auto-sync {fp.name}",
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
    """Full Master Cycle: Scrape Betman -> Extract Full Evidence -> Run 5-Stage Logic Brain -> Race-Free Atomic Publish."""
    base_dir, rt_file, pr_file = _resolve_db_paths(out_dir, runtime_db, predictions_db)
    bm_file = Path(betman_path) if betman_path else (base_dir / "betman_data.json")

    if allow_network and not skip_betman_scrape and betman_path is None:
        betman_doc = collect_and_save_betman_data(bm_file)
    else:
        betman_doc = load_betman_data(bm_file)

    proto_matches = betman_doc.get("proto_matches") or []
    toto_matches = betman_doc.get("toto_14_matches") or []
    if allow_network:
        _evict_stale_pending_dossiers_for_supplemental_teams(
            rt_file,
            pr_file,
            list(proto_matches) + list(toto_matches),
        )
    smap = load_clean_smart_mapping()

    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    proto_dossiers: Dict[str, Dict[str, Any]] = {}
    toto_dossiers: Dict[str, Dict[str, Any]] = {}
    dossier_by_day_pair: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    try:
        with RuntimeCacheStore(rt_file, pr_file) as store:
            for pm in proto_matches:
                mid = str(pm.get("id") or "")
                dos = extract_match_dossier(pm, store=store, client=client, smart_map=smap)
                proto_dossiers[mid] = dos
                dp_k = _match_pair_day_key(
                    pm.get("home"), pm.get("away"), pm.get("match_time") or pm.get("time"), dos.get("kickoff_ts")
                )
                dossier_by_day_pair[dp_k] = dos

            for tm in toto_matches:
                tid = str(tm.get("id") or "")
                dp_tk = _match_pair_day_key(tm.get("home"), tm.get("away"), tm.get("match_time") or tm.get("time"))
                if dp_tk in dossier_by_day_pair:
                    toto_dossiers[tid] = dossier_by_day_pair[dp_tk]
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
    settled_ids = _load_settled_match_ids(pr_file)

    dash_payload, mgr_payload, updated_locks, all_proto_cards = apply_smart_locks_and_build_payloads(
        betman_doc,
        proto_dossiers,
        round_res,
        toto_dossiers=toto_dossiers,
        locks_path=lk_path,
        live_scores=read_json_safe(ls_path, {}),
        settled_ids=settled_ids,
        now_ts=now_ts,
    )
    _sanitize_soccer_payload_logos(
        dash_payload,
        mgr_payload,
        updated_locks,
        all_proto_cards,
        base_dir=base_dir,
        allow_network=allow_network,
    )
    dash_payload["source_meta"]["api_usage"] = quota_stat

    # 1) Persist locked picks to SQLite first (consuming transient `_pre_ko_refreshed` / `_invalidated_ledger_ids`)
    db_rows = sync_predictions_to_db(
        all_proto_cards,
        dash_payload["toto14"],
        updated_locks,
        db_path=pr_file,
        now_ts=now_ts,
    )
    _strip_transient_payload_keys(dash_payload, mgr_payload, updated_locks, all_proto_cards)

    # 2) Under `_FEED_PRUNE_LOCK`, re-read latest 15s `live_scores.json` & settled DB IDs so finished matches NEVER resurrect!
    with _FEED_PRUNE_LOCK:
        latest_ls = read_json_safe(ls_path, {}) or {}
        latest_settled_proto = _load_settled_match_ids(pr_file, table_only="predictions")
        latest_settled_mgr = _load_settled_match_ids(pr_file, table_only="manager_predictions") | latest_settled_proto
        _sync_latest_live_and_prune_soccer_payloads_in_memory(
            dash_payload,
            mgr_payload,
            latest_ls if isinstance(latest_ls, dict) else {},
            latest_settled_proto,
            latest_settled_mgr,
            now_ts if now_ts is not None else time.time(),
        )
        atomic_write_json(lk_path, updated_locks)
        atomic_write_json(base_dir / "dashboard_data.json", dash_payload)
        atomic_write_json(base_dir / "manager_investment_picks.json", mgr_payload)

    bk_summary: Dict[str, Any] = {}
    if betman_path is None:
        try:
            bk_summary = run_basketball_master_cycle(
                allow_network=allow_network,
                skip_betman_scrape=skip_betman_scrape,
                out_dir=out_dir,
                now_ts=now_ts,
            )
        except Exception as bk_err:
            bk_summary = {"error": f"{type(bk_err).__name__}: {bk_err}"[:300]}

    if out_dir is None:
        push_json_feeds_to_github_if_enabled()

    return {
        "proto_count": len(dash_payload["proto"]),
        "top3_count": len(dash_payload["top3"]),
        "manager_count": len(mgr_payload["owner_private_slate"]),
        "toto14_count": len(dash_payload["toto14"]),
        "db_upserted": db_rows,
        "api_usage": quota_stat,
        "basketball": bk_summary,
    }


def _format_live_status_ko(status_short: str, elapsed: Optional[int], reg_score: Optional[str]) -> str:
    st_u = str(status_short or "").upper()
    if st_u in ("FT", "AET", "PEN"):
        return f"종료 ({reg_score or ''})".strip()
    if st_u in _VOID_TERMINAL_SOCCER_STATUSES:
        return f"경기취소/연기 ({st_u})"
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
    """Ultra-lightweight 15-second live score poller covering Proto LIVE + Manager TOP 10 + Toto 14."""
    base_dir, rt_file, pr_file = _resolve_db_paths(out_dir, runtime_db, predictions_db)
    dash = read_json_safe(base_dir / "dashboard_data.json", {}) or {}
    mgr_doc = read_json_safe(base_dir / "manager_investment_picks.json", {}) or {}
    lk_doc = read_json_safe(base_dir / "locked_initial_picks.json", {}) or {}
    ls_path = base_dir / "live_scores.json"
    prev_ls = read_json_safe(ls_path, {})
    if not isinstance(prev_ls, dict):
        prev_ls = {}

    now_ts = time.time()
    active_fids: List[int] = []
    fid_to_mids: Dict[int, List[str]] = {}

    proto_locks_vals = list((lk_doc.get("proto_locks") or {}).values()) if isinstance(lk_doc.get("proto_locks"), dict) else []
    top3_locks_vals = list((lk_doc.get("top3_locks") or {}).values()) if isinstance(lk_doc.get("top3_locks"), dict) else []
    mgr_locks_vals = list((lk_doc.get("manager_locks") or {}).values()) if isinstance(lk_doc.get("manager_locks"), dict) else []
    toto14_locks_vals = list((lk_doc.get("toto14_locks") or {}).values()) if isinstance(lk_doc.get("toto14_locks"), dict) else []
    db_pending_cards: List[Dict[str, Any]] = []
    if pr_file.is_file():
        try:
            with connect_sqlite(pr_file, readonly=True) as pconn_lv:
                tbls_lv = {str(r[0]) for r in pconn_lv.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "predictions" in tbls_lv:
                    for r_lv in pconn_lv.execute(
                        "SELECT match_id, api_fixture_id, match_time FROM predictions "
                        "WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING' AND COALESCE(api_fixture_id, 0) > 0 "
                        "ORDER BY id DESC LIMIT 120"
                    ).fetchall():
                        db_pending_cards.append({
                            "ledger_id": str(r_lv["match_id"] or ""),
                            "match_id": str(r_lv["match_id"] or ""),
                            "api_fixture_id": int(r_lv["api_fixture_id"] or 0),
                            "match_time": str(r_lv["match_time"] or ""),
                        })
        except Exception:
            pass
    all_tracked_cards = (
        list(dash.get("proto") or [])
        + list(dash.get("toto14") or [])
        + list(mgr_doc.get("owner_private_slate") or [])
        + proto_locks_vals
        + top3_locks_vals
        + mgr_locks_vals
        + toto14_locks_vals
        + db_pending_cards
    )
    for c in all_tracked_cards:
        if not isinstance(c, dict):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        if fid <= 0 or (not mid and not lkey):
            continue
        existing_s = prev_ls.get(str(fid)) or (prev_ls.get(lkey) if lkey else None)
        if isinstance(existing_s, dict) and existing_s.get("final") is True and (
            existing_s.get("regulation_score") or existing_s.get("cancelled")
        ):
            continue

        kts = (
            c.get("kickoff_ts")
            or c.get("kickoff_timestamp")
            or parse_kst_timestamp(c.get("match_time") or c.get("time") or c.get("kickoff_at"))
        )
        if kts is not None:
            mins_to_ko = (float(kts) - now_ts) / 60.0
            if -270.0 <= mins_to_ko <= 3.0:
                if fid not in fid_to_mids:
                    active_fids.append(fid)
                slot_keys = fid_to_mids.setdefault(fid, [])
                for k_reg in (lkey, mid):
                    if k_reg and k_reg not in slot_keys:
                        slot_keys.append(k_reg)

    if not active_fids:
        bk_tick_idle: Dict[str, Any] = {}
        try:
            bk_tick_idle = run_basketball_live_score_tick(allow_network=allow_network, out_dir=base_dir)
        except Exception as bk_err:
            bk_tick_idle = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}
        return {"polled_fixtures": 0, "changed_matches": 0, "newly_finished": 0, "basketball": bk_tick_idle}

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
        bk_tick_ns: Dict[str, Any] = {}
        try:
            bk_tick_ns = run_basketball_live_score_tick(allow_network=allow_network, out_dir=base_dir)
        except Exception as bk_err:
            bk_tick_ns = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}
        return {"polled_fixtures": len(active_fids), "changed_matches": 0, "newly_finished": 0, "basketball": bk_tick_ns}

    changed_matches = 0
    newly_finished = 0
    with _LIVE_SCORES_WRITE_LOCK:
        ls_doc = read_json_safe(ls_path, {})
        if not isinstance(ls_doc, dict):
            ls_doc = {}

        for fid, s_info in score_map.items():
            st_short = str(s_info.get("status") or "").upper()
            is_void_st = st_short in _VOID_TERMINAL_SOCCER_STATUSES
            is_fin_st = bool(s_info.get("final") or is_void_st)
            sc_fmt = st_short if is_void_st else (s_info.get("live_score") or "0:0").replace(":", " : ")
            ev_txt = _format_live_status_ko(
                st_short,
                s_info.get("elapsed"),
                s_info.get("regulation_score"),
            )
            payload_s = {
                "fixture_id": fid,
                "score": sc_fmt,
                "status": st_short,
                "elapsed": s_info.get("elapsed"),
                "is_live": False if is_void_st else bool(s_info.get("is_live")),
                "final": is_fin_st,
                "cancelled": is_void_st,
                "regulation_home": None if is_void_st else s_info.get("regulation_home"),
                "regulation_away": None if is_void_st else s_info.get("regulation_away"),
                "regulation_score": None if is_void_st else s_info.get("regulation_score"),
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

    if changed_matches > 0:
        try:
            _refresh_live_entries_in_feeds(base_dir, ls_doc)
        except Exception:
            pass

    if newly_finished > 0:
        try:
            run_score_cycle(allow_network=allow_network, runtime_db=rt_file, predictions_db=pr_file, out_dir=base_dir)
            _prune_finished_matches_from_feeds(base_dir, ls_doc, pr_file)
        except Exception:
            pass

    bk_tick_res: Dict[str, Any] = {}
    try:
        bk_tick_res = run_basketball_live_score_tick(allow_network=allow_network, out_dir=base_dir)
    except Exception as bk_err:
        bk_tick_res = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}

    return {
        "polled_fixtures": len(active_fids),
        "changed_matches": changed_matches,
        "newly_finished": newly_finished,
        "basketball": bk_tick_res,
    }


def run_lineup_window_check(
    *,
    allow_network: bool = True,
    runtime_db: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> int:
    """Check pre-kickoff matches (`T-65m ~ T-1m`, Proto + Toto14) for newly released starting XIs & refresh pre-KO picks."""
    base_dir, rt_file, pr_file = _resolve_db_paths(out_dir, runtime_db, predictions_db)
    dash = read_json_safe(base_dir / "dashboard_data.json", {}) or {}
    cards = list(dash.get("proto") or []) + list(dash.get("toto14") or [])

    now_ts = time.time()
    lineup_window_matches: List[Dict[str, Any]] = []
    seen_fids: set[int] = set()
    for c in cards:
        if not isinstance(c, dict) or c.get("official_lineup_confirmed"):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        if fid <= 0 or fid in seen_fids:
            continue
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        if kts is not None:
            mins_to_ko = (float(kts) - now_ts) / 60.0
            if 1.0 <= mins_to_ko <= 65.0:
                seen_fids.add(fid)
                lineup_window_matches.append(c)

    if not lineup_window_matches:
        return 0

    newly_confirmed = 0
    smap = load_clean_smart_mapping()
    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    try:
        with RuntimeCacheStore(rt_file, pr_file) as store:
            for mc in lineup_window_matches:
                was_partial = bool(mc.get("partial_lineup_confirmed"))
                dos = extract_match_dossier(mc, store=store, client=client, smart_map=smap)
                if dos.get("lineup_confirmed") or (dos.get("partial_lineup_confirmed") and not was_partial):
                    newly_confirmed += 1
    finally:
        client.close()

    if newly_confirmed > 0:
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
    """Auto-Settle `PENDING` rows in `predictions` & `manager_predictions` strictly on 90m regulation scores.

    - Preserves SQL `NULL` (`None`) for Push / Void / Unpicked `ev_pick` (NEVER coerces `None -> 0` miss!).
    - Terminates postponed/cancelled/abandoned fixtures (`PST/CANC/ABD/WO/AWD`) as `CANCELLED` so they never poll every 2m forever.
    - Protects the `1,500` API live reserve on optional post-match `/fixtures/statistics` enrichment.
    """
    base_dir, rt_file, pr_file = _resolve_db_paths(out_dir, runtime_db, predictions_db)
    lk_path_sc = base_dir / "locked_initial_picks.json"
    lk_doc = _load_locks(lk_path_sc)
    has_any_soccer_locks = bool(
        lk_doc.get("proto_locks")
        or lk_doc.get("top3_locks")
        or lk_doc.get("manager_locks")
        or lk_doc.get("toto14_locks")
    )
    if not pr_file.is_file():
        if has_any_soccer_locks:
            init_cache_db(pr_file)
        else:
            bk_sc_only: Dict[str, Any] = {}
            try:
                bk_sc_only = run_basketball_score_cycle(allow_network=allow_network, out_dir=base_dir)
            except Exception as bk_err:
                bk_sc_only = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}
            return {"settled": 0, "manager_settled": 0, "checked": 0, "basketball": bk_sc_only}
    else:
        init_cache_db(pr_file)

    ls_path_sc = base_dir / "live_scores.json"
    ls_doc = read_json_safe(ls_path_sc, {}) or {}
    now_ts = time.time()

    pending_rows: List[Dict[str, Any]] = []
    pending_mgr_rows: List[Dict[str, Any]] = []
    settled_proto_scores: Dict[str, Tuple[int, int, int]] = {}
    voided_proto_by_mid: Dict[str, Tuple[str, int]] = {}

    with connect_sqlite(pr_file, readonly=False) as init_conn:
        _ensure_manager_predictions_table(init_conn)
        mgr_locks_sc = lk_doc.get("manager_locks") if isinstance(lk_doc.get("manager_locks"), dict) else {}
        proto_locks_sc = lk_doc.get("proto_locks") if isinstance(lk_doc.get("proto_locks"), dict) else {}
        top3_locks_sc = lk_doc.get("top3_locks") if isinstance(lk_doc.get("top3_locks"), dict) else {}
        combined_pl_sc: List[Tuple[str, Dict[str, Any]]] = list(proto_locks_sc.items()) + [
            (k_t3, v_t3) for k_t3, v_t3 in top3_locks_sc.items() if k_t3 not in proto_locks_sc
        ]
        for k_pl, plk in combined_pl_sc:
            if not isinstance(plk, dict):
                continue
            lkey_pl = str(plk.get("ledger_id") or k_pl or plk.get("match_id") or "").strip()
            pk_pl = str(plk.get("raw_pick") or plk.get("prob_pick") or plk.get("pick") or "").strip()
            if not lkey_pl or not pk_pl:
                continue
            mp_pl = mgr_locks_sc.get(lkey_pl) if isinstance(mgr_locks_sc.get(lkey_pl), dict) else None
            ev_pl = str(mp_pl.get("raw_pick") or "") if mp_pl else ""
            odds_pl = plk.get("odds") if isinstance(plk.get("odds"), dict) else {}
            mtime_pl = str(plk.get("match_time") or plk.get("time") or "").strip()
            if not mtime_pl and plk.get("kickoff_ts"):
                try:
                    mtime_pl = datetime.fromtimestamp(float(plk["kickoff_ts"]), tz=KST).isoformat()
                except (TypeError, ValueError, OSError):
                    mtime_pl = ""
            init_conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    odd_h, odd_d, odd_a, ai_note, is_toto14,
                    api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END,
                    match_time = CASE
                        WHEN COALESCE(predictions.match_time, '') = '' THEN excluded.match_time
                        ELSE predictions.match_time
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    lkey_pl,
                    str(plk.get("competition") or plk.get("league") or "축구"),
                    str(plk.get("home") or ""),
                    str(plk.get("away") or ""),
                    pk_pl,
                    ev_pl,
                    odds_pl.get("h"),
                    odds_pl.get("d"),
                    odds_pl.get("a"),
                    str(plk.get("reason_ko") or plk.get("reason") or "")[:1000],
                    int(plk.get("fixture_id") or plk.get("api_fixture_id") or 0),
                    mtime_pl,
                    str(plk.get("engine_version") or ENGINE_VERSION),
                ),
            )

        for k_t14, t_lk in (lk_doc.get("toto14_locks") or {}).items():
            if not isinstance(t_lk, dict):
                continue
            t_mid = str(t_lk.get("id") or k_t14 or "").strip()
            if not t_mid:
                continue
            if not t_mid.startswith("TOTO14_") and not t_mid.startswith("G011_"):
                t_mid = f"TOTO14_{t_mid}"
            t_pick = str(t_lk.get("multi_pick_label") or t_lk.get("primary_mark") or t_lk.get("pick") or "").strip()
            if not t_pick:
                continue
            init_conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    ai_note, is_toto14, api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, 1, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    t_mid,
                    str(t_lk.get("league") or "축구 승무패"),
                    str(t_lk.get("home") or ""),
                    str(t_lk.get("away") or ""),
                    str(t_lk.get("pick") or f"일반 {t_lk.get('primary_mark')}"),
                    t_pick,
                    str(t_lk.get("reason_ko") or "")[:1000],
                    int(t_lk.get("fixture_id") or 0),
                    str(t_lk.get("time") or t_lk.get("match_time") or ""),
                    str(t_lk.get("engine_version") or ENGINE_VERSION),
                ),
            )

        for lkey_m, mp in mgr_locks_sc.items():
            if not isinstance(mp, dict):
                continue
            m_id_c = str(mp.get("ledger_id") or lkey_m or mp.get("match_id") or "").strip()
            raw_p_c = str(mp.get("raw_pick") or mp.get("label") or "").strip()
            if not m_id_c or not raw_p_c:
                continue
            kts_m = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
                mp.get("match_time") or mp.get("kickoff_at")
            )
            init_conn.execute(
                """
                INSERT INTO manager_predictions (
                    match_id, owner_rank, league, home_team, away_team,
                    raw_pick, decimal_odds, market_key, selection_side, line,
                    score_grain, expected_score, role_ko, stat_badge, ai_note,
                    api_fixture_id, match_time, kickoff_ts, analysis_version, locked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO NOTHING
                """,
                (
                    m_id_c,
                    int(mp.get("owner_rank") or mp.get("rank") or 0),
                    str(mp.get("league") or mp.get("competition") or "축구"),
                    str(mp.get("home") or ""),
                    str(mp.get("away") or ""),
                    raw_p_c,
                    float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                    str(mp.get("market_key") or ""),
                    str(mp.get("selection_side") or ""),
                    mp.get("line"),
                    str(mp.get("score_grain") or ""),
                    str(mp.get("expected_score") or mp.get("score_grain") or ""),
                    str(mp.get("role_ko") or ""),
                    str(mp.get("stat_badge") or ""),
                    str(mp.get("reason") or mp.get("precision_reason_ko") or "")[:1000],
                    int(mp.get("fixture_id") or 0),
                    str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                    float(kts_m) if kts_m is not None else None,
                    str(mp.get("engine_version") or ENGINE_VERSION),
                    str(mp.get("initial_pick_locked_at") or mp.get("frozen_at") or ""),
                ),
            )
        init_conn.commit()

    with connect_sqlite(pr_file, readonly=True) as conn:
        for r_fin in conn.execute(
            """
            SELECT match_id, actual_score, actual_result, api_fixture_id
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')
            ORDER BY id DESC LIMIT 300
            """
        ).fetchall():
            res_u = str(r_fin["actual_result"] or "").upper()
            if res_u == "FINISHED" and r_fin["actual_score"]:
                m_fin = re.match(r"^(\d+)\s*:\s*(\d+)$", str(r_fin["actual_score"]).strip())
                if m_fin:
                    settled_proto_scores[str(r_fin["match_id"])] = (
                        int(m_fin.group(1)),
                        int(m_fin.group(2)),
                        int(r_fin["api_fixture_id"] or 0),
                    )
            elif res_u in ("CANCELLED", "VOID"):
                voided_proto_by_mid[str(r_fin["match_id"])] = (
                    str(r_fin["actual_score"] or res_u),
                    int(r_fin["api_fixture_id"] or 0),
                )

        for r in conn.execute(
            """
            SELECT id, match_id, league, home_team, away_team, prob_pick, ev_pick,
                   api_fixture_id, match_time, is_toto14
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 200
            """
        ).fetchall():
            fid = int(r["api_fixture_id"] or 0)
            mid = str(r["match_id"] or "")
            kts = parse_kst_timestamp(r["match_time"])
            ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts, ref_now=now_ts)
            already_final_local = bool(isinstance(ls_hit, dict) and (ls_hit.get("final") or ls_hit.get("cancelled")))
            if not already_final_local and kts is not None and (now_ts - kts) < 98 * 60:
                continue
            pending_rows.append(dict(r))

        for rm in conn.execute(
            """
            SELECT id, match_id, league, home_team, away_team, raw_pick,
                   api_fixture_id, match_time, kickoff_ts
            FROM manager_predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 100
            """
        ).fetchall():
            fid = int(rm["api_fixture_id"] or 0)
            mid = str(rm["match_id"] or "")
            kts = rm["kickoff_ts"] if rm["kickoff_ts"] is not None else parse_kst_timestamp(rm["match_time"])
            ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts, ref_now=now_ts)
            already_final_local = bool(
                mid in settled_proto_scores
                or mid in voided_proto_by_mid
                or (isinstance(ls_hit, dict) and (ls_hit.get("final") or ls_hit.get("cancelled")))
            )
            if not already_final_local and kts is not None and (now_ts - float(kts)) < 98 * 60:
                continue
            pending_mgr_rows.append(dict(rm))

    if not pending_rows and not pending_mgr_rows:
        bk_sc_idle: Dict[str, Any] = {}
        try:
            bk_sc_idle = run_basketball_score_cycle(allow_network=allow_network, out_dir=base_dir)
        except Exception as bk_err:
            bk_sc_idle = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}
        return {"settled": 0, "manager_settled": 0, "checked": 0, "basketball": bk_sc_idle}

    scores_by_row_id: Dict[int, Tuple[int, int, int]] = {}
    mgr_scores_by_row_id: Dict[int, Tuple[int, int, int]] = {}
    voids_by_row_id: Dict[int, Tuple[str, int]] = {}
    mgr_voids_by_row_id: Dict[int, Tuple[str, int]] = {}
    need_api_fids: List[int] = []
    recovered_fids: Dict[int, int] = {}
    recovered_mgr_fids: Dict[int, int] = {}

    smap = load_clean_smart_mapping()
    client = ApiSportsClient(runtime_db=rt_file, allow_network=allow_network)
    try:
        with RuntimeCacheStore(rt_file, pr_file) as store:
            for row in pending_rows:
                rid = int(row["id"])
                fid = int(row["api_fixture_id"] or 0)
                mid = str(row["match_id"] or "")
                kts_r = parse_kst_timestamp(row.get("match_time"))

                if fid <= 0:
                    ident = resolve_fixture_identity(
                        {
                            "home": row.get("home_team") or "",
                            "away": row.get("away_team") or "",
                            "league": row.get("league") or "",
                            "match_time": row.get("match_time") or "",
                        },
                        store,
                        client=client if allow_network else None,
                        smart_map=smap,
                        purpose="score",
                    )
                    if ident.get("fixture_id"):
                        fid = int(ident["fixture_id"])
                        row["api_fixture_id"] = fid
                        recovered_fids[rid] = fid
                    elif kts_r is not None and (now_ts - float(kts_r)) > 48 * 3600.0:
                        voids_by_row_id[rid] = ("VOID", 0)
                        voided_proto_by_mid[mid] = ("VOID", 0)
                        continue

                ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts_r, ref_now=now_ts)
                if isinstance(ls_hit, dict):
                    st_l = str(ls_hit.get("status") or "").upper()
                    if ls_hit.get("cancelled") or st_l in _VOID_TERMINAL_SOCCER_STATUSES:
                        voids_by_row_id[rid] = (st_l or "CANC", fid)
                        voided_proto_by_mid[mid] = voids_by_row_id[rid]
                        continue
                    if ls_hit.get("final") and ls_hit.get("regulation_score"):
                        m_sc = re.match(r"^(\d+)\s*:\s*(\d+)$", str(ls_hit["regulation_score"]).strip())
                        if m_sc:
                            scores_by_row_id[rid] = (int(m_sc.group(1)), int(m_sc.group(2)), fid)
                            settled_proto_scores[mid] = scores_by_row_id[rid]
                            continue
                if fid > 0 and fid not in need_api_fids:
                    need_api_fids.append(fid)

            for mrow in pending_mgr_rows:
                mrid = int(mrow["id"])
                fid = int(mrow["api_fixture_id"] or 0)
                mid = str(mrow["match_id"] or "")
                kts_m = mrow.get("kickoff_ts") if mrow.get("kickoff_ts") is not None else parse_kst_timestamp(mrow.get("match_time"))

                if mid in settled_proto_scores:
                    rh_s, ra_s, fid_s = settled_proto_scores[mid]
                    use_fid = fid if fid > 0 else fid_s
                    if fid <= 0 and fid_s > 0:
                        recovered_mgr_fids[mrid] = fid_s
                    mgr_scores_by_row_id[mrid] = (rh_s, ra_s, use_fid)
                    continue
                if mid in voided_proto_by_mid:
                    vst, fid_s = voided_proto_by_mid[mid]
                    mgr_voids_by_row_id[mrid] = (vst, fid if fid > 0 else fid_s)
                    continue

                if fid <= 0:
                    ident = resolve_fixture_identity(
                        {
                            "home": mrow.get("home_team") or "",
                            "away": mrow.get("away_team") or "",
                            "league": mrow.get("league") or "",
                            "match_time": mrow.get("match_time") or "",
                        },
                        store,
                        client=client if allow_network else None,
                        smart_map=smap,
                        purpose="score",
                    )
                    if ident.get("fixture_id"):
                        fid = int(ident["fixture_id"])
                        mrow["api_fixture_id"] = fid
                        recovered_mgr_fids[mrid] = fid
                    elif kts_m is not None and (now_ts - float(kts_m)) > 48 * 3600.0:
                        mgr_voids_by_row_id[mrid] = ("VOID", 0)
                        continue

                ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts_m, ref_now=now_ts)
                if isinstance(ls_hit, dict):
                    st_l = str(ls_hit.get("status") or "").upper()
                    if ls_hit.get("cancelled") or st_l in _VOID_TERMINAL_SOCCER_STATUSES:
                        mgr_voids_by_row_id[mrid] = (st_l or "CANC", fid)
                        continue
                    if ls_hit.get("final") and ls_hit.get("regulation_score"):
                        m_sc = re.match(r"^(\d+)\s*:\s*(\d+)$", str(ls_hit["regulation_score"]).strip())
                        if m_sc:
                            mgr_scores_by_row_id[mrid] = (int(m_sc.group(1)), int(m_sc.group(2)), fid)
                            continue
                if fid > 0 and fid not in need_api_fids:
                    need_api_fids.append(fid)

            if need_api_fids and allow_network:
                fetched_map = fetch_live_and_finished_scores(
                    client,
                    need_api_fids,
                    ttl_override=30,
                    use_live_feed_first=False,
                )
                for row in pending_rows:
                    rid = int(row["id"])
                    if rid in scores_by_row_id or rid in voids_by_row_id:
                        continue
                    fid = int(row.get("api_fixture_id") or 0)
                    s_info = fetched_map.get(fid)
                    if not s_info:
                        continue
                    st_f = str(s_info.get("status") or "").upper()
                    if st_f in _VOID_TERMINAL_SOCCER_STATUSES:
                        voids_by_row_id[rid] = (st_f, fid)
                        voided_proto_by_mid[str(row.get("match_id") or "")] = (st_f, fid)
                    elif s_info.get("final"):
                        rh = s_info.get("regulation_home")
                        ra = s_info.get("regulation_away")
                        if rh is not None and ra is not None:
                            scores_by_row_id[rid] = (int(rh), int(ra), fid)
                            settled_proto_scores[str(row.get("match_id") or "")] = (int(rh), int(ra), fid)

                for mrow in pending_mgr_rows:
                    mrid = int(mrow["id"])
                    if mrid in mgr_scores_by_row_id or mrid in mgr_voids_by_row_id:
                        continue
                    mid = str(mrow.get("match_id") or "")
                    if mid in settled_proto_scores:
                        mgr_scores_by_row_id[mrid] = settled_proto_scores[mid]
                        continue
                    if mid in voided_proto_by_mid:
                        mgr_voids_by_row_id[mrid] = voided_proto_by_mid[mid]
                        continue
                    fid = int(mrow.get("api_fixture_id") or 0)
                    s_info = fetched_map.get(fid)
                    if not s_info:
                        continue
                    st_f = str(s_info.get("status") or "").upper()
                    if st_f in _VOID_TERMINAL_SOCCER_STATUSES:
                        mgr_voids_by_row_id[mrid] = (st_f, fid)
                    elif s_info.get("final"):
                        rh = s_info.get("regulation_home")
                        ra = s_info.get("regulation_away")
                        if rh is not None and ra is not None:
                            mgr_scores_by_row_id[mrid] = (int(rh), int(ra), fid)

                # Mirror terminal FT / VOID results from `run_score_cycle` into `live_scores.json`
                with _LIVE_SCORES_WRITE_LOCK:
                    cur_ls_doc = read_json_safe(ls_path_sc, {})
                    if not isinstance(cur_ls_doc, dict):
                        cur_ls_doc = {}
                    ls_dirty = False
                    mids_by_fid_sc: Dict[int, List[str]] = {}
                    for r_any in list(pending_rows) + list(pending_mgr_rows):
                        f_any = int(r_any.get("api_fixture_id") or 0)
                        m_any = str(r_any.get("match_id") or "").strip()
                        if f_any > 0 and m_any:
                            mids_by_fid_sc.setdefault(f_any, []).append(m_any)
                    for fid_f, s_info_f in fetched_map.items():
                        st_sh_f = str(s_info_f.get("status") or "").upper()
                        is_void_f = st_sh_f in _VOID_TERMINAL_SOCCER_STATUSES
                        is_fin_f = bool(s_info_f.get("final") or is_void_f)
                        if not is_fin_f:
                            continue
                        sc_fmt_f = st_sh_f if is_void_f else (s_info_f.get("live_score") or "0:0").replace(":", " : ")
                        payload_f = {
                            "fixture_id": fid_f,
                            "score": sc_fmt_f,
                            "status": st_sh_f,
                            "elapsed": s_info_f.get("elapsed"),
                            "is_live": False,
                            "final": True,
                            "cancelled": is_void_f,
                            "regulation_home": None if is_void_f else s_info_f.get("regulation_home"),
                            "regulation_away": None if is_void_f else s_info_f.get("regulation_away"),
                            "regulation_score": None if is_void_f else s_info_f.get("regulation_score"),
                            "event": _format_live_status_ko(st_sh_f, s_info_f.get("elapsed"), s_info_f.get("regulation_score")),
                        }
                        if cur_ls_doc.get(str(fid_f)) != payload_f:
                            cur_ls_doc[str(fid_f)] = payload_f
                            ls_dirty = True
                        for m_bind in mids_by_fid_sc.get(fid_f, []):
                            if cur_ls_doc.get(m_bind) != payload_f:
                                cur_ls_doc[m_bind] = payload_f
                                ls_dirty = True
                    if ls_dirty:
                        atomic_write_json(ls_path_sc, cur_ls_doc)
                        ls_doc = cur_ls_doc

            # Optional post-match Shots on Target / xG enrichment: gated above `_effective_live_reserve_vault()`
            if allow_network and client.allow_network:
                rem_q = int(client.get_quota_status().get("remaining", 0))
                live_vault = _effective_live_reserve_vault()
                if rem_q > live_vault:
                    all_settled_fids = [
                        fid_s for _, (_, _, fid_s) in (list(scores_by_row_id.items()) + list(mgr_scores_by_row_id.items()))
                        if fid_s > 0
                    ]
                    seen_fids: set[int] = set()
                    for fid_settled in all_settled_fids:
                        if fid_settled in seen_fids or len(seen_fids) >= 12:
                            continue
                        if int(client.get_quota_status().get("remaining", 0)) <= live_vault:
                            break
                        seen_fids.add(fid_settled)
                        if not store.get_general(f"completed_fixture_stats_v22_{fid_settled}"):
                            st_rows = client.request(
                                "/fixtures/statistics",
                                {"fixture": fid_settled},
                                purpose="analysis",
                                ttl_override=86400,
                            )
                            if st_rows:
                                store.set_general(f"completed_fixture_stats_v22_{fid_settled}", st_rows)
    finally:
        client.close()

    settled_count = 0
    mgr_settled_count = 0
    now_settled_iso = datetime.now(KST).isoformat(timespec="seconds")

    with connect_sqlite(pr_file, readonly=False) as wconn:
        for rid, new_fid in recovered_fids.items():
            wconn.execute("UPDATE predictions SET api_fixture_id = ? WHERE id = ?", (new_fid, rid))
        for mrid, new_fid in recovered_mgr_fids.items():
            wconn.execute("UPDATE manager_predictions SET api_fixture_id = ? WHERE id = ?", (new_fid, mrid))

        for row in pending_rows:
            rid = int(row["id"])
            if rid in voids_by_row_id:
                vst, fid_used = voids_by_row_id[rid]
                pm_json = json.dumps(
                    {"settled_at": now_settled_iso, "void_status": vst, "prob_pick_hit": None, "ev_pick_hit": None},
                    ensure_ascii=False,
                )
                wconn.execute(
                    """
                    UPDATE predictions
                    SET actual_score = ?,
                        actual_result = 'CANCELLED',
                        is_correct_prob = NULL,
                        is_correct_ev = NULL,
                        api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                        postmortem_json = ?
                    WHERE id = ?
                    """,
                    (vst, fid_used, fid_used, pm_json, rid),
                )
                settled_count += 1
                continue

            sc_tuple = scores_by_row_id.get(rid)
            if sc_tuple is None:
                continue
            rh, ra, fid_used = sc_tuple
            g_prob = grade_pick_label(row.get("prob_pick"), rh, ra)
            ev_txt = str(row.get("ev_pick") or "").strip()
            g_ev = grade_pick_label(ev_txt, rh, ra) if ev_txt else None
            act_wdl = "HOME" if rh > ra else ("DRAW" if rh == ra else "AWAY")
            sc_str = f"{rh}:{ra}"
            pm_json = json.dumps(
                {
                    "settled_at": now_settled_iso,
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
                    api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                    postmortem_json = ?
                WHERE id = ?
                """,
                (sc_str, g_prob, g_ev, fid_used, fid_used, pm_json, rid),
            )
            settled_count += 1

        for mrow in pending_mgr_rows:
            mrid = int(mrow["id"])
            if mrid in mgr_voids_by_row_id:
                vst, fid_used = mgr_voids_by_row_id[mrid]
                pm_json = json.dumps(
                    {"settled_at": now_settled_iso, "void_status": vst, "manager_pick_hit": None},
                    ensure_ascii=False,
                )
                wconn.execute(
                    """
                    UPDATE manager_predictions
                    SET actual_score = ?,
                        actual_result = 'CANCELLED',
                        is_correct = NULL,
                        api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                        postmortem_json = ?
                    WHERE id = ?
                    """,
                    (vst, fid_used, fid_used, pm_json, mrid),
                )
                mgr_settled_count += 1
                continue

            sc_tuple = mgr_scores_by_row_id.get(mrid)
            if sc_tuple is None:
                continue
            rh, ra, fid_used = sc_tuple
            g_mgr = grade_pick_label(mrow.get("raw_pick"), rh, ra)
            act_wdl = "HOME" if rh > ra else ("DRAW" if rh == ra else "AWAY")
            sc_str = f"{rh}:{ra}"
            pm_json = json.dumps(
                {
                    "settled_at": now_settled_iso,
                    "regulation_score": sc_str,
                    "outcome_1x2": act_wdl,
                    "manager_pick_hit": g_mgr,
                },
                ensure_ascii=False,
            )
            wconn.execute(
                """
                UPDATE manager_predictions
                SET actual_score = ?,
                    actual_result = 'FINISHED',
                    is_correct = ?,
                    api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                    postmortem_json = ?
                WHERE id = ?
                """,
                (sc_str, g_mgr, fid_used, fid_used, pm_json, mrid),
            )
            mgr_settled_count += 1

        wconn.commit()

    if settled_count > 0 or mgr_settled_count > 0:
        _prune_finished_matches_from_feeds(base_dir, ls_doc, pr_file)

    bk_sc_res: Dict[str, Any] = {}
    try:
        bk_sc_res = run_basketball_score_cycle(allow_network=allow_network, out_dir=base_dir)
    except Exception as bk_err:
        bk_sc_res = {"error": f"{type(bk_err).__name__}: {bk_err}"[:240]}

    return {
        "settled": settled_count,
        "manager_settled": mgr_settled_count,
        "checked": len(pending_rows) + len(pending_mgr_rows),
        "basketball": bk_sc_res,
    }

# ---------------------------------------------------------------------------
# 5B. Isolated Basketball Pipeline (15s Quarter Live, Permanent Lock & OT Auto-Grader)
# ---------------------------------------------------------------------------
def _resolve_basketball_paths(out_dir: Optional[Path] = None) -> Tuple[Path, Path]:
    base_dir = Path(out_dir) if out_dir else WORK_DIR
    bk_pr_file = (
        BASKETBALL_PREDICTIONS_DB_PATH
        if out_dir is None
        else (base_dir / BASKETBALL_PREDICTIONS_DB_PATH.name)
    )
    return base_dir, bk_pr_file


def grade_basketball_pick_label(
    pick_text: Optional[str],
    home_pts: int,
    away_pts: int,
    *,
    is_w5l14: bool = False,
) -> Optional[int]:
    """Grade Basketball Proto (`일반 승·패`, `핸디캡`, `언더/오버`) & Toto `승5패 14` strictly INCLUDING Overtime (`FT`/`AOT`)."""
    s = str(pick_text or "").strip()
    if not s or s.upper() in ("PASS", "PENDING", "NONE", "-"):
        return None
    hp, ap = int(home_pts), int(away_pts)

    # 1) Totals (`217.5 오버`, `162.5 언더`, etc.)
    m_tot = re.search(r"(\d+(?:\.\d+)?)\s*(오버|언더)", s)
    if m_tot:
        ln = float(m_tot.group(1))
        side = m_tot.group(2)
        tot = hp + ap
        if abs(tot - ln) < 1e-9:
            return None
        return 1 if (tot > ln if side == "오버" else tot < ln) else 0

    # 2) Point Spread Handicap (`홈 -10.5 핸디승`, `홈 -10.5 핸승`, `홈 +4.5 핸디승`, `홈 +8.5 핸디패`, `H -4.5 승`)
    hc_val: Optional[float] = None
    hc_oc: Optional[str] = None
    m_hc = re.search(r"(?:\[([+-]?\d+(?:\.\d+)?)\]|([+-]?\d+(?:\.\d+)?))\s*(?:핸디캡|핸디|핸)\s*(승|패)", s)
    if m_hc:
        hc_val = float(m_hc.group(1) if m_hc.group(1) is not None else m_hc.group(2))
        hc_oc = m_hc.group(3)
    else:
        m_hc_alt = re.search(r"(?:핸디캡|핸디|핸|H)\s*([+-]?\d+(?:\.\d+)?)\s*(?:핸디캡|핸디|핸)?\s*(승|패)", s, flags=re.IGNORECASE)
        if m_hc_alt:
            hc_val = float(m_hc_alt.group(1))
            hc_oc = m_hc_alt.group(2)

    if hc_val is not None and hc_oc is not None:
        diff = (hp + hc_val) - ap
        if abs(diff) < 1e-9:
            return None
        if hc_oc == "승":
            return 1 if diff > 0 else 0
        return 1 if diff < 0 else 0

    # 3) Basketball Toto `승5패 14` (`승` = Home >=6pt, `5` = Either <=5pt, `패` = Away >=6pt, plus `승+5` / `5+패`)
    has_w5l_token = bool("5" in s or "⑤" in s or ("+" in s and "핸디" not in s))
    if is_w5l14 or has_w5l_token:
        margin = hp - ap
        actual_w5l = "5" if abs(margin) <= 5 else ("승" if margin >= 6 else "패")
        s_norm = s.replace("⑤", "5")
        marks: List[str] = []
        if "승" in s_norm:
            marks.append("승")
        if re.search(r"(?:^|[+/\s일반단통복수])5(?:$|[+/\s])", s_norm) or s_norm == "5":
            marks.append("5")
        if "패" in s_norm:
            marks.append("패")
        if marks:
            return 1 if actual_w5l in marks else 0

    # 4) Basketball Proto 2-Way Moneyline (`일반 승`, `일반 패`, `단통 승`, `단통 패`, `홈승`, `원정승`, `승`, `패`)
    if hp == ap:
        return None
    actual_ml = "승" if hp > ap else "패"
    if s in ("홈승", "홈 승", "일반 홈승"):
        return 1 if actual_ml == "승" else 0
    if s in ("원정승", "원정 승", "일반 원정승"):
        return 1 if actual_ml == "패" else 0
    for mk in ("승", "패"):
        if f"일반 {mk}" in s or f"일반{mk}" in s or f"단통 {mk}" in s or f"단통{mk}" in s or s == mk:
            return 1 if actual_ml == mk else 0
    return None


def _load_basketball_locks(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or BASKETBALL_LOCKED_PICKS_PATH
    doc = read_json_safe(target, {})
    if not isinstance(doc, dict) or doc.get("schema_version") not in ("v22_bk_pure_logic_locks", "v43_bk_pure_logic_locks"):
        doc = {}
    doc["schema_version"] = "v43_bk_pure_logic_locks"
    doc.setdefault("proto_locks", {})
    doc.setdefault("manager_locks", {})
    doc.setdefault("top3_locks", {})
    doc.setdefault("w5l14_locks", {})
    return doc


def _is_bk_match_finished(
    mid: str,
    fid: Any,
    kts: Optional[float],
    ls_map: Dict[str, Any],
    settled_ids: set[str],
    ref_now: float,
    *,
    ledger_id: str = "",
    home: Any = "",
    away: Any = "",
) -> bool:
    return _is_match_finished(
        mid,
        fid,
        kts,
        ls_map,
        settled_ids,
        ref_now,
        ledger_id=ledger_id,
        home=home,
        away=away,
        active_window_hours=BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS,
    )


def _format_basketball_live_status_ko(
    status_short: str,
    timer_s: Optional[str],
    final_score: Optional[str],
    quarter_summary_ko: str = "",
) -> str:
    st_u = str(status_short or "").upper()
    tm = str(timer_s or "").strip()
    q_sfx = f" ({quarter_summary_ko})" if quarter_summary_ko else ""
    if st_u == "AOT":
        return f"연장종료 ({final_score or ''})".strip()
    if st_u == "FT":
        return f"종료 ({final_score or ''})".strip()
    if st_u == "HT":
        return f"하프타임{q_sfx}"
    if st_u == "BT":
        return f"쿼터휴식{q_sfx}"
    if st_u in ("Q1", "Q2", "Q3", "Q4"):
        q_no = st_u[1]
        return f"{q_no}쿼터 {tm} 진행 중{q_sfx}".replace("  ", " ").strip()
    if st_u == "OT":
        return f"연장전 {tm} 진행 중{q_sfx}".replace("  ", " ").strip()
    return f"진행 중 ({st_u}){q_sfx}".strip()


def _build_bk_live_payload_from_parts(
    fid: int,
    status_short: str,
    timer_s: str,
    hq: Dict[str, Optional[int]],
    aq: Dict[str, Optional[int]],
) -> Optional[Dict[str, Any]]:
    st_u = str(status_short or "").upper()
    if st_u not in BK_LIVE_STATUSES and st_u not in BK_FINISHED_STATUSES:
        return None
    hp = hq.get("total")
    ap = aq.get("total")
    if hp is None and any(hq.get(k) is not None for k in ("q1", "q2", "q3", "q4")):
        hp = sum(int(hq.get(k) or 0) for k in ("q1", "q2", "q3", "q4", "ot"))
    if ap is None and any(aq.get(k) is not None for k in ("q1", "q2", "q3", "q4")):
        ap = sum(int(aq.get(k) or 0) for k in ("q1", "q2", "q3", "q4", "ot"))
    if hp is None or ap is None:
        return None

    q_parts: List[str] = []
    for qi, qk in enumerate(("q1", "q2", "q3", "q4"), start=1):
        if hq.get(qk) is not None and aq.get(qk) is not None:
            q_parts.append(f"{qi}Q {hq[qk]}:{aq[qk]}")
    if hq.get("ot") is not None and aq.get("ot") is not None and ((hq["ot"] or 0) > 0 or (aq["ot"] or 0) > 0):
        q_parts.append(f"OT {hq['ot']}:{aq['ot']}")
    q_sum = " · ".join(q_parts)

    final_sc = f"{int(hp)}:{int(ap)}"
    sc_fmt = f"{int(hp)} : {int(ap)}"
    fh_h, fh_a = hq.get("fh"), aq.get("fh")
    fh_sc = f"{int(fh_h)}:{int(fh_a)}" if (fh_h is not None and fh_a is not None) else None
    is_fin = st_u in BK_FINISHED_STATUSES
    is_lv = st_u in BK_LIVE_STATUSES
    ev_txt = _format_basketball_live_status_ko(st_u, timer_s, final_sc if is_fin else None, q_sum)

    return {
        "fixture_id": int(fid),
        "sport": "basketball",
        "score": sc_fmt,
        "status": st_u,
        "elapsed": timer_s or None,
        "is_live": is_lv,
        "final": is_fin,
        "overtime": bool(st_u in ("OT", "AOT") or (hq.get("ot") or 0) > 0 or (aq.get("ot") or 0) > 0),
        "regulation_home": int(hp),
        "regulation_away": int(ap),
        "regulation_score": final_sc,
        "final_home": int(hp),
        "final_away": int(ap),
        "final_score": final_sc,
        "first_half_home": fh_h,
        "first_half_away": fh_a,
        "first_half_score": fh_sc,
        "quarter_summary_ko": q_sum,
        "home_quarters": hq,
        "away_quarters": aq,
        "event": ev_txt,
    }


def apply_basketball_locks_and_build_payloads(
    betman_doc: Dict[str, Any],
    proto_dossiers: Dict[str, Dict[str, Any]],
    round_result: Dict[str, Any],
    *,
    w5l_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    locks_path: Optional[Path] = None,
    live_scores: Optional[Dict[str, Any]] = None,
    settled_ids: Optional[set[str]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """Apply round-isolated permanent initial-pick locks for Basketball (`프로토 LIVE`, `TOP3`, `관리자 투자픽`, `승5패 14`)."""
    ref_now = now_ts if now_ts is not None else time.time()
    now_iso = datetime.fromtimestamp(ref_now, tz=timezone.utc).isoformat()
    locks = _load_basketball_locks(locks_path)
    proto_locks: Dict[str, Dict[str, Any]] = locks["proto_locks"]
    mgr_locks: Dict[str, Dict[str, Any]] = locks["manager_locks"]
    top3_locks: Dict[str, Dict[str, Any]] = locks["top3_locks"]
    w5l14_locks: Dict[str, Dict[str, Any]] = locks["w5l14_locks"]
    invalidated_bk_ids: List[str] = list(locks.get("_invalidated_ledger_ids") or [])

    ls_map: Dict[str, Any] = dict(live_scores) if isinstance(live_scores, dict) else dict(
        read_json_safe(BASKETBALL_LIVE_SCORES_PATH, {}) or {}
    )
    done_ids = settled_ids if settled_ids is not None else set()
    bk_round_id = str(((betman_doc.get("source_status") or {}).get("proto") or {}).get("round_id") or "").strip() or None

    for _mid_d, dos_d in (proto_dossiers or {}).items():
        if not isinstance(dos_d, dict):
            continue
        fid_d = int(dos_d.get("fixture_id") or 0)
        snap = dos_d.get("live_snapshot") if isinstance(dos_d.get("live_snapshot"), dict) else {}
        if fid_d > 0 and snap and str(fid_d) not in ls_map:
            lv_seed = _build_bk_live_payload_from_parts(
                fid_d,
                str(snap.get("status_short") or "NS"),
                str(snap.get("timer") or ""),
                snap.get("home_quarters") or {},
                snap.get("away_quarters") or {},
            )
            if lv_seed is not None:
                ls_map[str(fid_d)] = lv_seed

    mgr_disk_path = (locks_path.parent / "basketball_manager_picks.json") if locks_path else BASKETBALL_MANAGER_JSON_PATH
    existing_mgr_doc = read_json_safe(mgr_disk_path, {})
    if isinstance(existing_mgr_doc, dict) and existing_mgr_doc.get("engine_version") == BASKETBALL_ENGINE_VERSION:
        for boot_mp in (existing_mgr_doc.get("owner_private_slate") or []):
            if not isinstance(boot_mp, dict) or not boot_mp.get("raw_pick"):
                continue
            b_mid = str(boot_mp.get("match_id") or "").strip()
            b_kts = boot_mp.get("kickoff_timestamp") or boot_mp.get("kickoff_ts")
            b_lkey = str(boot_mp.get("ledger_id") or "").strip() or _build_proto_ledger_id(
                b_mid,
                boot_mp.get("home"),
                boot_mp.get("away"),
                match_time=boot_mp.get("match_time") or boot_mp.get("kickoff_at"),
                kickoff_ts=b_kts,
                round_id=bk_round_id,
                retained=True,
                sport="basketball",
            )
            ex_k, _ = _find_matching_lock_entry(
                mgr_locks, b_lkey, b_mid, boot_mp.get("home"), boot_mp.get("away"), b_kts, boot_mp.get("match_time")
            )
            if not ex_k and b_lkey:
                mgr_locks[b_lkey] = {**boot_mp, "ledger_id": b_lkey, "engine_version": BASKETBALL_ENGINE_VERSION}

    dash_disk_path = (locks_path.parent / "basketball_dashboard.json") if locks_path else BASKETBALL_DASHBOARD_JSON_PATH
    existing_dash_doc = read_json_safe(dash_disk_path, {})
    if isinstance(existing_dash_doc, dict) and (existing_dash_doc.get("source_meta") or {}).get("engine_version") == BASKETBALL_ENGINE_VERSION:
        for idx_bw, boot_w in enumerate((existing_dash_doc.get("w5l14") or existing_dash_doc.get("toto14") or []), start=1):
            if not isinstance(boot_w, dict) or boot_w.get("locked_initial_pick") is False:
                continue
            bw_key = str(boot_w.get("id") or f"W5L_{boot_w.get('round_id')}_{boot_w.get('game_no') or idx_bw}").strip()
            if bw_key and bw_key not in w5l14_locks and boot_w.get("primary_mark"):
                w5l14_locks[bw_key] = {
                    **boot_w,
                    "engine_version": BASKETBALL_ENGINE_VERSION,
                    "locked_at": boot_w.get("initial_pick_locked_at") or now_iso,
                }

    for lk_bucket in (proto_locks, mgr_locks, top3_locks, w5l14_locks):
        for k_old in list(lk_bucket.keys()):
            v_old = lk_bucket.get(k_old)
            if not isinstance(v_old, dict) or v_old.get("engine_version") != BASKETBALL_ENGINE_VERSION:
                lk_bucket.pop(k_old, None)

    pm_by_id = {str(m.get("id") or ""): m for m in (betman_doc.get("proto_matches") or []) if isinstance(m, dict)}
    proto_dos_by_day_pair: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for mid_pd, d_pd in (proto_dossiers or {}).items():
        if not isinstance(d_pd, dict):
            continue
        pm_pd = pm_by_id.get(str(mid_pd)) or {}
        kts_pd = d_pd.get("kickoff_ts") or parse_kst_timestamp(pm_pd.get("match_time") or pm_pd.get("time"))
        dp_k = _match_pair_day_key(
            d_pd.get("home_ko") or pm_pd.get("home"),
            d_pd.get("away_ko") or pm_pd.get("away"),
            pm_pd.get("match_time") or pm_pd.get("time"),
            kts_pd,
        )
        proto_dos_by_day_pair[dp_k] = d_pd

    # --- Basketball Toto `승5패 14` Permanent Initial-Pick Lock ---
    w5l_raw_rows = [r for r in (round_result.get("w5l14_slate") or round_result.get("toto14_slate") or []) if isinstance(r, dict)]
    w5l_round_id = w5l_raw_rows[0].get("round_id") if w5l_raw_rows else None
    if w5l_round_id is not None:
        for k_wr in list(w5l14_locks.keys()):
            v_wr = w5l14_locks.get(k_wr)
            if isinstance(v_wr, dict) and v_wr.get("round_id") not in (None, "", w5l_round_id):
                w5l14_locks.pop(k_wr, None)

    used_swing_ranks: set[int] = set()
    for idx_w, r_raw in enumerate(w5l_raw_rows, start=1):
        wid_k = str(r_raw.get("id") or f"W5L_{w5l_round_id}_{r_raw.get('game_no') or idx_w}").strip()
        prev_wlk = w5l14_locks.get(wid_k)
        if isinstance(prev_wlk, dict) and prev_wlk.get("primary_mark"):
            srk_old = int(prev_wlk.get("swing_rank") or 0)
            if 1 <= srk_old <= 3:
                used_swing_ranks.add(srk_old)

    w5l_slate: List[Dict[str, Any]] = []
    for idx_w, r in enumerate(w5l_raw_rows, start=1):
        r_copy = dict(r)
        r_copy["sport"] = "basketball"
        wid_raw = str(r_copy.get("id") or "").strip()
        wid_k = wid_raw or f"W5L_{w5l_round_id}_{r_copy.get('game_no') or idx_w}"
        dp_wk = _match_pair_day_key(r_copy.get("home"), r_copy.get("away"), r_copy.get("match_time") or r_copy.get("time"))
        w_dos = (
            ((w5l_dossiers or {}).get(wid_raw) if wid_raw else None)
            or proto_dos_by_day_pair.get(dp_wk)
            or {}
        )
        w_data_state = str(w_dos.get("data_state") or "READY")
        prev_wlk = w5l14_locks.get(wid_k) if isinstance(w5l14_locks.get(wid_k), dict) else None

        if prev_wlk and prev_wlk.get("primary_mark"):
            if not prev_wlk.get("fixture_id") and r_copy.get("fixture_id"):
                prev_wlk["fixture_id"] = r_copy["fixture_id"]
            for fk in (
                "primary_mark",
                "is_pillar",
                "swing_rank",
                "candidate_multi_marks",
                "candidate_multi_label",
                "ticket_marks",
                "pick",
                "multi_pick_label",
                "expected_score",
                "stat_badge",
                "reason_ko",
            ):
                if fk in prev_wlk:
                    r_copy[fk] = prev_wlk[fk]
            r_copy["fixture_id"] = r_copy.get("fixture_id") or prev_wlk.get("fixture_id")
            r_copy["home_logo"] = r_copy.get("home_logo") or prev_wlk.get("home_logo") or w_dos.get("home_logo")
            r_copy["away_logo"] = r_copy.get("away_logo") or prev_wlk.get("away_logo") or w_dos.get("away_logo")
            r_copy["lineup_badge"] = w_dos.get("lineup_badge") or r_copy.get("lineup_badge") or prev_wlk.get("lineup_badge")
            r_copy["locked_initial_pick"] = True
            r_copy["initial_pick_locked_at"] = prev_wlk.get("locked_at") or now_iso
        elif w_data_state != "DATA_PENDING" and r_copy.get("primary_mark") and r_copy.get("expected_score") != "-":
            srk_cur = int(r_copy.get("swing_rank") or 0)
            if srk_cur > 0:
                if srk_cur in used_swing_ranks or srk_cur > 3:
                    avail_slots = [s for s in (1, 2, 3) if s not in used_swing_ranks]
                    srk_cur = avail_slots[0] if avail_slots else 0
                if 1 <= srk_cur <= 3:
                    used_swing_ranks.add(srk_cur)
                    r_copy["swing_rank"] = srk_cur
                    c_marks = list(r_copy.get("candidate_multi_marks") or [r_copy["primary_mark"]])
                    c_lbl = "+".join(c_marks)
                    r_copy["candidate_multi_label"] = c_lbl
                    if srk_cur <= 2:
                        r_copy["ticket_marks"] = c_marks
                        r_copy["multi_pick_label"] = c_lbl
                    else:
                        r_copy["ticket_marks"] = [r_copy["primary_mark"]]
                        r_copy["multi_pick_label"] = r_copy["primary_mark"]
                else:
                    r_copy["swing_rank"] = 0
                    r_copy["candidate_multi_marks"] = [r_copy["primary_mark"]]
                    r_copy["candidate_multi_label"] = r_copy["primary_mark"]
                    r_copy["ticket_marks"] = [r_copy["primary_mark"]]
                    r_copy["multi_pick_label"] = r_copy["primary_mark"]

            r_copy["locked_initial_pick"] = True
            r_copy["initial_pick_locked_at"] = now_iso
            w5l14_locks[wid_k] = {
                **{k: v for k, v in r_copy.items() if k != "live"},
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "locked_at": now_iso,
            }
        else:
            r_copy["locked_initial_pick"] = False
            r_copy["initial_pick_locked_at"] = None

        w_kts_lv = parse_kst_timestamp(r_copy.get("match_time") or r_copy.get("time"))
        lv_w = _resolve_live_entry(
            ls_map, ledger_id=wid_k, raw_mid=wid_raw, fid=r_copy.get("fixture_id"), kts=w_kts_lv, ref_now=ref_now
        )
        if lv_w:
            r_copy["live"] = lv_w
        w5l_slate.append(r_copy)

    w5l_by_day_pair = {
        _match_pair_day_key(t.get("home"), t.get("away"), t.get("match_time") or t.get("time")): t
        for t in w5l_slate
    }

    lkey_by_mid: Dict[str, str] = {}
    res_by_lkey: Dict[str, Dict[str, Any]] = {}
    pm_by_lkey: Dict[str, Dict[str, Any]] = {}
    dos_by_lkey: Dict[str, Dict[str, Any]] = {}

    for res in (round_result.get("proto_results") or []):
        mid = str(res["match_id"])
        pm = pm_by_id.get(mid) or {}
        kts = res.get("kickoff_ts")
        mtime = res.get("match_time") or pm.get("match_time") or pm.get("time") or ""
        cand_lkey = _build_proto_ledger_id(
            mid,
            res["home"],
            res["away"],
            match_time=mtime,
            kickoff_ts=kts,
            round_id=bk_round_id,
            retained=bool(pm.get("retained_from_last_good")),
            sport="basketball",
        )
        ex_pk, ex_pv = _find_matching_lock_entry(proto_locks, cand_lkey, mid, res["home"], res["away"], kts, mtime)
        if ex_pk and ex_pv and str(ex_pv.get("ledger_id") or "").startswith("BK101_"):
            lkey = str(ex_pv["ledger_id"])
            if ex_pk != lkey:
                proto_locks[lkey] = proto_locks.pop(ex_pk)
        elif ex_pk and ex_pk != cand_lkey:
            proto_locks[cand_lkey] = proto_locks.pop(ex_pk)
            proto_locks[cand_lkey]["ledger_id"] = cand_lkey
            lkey = cand_lkey
        else:
            lkey = cand_lkey

        lkey_by_mid[mid] = lkey
        res_by_lkey[lkey] = res
        pm_by_lkey[lkey] = pm
        dos_by_lkey[lkey] = proto_dossiers.get(mid) or {}

    top3_rank_by_lkey = {
        lkey_by_mid[str(t["match_id"])]: int(t["top_rank"])
        for t in (round_result.get("proto_top3") or [])
        if str(t.get("match_id") or "") in lkey_by_mid
    }

    all_proto_cards: List[Dict[str, Any]] = []
    active_proto_cards: List[Dict[str, Any]] = []
    active_card_by_lkey: Dict[str, Dict[str, Any]] = {}

    for res in (round_result.get("proto_results") or []):
        mid = str(res["match_id"])
        lkey = lkey_by_mid[mid]
        pm = pm_by_id.get(mid) or {}
        dos = proto_dossiers.get(mid) or {}
        h_prof = dos.get("home") or {}
        a_prof = dos.get("away") or {}
        kts = res.get("kickoff_ts")
        mtime = res.get("match_time") or pm.get("match_time") or ""
        gate_state = str(res.get("gate_state") or "PENDING")
        is_sale_blocked = bool(pm.get("sale_blocked") or gate_state == "SALE_BLOCKED")

        synth = res.get("synth") or {}
        exp_sc = (synth.get("summary") or {}).get("expected_score")
        exp_fh_sc = (synth.get("summary") or {}).get("expected_fh_score")
        board_intent = (res.get("board") or {}).get("intent_ko", "")
        live_entry = _resolve_live_entry(
            ls_map, ledger_id=lkey, raw_mid=mid, fid=res.get("fixture_id"), kts=kts, ref_now=ref_now
        )
        match_started = _is_lock_started({"kickoff_ts": kts, "match_time": mtime}, ref_now, live_entry)

        cur_pp = res.get("proto_pick")
        prev_lock = proto_locks.get(lkey) if isinstance(proto_locks.get(lkey), dict) else None
        if prev_lock and not _is_same_fixture_record(prev_lock, res["home"], res["away"], kts, mtime):
            proto_locks.pop(lkey, None)
            prev_lock = None

        use_pp: Optional[Dict[str, Any]] = None
        is_locked = False
        locked_at: Optional[str] = None

        if is_sale_blocked and not match_started:
            proto_locks.pop(lkey, None)
            if lkey not in invalidated_bk_ids:
                invalidated_bk_ids.append(lkey)
            gate_state = "SALE_BLOCKED"
        elif prev_lock and prev_lock.get("raw_pick"):
            if not prev_lock.get("fixture_id") and res.get("fixture_id"):
                prev_lock["fixture_id"] = res.get("fixture_id")
            if kts is not None and not prev_lock.get("kickoff_ts"):
                prev_lock["kickoff_ts"] = kts
            prev_lock["match_id"] = mid
            prev_lock["ledger_id"] = lkey
            use_pp = prev_lock
            is_locked = True
            locked_at = prev_lock.get("locked_at") or now_iso
        elif cur_pp and cur_pp.get("raw_pick") and gate_state == "READY":
            lock_entry = {
                **cur_pp,
                "match_id": mid,
                "ledger_id": lkey,
                "sport": "basketball",
                "fixture_id": res.get("fixture_id"),
                "home": res["home"],
                "away": res["away"],
                "competition": res["league"],
                "match_time": mtime,
                "kickoff_ts": kts,
                "gate_state": gate_state,
                "score_grain": cur_pp.get("score_grain") or synth.get("score_grain"),
                "expected_score": cur_pp.get("expected_score") or exp_sc,
                "expected_fh_score": cur_pp.get("expected_fh_score") or exp_fh_sc,
                "lambda_home": synth.get("lambda_home"),
                "mu_away": synth.get("mu_away"),
                "domain_badges": list(synth.get("domain_badges") or []),
                "board_intent_ko": board_intent,
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "locked_at": now_iso,
            }
            proto_locks[lkey] = lock_entry
            use_pp = lock_entry
            is_locked = True
            locked_at = now_iso

        w5l_match = w5l_by_day_pair.get(_match_pair_day_key(res["home"], res["away"], mtime, kts))
        ui_meta = {
            "sport": "basketball",
            "proto_match_id": mid,
            "ledger_id": lkey,
            "home_logo": res.get("home_logo") or dos.get("home_logo"),
            "away_logo": res.get("away_logo") or dos.get("away_logo"),
            "home_form": _form_wdl_ko(h_prof.get("form_str") or ""),
            "away_form": _form_wdl_ko(a_prof.get("form_str") or ""),
            "h_rank_html": f"{h_prof['rank']}위" if h_prof.get("rank") else "",
            "a_rank_html": f"{a_prof['rank']}위" if a_prof.get("rank") else "",
            "odd_h": pm.get("odd_h"),
            "odd_d": None,
            "odd_a": pm.get("odd_a"),
            "handi_h": pm.get("handi_h"),
            "handi_d": None,
            "handi_a": pm.get("handi_a"),
            "handi_base": pm.get("handi_base"),
            "handicap_markets": pm.get("handicap_markets") or [],
            "uo_under": pm.get("uo_under"),
            "uo_over": pm.get("uo_over"),
            "uo_base": pm.get("uo_base"),
            "totals_markets": pm.get("totals_markets") or [],
            "w5l_market": pm.get("w5l_market"),
            "odds_pending": bool(pm.get("odds_pending")),
        }

        ko_iso = (
            datetime.fromtimestamp(float(kts), tz=KST).isoformat()
            if kts is not None
            else str(mtime)
        )

        raw_pick_str = use_pp.get("raw_pick") if use_pp else None
        odd_val = use_pp.get("decimal_odds") if use_pp else None
        reason_str = str((use_pp.get("reason_ko") if use_pp else res.get("gate_reason")) or "").strip()
        badge_str = str((use_pp.get("stat_badge") if use_pp else res.get("lineup_badge")) or "").strip()
        locked_grain = (use_pp.get("score_grain") if use_pp else None) or synth.get("score_grain")
        locked_exp_score = (use_pp.get("expected_score") if use_pp else None) or exp_sc
        locked_fh_score = (use_pp.get("expected_fh_score") if use_pp else None) or exp_fh_sc
        locked_badges = (
            use_pp.get("domain_badges")
            if (use_pp and use_pp.get("domain_badges"))
            else (synth.get("domain_badges") or [])
        )
        locked_intent = (
            use_pp.get("board_intent_ko")
            if (use_pp and use_pp.get("board_intent_ko"))
            else board_intent
        )

        card = {
            "id": mid,
            "match_id": mid,
            "ledger_id": lkey,
            "sport": "basketball",
            "sample_id": int(res.get("fixture_id") or (int(mid) if mid.isdigit() else 0)),
            "api_fixture_id": res.get("fixture_id"),
            "fixture_id": res.get("fixture_id"),
            "league": res["league"],
            "home": res["home"],
            "away": res["away"],
            "time": ko_iso,
            "match_time": mtime,
            "kickoff_ts": kts,
            "odds": {"h": pm.get("odd_h"), "d": None, "a": pm.get("odd_a")},
            "handicap_markets": pm.get("handicap_markets") or [],
            "totals_markets": pm.get("totals_markets") or [],
            "w5l_market": pm.get("w5l_market"),
            "prob_pick": raw_pick_str,
            "pick": raw_pick_str,
            "official_pick": raw_pick_str,
            "recommended_pick": raw_pick_str,
            "raw_pick": raw_pick_str,
            "prob_odd": odd_val,
            "odd": odd_val,
            "market_key": use_pp.get("market_key") if use_pp else None,
            "selection_side": use_pp.get("selection_side") if use_pp else None,
            "line": use_pp.get("line") if use_pp else None,
            "score_grain": locked_grain,
            "lambda_home": (use_pp.get("lambda_home") if (use_pp and use_pp.get("lambda_home") is not None) else synth.get("lambda_home")),
            "mu_away": (use_pp.get("mu_away") if (use_pp and use_pp.get("mu_away") is not None) else synth.get("mu_away")),
            "expected_score": locked_exp_score,
            "expected_fh_score": locked_fh_score,
            "status": "SELECTED" if is_locked else gate_state,
            "pick_gate_state": "READY" if is_locked else gate_state,
            "pick_gate_reason": res.get("gate_reason"),
            "stat_badge": badge_str,
            "reason": reason_str,
            "analysis_reason": reason_str,
            "board_intent_ko": locked_intent,
            "domain_badges": locked_badges,
            "top3_rank": None,
            "w5l14_pick": w5l_match.get("pick") if w5l_match else None,
            "toto14_pick": w5l_match.get("pick") if w5l_match else None,
            "locked_initial_pick": is_locked,
            "initial_pick_locked_at": locked_at,
            "lineup_verification_state": "ROTATION_VERIFIED",
            "lineup_verification_badge": dos.get("lineup_badge") or "🏀 주전 로테이션·쿼터 템포 검증",
            "ui_display_meta": ui_meta,
            "home_team_id": h_prof.get("team_id"),
            "home_logo": ui_meta["home_logo"],
            "home_form": ui_meta["home_form"],
            "away_team_id": a_prof.get("team_id"),
            "away_logo": ui_meta["away_logo"],
            "away_form": ui_meta["away_form"],
            "live": live_entry,
            "tactical_summary": {
                "home_pf5": h_prof.get("pf5"),
                "away_pf5": a_prof.get("pf5"),
                "home_pa5": h_prof.get("pa5"),
                "away_pa5": a_prof.get("pa5"),
                "home_fh_pf": h_prof.get("first_half_pf"),
                "away_fh_pf": a_prof.get("first_half_pf"),
                "home_q4_net": h_prof.get("q4_net_margin"),
                "away_q4_net": a_prof.get("q4_net_margin"),
                "home_reb": h_prof.get("reb_for_pg"),
                "away_reb": a_prof.get("reb_for_pg"),
                "home_reb_margin": h_prof.get("reb_margin_pg"),
                "away_reb_margin": a_prof.get("reb_margin_pg"),
                "home_fg3": h_prof.get("fg3_made_pg"),
                "away_fg3": a_prof.get("fg3_made_pg"),
                "home_pace": h_prof.get("pace_poss"),
                "away_pace": a_prof.get("pace_poss"),
                "home_b2b": h_prof.get("is_b2b"),
                "away_b2b": a_prof.get("is_b2b"),
                "home_rest_days": h_prof.get("rest_days"),
                "away_rest_days": a_prof.get("rest_days"),
                "home_ace": h_prof.get("ace_name"),
                "away_ace": a_prof.get("ace_name"),
                "home_ace_ppg": h_prof.get("ace_ppg"),
                "away_ace_ppg": a_prof.get("ace_ppg"),
            },
        }
        all_proto_cards.append(card)

        if is_sale_blocked:
            continue
        if _is_bk_match_finished(
            mid, res.get("fixture_id"), kts, ls_map, done_ids, ref_now,
            ledger_id=lkey, home=res["home"], away=res["away"],
        ):
            continue

        active_proto_cards.append(card)
        active_card_by_lkey[lkey] = card

    for bucket_bk in (top3_locks, mgr_locks):
        for k_b in list(bucket_bk.keys()):
            v_b = bucket_bk.get(k_b)
            if not isinstance(v_b, dict):
                bucket_bk.pop(k_b, None)
                continue
            if not str(k_b).startswith("BK101_"):
                kts_b = v_b.get("kickoff_timestamp") or v_b.get("kickoff_ts") or parse_kst_timestamp(
                    v_b.get("match_time") or v_b.get("kickoff_at")
                )
                new_lk = _build_proto_ledger_id(
                    v_b.get("match_id") or v_b.get("id") or k_b,
                    v_b.get("home"),
                    v_b.get("away"),
                    match_time=v_b.get("match_time") or v_b.get("kickoff_at"),
                    kickoff_ts=kts_b,
                    round_id=bk_round_id,
                    retained=True,
                    sport="basketball",
                )
                if new_lk:
                    v_b["ledger_id"] = new_lk
                    bucket_bk.pop(k_b, None)
                    bucket_bk.setdefault(new_lk, v_b)

    has_live_bk_board = bool(betman_doc.get("proto_matches"))

    # --- Basketball TOP 3 Permanent Lock & In-Play Retention ---
    top3_cards: List[Dict[str, Any]] = []
    for lkey_t3, v_t3 in list(top3_locks.items()):
        if not isinstance(v_t3, dict) or not v_t3.get("raw_pick"):
            top3_locks.pop(lkey_t3, None)
            continue
        mid_t3 = str(v_t3.get("match_id") or v_t3.get("id") or "")
        kts_t3 = v_t3.get("kickoff_ts") or parse_kst_timestamp(v_t3.get("match_time"))
        if _is_bk_match_finished(
            mid_t3, v_t3.get("fixture_id"), kts_t3, ls_map, done_ids, ref_now,
            ledger_id=lkey_t3, home=v_t3.get("home"), away=v_t3.get("away"),
        ):
            top3_locks.pop(lkey_t3, None)
            continue
        lv_t3 = _resolve_live_entry(ls_map, ledger_id=lkey_t3, raw_mid=mid_t3, fid=v_t3.get("fixture_id"), kts=kts_t3, ref_now=ref_now)
        started_t3 = _is_lock_started(v_t3, ref_now, lv_t3)
        pm_t3 = pm_by_lkey.get(lkey_t3) or {}
        res_t3 = res_by_lkey.get(lkey_t3) or {}
        if not started_t3 and (
            pm_t3.get("sale_blocked")
            or res_t3.get("gate_state") == "SALE_BLOCKED"
            or (has_live_bk_board and lkey_t3 not in res_by_lkey)
        ):
            top3_locks.pop(lkey_t3, None)
            continue

        base_c = active_card_by_lkey.get(lkey_t3)
        if base_c:
            top3_cards.append({
                **base_c,
                "top3_rank": int(v_t3.get("top3_rank") or 99),
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "locked_at": v_t3.get("locked_at") or now_iso,
            })
        else:
            top3_cards.append({
                **v_t3,
                "id": mid_t3,
                "match_id": mid_t3,
                "ledger_id": lkey_t3,
                "sport": "basketball",
                "pick": v_t3.get("raw_pick"),
                "prob_pick": v_t3.get("raw_pick"),
                "official_pick": v_t3.get("raw_pick"),
                "recommended_pick": v_t3.get("raw_pick"),
                "odd": v_t3.get("decimal_odds"),
                "prob_odd": v_t3.get("decimal_odds"),
                "locked_initial_pick": True,
                "live": lv_t3,
            })

    existing_top3_lkeys = {str(c.get("ledger_id") or c["id"]) for c in top3_cards}
    if len(top3_cards) < 3:
        cand_t3 = sorted(top3_rank_by_lkey.items(), key=lambda kv: kv[1])
        for lkey_cand, rk_cand in cand_t3:
            if len(top3_cards) >= 3:
                break
            if lkey_cand in existing_top3_lkeys or lkey_cand in top3_locks:
                continue
            c_obj = active_card_by_lkey.get(lkey_cand)
            if not c_obj or not c_obj.get("raw_pick") or not c_obj.get("locked_initial_pick"):
                continue
            kts_c = c_obj.get("kickoff_ts")
            if kts_c is not None and float(kts_c) <= ref_now:
                continue
            t3_new = {
                **c_obj,
                "top3_rank": rk_cand,
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "locked_at": now_iso,
            }
            top3_cards.append(t3_new)
            existing_top3_lkeys.add(lkey_cand)
            top3_locks[lkey_cand] = {
                "id": c_obj["id"],
                "match_id": c_obj["id"],
                "ledger_id": lkey_cand,
                "sport": "basketball",
                "fixture_id": c_obj.get("fixture_id"),
                "home": c_obj["home"],
                "away": c_obj["away"],
                "league": c_obj["league"],
                "time": c_obj.get("time"),
                "match_time": c_obj.get("match_time"),
                "kickoff_ts": kts_c,
                "raw_pick": c_obj.get("raw_pick"),
                "decimal_odds": c_obj.get("odd"),
                "score_grain": c_obj.get("score_grain"),
                "expected_score": c_obj.get("expected_score"),
                "expected_fh_score": c_obj.get("expected_fh_score"),
                "top3_rank": rk_cand,
                "stat_badge": c_obj.get("stat_badge"),
                "reason": c_obj.get("reason"),
                "home_logo": c_obj.get("home_logo"),
                "away_logo": c_obj.get("away_logo"),
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "locked_at": now_iso,
            }

    top3_cards.sort(key=lambda c: int(c.get("top3_rank") or 99))
    for idx_t3, tc in enumerate(top3_cards, start=1):
        tc["top3_rank"] = idx_t3
        lk_tc = str(tc.get("ledger_id") or "")
        if lk_tc in active_card_by_lkey:
            active_card_by_lkey[lk_tc]["top3_rank"] = idx_t3

    # --- Basketball Manager Investment Picks TOP 10 ---
    owner_slate: List[Dict[str, Any]] = []
    archived_mgr_keys: List[Tuple[float, str]] = []

    for lkey_lk, v_lk in list(mgr_locks.items()):
        if not isinstance(v_lk, dict) or not v_lk.get("raw_pick"):
            mgr_locks.pop(lkey_lk, None)
            continue
        mid_lk = str(v_lk.get("match_id") or "")
        kts_lk = v_lk.get("kickoff_timestamp") or v_lk.get("kickoff_ts") or parse_kst_timestamp(
            v_lk.get("match_time") or v_lk.get("kickoff_at")
        )
        fid_lk = v_lk.get("fixture_id")
        dos_lk = dos_by_lkey.get(lkey_lk) or {}
        res_lk = res_by_lkey.get(lkey_lk) or {}
        pm_lk = pm_by_lkey.get(lkey_lk) or {}
        if not fid_lk and res_lk.get("fixture_id"):
            fid_lk = res_lk.get("fixture_id")
            v_lk["fixture_id"] = fid_lk
            v_lk["sample_id"] = int(fid_lk)

        if _is_bk_match_finished(
            mid_lk, fid_lk, kts_lk, ls_map, done_ids, ref_now,
            ledger_id=lkey_lk, home=v_lk.get("home"), away=v_lk.get("away"),
        ):
            archived_mgr_keys.append((float(kts_lk or 0.0), lkey_lk))
            continue

        lv_lk = _resolve_live_entry(ls_map, ledger_id=lkey_lk, raw_mid=mid_lk, fid=fid_lk, kts=kts_lk, ref_now=ref_now)
        started_lk = _is_lock_started(v_lk, ref_now, lv_lk)
        if not started_lk and (
            pm_lk.get("sale_blocked")
            or res_lk.get("gate_state") == "SALE_BLOCKED"
            or (has_live_bk_board and lkey_lk not in res_by_lkey)
        ):
            mgr_locks.pop(lkey_lk, None)
            if lkey_lk not in invalidated_bk_ids:
                invalidated_bk_ids.append(lkey_lk)
            continue

        cur_mid_display = str((res_lk.get("match_id") if res_lk else None) or mid_lk)
        refreshed_lk = {
            **v_lk,
            "match_id": cur_mid_display,
            "ledger_id": lkey_lk,
            "sport": "basketball",
            "fixture_id": fid_lk,
            "kickoff_timestamp": kts_lk,
            "home_logo": v_lk.get("home_logo") or res_lk.get("home_logo") or dos_lk.get("home_logo"),
            "away_logo": v_lk.get("away_logo") or res_lk.get("away_logo") or dos_lk.get("away_logo"),
            "locked_initial_pick": True,
            "initial_pick_locked_at": v_lk.get("initial_pick_locked_at") or v_lk.get("frozen_at") or now_iso,
            "lineup_verification_badge": dos_lk.get("lineup_badge") or v_lk.get("lineup_verification_badge") or "🏀 주전 로테이션·쿼터 템포 검증",
            "live": lv_lk,
            "engine_version": BASKETBALL_ENGINE_VERSION,
        }
        mgr_locks[lkey_lk] = refreshed_lk
        owner_slate.append(refreshed_lk)

    if len(archived_mgr_keys) > MAX_ARCHIVED_MANAGER_LOCKS:
        archived_mgr_keys.sort(key=lambda x: x[0])
        for _, old_lkey in archived_mgr_keys[:-MAX_ARCHIVED_MANAGER_LOCKS]:
            mgr_locks.pop(old_lkey, None)

    if len(owner_slate) < 10:
        for mp in (round_result.get("owner_private_slate") or []):
            if len(owner_slate) >= 10:
                break
            mid = str(mp.get("match_id") or "").strip()
            if not mid or mid not in lkey_by_mid:
                continue
            lkey = lkey_by_mid[mid]
            if lkey in mgr_locks:
                continue
            res_m = res_by_lkey.get(lkey) or {}
            pm_m = pm_by_lkey.get(lkey) or {}
            if str(res_m.get("gate_state") or "") != "READY" or pm_m.get("sale_blocked"):
                continue
            kts = mp.get("kickoff_ts")
            if _is_bk_match_finished(
                mid, mp.get("fixture_id"), kts, ls_map, done_ids, ref_now,
                ledger_id=lkey, home=mp.get("home"), away=mp.get("away"),
            ):
                continue
            if kts is not None and float(kts) <= ref_now:
                continue

            dos = proto_dossiers.get(mid) or {}
            synth_m = res_m.get("synth") or {}
            ko_iso = datetime.fromtimestamp(float(kts), tz=timezone.utc).isoformat() if kts else ""
            live_entry = _resolve_live_entry(ls_map, ledger_id=lkey, raw_mid=mid, fid=mp.get("fixture_id"), kts=kts, ref_now=ref_now)

            mgr_item = {
                "match_id": mid,
                "ledger_id": lkey,
                "sport": "basketball",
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
                "home_logo": mp.get("home_logo") or dos.get("home_logo"),
                "away_logo": mp.get("away_logo") or dos.get("away_logo"),
                "market_key": mp["market_key"],
                "raw_pick": mp["raw_pick"],
                "label": mp["raw_pick"],
                "selection_side": mp["selection_side"],
                "line": mp.get("line"),
                "odd": mp["decimal_odds"],
                "decimal_odds": mp["decimal_odds"],
                "score_grain": mp.get("score_grain"),
                "expected_score": mp.get("expected_score"),
                "expected_fh_score": mp.get("expected_fh_score"),
                "conviction_score": mp.get("conviction_score"),
                "role_ko": mp.get("role_ko"),
                "sniper_triggers": mp.get("triggers") or [],
                "locked_initial_pick": True,
                "initial_pick_locked_at": now_iso,
                "lineup_verification_state": "ROTATION_VERIFIED",
                "lineup_verification_badge": dos.get("lineup_badge") or "🏀 주전 로테이션·쿼터 템포 검증",
                "rank": mp["owner_rank"],
                "owner_rank": mp["owner_rank"],
                "member_rank": mp["member_rank"],
                "stat_badge": str(mp.get("stat_badge") or ""),
                "reason": str(mp.get("reason_ko") or ""),
                "precision_reason_ko": str(mp.get("reason_ko") or ""),
                "domain_badges": list(synth_m.get("domain_badges") or []),
                "live": live_entry,
                "tier": "VIP_TOP2" if mp["owner_rank"] <= 2 else "OWNER_PICK",
                "status": "SELECTED",
                "engine_version": BASKETBALL_ENGINE_VERSION,
                "frozen_at": now_iso,
            }
            mgr_locks[lkey] = mgr_item
            owner_slate.append(mgr_item)

    owner_slate.sort(
        key=lambda x: (
            -float(x.get("conviction_score") or 0.0),
            float(x.get("kickoff_timestamp") or 0.0),
        )
    )

    picks_dict: Dict[str, Dict[str, Any]] = {}
    for idx_rk, item_m in enumerate(owner_slate, start=1):
        item_m["rank"] = idx_rk
        item_m["owner_rank"] = idx_rk
        item_m["member_rank"] = idx_rk
        item_m["tier"] = "VIP_TOP2" if idx_rk <= 2 else "OWNER_PICK"
        picks_dict[str(item_m["match_id"])] = item_m

    locks["_invalidated_ledger_ids"] = invalidated_bk_ids[-100:]
    locks["updated_at"] = now_iso

    active_doubles = sum(1 for r in w5l_slate if len(r.get("ticket_marks") or []) >= 2)
    comb_cnt = 1
    for r in w5l_slate:
        comb_cnt *= max(1, len(r.get("ticket_marks") or ["5"]))
    five_cnt = sum(1 for r in w5l_slate if r.get("primary_mark") == "5")
    w5l14_meta = {
        "sport": "basketball",
        "game_type": "w5l14",
        "total_games": len(w5l_slate),
        "round_id": w5l_round_id,
        "unit_price": 1000,
        "active_double_count": active_doubles if w5l_slate else 0,
        "primary_five_count": five_cnt,
        "primary_draw_count": five_cnt,
        "combination_count": comb_cnt if w5l_slate else 0,
        "estimated_cost": (comb_cnt * 1000) if w5l_slate else 0,
    }

    manager_payload = {
        "sport": "basketball",
        "generated_at": now_iso,
        "engine_version": BASKETBALL_ENGINE_VERSION,
        "decision_source": BASKETBALL_ENGINE_VERSION,
        "owner_private_count": len(owner_slate),
        "paid_member_status": "SELECTED" if owner_slate else "PASS",
        "premium_member_count": len(owner_slate[:2]),
        "initial_picks_locked": True,
        "owner_private_slate": owner_slate,
        "paid_member_top1": owner_slate[0] if owner_slate else None,
        "premium_member_top2": owner_slate[:2],
        "picks": picks_dict,
    }

    dashboard_payload = {
        "sport": "basketball",
        "source_meta": {
            "sport": "basketball",
            "generated_at": now_iso,
            "engine_version": BASKETBALL_ENGINE_VERSION,
            "decision_source": BASKETBALL_ENGINE_VERSION,
            "betman_proto_count": len(active_proto_cards),
            "display_proto_count": len(active_proto_cards),
            "proto_parity_ok": True,
            "betman_w5l14_count": len(betman_doc.get("w5l_14_matches") or []),
            "display_w5l14_count": len(w5l_slate),
            "w5l14_parity_ok": len(betman_doc.get("w5l_14_matches") or []) == len(w5l_slate),
            "match_count": len(active_proto_cards),
            "w5l14_round_id": w5l_round_id,
            "toto14_round_id": w5l_round_id,
            "initial_picks_locked": True,
        },
        "proto": active_proto_cards,
        "top3": top3_cards,
        "w5l14": w5l_slate,
        "w5l14_meta": w5l14_meta,
        "toto14": w5l_slate,
        "toto14_meta": w5l14_meta,
        "manager_product_mode": BASKETBALL_ENGINE_VERSION,
        "manager_analyst_picks": owner_slate,
    }
    _sanitize_basketball_payload_logos(
        dashboard_payload,
        manager_payload,
        locks,
        all_proto_cards,
        base_dir=(locks_path.parent if locks_path else WORK_DIR),
        allow_network=False,
    )
    return dashboard_payload, manager_payload, locks, all_proto_cards


def sync_basketball_predictions_to_db(
    proto_cards_for_db: Sequence[Dict[str, Any]],
    w5l_rows_for_db: Sequence[Dict[str, Any]],
    locks_doc: Dict[str, Any],
    *,
    db_path: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> int:
    """Persist round-isolated Basketball Proto, Manager (`manager_predictions`), and `승5패 14` picks into `basketball_predictions.db`."""
    target_db = Path(db_path) if db_path else BASKETBALL_PREDICTIONS_DB_PATH
    init_cache_db(target_db)
    ref_now = now_ts if now_ts is not None else time.time()
    mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
    invalidated_ids = [str(x).strip() for x in (locks_doc.get("_invalidated_ledger_ids") or []) if str(x).strip()]
    upserted = 0

    with connect_sqlite(target_db, readonly=False) as conn:
        _ensure_manager_predictions_table(conn)

        for inv_id in invalidated_ids:
            if inv_id not in mgr_locks:
                conn.execute(
                    "DELETE FROM manager_predictions WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
                conn.execute(
                    "UPDATE predictions SET ev_pick = '' WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
            if inv_id not in (locks_doc.get("proto_locks") or {}):
                conn.execute(
                    "DELETE FROM predictions WHERE match_id = ? AND UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'",
                    (inv_id,),
                )
        locks_doc["_invalidated_ledger_ids"] = []

        settled_ids = {
            str(r["match_id"])
            for r in conn.execute(
                "SELECT match_id FROM predictions WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')"
            ).fetchall()
        }
        existing_ids = {
            str(r["match_id"])
            for r in conn.execute("SELECT match_id FROM predictions").fetchall()
        }

        for card in proto_cards_for_db:
            if not card.get("locked_initial_pick"):
                continue
            lkey = str(card.get("ledger_id") or card.get("id") or "").strip()
            prob_pick = card.get("prob_pick")
            if not lkey or not prob_pick or lkey in settled_ids:
                continue

            mp = mgr_locks.get(lkey) if isinstance(mgr_locks.get(lkey), dict) else None
            ev_pick = str(mp.get("raw_pick") or "") if mp else ""
            odds = card.get("odds") or {}

            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    odd_h, odd_d, odd_a, ai_note, is_toto14,
                    api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    ev_pick = CASE
                        WHEN COALESCE(predictions.ev_pick, '') = '' AND excluded.ev_pick != ''
                        THEN excluded.ev_pick
                        ELSE predictions.ev_pick
                    END,
                    odd_h = COALESCE(predictions.odd_h, excluded.odd_h),
                    odd_a = COALESCE(predictions.odd_a, excluded.odd_a),
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    lkey,
                    card.get("league") or "농구",
                    card.get("home") or "",
                    card.get("away") or "",
                    str(prob_pick),
                    ev_pick,
                    odds.get("h"),
                    None,
                    odds.get("a"),
                    str(card.get("reason") or "")[:1000],
                    int(card.get("api_fixture_id") or 0),
                    str(card.get("match_time") or card.get("time") or ""),
                    BASKETBALL_ENGINE_VERSION,
                ),
            )
            upserted += 1

        for lkey_m, mp in mgr_locks.items():
            if not isinstance(mp, dict):
                continue
            m_id_clean = str(mp.get("ledger_id") or lkey_m or mp.get("match_id") or "").strip()
            raw_m_pick = str(mp.get("raw_pick") or mp.get("label") or "").strip()
            if not m_id_clean or not raw_m_pick:
                continue
            kts_m = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
                mp.get("match_time") or mp.get("kickoff_at")
            )
            conn.execute(
                """
                INSERT INTO manager_predictions (
                    match_id, owner_rank, league, home_team, away_team,
                    raw_pick, decimal_odds, market_key, selection_side, line,
                    score_grain, expected_score, role_ko, stat_badge, ai_note,
                    api_fixture_id, match_time, kickoff_ts, analysis_version, locked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    api_fixture_id = CASE
                        WHEN COALESCE(manager_predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE manager_predictions.api_fixture_id
                    END,
                    kickoff_ts = COALESCE(manager_predictions.kickoff_ts, excluded.kickoff_ts),
                    match_time = CASE
                        WHEN COALESCE(manager_predictions.match_time, '') = '' THEN excluded.match_time
                        ELSE manager_predictions.match_time
                    END
                WHERE UPPER(COALESCE(manager_predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    m_id_clean,
                    int(mp.get("owner_rank") or mp.get("rank") or 0),
                    str(mp.get("league") or mp.get("competition") or "농구"),
                    str(mp.get("home") or ""),
                    str(mp.get("away") or ""),
                    raw_m_pick,
                    float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                    str(mp.get("market_key") or ""),
                    str(mp.get("selection_side") or ""),
                    mp.get("line"),
                    str(mp.get("score_grain") or ""),
                    str(mp.get("expected_score") or mp.get("score_grain") or ""),
                    str(mp.get("role_ko") or ""),
                    str(mp.get("stat_badge") or ""),
                    str(mp.get("reason") or mp.get("precision_reason_ko") or "")[:1000],
                    int(mp.get("fixture_id") or 0),
                    str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                    float(kts_m) if kts_m is not None else None,
                    str(mp.get("engine_version") or BASKETBALL_ENGINE_VERSION),
                    str(mp.get("initial_pick_locked_at") or mp.get("frozen_at") or ""),
                ),
            )
            upserted += 1

        for w_row in w5l_rows_for_db:
            if w_row.get("locked_initial_pick") is False:
                continue
            w_mid = str(w_row.get("id") or "").strip()
            if not w_mid or w_mid in settled_ids:
                continue
            if not w_mid.startswith("BK_W5L_"):
                w_mid = f"BK_W5L_{w_mid}"
            kts_w = parse_kst_timestamp(w_row.get("time") or w_row.get("match_time"))
            if kts_w is not None and kts_w <= ref_now and w_mid in existing_ids:
                continue
            w_prim = str(w_row.get("primary_mark") or w_row.get("pick") or "").strip()
            w_multi = str(w_row.get("multi_pick_label") or w_prim).strip()
            if not w_prim:
                continue
            conn.execute(
                """
                INSERT INTO predictions (
                    match_id, league, home_team, away_team,
                    prob_pick, prob_pick_prob, ev_pick, ev_pick_prob,
                    ai_note, is_toto14, api_fixture_id, match_time, analysis_version
                ) VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, 1, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    prob_pick = CASE
                        WHEN COALESCE(predictions.prob_pick, '') = '' THEN excluded.prob_pick
                        ELSE predictions.prob_pick
                    END,
                    ev_pick = CASE
                        WHEN COALESCE(predictions.ev_pick, '') = '' THEN excluded.ev_pick
                        ELSE predictions.ev_pick
                    END,
                    api_fixture_id = CASE
                        WHEN COALESCE(predictions.api_fixture_id, 0) <= 0 AND excluded.api_fixture_id > 0
                        THEN excluded.api_fixture_id
                        ELSE predictions.api_fixture_id
                    END
                WHERE UPPER(COALESCE(predictions.actual_result, 'PENDING')) = 'PENDING'
                """,
                (
                    w_mid,
                    w_row.get("league") or "농구 승5패",
                    w_row.get("home") or "",
                    w_row.get("away") or "",
                    w_prim,
                    w_multi,
                    str(w_row.get("reason_ko") or "")[:1000],
                    int(w_row.get("fixture_id") or 0),
                    str(w_row.get("match_time") or w_row.get("time") or ""),
                    BASKETBALL_ENGINE_VERSION,
                ),
            )
            upserted += 1

        conn.commit()
    return upserted

def _sync_latest_live_and_prune_basketball_payloads_in_memory(
    dash_payload: Dict[str, Any],
    mgr_payload: Dict[str, Any],
    ls_doc: Dict[str, Any],
    settled_proto: set[str],
    settled_mgr: set[str],
    ref_now: float,
) -> None:
    for w_item in (dash_payload.get("w5l14") or []):
        if not isinstance(w_item, dict):
            continue
        w_mid = str(w_item.get("id") or "")
        w_kts = parse_kst_timestamp(w_item.get("match_time") or w_item.get("time"))
        lv_w = _resolve_live_entry(ls_doc, ledger_id=w_mid, raw_mid=w_mid, fid=w_item.get("fixture_id"), kts=w_kts, ref_now=ref_now)
        if lv_w is not None:
            w_item["live"] = lv_w

    fresh_proto: List[Dict[str, Any]] = []
    for c in (dash_payload.get("proto") or []):
        if not isinstance(c, dict):
            continue
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        fid = c.get("api_fixture_id") or c.get("fixture_id")
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            c["live"] = lv
        if _is_bk_match_finished(mid, fid, kts, ls_doc, settled_proto, ref_now, ledger_id=lkey, home=c.get("home"), away=c.get("away")):
            continue
        fresh_proto.append(c)

    fresh_top3: List[Dict[str, Any]] = []
    for c in (dash_payload.get("top3") or []):
        if not isinstance(c, dict):
            continue
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        fid = c.get("api_fixture_id") or c.get("fixture_id")
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            c["live"] = lv
        if _is_bk_match_finished(mid, fid, kts, ls_doc, settled_proto, ref_now, ledger_id=lkey, home=c.get("home"), away=c.get("away")):
            continue
        fresh_top3.append(c)
    for idx_t, tc in enumerate(fresh_top3, start=1):
        tc["top3_rank"] = idx_t

    fresh_mgr: List[Dict[str, Any]] = []
    for p in (mgr_payload.get("owner_private_slate") or []):
        if not isinstance(p, dict):
            continue
        mid = str(p.get("match_id") or p.get("id") or "")
        lkey = str(p.get("ledger_id") or "")
        fid = p.get("fixture_id")
        kts = p.get("kickoff_timestamp") or parse_kst_timestamp(p.get("match_time") or p.get("kickoff_at"))
        lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
        if lv is not None:
            p["live"] = lv
        if _is_bk_match_finished(mid, fid, kts, ls_doc, settled_mgr, ref_now, ledger_id=lkey, home=p.get("home"), away=p.get("away")):
            continue
        fresh_mgr.append(p)

    for rk_i, item_p in enumerate(fresh_mgr, start=1):
        item_p["rank"] = rk_i
        item_p["owner_rank"] = rk_i
        item_p["member_rank"] = rk_i
        item_p["tier"] = "VIP_TOP2" if rk_i <= 2 else "OWNER_PICK"

    dash_payload["proto"] = fresh_proto
    dash_payload["top3"] = fresh_top3
    dash_payload["manager_analyst_picks"] = fresh_mgr
    smeta = dash_payload.setdefault("source_meta", {})
    smeta["betman_proto_count"] = len(fresh_proto)
    smeta["display_proto_count"] = len(fresh_proto)
    smeta["match_count"] = len(fresh_proto)

    mgr_payload["owner_private_slate"] = fresh_mgr
    mgr_payload["owner_private_count"] = len(fresh_mgr)
    mgr_payload["paid_member_status"] = "SELECTED" if fresh_mgr else "PASS"
    mgr_payload["paid_member_top1"] = fresh_mgr[0] if fresh_mgr else None
    mgr_payload["premium_member_top2"] = fresh_mgr[:2]
    mgr_payload["premium_member_count"] = len(fresh_mgr[:2])
    mgr_payload["picks"] = {str(x["match_id"]): x for x in fresh_mgr if x.get("match_id")}


def _refresh_basketball_live_entries_in_feeds(base_dir: Path, ls_doc: Dict[str, Any]) -> None:
    dash_p = base_dir / "basketball_dashboard.json"
    mgr_p = base_dir / "basketball_manager_picks.json"
    ref_now = time.time()

    with _BK_FEED_PRUNE_LOCK:
        dash = read_json_safe(dash_p, None)
        if isinstance(dash, dict):
            dash_changed = False
            for list_key in ("proto", "top3", "w5l14", "toto14", "manager_analyst_picks"):
                for item in (dash.get(list_key) or []):
                    if not isinstance(item, dict):
                        continue
                    mid = str(item.get("id") or item.get("match_id") or "")
                    lkey = str(item.get("ledger_id") or "")
                    fid = item.get("api_fixture_id") or item.get("fixture_id")
                    kts = item.get("kickoff_ts") or item.get("kickoff_timestamp") or parse_kst_timestamp(
                        item.get("match_time") or item.get("time")
                    )
                    lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
                    if lv is not None and item.get("live") != lv:
                        item["live"] = lv
                        dash_changed = True
            if dash_changed:
                atomic_write_json(dash_p, dash)

        mgr = read_json_safe(mgr_p, None)
        if isinstance(mgr, dict):
            mgr_changed = False
            slate = list(mgr.get("owner_private_slate") or [])
            for item in slate:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("match_id") or item.get("id") or "")
                lkey = str(item.get("ledger_id") or "")
                fid = item.get("fixture_id")
                kts = item.get("kickoff_timestamp") or parse_kst_timestamp(item.get("match_time") or item.get("kickoff_at"))
                lv = _resolve_live_entry(ls_doc, ledger_id=lkey, raw_mid=mid, fid=fid, kts=kts, ref_now=ref_now)
                if lv is not None and item.get("live") != lv:
                    item["live"] = lv
                    mgr_changed = True
            if mgr_changed:
                mgr["paid_member_top1"] = slate[0] if slate else None
                mgr["premium_member_top2"] = slate[:2]
                mgr["picks"] = {str(x["match_id"]): x for x in slate if isinstance(x, dict) and x.get("match_id")}
                atomic_write_json(mgr_p, mgr)


def _prune_finished_basketball_matches_from_feeds(
    base_dir: Path,
    ls_doc: Dict[str, Any],
    bk_pr_file: Path,
) -> int:
    dash_p = base_dir / "basketball_dashboard.json"
    mgr_p = base_dir / "basketball_manager_picks.json"
    settled_proto = _load_settled_match_ids(bk_pr_file, table_only="predictions")
    settled_mgr = _load_settled_match_ids(bk_pr_file, table_only="manager_predictions") | settled_proto
    ref_now = time.time()
    pruned_count = 0

    with _BK_FEED_PRUNE_LOCK:
        mgr = read_json_safe(mgr_p, None)
        new_mgr_slate: Optional[List[Dict[str, Any]]] = None
        if isinstance(mgr, dict):
            old_slate = list(mgr.get("owner_private_slate") or [])
            new_slate = [
                p for p in old_slate
                if isinstance(p, dict)
                and not _is_bk_match_finished(
                    str(p.get("match_id") or p.get("id") or ""),
                    p.get("fixture_id"),
                    p.get("kickoff_timestamp") or parse_kst_timestamp(p.get("match_time") or p.get("kickoff_at")),
                    ls_doc,
                    settled_mgr,
                    ref_now,
                    ledger_id=str(p.get("ledger_id") or ""),
                    home=p.get("home"),
                    away=p.get("away"),
                )
            ]
            if len(new_slate) != len(old_slate):
                for rk_i, item_p in enumerate(new_slate, start=1):
                    item_p["rank"] = rk_i
                    item_p["owner_rank"] = rk_i
                    item_p["member_rank"] = rk_i
                    item_p["tier"] = "VIP_TOP2" if rk_i <= 2 else "OWNER_PICK"
                mgr["owner_private_slate"] = new_slate
                mgr["owner_private_count"] = len(new_slate)
                mgr["paid_member_status"] = "SELECTED" if new_slate else "PASS"
                mgr["paid_member_top1"] = new_slate[0] if new_slate else None
                mgr["premium_member_top2"] = new_slate[:2]
                mgr["premium_member_count"] = len(new_slate[:2])
                mgr["picks"] = {str(x["match_id"]): x for x in new_slate if x.get("match_id")}
                atomic_write_json(mgr_p, mgr)
                new_mgr_slate = new_slate

        dash = read_json_safe(dash_p, None)
        if isinstance(dash, dict):
            old_proto = list(dash.get("proto") or [])
            new_proto = [
                c for c in old_proto
                if isinstance(c, dict)
                and not _is_bk_match_finished(
                    str(c.get("id") or c.get("match_id") or ""),
                    c.get("api_fixture_id") or c.get("fixture_id"),
                    c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time")),
                    ls_doc,
                    settled_proto,
                    ref_now,
                    ledger_id=str(c.get("ledger_id") or ""),
                    home=c.get("home"),
                    away=c.get("away"),
                )
            ]
            old_top3 = list(dash.get("top3") or [])
            new_top3 = [
                c for c in old_top3
                if isinstance(c, dict)
                and not _is_bk_match_finished(
                    str(c.get("id") or c.get("match_id") or ""),
                    c.get("api_fixture_id") or c.get("fixture_id"),
                    c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time")),
                    ls_doc,
                    settled_proto,
                    ref_now,
                    ledger_id=str(c.get("ledger_id") or ""),
                    home=c.get("home"),
                    away=c.get("away"),
                )
            ]
            if len(new_proto) != len(old_proto) or len(new_top3) != len(old_top3) or new_mgr_slate is not None:
                pruned_count += len(old_proto) - len(new_proto)
                for idx_t, tc in enumerate(new_top3, start=1):
                    tc["top3_rank"] = idx_t
                dash["proto"] = new_proto
                dash["top3"] = new_top3
                if new_mgr_slate is not None:
                    dash["manager_analyst_picks"] = new_mgr_slate
                smeta = dash.setdefault("source_meta", {})
                smeta["display_proto_count"] = len(new_proto)
                smeta["match_count"] = len(new_proto)
                atomic_write_json(dash_p, dash)

    return pruned_count


def run_basketball_master_cycle(
    *,
    allow_network: bool = True,
    skip_betman_scrape: bool = False,
    betman_path: Optional[Path] = None,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Full Basketball Master Cycle (`sports=bk` Proto + `bk1` 승5패 14 -> Stats -> 5-Step Brain -> Race-Free Feeds & DB)."""
    base_dir, default_bk_pr = _resolve_basketball_paths(out_dir)
    bk_pr_file = Path(predictions_db) if predictions_db else default_bk_pr
    bm_file = Path(betman_path) if betman_path else (base_dir / "basketball_betman_data.json")

    if allow_network and not skip_betman_scrape and betman_path is None:
        betman_doc = collect_and_save_basketball_betman_data(bm_file)
    else:
        betman_doc = load_basketball_betman_data(bm_file)

    proto_matches = betman_doc.get("proto_matches") or []
    w5l_matches = betman_doc.get("w5l_14_matches") or []

    proto_dossiers, w5l_dossiers, quota_meta = build_basketball_round_dossiers(
        proto_matches,
        w5l_matches,
        now_ts=now_ts,
    )
    round_res = analyze_basketball_full_round(
        proto_matches,
        proto_dossiers,
        w5l_matches=w5l_matches,
        w5l_dossiers=w5l_dossiers,
        now_ts=now_ts,
    )

    ls_path = base_dir / "basketball_live_scores.json"
    lk_path = base_dir / "basketball_locks.json"
    settled_ids = _load_settled_match_ids(bk_pr_file)

    dash_payload, mgr_payload, updated_locks, all_proto_cards = apply_basketball_locks_and_build_payloads(
        betman_doc,
        proto_dossiers,
        round_res,
        w5l_dossiers=w5l_dossiers,
        locks_path=lk_path,
        live_scores=read_json_safe(ls_path, {}),
        settled_ids=settled_ids,
        now_ts=now_ts,
    )
    _sanitize_basketball_payload_logos(
        dash_payload,
        mgr_payload,
        updated_locks,
        all_proto_cards,
        base_dir=base_dir,
        allow_network=allow_network,
    )
    dash_payload["source_meta"]["api_usage"] = quota_meta

    db_rows = sync_basketball_predictions_to_db(
        all_proto_cards,
        dash_payload["w5l14"],
        updated_locks,
        db_path=bk_pr_file,
        now_ts=now_ts,
    )
    _strip_transient_payload_keys(dash_payload, mgr_payload, updated_locks, all_proto_cards)

    with _BK_FEED_PRUNE_LOCK:
        latest_ls = read_json_safe(ls_path, {}) or {}
        latest_settled_proto = _load_settled_match_ids(bk_pr_file, table_only="predictions")
        latest_settled_mgr = _load_settled_match_ids(bk_pr_file, table_only="manager_predictions") | latest_settled_proto
        _sync_latest_live_and_prune_basketball_payloads_in_memory(
            dash_payload,
            mgr_payload,
            latest_ls if isinstance(latest_ls, dict) else {},
            latest_settled_proto,
            latest_settled_mgr,
            now_ts if now_ts is not None else time.time(),
        )
        atomic_write_json(lk_path, updated_locks)
        atomic_write_json(base_dir / "basketball_dashboard.json", dash_payload)
        atomic_write_json(base_dir / "basketball_manager_picks.json", mgr_payload)

    return {
        "proto_count": len(dash_payload["proto"]),
        "top3_count": len(dash_payload["top3"]),
        "manager_count": len(mgr_payload["owner_private_slate"]),
        "w5l14_count": len(dash_payload["w5l14"]),
        "db_upserted": db_rows,
        "api_usage": quota_meta,
    }


def run_basketball_live_score_tick(
    *,
    allow_network: bool = True,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """15-second real-time Basketball quarter (`1Q~4Q/OT`) live score poller & immediate `FT/AOT` settlement trigger."""
    base_dir, default_bk_pr = _resolve_basketball_paths(out_dir)
    bk_pr_file = Path(predictions_db) if predictions_db else default_bk_pr

    dash = read_json_safe(base_dir / "basketball_dashboard.json", {}) or {}
    mgr_doc = read_json_safe(base_dir / "basketball_manager_picks.json", {}) or {}
    lk_doc = read_json_safe(base_dir / "basketball_locks.json", {}) or {}
    ls_path = base_dir / "basketball_live_scores.json"
    prev_ls = read_json_safe(ls_path, {})
    if not isinstance(prev_ls, dict):
        prev_ls = {}

    now_ts = time.time()
    active_fids: List[int] = []
    fid_to_mids: Dict[int, List[str]] = {}
    active_dates: set[str] = set()

    proto_locks_vals = list((lk_doc.get("proto_locks") or {}).values()) if isinstance(lk_doc.get("proto_locks"), dict) else []
    mgr_locks_vals = list((lk_doc.get("manager_locks") or {}).values()) if isinstance(lk_doc.get("manager_locks"), dict) else []
    w5l_locks_vals = list((lk_doc.get("w5l14_locks") or {}).values()) if isinstance(lk_doc.get("w5l14_locks"), dict) else []
    all_tracked = (
        list(dash.get("proto") or [])
        + list(dash.get("w5l14") or [])
        + list(mgr_doc.get("owner_private_slate") or [])
        + proto_locks_vals
        + mgr_locks_vals
        + w5l_locks_vals
    )

    for c in all_tracked:
        if not isinstance(c, dict):
            continue
        fid = int(c.get("api_fixture_id") or c.get("fixture_id") or 0)
        mid = str(c.get("id") or c.get("match_id") or "")
        lkey = str(c.get("ledger_id") or "")
        if fid <= 0 or (not mid and not lkey):
            continue
        existing_s = prev_ls.get(str(fid)) or (prev_ls.get(lkey) if lkey else None)
        if isinstance(existing_s, dict) and existing_s.get("final") is True and (
            existing_s.get("final_score") or existing_s.get("cancelled")
        ):
            continue

        kts = (
            c.get("kickoff_ts")
            or c.get("kickoff_timestamp")
            or parse_kst_timestamp(c.get("match_time") or c.get("time") or c.get("kickoff_at"))
        )
        if kts is not None:
            mins_to_ko = (float(kts) - now_ts) / 60.0
            if -300.0 <= mins_to_ko <= 4.0:
                if fid not in fid_to_mids:
                    active_fids.append(fid)
                slot_keys = fid_to_mids.setdefault(fid, [])
                for k_reg in (lkey, mid):
                    if k_reg and k_reg not in slot_keys:
                        slot_keys.append(k_reg)
                active_dates.add(datetime.fromtimestamp(float(kts), tz=KST).strftime("%Y-%m-%d"))

    if not active_fids or not allow_network:
        return {"polled_fixtures": 0, "changed_matches": 0, "newly_finished": 0}

    live_api_map = fetch_basketball_live_scores_by_dates(sorted(active_dates))
    if not live_api_map:
        return {"polled_fixtures": len(active_fids), "changed_matches": 0, "newly_finished": 0}

    changed_matches = 0
    newly_finished = 0
    with _BK_LIVE_SCORES_WRITE_LOCK:
        ls_doc = read_json_safe(ls_path, {})
        if not isinstance(ls_doc, dict):
            ls_doc = {}

        for fid in active_fids:
            s_info = live_api_map.get(fid)
            if not isinstance(s_info, dict):
                continue
            st_short = str(s_info.get("status_short") or "").upper()
            if st_short in _VOID_TERMINAL_BK_STATUSES:
                payload_s: Optional[Dict[str, Any]] = {
                    "fixture_id": int(fid),
                    "sport": "basketball",
                    "score": st_short,
                    "status": st_short,
                    "elapsed": None,
                    "is_live": False,
                    "final": True,
                    "cancelled": True,
                    "overtime": False,
                    "regulation_home": None,
                    "regulation_away": None,
                    "regulation_score": None,
                    "final_home": None,
                    "final_away": None,
                    "final_score": None,
                    "event": f"경기취소/연기 ({st_short})",
                }
            else:
                payload_s = _build_bk_live_payload_from_parts(
                    fid,
                    st_short,
                    str(s_info.get("timer") or ""),
                    s_info.get("home_quarters") or {},
                    s_info.get("away_quarters") or {},
                )
            if payload_s is None:
                continue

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

    if changed_matches > 0:
        try:
            _refresh_basketball_live_entries_in_feeds(base_dir, ls_doc)
        except Exception:
            pass

    if newly_finished > 0:
        try:
            run_basketball_score_cycle(allow_network=allow_network, predictions_db=bk_pr_file, out_dir=base_dir)
            _prune_finished_basketball_matches_from_feeds(base_dir, ls_doc, bk_pr_file)
        except Exception:
            pass

    return {
        "polled_fixtures": len(active_fids),
        "changed_matches": changed_matches,
        "newly_finished": newly_finished,
    }


def run_basketball_score_cycle(
    *,
    allow_network: bool = True,
    predictions_db: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Auto-Settle `PENDING` Basketball rows in `basketball_predictions.db` strictly INCLUDING Overtime (`FT` / `AOT`)."""
    base_dir, default_bk_pr = _resolve_basketball_paths(out_dir)
    bk_pr_file = Path(predictions_db) if predictions_db else default_bk_pr
    if not bk_pr_file.is_file():
        return {"settled": 0, "manager_settled": 0, "checked": 0}

    ls_doc = read_json_safe(base_dir / "basketball_live_scores.json", {}) or {}
    lk_doc = _load_basketball_locks(base_dir / "basketball_locks.json")
    now_ts = time.time()

    pending_rows: List[Dict[str, Any]] = []
    pending_mgr_rows: List[Dict[str, Any]] = []
    settled_proto_scores: Dict[str, Tuple[int, int, int, Dict[str, Any]]] = {}
    voided_proto_by_mid: Dict[str, Tuple[str, int]] = {}

    with connect_sqlite(bk_pr_file, readonly=False) as init_conn:
        _ensure_manager_predictions_table(init_conn)
        for lkey_m, mp in (lk_doc.get("manager_locks") or {}).items():
            if not isinstance(mp, dict):
                continue
            m_id_c = str(mp.get("ledger_id") or lkey_m or mp.get("match_id") or "").strip()
            raw_p_c = str(mp.get("raw_pick") or mp.get("label") or "").strip()
            if not m_id_c or not raw_p_c:
                continue
            kts_m = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
                mp.get("match_time") or mp.get("kickoff_at")
            )
            init_conn.execute(
                """
                INSERT INTO manager_predictions (
                    match_id, owner_rank, league, home_team, away_team,
                    raw_pick, decimal_odds, market_key, selection_side, line,
                    score_grain, expected_score, role_ko, stat_badge, ai_note,
                    api_fixture_id, match_time, kickoff_ts, analysis_version, locked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO NOTHING
                """,
                (
                    m_id_c,
                    int(mp.get("owner_rank") or mp.get("rank") or 0),
                    str(mp.get("league") or mp.get("competition") or "농구"),
                    str(mp.get("home") or ""),
                    str(mp.get("away") or ""),
                    raw_p_c,
                    float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                    str(mp.get("market_key") or ""),
                    str(mp.get("selection_side") or ""),
                    mp.get("line"),
                    str(mp.get("score_grain") or ""),
                    str(mp.get("expected_score") or mp.get("score_grain") or ""),
                    str(mp.get("role_ko") or ""),
                    str(mp.get("stat_badge") or ""),
                    str(mp.get("reason") or mp.get("precision_reason_ko") or "")[:1000],
                    int(mp.get("fixture_id") or 0),
                    str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                    float(kts_m) if kts_m is not None else None,
                    str(mp.get("engine_version") or BASKETBALL_ENGINE_VERSION),
                    str(mp.get("initial_pick_locked_at") or mp.get("frozen_at") or ""),
                ),
            )
        init_conn.commit()

    with connect_sqlite(bk_pr_file, readonly=True) as conn:
        for r_fin in conn.execute(
            """
            SELECT match_id, actual_score, actual_result, api_fixture_id
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, '')) IN ('FINISHED', 'CANCELLED', 'VOID')
            ORDER BY id DESC LIMIT 300
            """
        ).fetchall():
            res_u = str(r_fin["actual_result"] or "").upper()
            if res_u == "FINISHED" and r_fin["actual_score"]:
                m_fin = re.match(r"^(\d+)\s*:\s*(\d+)$", str(r_fin["actual_score"]).strip())
                if m_fin:
                    settled_proto_scores[str(r_fin["match_id"])] = (
                        int(m_fin.group(1)),
                        int(m_fin.group(2)),
                        int(r_fin["api_fixture_id"] or 0),
                        {},
                    )
            elif res_u in ("CANCELLED", "VOID"):
                voided_proto_by_mid[str(r_fin["match_id"])] = (
                    str(r_fin["actual_score"] or res_u),
                    int(r_fin["api_fixture_id"] or 0),
                )

        for r in conn.execute(
            """
            SELECT id, match_id, league, home_team, away_team, prob_pick, ev_pick,
                   api_fixture_id, match_time, is_toto14
            FROM predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 200
            """
        ).fetchall():
            fid = int(r["api_fixture_id"] or 0)
            mid = str(r["match_id"] or "")
            kts = parse_kst_timestamp(r["match_time"])
            ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts, ref_now=now_ts)
            already_final_local = bool(isinstance(ls_hit, dict) and (ls_hit.get("final") or ls_hit.get("cancelled")))
            if not already_final_local and kts is not None and (now_ts - kts) < 112 * 60:
                continue
            pending_rows.append(dict(r))

        for rm in conn.execute(
            """
            SELECT id, match_id, league, home_team, away_team, raw_pick,
                   api_fixture_id, match_time, kickoff_ts
            FROM manager_predictions
            WHERE UPPER(COALESCE(actual_result, 'PENDING')) = 'PENDING'
            ORDER BY id DESC LIMIT 100
            """
        ).fetchall():
            fid = int(rm["api_fixture_id"] or 0)
            mid = str(rm["match_id"] or "")
            kts = rm["kickoff_ts"] if rm["kickoff_ts"] is not None else parse_kst_timestamp(rm["match_time"])
            ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts, ref_now=now_ts)
            already_final_local = bool(
                mid in settled_proto_scores
                or mid in voided_proto_by_mid
                or (isinstance(ls_hit, dict) and (ls_hit.get("final") or ls_hit.get("cancelled")))
            )
            if not already_final_local and kts is not None and (now_ts - float(kts)) < 112 * 60:
                continue
            pending_mgr_rows.append(dict(rm))

    if not pending_rows and not pending_mgr_rows:
        return {"settled": 0, "manager_settled": 0, "checked": 0}

    scores_by_row_id: Dict[int, Tuple[int, int, int, Dict[str, Any]]] = {}
    mgr_scores_by_row_id: Dict[int, Tuple[int, int, int, Dict[str, Any]]] = {}
    voids_by_row_id: Dict[int, Tuple[str, int]] = {}
    mgr_voids_by_row_id: Dict[int, Tuple[str, int]] = {}
    need_dates: set[str] = set()
    need_fids: List[int] = []
    recovered_fids: Dict[int, int] = {}
    recovered_mgr_fids: Dict[int, int] = {}

    for row in pending_rows:
        rid = int(row["id"])
        fid = int(row.get("api_fixture_id") or 0)
        mid = str(row.get("match_id") or "")
        kts_r = parse_kst_timestamp(row.get("match_time"))
        ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts_r, ref_now=now_ts)
        if isinstance(ls_hit, dict):
            st_l = str(ls_hit.get("status") or "").upper()
            if ls_hit.get("cancelled") or st_l in _VOID_TERMINAL_BK_STATUSES:
                voids_by_row_id[rid] = (st_l or "CANC", fid)
                voided_proto_by_mid[mid] = voids_by_row_id[rid]
                continue
            sc_raw = ls_hit.get("final_score") or ls_hit.get("regulation_score")
            if ls_hit.get("final") and sc_raw:
                m_sc = re.match(r"^(\d+)\s*:\s*(\d+)$", str(sc_raw).strip())
                if m_sc:
                    meta_d = {
                        "first_half_score": ls_hit.get("first_half_score"),
                        "quarter_summary_ko": ls_hit.get("quarter_summary_ko"),
                        "overtime": bool(ls_hit.get("overtime")),
                    }
                    scores_by_row_id[rid] = (int(m_sc.group(1)), int(m_sc.group(2)), fid, meta_d)
                    settled_proto_scores[mid] = scores_by_row_id[rid]
                    continue
        dt_ko = parse_kst_kickoff(row.get("match_time"))
        if dt_ko is not None:
            need_dates.add(dt_ko.strftime("%Y-%m-%d"))
        if fid > 0 and fid not in need_fids:
            need_fids.append(fid)

    for mrow in pending_mgr_rows:
        mrid = int(mrow["id"])
        fid = int(mrow.get("api_fixture_id") or 0)
        mid = str(mrow.get("match_id") or "")
        if mid in settled_proto_scores:
            hp_s, ap_s, fid_s, meta_s = settled_proto_scores[mid]
            use_fid = fid if fid > 0 else fid_s
            if fid <= 0 and fid_s > 0:
                recovered_mgr_fids[mrid] = fid_s
            mgr_scores_by_row_id[mrid] = (hp_s, ap_s, use_fid, meta_s)
            continue
        if mid in voided_proto_by_mid:
            vst, fid_s = voided_proto_by_mid[mid]
            mgr_voids_by_row_id[mrid] = (vst, fid if fid > 0 else fid_s)
            continue
        kts_m = mrow.get("kickoff_ts") if mrow.get("kickoff_ts") is not None else parse_kst_timestamp(mrow.get("match_time"))
        ls_hit = _resolve_live_entry(ls_doc, ledger_id=mid, raw_mid=mid, fid=fid, kts=kts_m, ref_now=now_ts)
        if isinstance(ls_hit, dict):
            st_l = str(ls_hit.get("status") or "").upper()
            if ls_hit.get("cancelled") or st_l in _VOID_TERMINAL_BK_STATUSES:
                mgr_voids_by_row_id[mrid] = (st_l or "CANC", fid)
                continue
            sc_raw = ls_hit.get("final_score") or ls_hit.get("regulation_score")
            if ls_hit.get("final") and sc_raw:
                m_sc = re.match(r"^(\d+)\s*:\s*(\d+)$", str(sc_raw).strip())
                if m_sc:
                    meta_d = {
                        "first_half_score": ls_hit.get("first_half_score"),
                        "quarter_summary_ko": ls_hit.get("quarter_summary_ko"),
                        "overtime": bool(ls_hit.get("overtime")),
                    }
                    mgr_scores_by_row_id[mrid] = (int(m_sc.group(1)), int(m_sc.group(2)), fid, meta_d)
                    continue
        dt_ko = parse_kst_kickoff(mrow.get("match_time"))
        if dt_ko is not None:
            need_dates.add(dt_ko.strftime("%Y-%m-%d"))
        if fid > 0 and fid not in need_fids:
            need_fids.append(fid)

    if allow_network and (need_dates or need_fids):
        bk_cache = BasketballApiCache()
        smap = _load_bk_smart_map()
        date_games_pool: List[Dict[str, Any]] = []
        live_by_fid: Dict[int, Dict[str, Any]] = {}
        void_status_by_fid: Dict[int, str] = {}

        for d_s in sorted(need_dates):
            g_rows = bk_cache.request_api("games", {"date": d_s, "timezone": "Asia/Seoul"}, ttl_sec=45.0, is_live_poll=True)
            if isinstance(g_rows, list):
                for g in g_rows:
                    if isinstance(g, dict) and g.get("id"):
                        date_games_pool.append(g)
                        gid = int(g["id"])
                        st_obj = g.get("status") or {}
                        st_sh = str(st_obj.get("short") or "").upper()
                        if st_sh in _VOID_TERMINAL_BK_STATUSES:
                            void_status_by_fid[gid] = st_sh
                            continue
                        sc_obj = g.get("scores") or {}
                        lv_p = _build_bk_live_payload_from_parts(
                            gid,
                            st_sh,
                            str(st_obj.get("timer") or ""),
                            _extract_bk_score_parts(sc_obj.get("home")),
                            _extract_bk_score_parts(sc_obj.get("away")),
                        )
                        if lv_p is not None:
                            live_by_fid[gid] = lv_p

        for fid_q in need_fids:
            if fid_q in live_by_fid or fid_q in void_status_by_fid:
                continue
            g_one = bk_cache.request_api("games", {"id": int(fid_q)}, ttl_sec=60.0, is_live_poll=True)
            if isinstance(g_one, list) and g_one and isinstance(g_one[0], dict):
                g = g_one[0]
                st_obj = g.get("status") or {}
                st_sh = str(st_obj.get("short") or "").upper()
                if st_sh in _VOID_TERMINAL_BK_STATUSES:
                    void_status_by_fid[int(fid_q)] = st_sh
                    continue
                sc_obj = g.get("scores") or {}
                lv_p = _build_bk_live_payload_from_parts(
                    int(fid_q),
                    st_sh,
                    str(st_obj.get("timer") or ""),
                    _extract_bk_score_parts(sc_obj.get("home")),
                    _extract_bk_score_parts(sc_obj.get("away")),
                )
                if lv_p is not None:
                    live_by_fid[int(fid_q)] = lv_p

        for row in pending_rows:
            rid = int(row["id"])
            if rid in scores_by_row_id or rid in voids_by_row_id:
                continue
            fid = int(row.get("api_fixture_id") or 0)
            kts_r = parse_kst_timestamp(row.get("match_time"))
            if fid <= 0 and date_games_pool:
                matched_g = match_betman_game_to_api(
                    {
                        "home": row.get("home_team") or "",
                        "away": row.get("away_team") or "",
                        "league": row.get("league") or "",
                        "match_time": row.get("match_time") or "",
                    },
                    date_games_pool,
                    smap,
                )
                if matched_g and matched_g.get("id"):
                    fid = int(matched_g["id"])
                    row["api_fixture_id"] = fid
                    recovered_fids[rid] = fid
            if fid <= 0 and kts_r is not None and (now_ts - float(kts_r)) > 48 * 3600.0:
                voids_by_row_id[rid] = ("VOID", 0)
                voided_proto_by_mid[str(row.get("match_id") or "")] = ("VOID", 0)
                continue
            if fid in void_status_by_fid:
                voids_by_row_id[rid] = (void_status_by_fid[fid], fid)
                voided_proto_by_mid[str(row.get("match_id") or "")] = (void_status_by_fid[fid], fid)
                continue
            lv_info = live_by_fid.get(fid)
            if lv_info and lv_info.get("final"):
                hp_f = lv_info.get("final_home")
                ap_f = lv_info.get("final_away")
                if hp_f is not None and ap_f is not None:
                    meta_d = {
                        "first_half_score": lv_info.get("first_half_score"),
                        "quarter_summary_ko": lv_info.get("quarter_summary_ko"),
                        "overtime": bool(lv_info.get("overtime")),
                    }
                    scores_by_row_id[rid] = (int(hp_f), int(ap_f), fid, meta_d)
                    settled_proto_scores[str(row.get("match_id") or "")] = scores_by_row_id[rid]

        for mrow in pending_mgr_rows:
            mrid = int(mrow["id"])
            if mrid in mgr_scores_by_row_id or mrid in mgr_voids_by_row_id:
                continue
            mid = str(mrow.get("match_id") or "")
            if mid in settled_proto_scores:
                mgr_scores_by_row_id[mrid] = settled_proto_scores[mid]
                continue
            if mid in voided_proto_by_mid:
                mgr_voids_by_row_id[mrid] = voided_proto_by_mid[mid]
                continue
            fid = int(mrow.get("api_fixture_id") or 0)
            kts_m = mrow.get("kickoff_ts") if mrow.get("kickoff_ts") is not None else parse_kst_timestamp(mrow.get("match_time"))
            if fid <= 0 and date_games_pool:
                matched_g = match_betman_game_to_api(
                    {
                        "home": mrow.get("home_team") or "",
                        "away": mrow.get("away_team") or "",
                        "league": mrow.get("league") or "",
                        "match_time": mrow.get("match_time") or "",
                    },
                    date_games_pool,
                    smap,
                )
                if matched_g and matched_g.get("id"):
                    fid = int(matched_g["id"])
                    mrow["api_fixture_id"] = fid
                    recovered_mgr_fids[mrid] = fid
            if fid <= 0 and kts_m is not None and (now_ts - float(kts_m)) > 48 * 3600.0:
                mgr_voids_by_row_id[mrid] = ("VOID", 0)
                continue
            if fid in void_status_by_fid:
                mgr_voids_by_row_id[mrid] = (void_status_by_fid[fid], fid)
                continue
            lv_info = live_by_fid.get(fid)
            if lv_info and lv_info.get("final"):
                hp_f = lv_info.get("final_home")
                ap_f = lv_info.get("final_away")
                if hp_f is not None and ap_f is not None:
                    meta_d = {
                        "first_half_score": lv_info.get("first_half_score"),
                        "quarter_summary_ko": lv_info.get("quarter_summary_ko"),
                        "overtime": bool(lv_info.get("overtime")),
                    }
                    mgr_scores_by_row_id[mrid] = (int(hp_f), int(ap_f), fid, meta_d)

    settled_count = 0
    mgr_settled_count = 0
    now_settled_iso = datetime.now(KST).isoformat(timespec="seconds")

    with connect_sqlite(bk_pr_file, readonly=False) as wconn:
        for rid, new_fid in recovered_fids.items():
            wconn.execute("UPDATE predictions SET api_fixture_id = ? WHERE id = ?", (new_fid, rid))
        for mrid, new_fid in recovered_mgr_fids.items():
            wconn.execute("UPDATE manager_predictions SET api_fixture_id = ? WHERE id = ?", (new_fid, mrid))

        for row in pending_rows:
            rid = int(row["id"])
            if rid in voids_by_row_id:
                vst, fid_used = voids_by_row_id[rid]
                pm_json = json.dumps(
                    {"sport": "basketball", "settled_at": now_settled_iso, "void_status": vst, "prob_pick_hit": None, "ev_pick_hit": None},
                    ensure_ascii=False,
                )
                wconn.execute(
                    """
                    UPDATE predictions
                    SET actual_score = ?,
                        actual_result = 'CANCELLED',
                        is_correct_prob = NULL,
                        is_correct_ev = NULL,
                        api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                        postmortem_json = ?
                    WHERE id = ?
                    """,
                    (vst, fid_used, fid_used, pm_json, rid),
                )
                settled_count += 1
                continue

            sc_tuple = scores_by_row_id.get(rid)
            if sc_tuple is None:
                continue
            hp_f, ap_f, fid_used, meta_d = sc_tuple
            is_w5l = bool(int(row.get("is_toto14") or 0) == 1)
            g_prob = grade_basketball_pick_label(row.get("prob_pick"), hp_f, ap_f, is_w5l14=is_w5l)
            ev_txt = str(row.get("ev_pick") or "").strip()
            g_ev = grade_basketball_pick_label(ev_txt, hp_f, ap_f, is_w5l14=is_w5l) if ev_txt else None
            act_side = "HOME" if hp_f > ap_f else ("DRAW" if hp_f == ap_f else "AWAY")
            margin = hp_f - ap_f
            act_w5l = "5" if abs(margin) <= 5 else ("승" if margin >= 6 else "패")
            sc_str = f"{hp_f}:{ap_f}"
            pm_json = json.dumps(
                {
                    "sport": "basketball",
                    "settled_at": now_settled_iso,
                    "final_score": sc_str,
                    "regulation_score": sc_str,
                    "first_half_score": meta_d.get("first_half_score"),
                    "quarter_summary_ko": meta_d.get("quarter_summary_ko"),
                    "overtime_included": True,
                    "had_overtime": bool(meta_d.get("overtime")),
                    "outcome_ml": act_side,
                    "outcome_w5l": act_w5l,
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
                    api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                    postmortem_json = ?
                WHERE id = ?
                """,
                (sc_str, g_prob, g_ev, fid_used, fid_used, pm_json, rid),
            )
            settled_count += 1

        for mrow in pending_mgr_rows:
            mrid = int(mrow["id"])
            if mrid in mgr_voids_by_row_id:
                vst, fid_used = mgr_voids_by_row_id[mrid]
                pm_json = json.dumps(
                    {"sport": "basketball", "settled_at": now_settled_iso, "void_status": vst, "manager_pick_hit": None},
                    ensure_ascii=False,
                )
                wconn.execute(
                    """
                    UPDATE manager_predictions
                    SET actual_score = ?,
                        actual_result = 'CANCELLED',
                        is_correct = NULL,
                        api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                        postmortem_json = ?
                    WHERE id = ?
                    """,
                    (vst, fid_used, fid_used, pm_json, mrid),
                )
                mgr_settled_count += 1
                continue

            sc_tuple = mgr_scores_by_row_id.get(mrid)
            if sc_tuple is None:
                continue
            hp_f, ap_f, fid_used, meta_d = sc_tuple
            g_mgr = grade_basketball_pick_label(mrow.get("raw_pick"), hp_f, ap_f, is_w5l14=False)
            act_side = "HOME" if hp_f > ap_f else ("DRAW" if hp_f == ap_f else "AWAY")
            sc_str = f"{hp_f}:{ap_f}"
            pm_json = json.dumps(
                {
                    "sport": "basketball",
                    "settled_at": now_settled_iso,
                    "final_score": sc_str,
                    "regulation_score": sc_str,
                    "first_half_score": meta_d.get("first_half_score"),
                    "quarter_summary_ko": meta_d.get("quarter_summary_ko"),
                    "overtime_included": True,
                    "had_overtime": bool(meta_d.get("overtime")),
                    "outcome_ml": act_side,
                    "manager_pick_hit": g_mgr,
                },
                ensure_ascii=False,
            )
            wconn.execute(
                """
                UPDATE manager_predictions
                SET actual_score = ?,
                    actual_result = 'FINISHED',
                    is_correct = ?,
                    api_fixture_id = CASE WHEN ? > 0 THEN ? ELSE api_fixture_id END,
                    postmortem_json = ?
                WHERE id = ?
                """,
                (sc_str, g_mgr, fid_used, fid_used, pm_json, mrid),
            )
            mgr_settled_count += 1

        wconn.commit()

    if settled_count > 0 or mgr_settled_count > 0:
        _prune_finished_basketball_matches_from_feeds(base_dir, ls_doc, bk_pr_file)

    return {
        "settled": settled_count,
        "manager_settled": mgr_settled_count,
        "checked": len(pending_rows) + len(pending_mgr_rows),
    }

# ---------------------------------------------------------------------------
# 6. Persistent 24h Multi-Threaded Scheduler (15s Live Thread + Master Loop)
# ---------------------------------------------------------------------------
def _live_score_daemon_loop(stop_event: threading.Event) -> None:
    """Dedicated background thread polling live scores every 15 seconds without blocking on Master."""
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
    ensure_clean_version_slate()
    print(
        f"🚀 [D.J Collector v43] 24시간 실시간 스케줄러 가동 "
        f"(LIVE스코어={LIVE_INTERVAL_SEC}초 독립스레드 · 선발감시={LINEUP_INTERVAL_SEC}초 · "
        f"마스터분석={MASTER_INTERVAL_SEC // 60}분 · 자동채점={SCORE_INTERVAL_SEC // 60}분)",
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
                    bk_m = res_m.get("basketball") if isinstance(res_m.get("basketball"), dict) else {}
                    print(
                        f"✅ [MASTER 완료 {dur}s] ⚽ 프로토 {res_m['proto_count']}·TOP3 {res_m['top3_count']}·"
                        f"관리자 {res_m['manager_count']}·승무패 {res_m['toto14_count']} | "
                        f"🏀 프로토 {bk_m.get('proto_count', 0)}·TOP3 {bk_m.get('top3_count', 0)}·"
                        f"관리자 {bk_m.get('manager_count', 0)}·승5패 {bk_m.get('w5l14_count', 0)}",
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
                        print(f"⚡ [확정선발 알림갱신] {n_xi}경기 라인업 변동 배지 반영 완료", flush=True)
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
                    bk_s = res_s.get("basketball") if isinstance(res_s.get("basketball"), dict) else {}
                    if (
                        res_s["settled"] > 0
                        or res_s.get("manager_settled", 0) > 0
                        or bk_s.get("settled", 0) > 0
                        or bk_s.get("manager_settled", 0) > 0
                    ):
                        print(
                            f"🎯 [자동채점 완료] ⚽ 프로토 {res_s['settled']}·관리자 {res_s.get('manager_settled', 0)} (90분) | "
                            f"🏀 프로토 {bk_s.get('settled', 0)}·관리자 {bk_s.get('manager_settled', 0)} (연장포함)",
                            flush=True,
                        )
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
    parser = argparse.ArgumentParser(description="D.J SPORTS ANALYTICS Collector v43 (15s Live)")
    parser.add_argument(
        "--mode",
        choices=(
            "scheduler", "master", "live", "score", "once",
            "team", "products", "recovery", "world", "backup", "learning",
        ),
        default="scheduler",
    )
    parser.add_argument("--offline", action="store_true", help="Run from local v22 caches without HTTP calls.")
    args = parser.parse_args(argv)
    os.chdir(WORK_DIR)
    ensure_clean_version_slate()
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

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
# DJ_V43_EXPORT_READY

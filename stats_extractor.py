# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Clean-Slate Full-Evidence Stats, Shooting, Tactics, Lineup & Overseas Market Extractor.

Clean modular replacement (File 3 of 8 — v22 Clean Slate):
- 100% isolated from pre-v22 legacy `api_runtime.db`, `ai_predictions.db`, `stats_cache.db`,
  `odds_movement_snapshots`, `team_identity_manual_aliases`, and partial `v1~v4` caches.
- Never reuses expired API responses (`allow_expired=False` enforced by default).
- Zero fake default numbers: uncollected metrics stay `None` and trigger explicit `DATA_PENDING`
  or `PARTIAL_TEAM_SHOTS` states rather than poisoning analysis with dummy averages.
- Resolves unlisted foreign/cup clubs via single-side ID fixture locking + pinpoint `/teams?search=`
  fallback and passes API original club crests directly so default soccerball icons never appear.
- Extracts 100% of match-deciding football evidence for `logic_brain.py`:
  1) Cross-league, continental & national team strength tiers
  2) 10/5/3-match W-D-L momentum, opponent-adjusted goal diff, home/away venue splits,
     scoring resistance, multi-goal win/loss habits & consecutive scored/conceded streaks
  3) Bilateral attacking & defensive shooting quality: Shots on Target (for & against),
     Inside-Box shots (for & against), xG / xGA, clinical conversion rate, GK saves, corners,
     pass accuracy, red cards, and recent SOT surge delta
  4) Primary & recent formations (`4-2-3-1`, `3-4-3`, etc.), style classification, new manager bounce,
     and formation-shift before-vs-after scoring delta
  5) Head-to-Head (H2H) dominance & 14-day immediate rematch score context
  6) Rest days, upcoming cup/continental lookahead congestion, confirmed absences vs minor questionable
     knocks, Core Best-11 synthesis, and Confirmed XI rotation count + ace striker status
  7) Overseas bookmaker opening -> latest 1X2, 2-way Asian Handicap, 3-way European Handicap, and U/O flows.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from config import (
    AI_PREDICTIONS_DB,
    API_ANALYSIS_SOFT_LIMIT,
    API_DAILY_TOTAL_LIMIT,
    API_HOST,
    API_KEY,
    API_LIVE_RESERVE,
    API_MIN_REQUEST_INTERVAL,
    API_RUNTIME_DB,
    DEFAULT_LOGO,
    KST,
    STRICT_REFEREES,
    WORK_DIR,
    connect_sqlite,
    ensure_clean_version_slate,
    infer_team_tier,
    is_cup_or_international,
    is_gender_age_compatible,
    load_clean_smart_mapping,
    normalize_alias_key,
    phonetic_similarity,
    resolve_team_logo,
    resolve_team_static,
    shared_dossier_cache_key,
    translate_team_name,
)
from market_collector import devig_probabilities, parse_kst_timestamp


# ---------------------------------------------------------------------------
# 1. Safe Parsers & Clean v22 SQLite Cache Store
# ---------------------------------------------------------------------------
def _sf(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        s = re.sub(r"[^0-9.+-]", "", str(val).strip())
        if not s or s in ("+", "-", "."):
            return default
        fv = float(s)
        return fv if math.isfinite(fv) else default
    except (TypeError, ValueError):
        return default


def _si(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _json_loads(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _norm_player_name(name: Any) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", str(name or "").casefold())


def _table_exists(conn: Optional[sqlite3.Connection], table_name: str) -> bool:
    if conn is None:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None
    except Exception:
        return False


_CONTINENTAL_CLUB_LEAGUE_IDS = {
    2, 3, 848, 17, 18, 13, 11, 16, 12, 15, 531, 541, 1083, 1139,
}


def classify_competition_type(league_id: Optional[int], league_name: str) -> str:
    """Classify competition into `FRIENDLY`, `CONTINENTAL`, `NATIONAL_TEAM`, `DOMESTIC_CUP`, or `DOMESTIC_LEAGUE`."""
    lid = _si(league_id, 0) or 0
    raw = str(league_name or "").strip()
    low = raw.casefold()
    compact = re.sub(r"\s+", "", low)

    if any(tok in low for tok in ("friendly", "friendlies", "친선", "연습경기")):
        return "FRIENDLY"

    if lid in _CONTINENTAL_CLUB_LEAGUE_IDS:
        return "CONTINENTAL"
    if any(
        tok in low
        for tok in (
            "champions league",
            "afc champions",
            "europa league",
            "conference league",
            "libertadores",
            "sudamericana",
            "concacaf champions",
            "caf champions",
            "club world cup",
            "uefa super cup",
            "afc cup",
            "챔피언스리그",
            "챔피언스 리그",
            "챔스",
            "유로파",
            "컨퍼런스리그",
            "컨퍼런스 리그",
            "리베르타도레스",
            "수다메리카나",
            "클럽월드컵",
            "클럽 월드컵",
        )
    ) or re.search(r"(?:^|[^a-z])(acle|acl2|acl|ucl|uel|uecl)(?:$|[^a-z])", low):
        return "CONTINENTAL"

    if any(
        tok in low
        for tok in (
            "world cup",
            "월드컵",
            "nations league",
            "네이션스",
            "asian cup",
            "아시안컵",
            "copa america",
            "코파아메리카",
            "코파 아메리카",
            "uefa euro",
            "euro qualification",
            "유로예선",
            "유로2",
            "afcon",
            "africa cup",
            "아프리카네이션스",
            "gold cup",
            "골드컵",
            "동아시안컵",
            "국가대표",
            "a매치",
            "olympics",
            "올림픽",
        )
    ):
        return "NATIONAL_TEAM"

    if "챔피언십" not in compact and "championship" not in low:
        if any(
            tok in low
            for tok in (
                "fa cup",
                "fa컵",
                "코리아컵",
                "일왕배",
                "천황배",
                "emperor",
                "국왕컵",
                "코파 델 레이",
                "코파델레이",
                "copa del rey",
                "coppa italia",
                "코파이탈리아",
                "코파 이탈리아",
                "pokal",
                "포칼",
                "coupe",
                "쿠프",
                "carabao",
                "카라바오",
                "efl cup",
                "efl컵",
                "league cup",
                "리그컵",
                "연맹컵",
                "르방컵",
                "levain",
                "super cup",
                "슈퍼컵",
                "supercopa",
                "수페르코파",
                "supercoppa",
                "community shield",
                "커뮤니티실드",
                "trophy",
                "트로피",
                "taça",
                "beker",
                "kupa",
                "puchar",
                " cup",
                "컵",
            )
        ):
            return "DOMESTIC_CUP"

    if is_cup_or_international(lid if lid > 0 else None, raw):
        return "DOMESTIC_CUP"
    return "DOMESTIC_LEAGUE"


def _diagnose_genuine_rotation_reason(
    *,
    today_comp_cat: str,
    next_comp_cat: str,
    days_until_next: Optional[float],
    rest_days: Optional[float],
    inj_count: int,
    key_injuries_count: int,
    motivation: str,
    is_new_manager: bool,
    formation_changed: bool,
    ppg3: Optional[float],
) -> Tuple[str, str, str]:
    """Return `(rotation_context, rotation_reason_ko, rotation_reason_short)` for genuine XI rotations (`>=3`)."""
    if today_comp_cat == "FRIENDLY":
        return (
            "FRIENDLY_EXPERIMENT",
            "친선경기 전력 점검 및 백업·신예 실험 로테이션",
            "친선실험",
        )

    if today_comp_cat == "DOMESTIC_CUP":
        if days_until_next is not None and days_until_next <= 5.0 and next_comp_cat in ("DOMESTIC_LEAGUE", "CONTINENTAL"):
            nxt_lbl = "대륙컵" if next_comp_cat == "CONTINENTAL" else "정규리그"
            return (
                "DOMESTIC_CUP_ROTATION",
                f"차기 {nxt_lbl}({days_until_next:.0f}일 뒤) 대비 컵대회 백업·서브 가동",
                "컵대회안배",
            )
        return (
            "DOMESTIC_CUP_ROTATION",
            "컵대회 백업·서브 전력 가동 로테이션",
            "컵대회로테",
        )

    if (
        today_comp_cat == "DOMESTIC_LEAGUE"
        and next_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP")
        and days_until_next is not None
        and days_until_next <= 5.0
    ):
        if next_comp_cat == "CONTINENTAL":
            return (
                "LOOKAHEAD_CONTINENTAL",
                f"차기 대륙컵({days_until_next:.0f}일 뒤) 대비 주전 체력 안배 로테이션",
                "차기챔스안배",
            )
        return (
            "LOOKAHEAD_CUP",
            f"차기 컵대회({days_until_next:.0f}일 뒤) 병행 대비 체력 안배 로테이션",
            "차기컵안배",
        )

    if today_comp_cat == "CONTINENTAL":
        if days_until_next is not None and days_until_next <= 4.5:
            return (
                "CONTINENTAL_ROTATION",
                f"주말 자국리그({days_until_next:.0f}일 뒤) 병행 대비 대륙컵 체력 안배",
                "주말리그안배",
            )
        return (
            "CONTINENTAL_ROTATION",
            "대륙컵 일정 관리 및 스쿼드 이원화 로테이션",
            "대륙컵안배",
        )

    if inj_count >= 3 or key_injuries_count >= 2:
        return (
            "INJURY_FORCED_ROTATION",
            f"주축 부상·결장({max(inj_count, key_injuries_count)}명) 여파에 따른 선발 재편",
            "부상결장여파",
        )

    if rest_days is not None and rest_days <= 3.8:
        return (
            "SHORT_REST_FATIGUE",
            f"단기 과밀일정(휴식 {rest_days:.1f}일)에 따른 주전 체력 안배",
            "과밀일정안배",
        )

    if days_until_next is not None and days_until_next <= 3.8:
        return (
            "CONGESTED_LOOKAHEAD",
            f"주중·주말 연전({days_until_next:.1f}일 뒤 차기 일정) 대비 체력 분배",
            "연전체력분배",
        )

    if motivation == "MIDTABLE":
        return (
            "LOW_STAKES_EXPERIMENT",
            "순위 동기부여 약화 구간 백업·전술 점검 로테이션",
            "동기약화실험",
        )

    if is_new_manager or formation_changed or (ppg3 is not None and ppg3 <= 0.75):
        return (
            "TACTICAL_SHAKEUP",
            "최근 흐름 반전 및 전술 변화를 위한 선발 개편",
            "전술쇄신개편",
        )

    return (
        "SQUAD_ROTATION",
        "주전 체력 관리 및 스쿼드 운용 로테이션",
        "스쿼드로테",
    )


class RuntimeCacheStore:
    """Clean v22 indexed cache reader/writer over `dj_v22_cache.db` (zero legacy DB/table reuse)."""

    def __init__(
        self,
        runtime_db: Optional[Path] = None,
        predictions_db: Optional[Path] = None,
    ) -> None:
        _ = predictions_db  # Signature retained for collector compatibility; legacy api_cache/oms retired
        if runtime_db is None or Path(runtime_db).resolve() == API_RUNTIME_DB.resolve():
            ensure_clean_version_slate()
        self.runtime_db = Path(runtime_db) if runtime_db else API_RUNTIME_DB
        self._rconn: Optional[sqlite3.Connection] = None
        self._has_general: bool = False
        self._has_req: bool = False
        self._open_readonly()

    def _open_readonly(self) -> None:
        if self._rconn is not None:
            try:
                self._rconn.close()
            except Exception:
                pass
            self._rconn = None
        if self.runtime_db.is_file():
            try:
                self._rconn = connect_sqlite(self.runtime_db, readonly=True)
                self._has_general = _table_exists(self._rconn, "general_cache")
                self._has_req = _table_exists(self._rconn, "request_cache")
            except Exception:
                self._rconn = None

    def close(self) -> None:
        if self._rconn is not None:
            try:
                self._rconn.close()
            except Exception:
                pass
            self._rconn = None

    def __enter__(self) -> "RuntimeCacheStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def get_general(self, key: str, max_age_hours: Optional[float] = None) -> Any:
        now_ts = time.time()
        if self._rconn is None and self.runtime_db.is_file():
            self._open_readonly()
        if self._rconn is not None and self._has_general:
            try:
                row = self._rconn.execute(
                    "SELECT cache_value, updated_at FROM general_cache WHERE cache_key = ? LIMIT 1",
                    (key,),
                ).fetchone()
                if row and row["cache_value"]:
                    upd = float(row["updated_at"] or 0.0)
                    if max_age_hours is None or (upd > 0.0 and (now_ts - upd) <= max_age_hours * 3600.0):
                        return _json_loads(row["cache_value"])
            except Exception:
                pass
        return None

    def get_general_with_age(self, key: str) -> Tuple[Any, Optional[float]]:
        """Return `(cached_value, age_seconds)` strictly from clean v22 `general_cache`."""
        now_ts = time.time()
        if self._rconn is None and self.runtime_db.is_file():
            self._open_readonly()
        if self._rconn is not None and self._has_general:
            try:
                row = self._rconn.execute(
                    "SELECT cache_value, updated_at FROM general_cache WHERE cache_key = ? LIMIT 1",
                    (key,),
                ).fetchone()
                if row and row["cache_value"]:
                    val = _json_loads(row["cache_value"])
                    if val is not None:
                        upd = float(row["updated_at"] or 0.0)
                        return val, (max(0.0, now_ts - upd) if upd > 0.0 else None)
            except Exception:
                pass
        return None, None

    def set_general(self, key: str, value: Any) -> bool:
        payload = json.dumps(value, ensure_ascii=False)
        now_ts = time.time()
        try:
            with connect_sqlite(self.runtime_db, readonly=False) as wconn:
                wconn.execute(
                    "CREATE TABLE IF NOT EXISTS general_cache ("
                    "cache_key TEXT PRIMARY KEY, cache_value TEXT NOT NULL, updated_at REAL NOT NULL)"
                )
                wconn.execute(
                    "INSERT OR REPLACE INTO general_cache (cache_key, cache_value, updated_at) VALUES (?, ?, ?)",
                    (key, payload, now_ts),
                )
                wconn.commit()
            if self._rconn is None or not self._has_general:
                self._open_readonly()
            return True
        except Exception:
            return False

    def get_request_cached(self, path: str, params: Dict[str, Any], allow_expired: bool = False) -> Any:
        """Read cached API-SPORTS response; `allow_expired=False` by default so stale responses never leak."""
        if self._rconn is None and self.runtime_db.is_file():
            self._open_readonly()
        if self._rconn is None or not self._has_req:
            return None
        norm_path = "/" + str(path).lstrip("/")
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        req_key = json.dumps([norm_path, clean_params], sort_keys=True, ensure_ascii=True)
        try:
            row = self._rconn.execute(
                "SELECT body, expires FROM request_cache WHERE key = ? LIMIT 1",
                (req_key,),
            ).fetchone()
            if not row or not row["body"]:
                return None
            if not allow_expired and float(row["expires"] or 0.0) <= time.time():
                return None
            body = _json_loads(row["body"])
            if isinstance(body, dict) and not body.get("errors"):
                return body.get("response")
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# 2. Quota-Protected API-SPORTS Client (7,500/day Guard + Clean v22 Request Cache)
# ---------------------------------------------------------------------------
class ApiSportsClient:
    """Lightweight API-SPORTS client backed by clean v22 `request_cache` & daily quota ledger."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        runtime_db: Optional[Path] = None,
        *,
        allow_network: bool = True,
    ) -> None:
        if runtime_db is None or Path(runtime_db).resolve() == API_RUNTIME_DB.resolve():
            ensure_clean_version_slate()
        self.api_key = (api_key if api_key is not None else API_KEY) or ""
        self.runtime_db = Path(runtime_db) if runtime_db else API_RUNTIME_DB
        self.allow_network = bool(allow_network and self.api_key)
        self._session: Optional[requests.Session] = None
        self._last_req_ts: float = 0.0

    def close(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def _today_utc(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def get_quota_status(self) -> Dict[str, Any]:
        day = self._today_utc()
        used = 0
        provider_rem: Optional[int] = None
        if self.runtime_db.is_file():
            try:
                with connect_sqlite(self.runtime_db, readonly=True) as conn:
                    if _table_exists(conn, "api_usage_daily"):
                        r = conn.execute(
                            "SELECT calls, provider_remaining FROM api_usage_daily WHERE usage_day = ? LIMIT 1",
                            (day,),
                        ).fetchone()
                        if r:
                            used = int(r["calls"] or 0)
                            if r["provider_remaining"] is not None:
                                provider_rem = int(r["provider_remaining"])
            except Exception:
                pass
        est_rem = provider_rem if provider_rem is not None else max(0, API_DAILY_TOTAL_LIMIT - used)
        return {
            "usage_day": day,
            "calls_used": used,
            "remaining": est_rem,
            "daily_limit": API_DAILY_TOTAL_LIMIT,
            "quota_exhausted": est_rem <= 50,
        }

    def _record_daily_usage(self, rem_hdr: Optional[int], *, increment_call: bool = True) -> None:
        day = self._today_utc()
        inc = 1 if increment_call else 0
        try:
            with connect_sqlite(self.runtime_db, readonly=False) as wconn:
                wconn.execute(
                    "CREATE TABLE IF NOT EXISTS api_usage_daily ("
                    "usage_day TEXT PRIMARY KEY, calls INTEGER DEFAULT 0, "
                    "provider_remaining INTEGER, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)"
                )
                wconn.execute(
                    "INSERT INTO api_usage_daily (usage_day, calls, provider_remaining, updated_at) "
                    "VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
                    "ON CONFLICT(usage_day) DO UPDATE SET "
                    "calls = calls + ?, "
                    "provider_remaining = COALESCE(excluded.provider_remaining, api_usage_daily.provider_remaining), "
                    "updated_at = CURRENT_TIMESTAMP",
                    (day, inc, rem_hdr, inc),
                )
                wconn.commit()
        except Exception:
            pass

    def _default_ttl_sec(self, path: str, params: Dict[str, Any], rows: Any) -> int:
        if path == "/fixtures" and "live" in params:
            return 14
        is_empty = isinstance(rows, list) and not rows
        if path in ("/fixtures/statistics", "/players/squads", "/teams", "/leagues"):
            return 86400
        if path == "/coachs":
            return 43200 if is_empty else 86400
        if path == "/standings" or path == "/fixtures/headtohead":
            return 43200 if is_empty else 43200
        if path == "/fixtures" and any(k in params for k in ("last", "next", "h2h")):
            return 21600 if is_empty else 43200
        if path == "/injuries":
            return 10800
        if path == "/fixtures" and "date" in params:
            return 10800 if is_empty else 21600
        if path == "/odds":
            return 7200 if is_empty else 3600
        if path == "/fixtures/lineups":
            return 600 if is_empty else 3600
        return 3600

    def request(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        purpose: str = "analysis",
        ttl_override: Optional[int] = None,
        empty_ttl_override: Optional[int] = None,
    ) -> Optional[List[Any]]:
        norm_path = "/" + str(path).lstrip("/")
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        req_key = json.dumps([norm_path, clean_params], sort_keys=True, ensure_ascii=True)
        now_ts = time.time()

        # 1) Check unexpired `request_cache` (preserving empty `[]` responses within cooldown; self-heals old 7d empty locks on <48h matches)
        if self.runtime_db.is_file():
            try:
                with connect_sqlite(self.runtime_db, readonly=True) as rconn:
                    if _table_exists(rconn, "request_cache"):
                        row = rconn.execute(
                            "SELECT body, expires FROM request_cache WHERE key = ? LIMIT 1",
                            (req_key,),
                        ).fetchone()
                        exp_ts = float(row["expires"] or 0.0) if row else 0.0
                        if row and row["body"] and exp_ts > now_ts:
                            body = _json_loads(row["body"])
                            if isinstance(body, dict) and not body.get("errors"):
                                resp_rows = body.get("response")
                                clean_resp = resp_rows if isinstance(resp_rows, list) else []
                                if (
                                    not clean_resp
                                    and self.allow_network
                                    and empty_ttl_override is not None
                                    and ttl_override is not None
                                    and ttl_override > empty_ttl_override
                                    and (exp_ts - now_ts) > empty_ttl_override
                                    and (ttl_override - (exp_ts - now_ts)) >= empty_ttl_override
                                ):
                                    # Old 7-day empty entry has aged past `empty_ttl_override` (6h): allow one fresh re-probe
                                    pass
                                else:
                                    return clean_resp
            except Exception:
                pass

        if not self.allow_network:
            return None

        # 2) Strict Hard Quota Reserve (`OR` brake!) so 15s live scores & Confirmed XI watchers NEVER starve
        q_stat = self.get_quota_status()
        is_live_purpose = purpose in ("live", "score", "lineup")
        live_vault = min(max(int(API_LIVE_RESERVE or 1500), 1000), 1800)
        min_rem_needed = 10 if purpose in ("live", "score") else (60 if purpose == "lineup" else live_vault)
        soft_cap = max(int(API_ANALYSIS_SOFT_LIMIT or 5700), API_DAILY_TOTAL_LIMIT - live_vault)
        if q_stat["remaining"] <= min_rem_needed:
            return None
        if not is_live_purpose and q_stat["calls_used"] >= soft_cap:
            return None

        # 3) Pace & execute HTTP call
        wait_s = API_MIN_REQUEST_INTERVAL - (time.monotonic() - self._last_req_ts)
        if wait_s > 0:
            time.sleep(wait_s)

        if self._session is None:
            self._session = requests.Session()
        url = f"https://{API_HOST}{norm_path}"
        try:
            resp = self._session.get(
                url,
                headers={"x-apisports-key": self.api_key},
                params=clean_params,
                timeout=8,
            )
            self._last_req_ts = time.monotonic()
            rem_hdr = _si(resp.headers.get("x-ratelimit-requests-remaining"))
            if resp.status_code == 429:
                if rem_hdr == 0:
                    self._record_daily_usage(0, increment_call=False)
                return None
            if resp.status_code != 200:
                return None
            payload = resp.json()
            if not isinstance(payload, dict):
                return None
            if payload.get("errors"):
                err_txt = json.dumps(payload.get("errors"), ensure_ascii=False).lower()
                if rem_hdr == 0 or any(k in err_txt for k in ("limit", "request", "quota", "plan")):
                    self._record_daily_usage(rem_hdr if rem_hdr is not None else 0, increment_call=False)
                return None
            rows = payload.get("response")
            if not isinstance(rows, list):
                rows = []
            is_empty_rows = isinstance(rows, list) and not rows
            if is_empty_rows and empty_ttl_override is not None:
                ttl = empty_ttl_override
            else:
                ttl = ttl_override if ttl_override is not None else self._default_ttl_sec(norm_path, clean_params, rows)

            try:
                with connect_sqlite(self.runtime_db, readonly=False) as wconn:
                    wconn.execute(
                        "CREATE TABLE IF NOT EXISTS request_cache ("
                        "key TEXT PRIMARY KEY, body TEXT, expires REAL DEFAULT 0, lease REAL DEFAULT 0)"
                    )
                    wconn.execute(
                        "INSERT OR REPLACE INTO request_cache (key, body, expires, lease) VALUES (?, ?, ?, 0)",
                        (req_key, json.dumps(payload, ensure_ascii=False), time.time() + ttl),
                    )
                    wconn.commit()
            except Exception:
                pass
            self._record_daily_usage(rem_hdr, increment_call=True)
            return rows
        except Exception:
            return None


# ---------------------------------------------------------------------------
# 3. Overseas Odds Parser (1X2 + 2-Way Asian Handicap + 3-Way Euro Handicap + Totals)
# ---------------------------------------------------------------------------
def _median(vals: Sequence[float]) -> Optional[float]:
    clean = sorted(v for v in vals if v is not None and math.isfinite(v) and v > 1.0)
    if not clean:
        return None
    n = len(clean)
    mid = n // 2
    return round(clean[mid] if n % 2 == 1 else 0.5 * (clean[mid - 1] + clean[mid]), 3)


def parse_overseas_odds_response(odds_rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Extract median overseas 1X2, Asian 2-way Handicap, European 3-way Handicap, and U/O lines.

    Strictly skips half-time, corner, card, Odd/Even, and single-team markets, and resolves both
    `Draw -1` and `Draw +1` notations on 3-way European handicaps so zero handicap lines are lost.
    """
    wdl: Dict[str, List[float]] = {"home": [], "draw": [], "away": []}
    ah_by_line: Dict[float, Dict[str, List[float]]] = {}
    eh_by_line: Dict[float, Dict[str, List[float]]] = {}
    tot_by_line: Dict[float, Dict[str, List[float]]] = {}
    bookmakers_seen: set[str] = set()

    skip_tokens = (
        "first half", "1st half", "second half", "2nd half", "halftime", "half time",
        "corner", "card", "team", "odd/even", "odd even",
    )

    def _num(s: Any) -> Optional[float]:
        m = re.search(r"([+-]?\d+(?:\.\d+)?)", str(s or ""))
        return float(m.group(1)) if m else None

    for row in (odds_rows or []):
        if not isinstance(row, dict):
            continue
        for bk in (row.get("bookmakers") or []):
            bk_id = str(bk.get("id") or bk.get("name") or "")
            bookmakers_seen.add(bk_id)
            for bet in (bk.get("bets") or []):
                bname = str(bet.get("name") or "").strip().casefold()
                if any(tok in bname for tok in skip_tokens):
                    continue
                values = bet.get("values") or []

                if bname in ("match winner", "1x2", "fulltime result", "full time result"):
                    found = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip().casefold()
                        sd = {"home": "home", "1": "home", "draw": "draw", "x": "draw", "away": "away", "2": "away"}.get(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if sd and od > 1.0:
                            found[sd] = od
                    if len(found) == 3:
                        for sd, od in found.items():
                            wdl[sd].append(od)

                elif bname.startswith(("goals over/under", "goals over under", "total goals")):
                    by_l: Dict[float, Dict[str, float]] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip().casefold()
                        sd = "under" if "under" in lbl else ("over" if "over" in lbl else "")
                        ln = _num(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if sd and ln is not None and od > 1.0:
                            by_l.setdefault(round(ln, 2), {})[sd] = od
                    for ln, pair in by_l.items():
                        if "under" in pair and "over" in pair:
                            slot = tot_by_line.setdefault(ln, {"under": [], "over": []})
                            slot["under"].append(pair["under"])
                            slot["over"].append(pair["over"])

                elif "asian handicap" in bname:
                    by_ah: Dict[float, Dict[str, float]] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip()
                        low = lbl.casefold()
                        ln = _num(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if ln is None or od <= 1.0:
                            continue
                        if low.startswith("home"):
                            by_ah.setdefault(round(ln, 2), {})["home"] = od
                        elif low.startswith("away"):
                            by_ah.setdefault(round(-ln, 2), {})["away"] = od
                    for ln, pair in by_ah.items():
                        if "home" in pair and "away" in pair:
                            slot = ah_by_line.setdefault(ln, {"home": [], "away": []})
                            slot["home"].append(pair["home"])
                            slot["away"].append(pair["away"])

                elif any(bname.startswith(p) for p in ("handicap result", "3 way handicap", "3-way handicap", "european handicap")):
                    eh_home: Dict[float, float] = {}
                    eh_away: Dict[float, float] = {}
                    eh_draw_raw: Dict[float, float] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip()
                        low = lbl.casefold()
                        ln = _num(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if ln is None or od <= 1.0 or abs(ln) < 1e-9:
                            continue
                        r_ln = round(ln, 2)
                        if low.startswith("home"):
                            eh_home[r_ln] = od
                        elif low.startswith("away"):
                            eh_away[round(-r_ln, 2)] = od
                        elif low.startswith(("draw", "tie")):
                            eh_draw_raw[r_ln] = od
                    common_lines = sorted(set(eh_home.keys()) & set(eh_away.keys()))
                    for ln in common_lines:
                        d_odd = eh_draw_raw.get(ln)
                        if d_odd is None and round(-ln, 2) not in common_lines:
                            d_odd = eh_draw_raw.get(round(-ln, 2))
                        if d_odd is not None:
                            slot = eh_by_line.setdefault(ln, {"home": [], "draw": [], "away": []})
                            slot["home"].append(eh_home[ln])
                            slot["draw"].append(d_odd)
                            slot["away"].append(eh_away[ln])

    out_1x2 = {sd: _median(wdl[sd]) for sd in ("home", "draw", "away")}
    has_1x2 = all(out_1x2[sd] is not None for sd in ("home", "draw", "away"))
    out_tot = {
        str(ln): {"line": ln, "under": _median(v["under"]), "over": _median(v["over"])}
        for ln, v in sorted(tot_by_line.items())
        if _median(v["under"]) and _median(v["over"])
    }
    out_ah = {
        str(ln): {"line": ln, "home": _median(v["home"]), "away": _median(v["away"])}
        for ln, v in sorted(ah_by_line.items())
        if _median(v["home"]) and _median(v["away"])
    }
    out_eh = {
        str(ln): {"line": ln, "home": _median(v["home"]), "draw": _median(v["draw"]), "away": _median(v["away"])}
        for ln, v in sorted(eh_by_line.items())
        if _median(v["home"]) and _median(v["draw"]) and _median(v["away"])
    }
    return {
        "bookmaker_count": len(bookmakers_seen),
        "1x2": out_1x2 if has_1x2 else {},
        "totals_by_line": out_tot,
        "asian_handicap_by_line": out_ah,
        "euro_handicap_by_line": out_eh,
    }


def _normalize_overseas_snapshot(snap: Any) -> Dict[str, Any]:
    if not isinstance(snap, dict):
        return {}
    w1 = snap.get("1x2") if isinstance(snap.get("1x2"), dict) else {}
    clean_1x2 = {
        sd: round(ov, 3)
        for sd in ("home", "draw", "away")
        if (ov := _sf(w1.get(sd))) is not None and ov > 1.0
    }

    tot_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("totals_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            uu, uo = _sf(v.get("under")), _sf(v.get("over"))
            if ln and uu and uo and uu > 1.0 and uo > 1.0:
                tot_map[round(ln, 2)] = {"under": round(uu, 3), "over": round(uo, 3)}

    eh_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("euro_handicap_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            hh, hd, ha = _sf(v.get("home")), _sf(v.get("draw")), _sf(v.get("away"))
            if ln is not None and hh and hd and ha and hh > 1.0 and hd > 1.0 and ha > 1.0:
                eh_map[round(ln, 2)] = {"home": round(hh, 3), "draw": round(hd, 3), "away": round(ha, 3)}

    ah_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("asian_handicap_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            hh, ha = _sf(v.get("home")), _sf(v.get("away"))
            if ln is not None and hh and ha and hh > 1.0 and ha > 1.0:
                ah_map[round(ln, 2)] = {"home": round(hh, 3), "away": round(ha, 3)}

    return {
        "bookmaker_count": int(snap.get("bookmaker_count") or 0),
        "1x2": clean_1x2,
        "totals_by_line": tot_map,
        "euro_handicap_by_line": eh_map,
        "asian_handicap_by_line": ah_map,
    }


def summarize_overseas_market(
    opening_raw: Any,
    latest_raw: Any,
) -> Dict[str, Any]:
    """Compute de-vigged overseas fair market shares, main Asian/Euro handicap lines, and steam/reverse drift."""
    op = _normalize_overseas_snapshot(opening_raw)
    lt = _normalize_overseas_snapshot(latest_raw)
    if not lt and op:
        lt = op
    if not op and lt:
        op = lt

    w1 = lt.get("1x2") or {}
    op1 = op.get("1x2") or {}
    fair_1x2: Dict[str, float] = {}
    drop_pct_1x2: Dict[str, float] = {}
    steam_sides: List[str] = []
    reverse_sides: List[str] = []

    if len(w1) == 3:
        probs, _ = devig_probabilities([w1["home"], w1["draw"], w1["away"]])
        fair_1x2 = {"home": probs[0], "draw": probs[1], "away": probs[2]}
        for sd in ("home", "draw", "away"):
            o_open = _sf(op1.get(sd))
            o_cur = _sf(w1.get(sd))
            if o_open and o_cur and o_open > 1.0:
                dp = round((o_open - o_cur) / o_open, 4)
                drop_pct_1x2[sd] = dp
                if dp >= 0.035:
                    steam_sides.append(sd)
                elif dp <= -0.045:
                    reverse_sides.append(sd)

    fair_euro_hcap: Dict[float, Dict[str, float]] = {}
    eh_drop_pct: Dict[float, Dict[str, float]] = {}
    op_eh_map = op.get("euro_handicap_by_line") or {}
    for ln, trip in (lt.get("euro_handicap_by_line") or {}).items():
        ps, _ = devig_probabilities([trip["home"], trip["draw"], trip["away"]])
        fair_euro_hcap[ln] = {"home": ps[0], "draw": ps[1], "away": ps[2]}
        op_trip = op_eh_map.get(ln) or {}
        if op_trip:
            eh_dp: Dict[str, float] = {}
            for sd in ("home", "draw", "away"):
                if op_trip.get(sd) and trip.get(sd) and op_trip[sd] > 1.0:
                    eh_dp[sd] = round((op_trip[sd] - trip[sd]) / op_trip[sd], 4)
            if eh_dp:
                eh_drop_pct[ln] = eh_dp

    fair_asian_hcap: Dict[float, Dict[str, float]] = {}
    main_ah_line: Optional[float] = None
    best_ah_gap = 99.0
    for ln, pair in (lt.get("asian_handicap_by_line") or {}).items():
        ps, _ = devig_probabilities([pair["home"], pair["away"]])
        fair_asian_hcap[ln] = {"home": ps[0], "away": ps[1]}
        gap = abs(pair["home"] - pair["away"])
        if gap < best_ah_gap:
            best_ah_gap = gap
            main_ah_line = ln

    opening_main_ah_line: Optional[float] = None
    best_op_ah_gap = 99.0
    op_ah_map = op.get("asian_handicap_by_line") or {}
    for ln, pair in op_ah_map.items():
        gap = abs(pair["home"] - pair["away"])
        if gap < best_op_ah_gap:
            best_op_ah_gap = gap
            opening_main_ah_line = ln

    ah_line_shift_home: Optional[float] = None
    ah_drop_pct: Dict[str, float] = {}
    ah_steam_sides: List[str] = []
    if main_ah_line is not None and opening_main_ah_line is not None:
        ah_line_shift_home = round(main_ah_line - opening_main_ah_line, 2)
        if ah_line_shift_home <= -0.25:
            ah_steam_sides.append("home")
        elif ah_line_shift_home >= 0.25:
            ah_steam_sides.append("away")

    if main_ah_line is not None:
        op_ah = op_ah_map.get(main_ah_line) or {}
        lt_ah = (lt.get("asian_handicap_by_line") or {}).get(main_ah_line) or {}
        for sd in ("home", "away"):
            if op_ah.get(sd) and lt_ah.get(sd) and op_ah[sd] > 1.0:
                dp_ah = round((op_ah[sd] - lt_ah[sd]) / op_ah[sd], 4)
                ah_drop_pct[sd] = dp_ah
                if dp_ah >= 0.035 and sd not in ah_steam_sides:
                    ah_steam_sides.append(sd)

    for a_sd in ah_steam_sides:
        opp_sd = "away" if a_sd == "home" else "home"
        if a_sd not in steam_sides and opp_sd not in steam_sides and a_sd not in reverse_sides:
            steam_sides.append(a_sd)

    fair_totals: Dict[float, Dict[str, float]] = {}
    main_tot_line: Optional[float] = None
    best_tot_gap = 99.0
    tot_drop_pct: Dict[str, float] = {}
    for ln, pair in (lt.get("totals_by_line") or {}).items():
        ps, _ = devig_probabilities([pair["under"], pair["over"]])
        fair_totals[ln] = {"under": ps[0], "over": ps[1]}
        gap = abs(pair["under"] - pair["over"])
        if gap < best_tot_gap:
            best_tot_gap = gap
            main_tot_line = ln

    if main_tot_line is not None:
        op_t = (op.get("totals_by_line") or {}).get(main_tot_line) or {}
        lt_t = (lt.get("totals_by_line") or {}).get(main_tot_line) or {}
        for sd in ("under", "over"):
            if op_t.get(sd) and lt_t.get(sd) and op_t[sd] > 1.0:
                tot_drop_pct[sd] = round((op_t[sd] - lt_t[sd]) / op_t[sd], 4)

    reverse_line_movement = bool(
        (steam_sides and any(s in reverse_sides for s in ("home", "away") if s not in steam_sides))
        or (ah_line_shift_home is not None and abs(ah_line_shift_home) >= 0.25 and reverse_sides)
    )
    available = bool(fair_1x2 or fair_euro_hcap or fair_asian_hcap or fair_totals)
    return {
        "available": available,
        "bookmaker_count": int(lt.get("bookmaker_count") or 0),
        "odds_1x2": w1,
        "opening_1x2": op1,
        "fair_1x2": fair_1x2,
        "drop_pct_1x2": drop_pct_1x2,
        "steam_sides": steam_sides,
        "reverse_drift_sides": reverse_sides,
        "main_asian_line": main_ah_line,
        "opening_main_asian_line": opening_main_ah_line,
        "ah_line_shift_home": ah_line_shift_home,
        "ah_drop_pct": ah_drop_pct,
        "ah_steam_sides": ah_steam_sides,
        "asian_handicap_by_line": lt.get("asian_handicap_by_line") or {},
        "fair_asian_hcap": fair_asian_hcap,
        "euro_handicap_by_line": lt.get("euro_handicap_by_line") or {},
        "fair_euro_hcap": fair_euro_hcap,
        "eh_drop_pct": eh_drop_pct,
        "main_totals_line": main_tot_line,
        "totals_by_line": lt.get("totals_by_line") or {},
        "fair_totals": fair_totals,
        "totals_drop_pct": tot_drop_pct,
        "reverse_line_movement": reverse_line_movement,
    }


# ---------------------------------------------------------------------------
# 4. Deep Team Form, Shooting, Tactical Formation Shift & Lineup Rotation Analyzers
# ---------------------------------------------------------------------------
def _extract_fixture_regulation_goals(fx: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    if "fulltime_goals" in fx and isinstance(fx["fulltime_goals"], dict):
        hg = _si(fx["fulltime_goals"].get("home"))
        ag = _si(fx["fulltime_goals"].get("away"))
        if hg is not None and ag is not None:
            return hg, ag
    sc = fx.get("score") if isinstance(fx.get("score"), dict) else {}
    ft = sc.get("fulltime") if isinstance(sc.get("fulltime"), dict) else {}
    gl = fx.get("goals") if isinstance(fx.get("goals"), dict) else {}
    hg = _si(ft.get("home") if ft.get("home") is not None else gl.get("home"))
    ag = _si(ft.get("away") if ft.get("away") is not None else gl.get("away"))
    if hg is None or ag is None:
        return None
    return hg, ag


def _normalize_recent_fixture_list(raw_list: Any, before_ts: Optional[float] = None) -> List[Dict[str, Any]]:
    if not isinstance(raw_list, list):
        return []
    seen_ids: set[int] = set()
    cleaned: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        fx_blk = item.get("fixture") if isinstance(item.get("fixture"), dict) else {}
        fid = _si(item.get("fixture_id") or fx_blk.get("id") or item.get("id"), 0) or 0
        st_short = str(
            item.get("status")
            or ((fx_blk.get("status") or {}).get("short") if isinstance(fx_blk.get("status"), dict) else "")
            or "FT"
        ).upper()
        if st_short not in ("FT", "AET", "PEN"):
            continue
        goals = _extract_fixture_regulation_goals(item)
        if goals is None:
            continue
        kts = _sf(item.get("kickoff_timestamp") or fx_blk.get("timestamp"))
        if kts is None and fx_blk.get("date"):
            kts = parse_kst_timestamp(fx_blk.get("date"))
        if before_ts is not None and kts is not None and kts >= before_ts - 60:
            continue
        if fid > 0:
            if fid in seen_ids:
                continue
            seen_ids.add(fid)

        tm_blk = item.get("teams") if isinstance(item.get("teams"), dict) else {}
        h_tm = item.get("home") if isinstance(item.get("home"), dict) else (tm_blk.get("home") or {})
        a_tm = item.get("away") if isinstance(item.get("away"), dict) else (tm_blk.get("away") or {})
        lg_blk = item.get("competition") if isinstance(item.get("competition"), dict) else (item.get("league") or {})

        cleaned.append({
            "fixture_id": fid,
            "timestamp": kts or 0.0,
            "home_id": _si(h_tm.get("id"), 0) or 0,
            "home_name": str(h_tm.get("name") or ""),
            "away_id": _si(a_tm.get("id"), 0) or 0,
            "away_name": str(a_tm.get("name") or ""),
            "home_goals": goals[0],
            "away_goals": goals[1],
            "league_id": _si(lg_blk.get("id")),
            "league_name": str(lg_blk.get("name") or ""),
            "comp_category": classify_competition_type(_si(lg_blk.get("id")), str(lg_blk.get("name") or "")),
            "season": _si(lg_blk.get("season")),
        })

    cleaned.sort(key=lambda x: x["timestamp"], reverse=True)
    return cleaned


def _parse_stat_array(stat_items: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    key_map = {
        "shots on goal": "sot",
        "shots on target": "sot",
        "shots insidebox": "insidebox",
        "shots inside box": "insidebox",
        "shots outsidebox": "outsidebox",
        "shots outside box": "outsidebox",
        "total shots": "total_shots",
        "blocked shots": "blocked_shots",
        "expected_goals": "xg",
        "expected goals": "xg",
        "xg": "xg",
        "ball possession": "possession",
        "corner kicks": "corners",
        "goalkeeper saves": "saves",
        "fouls": "fouls",
        "yellow cards": "yellow_cards",
        "red cards": "red_cards",
        "passes accurate": "passes_acc",
        "total passes": "passes_tot",
    }
    parsed: Dict[str, float] = {}
    for s in (stat_items or []):
        if not isinstance(s, dict):
            continue
        tp = str(s.get("type") or "").strip().casefold()
        mk = key_map.get(tp)
        if not mk:
            continue
        fv = _sf(s.get("value"))
        if fv is not None and fv >= 0.0:
            parsed[mk] = fv

    tot_sh = parsed.get("total_shots", 0.0)
    sot_sh = parsed.get("sot", 0.0)
    # Strip untracked `0.00` xG placeholders when real shots were taken (every real shot has xG > 0)
    if parsed.get("xg") == 0.0 and (tot_sh > 0.0 or sot_sh > 0.0):
        parsed.pop("xg", None)
    # Strip untracked `0` shot-zone placeholders when `total_shots > 0` yet `insidebox + outsidebox == 0`
    if tot_sh > 0.0 and parsed.get("insidebox", 0.0) == 0.0 and parsed.get("outsidebox", 0.0) == 0.0:
        parsed.pop("insidebox", None)
        parsed.pop("outsidebox", None)
    return parsed


def _extract_past_lineup_team_detail(
    lu_past: Any,
    tid: int,
) -> Tuple[str, List[Dict[str, str]]]:
    """Extract `(formation, start_xi_list)` for `tid` from cached or raw API `/fixtures/lineups`."""
    if tid <= 0 or not lu_past:
        return "", []
    if isinstance(lu_past, dict) and "details" in lu_past:
        det_t = (lu_past.get("details") or {}).get(str(tid)) or {}
        fmt = str(det_t.get("formation") or "").strip()
        sxi = [
            {
                "name": str(r.get("name") or "").strip(),
                "pos": str(r.get("position") or r.get("pos") or "").strip().upper()[:1],
            }
            for r in (det_t.get("start_xi") or [])
            if isinstance(r, dict) and r.get("name")
        ]
        return fmt, sxi
    if isinstance(lu_past, list):
        for lt_row in lu_past:
            if isinstance(lt_row, dict) and _si((lt_row.get("team") or {}).get("id")) == tid:
                fmt = str(lt_row.get("formation") or "").strip()
                sxi = []
                for p in (lt_row.get("startXI") or []):
                    pl = (p.get("player") if isinstance(p, dict) else None) or {}
                    nm = str(pl.get("name") or "").strip()
                    if nm:
                        sxi.append({"name": nm, "pos": str(pl.get("pos") or "").strip().upper()[:1]})
                return fmt, sxi
    return "", []


def _check_recent_coach_change(
    coach_raw: Any,
    kickoff_ts: Optional[float],
) -> bool:
    """Detect if the current manager was appointed within the last 45 days."""
    if isinstance(coach_raw, dict) and "is_new_manager" in coach_raw:
        return bool(coach_raw["is_new_manager"])
    if not isinstance(coach_raw, list) or not coach_raw:
        return False
    ref_ts = kickoff_ts or time.time()
    ref_dt = datetime.fromtimestamp(ref_ts, tz=timezone.utc).date()
    for c_row in coach_raw:
        if not isinstance(c_row, dict):
            continue
        for car in (c_row.get("career") or []):
            if not isinstance(car, dict) or car.get("end") not in (None, ""):
                continue
            st_s = str(car.get("start") or "")[:10]
            if len(st_s) == 10:
                try:
                    st_dt = datetime.strptime(st_s, "%Y-%m-%d").date()
                    days_in = (ref_dt - st_dt).days
                    if 0 <= days_in <= 45:
                        return True
                except ValueError:
                    pass
    return False


def _fetch_completed_fixture_stats_rows(
    fid: int,
    match_ts: float,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
    *,
    allow_fetch: bool,
) -> Optional[List[Any]]:
    """Load completed fixture stats with 6h delayed-upload retry for recent (<48h) empty `[]` responses & permanent cache otherwise."""
    if fid <= 0:
        return None
    now_ts = time.time()
    is_recent_48h = bool(match_ts > 0.0 and (now_ts - match_ts) <= 48.0 * 3600.0)
    gkey = f"completed_fixture_stats_v22_{fid}"

    cached_val, age_sec = store.get_general_with_age(gkey)
    if isinstance(cached_val, list):
        if cached_val:
            return cached_val
        # Empty `[]` cached: permanent if match is >48h old, 6-hour retry cooldown if <=48h old
        if not is_recent_48h or (age_sec is not None and age_sec < 21600.0) or not allow_fetch:
            return cached_val

    if not is_recent_48h:
        req_cached = store.get_request_cached("/fixtures/statistics", {"fixture": fid})
        if isinstance(req_cached, list):
            store.set_general(gkey, req_cached)
            return req_cached

    if allow_fetch and client is not None and client.allow_network:
        emp_ttl = 21600 if is_recent_48h else 86400 * 7
        fetched_st = client.request(
            "/fixtures/statistics",
            {"fixture": fid},
            purpose="analysis",
            ttl_override=86400 * 7,
            empty_ttl_override=emp_ttl,
        )
        if isinstance(fetched_st, list):
            store.set_general(gkey, fetched_st)
            return fetched_st

    req_fallback = store.get_request_cached("/fixtures/statistics", {"fixture": fid})
    if isinstance(req_fallback, list):
        store.set_general(gkey, req_fallback)
        return req_fallback
    return cached_val if isinstance(cached_val, list) else None


def _extract_bilateral_stats_for_team(
    raw_rows: Any,
    tid: int,
    gf: int,
    ga: int,
) -> Optional[Tuple[Dict[str, float], Dict[str, float]]]:
    """Extract `(own_st, opp_st)` while rejecting physically impossible 0-vs-0 unrecorded-shot referee stubs."""
    if not isinstance(raw_rows, list) or not raw_rows or tid <= 0:
        return None
    own_st: Dict[str, float] = {}
    opp_st: Dict[str, float] = {}
    for tr in raw_rows:
        if not isinstance(tr, dict):
            continue
        tr_tid = _si((tr.get("team") or {}).get("id"), 0) or 0
        p_st = _parse_stat_array(tr.get("statistics") or [])
        if tr_tid == tid:
            own_st = p_st
        elif tr_tid > 0:
            opp_st = p_st
    if not own_st:
        return None
    if own_st.get("xg") == 0.0 and gf > 0:
        own_st.pop("xg", None)
    if opp_st.get("xg") == 0.0 and ga > 0:
        opp_st.pop("xg", None)

    has_real_shot_tracking = bool(
        (own_st.get("total_shots", 0.0) + opp_st.get("total_shots", 0.0)) > 0.0
        or (own_st.get("sot", 0.0) + opp_st.get("sot", 0.0)) > 0.0
    )
    if not has_real_shot_tracking:
        return None
    return own_st, opp_st


def build_team_deep_profile(
    *,
    side: str,
    team_id: Optional[int],
    local_name: str,
    league_name: str,
    league_id: Optional[int],
    kickoff_ts: Optional[float],
    standings_side: Dict[str, Any],
    injuries_side: Any,
    official_lineups: Dict[str, Any],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
    season: Optional[int] = None,
) -> Dict[str, Any]:
    """Build complete, zero-fake-default team profile with competition-aware lineup & rotation diagnosis."""
    tid = _si(team_id, 0) or 0
    today_comp_cat = classify_competition_type(league_id, league_name)

    fx_raw: Any = None
    if tid > 0:
        fx_raw = store.get_general(f"recent_fixtures_v22_{tid}", max_age_hours=24.0)
        if fx_raw is None:
            fx_raw = store.get_request_cached("/fixtures", {"team": tid, "last": 10})
            if isinstance(fx_raw, list):
                store.set_general(f"recent_fixtures_v22_{tid}", fx_raw)
        if fx_raw is None and client is not None and client.allow_network:
            fetched_fx = client.request("/fixtures", {"team": tid, "last": 10}, purpose="analysis", ttl_override=43200)
            if isinstance(fetched_fx, list):
                store.set_general(f"recent_fixtures_v22_{tid}", fetched_fx)
                fx_raw = fetched_fx

    matches = _normalize_recent_fixture_list(fx_raw, before_ts=kickoff_ts)
    recent_lids = [m["league_id"] for m in matches if m.get("league_id")]
    st_lid = _si((standings_side or {}).get("league_id"))
    if st_lid:
        recent_lids.insert(0, st_lid)
    own_tier = infer_team_tier(local_name, league_id=league_id, league_name=league_name, recent_league_ids=recent_lids)

    # 1) Recent Results, Venue Split, Scoring Resistance, Breakdown Margins & Conceded Streak
    last10 = matches[:10]
    last5 = matches[:5]
    last3 = matches[:3]
    last_match_comp_cat = str(last10[0].get("comp_category") or "") if last10 else ""
    form_chars: List[str] = []
    gf_list: List[int] = []
    ga_list: List[int] = []
    pts_list: List[int] = []
    venue_gf: List[int] = []
    venue_ga: List[int] = []
    venue_pts: List[int] = []
    opp_adj_diffs: List[float] = []

    conceded_streak = 0
    streak_open = True
    scored_streak = 0
    s_streak_open = True
    win_2plus = 0
    loss_2plus = 0
    scored_2plus = 0
    conceded_2plus = 0
    scored_3plus = 0
    conceded_3plus = 0
    btts_games = 0
    one_goal_games = 0
    clean_sheets = 0
    failed_to_score = 0

    for m in last10:
        is_h = (tid > 0 and m["home_id"] == tid) or (
            tid <= 0 and normalize_alias_key(local_name) in normalize_alias_key(m["home_name"])
        )
        gf = m["home_goals"] if is_h else m["away_goals"]
        ga = m["away_goals"] if is_h else m["home_goals"]
        opp_name = m["away_name"] if is_h else m["home_name"]
        opp_tier = infer_team_tier(opp_name, league_id=m.get("league_id"), league_name=m.get("league_name") or "")

        pts = 3 if gf > ga else (1 if gf == ga else 0)
        ch = "W" if gf > ga else ("D" if gf == ga else "L")
        form_chars.append(ch)
        gf_list.append(gf)
        ga_list.append(ga)
        pts_list.append(pts)

        tier_shift = (opp_tier - own_tier) * 1.8
        opp_adj_diffs.append((gf - ga) + tier_shift)

        if streak_open:
            if ga > 0:
                conceded_streak += 1
            else:
                streak_open = False
        if s_streak_open:
            if gf > 0:
                scored_streak += 1
            else:
                s_streak_open = False

        if ga == 0:
            clean_sheets += 1
        if gf == 0:
            failed_to_score += 1
        if gf >= 2:
            scored_2plus += 1
        if ga >= 2:
            conceded_2plus += 1
        if gf >= 3:
            scored_3plus += 1
        if ga >= 3:
            conceded_3plus += 1
        if gf > 0 and ga > 0:
            btts_games += 1
        if gf - ga >= 2:
            win_2plus += 1
        if ga - gf >= 2:
            loss_2plus += 1
        if abs(gf - ga) == 1:
            one_goal_games += 1

        if (side == "home" and is_h) or (side == "away" and not is_h):
            venue_gf.append(gf)
            venue_ga.append(ga)
            venue_pts.append(pts)

    n10 = len(last10)
    n5 = len(last5)
    n3 = len(last3)
    gf5 = round(sum(gf_list[:5]) / n5, 2) if n5 > 0 else None
    ga5 = round(sum(ga_list[:5]) / n5, 2) if n5 > 0 else None
    ppg5 = round(sum(pts_list[:5]) / n5, 2) if n5 > 0 else None
    avg_total_goals_5 = round((sum(gf_list[:5]) + sum(ga_list[:5])) / n5, 2) if n5 > 0 else None
    gf10 = round(sum(gf_list) / n10, 2) if n10 > 0 else gf5
    ga10 = round(sum(ga_list) / n10, 2) if n10 > 0 else ga5
    ppg10 = round(sum(pts_list) / n10, 2) if n10 > 0 else ppg5
    gf3 = round(sum(gf_list[:3]) / n3, 2) if n3 > 0 else gf5
    ga3 = round(sum(ga_list[:3]) / n3, 2) if n3 > 0 else ga5
    ppg3 = round(sum(pts_list[:3]) / n3, 2) if n3 > 0 else ppg5
    form_momentum = round((ppg3 - ppg10), 2) if (ppg3 is not None and ppg10 is not None) else 0.0

    v_slice_gf = venue_gf[:5]
    v_slice_ga = venue_ga[:5]
    v_slice_pts = venue_pts[:5]
    nv = len(v_slice_gf)
    venue_scored_rate = round(sum(1 for g in v_slice_gf if g >= 1) / nv, 2) if nv > 0 else None
    venue_scored_2plus_rate = round(sum(1 for g in v_slice_gf if g >= 2) / nv, 2) if nv > 0 else None
    venue_clean_sheet_rate = round(sum(1 for g in v_slice_ga if g == 0) / nv, 2) if nv > 0 else None
    venue_conceded_2plus_rate = round(sum(1 for g in v_slice_ga if g >= 2) / nv, 2) if nv > 0 else None
    venue_win_rate = round(sum(1 for p in v_slice_pts if p == 3) / nv, 2) if nv > 0 else None
    venue_unbeaten_rate = round(sum(1 for p in v_slice_pts if p >= 1) / nv, 2) if nv > 0 else None

    # 2) Full 10-Match + Same-Competition Supplement Shooting, Inside-Box, Saves & xG Recovery
    stat_by_fid: Dict[int, Dict[str, Any]] = {}
    own_sot_by_fid: Dict[int, Optional[float]] = {}
    checked_stat_fids: set[int] = set()
    uncached_stat_cands: List[Tuple[int, int]] = []

    for idx_m, m in enumerate(last10):
        fid = m["fixture_id"]
        if fid <= 0:
            continue
        m_cat = str(m.get("comp_category") or "DOMESTIC_LEAGUE")
        if m_cat == "FRIENDLY" and today_comp_cat != "FRIENDLY":
            continue
        is_h = tid > 0 and m["home_id"] == tid
        gf = m["home_goals"] if is_h else m["away_goals"]
        ga = m["away_goals"] if is_h else m["home_goals"]

        cached_rows = _fetch_completed_fixture_stats_rows(
            fid, float(m.get("timestamp") or 0.0), store, client, allow_fetch=False
        )
        if cached_rows is not None:
            checked_stat_fids.add(fid)
            pair_st = _extract_bilateral_stats_for_team(cached_rows, tid, gf, ga)
            if pair_st is not None:
                stat_by_fid[fid] = {
                    "fid": fid,
                    "ts": float(m.get("timestamp") or 0.0),
                    "gf": gf,
                    "ga": ga,
                    "own": pair_st[0],
                    "opp": pair_st[1],
                }
                own_sot_by_fid[fid] = pair_st[0].get("sot")
        else:
            same_lid = bool(league_id and m.get("league_id") == league_id)
            same_cat = m_cat == today_comp_cat
            s_prio = 0 if (same_lid or (same_cat and m_cat in ("CONTINENTAL", "DOMESTIC_CUP", "NATIONAL_TEAM"))) else 1
            uncached_stat_cands.append((s_prio, idx_m))

    if tid > 0 and client is not None and client.allow_network and uncached_stat_cands:
        uncached_stat_cands.sort(key=lambda pair: (pair[0], pair[1]))
        net_stat_fetches = 0
        for s_prio, idx_m in uncached_stat_cands:
            has_any_xg = any("xg" in v["own"] for v in stat_by_fid.values())
            if len(stat_by_fid) >= 6 and not (s_prio == 0 and not has_any_xg and len(stat_by_fid) < 8):
                break
            if net_stat_fetches >= 8:
                break
            m = last10[idx_m]
            fid = m["fixture_id"]
            checked_stat_fids.add(fid)
            is_h = m["home_id"] == tid
            gf = m["home_goals"] if is_h else m["away_goals"]
            ga = m["away_goals"] if is_h else m["home_goals"]
            fetched_rows = _fetch_completed_fixture_stats_rows(
                fid, float(m.get("timestamp") or 0.0), store, client, allow_fetch=True
            )
            net_stat_fetches += 1
            pair_st = _extract_bilateral_stats_for_team(fetched_rows, tid, gf, ga)
            if pair_st is not None:
                stat_by_fid[fid] = {
                    "fid": fid,
                    "ts": float(m.get("timestamp") or 0.0),
                    "gf": gf,
                    "ga": ga,
                    "own": pair_st[0],
                    "opp": pair_st[1],
                }
                own_sot_by_fid[fid] = pair_st[0].get("sot")

    # Same-Competition Season Supplement: when domestic 2nd-tier / secondary leagues lack API stats in `last10`,
    # recover real official tournament stats & formations from earlier rounds of today's competition (`league_id`)!
    comp_extra_matches: List[Dict[str, Any]] = []
    eff_season = _si(season) or (
        next((m.get("season") for m in last10 if m.get("season")), None)
        or (datetime.fromtimestamp(kickoff_ts, tz=KST).year if kickoff_ts else datetime.now(KST).year)
    )
    need_comp_supplement = bool(
        len(stat_by_fid) < 2
        and tid > 0
        and league_id
        and (
            today_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP", "NATIONAL_TEAM")
            or any(m.get("league_id") and m.get("league_id") != league_id for m in last10[:3])
        )
    )
    if need_comp_supplement:
        comp_ckey = f"comp_recent_fx_v22_{tid}_{league_id}_{eff_season}"
        comp_fx_raw = store.get_general(comp_ckey, max_age_hours=24.0)
        if comp_fx_raw is None:
            comp_fx_raw = store.get_request_cached(
                "/fixtures", {"team": tid, "league": int(league_id), "season": int(eff_season), "last": 6}
            )
            if isinstance(comp_fx_raw, list):
                store.set_general(comp_ckey, comp_fx_raw)
        if comp_fx_raw is None and client is not None and client.allow_network:
            comp_fx_raw = client.request(
                "/fixtures",
                {"team": tid, "league": int(league_id), "season": int(eff_season), "last": 6},
                purpose="analysis",
                ttl_override=43200,
                empty_ttl_override=21600,
            )
            if isinstance(comp_fx_raw, list):
                store.set_general(comp_ckey, comp_fx_raw)

        comp_norm = _normalize_recent_fixture_list(comp_fx_raw, before_ts=kickoff_ts)
        comp_stat_fetches = 0
        for cm in comp_norm:
            cfid = cm["fixture_id"]
            if cfid <= 0:
                continue
            comp_extra_matches.append(cm)
            if cfid in checked_stat_fids or len(stat_by_fid) >= 5:
                continue
            checked_stat_fids.add(cfid)
            is_h = cm["home_id"] == tid
            gf = cm["home_goals"] if is_h else cm["away_goals"]
            ga = cm["away_goals"] if is_h else cm["home_goals"]
            can_net = bool(comp_stat_fetches < 4 and client is not None and client.allow_network)
            c_rows = _fetch_completed_fixture_stats_rows(
                cfid, float(cm.get("timestamp") or 0.0), store, client, allow_fetch=can_net
            )
            if can_net:
                comp_stat_fetches += 1
            pair_st = _extract_bilateral_stats_for_team(c_rows, tid, gf, ga)
            if pair_st is not None:
                stat_by_fid[cfid] = {
                    "fid": cfid,
                    "ts": float(cm.get("timestamp") or 0.0),
                    "gf": gf,
                    "ga": ga,
                    "own": pair_st[0],
                    "opp": pair_st[1],
                }
                own_sot_by_fid[cfid] = pair_st[0].get("sot")

    per_match_stats: List[Dict[str, Any]] = sorted(
        stat_by_fid.values(), key=lambda x: float(x.get("ts") or 0.0), reverse=True
    )

    # 2-B) Competition-Aware & Stat-Guided Past Lineup Sampling across `last10` + same-comp supplement
    combined_lu_pool: List[Dict[str, Any]] = list(last10)
    seen_lu_fids = {m["fixture_id"] for m in last10 if m["fixture_id"] > 0}
    for cm in comp_extra_matches:
        if cm["fixture_id"] > 0 and cm["fixture_id"] not in seen_lu_fids:
            combined_lu_pool.append(cm)
            seen_lu_fids.add(cm["fixture_id"])

    lineup_by_idx: Dict[int, Tuple[str, List[Dict[str, str]]]] = {}
    if tid > 0 and combined_lu_pool:
        now_lu_ts = time.time()
        uncached_candidates: List[Tuple[int, int]] = []
        for idx_m, m in enumerate(combined_lu_pool):
            fid = m["fixture_id"]
            if fid <= 0:
                continue
            m_ts = float(m.get("timestamp") or 0.0)
            is_recent_48h = bool(m_ts > 0.0 and (now_lu_ts - m_ts) <= 48.0 * 3600.0)
            lu_gkey = f"lineups_v22_detailed_{fid}"
            lu_cached, lu_age_s = store.get_general_with_age(lu_gkey)
            if lu_cached is None and not is_recent_48h:
                lu_cached = store.get_request_cached("/fixtures/lineups", {"fixture": fid})
                if isinstance(lu_cached, list):
                    store.set_general(lu_gkey, lu_cached)
            if lu_cached is not None:
                fmt_c, sxi_c = _extract_past_lineup_team_detail(lu_cached, tid)
                if fmt_c or sxi_c:
                    lineup_by_idx[idx_m] = (fmt_c, sxi_c)
                    continue
                # If empty `[]` on a recent (<48h) match and >=6h old, allow re-probe
                if not is_recent_48h or (lu_age_s is not None and lu_age_s < 21600.0):
                    continue

            m_cat = str(m.get("comp_category") or "DOMESTIC_LEAGUE")
            same_lid = bool(league_id and m.get("league_id") == league_id)
            same_cat = m_cat == today_comp_cat
            has_stats_hit = fid in stat_by_fid
            if m_cat == "FRIENDLY" and today_comp_cat != "FRIENDLY":
                prio = 9
            elif (same_lid or same_cat) and has_stats_hit:
                prio = 0
            elif same_lid or same_cat or has_stats_hit:
                prio = 1
            elif idx_m == 0 and m_cat != "FRIENDLY":
                prio = 2
            else:
                prio = 3
            uncached_candidates.append((prio, idx_m))

        uncached_candidates.sort(key=lambda pair: (pair[0], pair[1]))
        net_lineup_fetches = 0
        for prio, idx_m in uncached_candidates:
            if prio >= 9:
                continue
            max_lu_calls = 5 if not lineup_by_idx else 4
            if len(lineup_by_idx) >= 6 or net_lineup_fetches >= max_lu_calls:
                break
            if client is None or not client.allow_network:
                break
            m_target = combined_lu_pool[idx_m]
            fid = m_target["fixture_id"]
            m_ts = float(m_target.get("timestamp") or 0.0)
            is_recent_48h = bool(m_ts > 0.0 and (now_lu_ts - m_ts) <= 48.0 * 3600.0)
            fetched_lu_past = client.request(
                "/fixtures/lineups",
                {"fixture": fid},
                purpose="analysis",
                ttl_override=86400 * 7,
                empty_ttl_override=(21600 if is_recent_48h else 86400 * 7),
            )
            net_lineup_fetches += 1
            if isinstance(fetched_lu_past, list):
                store.set_general(f"lineups_v22_detailed_{fid}", fetched_lu_past)
                fmt_f, sxi_f = _extract_past_lineup_team_detail(fetched_lu_past, tid)
                if fmt_f or sxi_f:
                    lineup_by_idx[idx_m] = (fmt_f, sxi_f)

    formations_seq: List[Tuple[str, int, int, Optional[float]]] = []
    starter_appearances: Dict[str, Dict[str, Any]] = {}
    past_lineup_samples = 0
    same_comp_samples = 0
    last_match_xi_norms: set[str] = set()

    ordered_lu_indices = sorted(
        lineup_by_idx.keys(),
        key=lambda ix: float(combined_lu_pool[ix].get("timestamp") or 0.0),
        reverse=True,
    )
    for idx_m in ordered_lu_indices:
        m = combined_lu_pool[idx_m]
        m_cat = str(m.get("comp_category") or "DOMESTIC_LEAGUE")
        is_h = tid > 0 and m["home_id"] == tid
        gf = m["home_goals"] if is_h else m["away_goals"]
        ga = m["away_goals"] if is_h else m["home_goals"]
        fmt_m, sxi_m = lineup_by_idx[idx_m]

        if fmt_m and (m_cat != "FRIENDLY" or today_comp_cat == "FRIENDLY"):
            formations_seq.append((fmt_m, gf, ga, own_sot_by_fid.get(m["fixture_id"])))

        if len(sxi_m) >= 11:
            if idx_m == 0 and last10 and m["fixture_id"] == last10[0]["fixture_id"]:
                last_match_xi_norms = {_norm_player_name(p["name"]) for p in sxi_m if _norm_player_name(p["name"])}
            if m_cat == "FRIENDLY" and today_comp_cat != "FRIENDLY":
                continue

            is_same_comp = bool((league_id and m.get("league_id") == league_id) or (m_cat == today_comp_cat))
            if today_comp_cat == "FRIENDLY":
                w_start = 1.0
            elif is_same_comp and today_comp_cat in ("CONTINENTAL", "DOMESTIC_LEAGUE", "NATIONAL_TEAM", "DOMESTIC_CUP"):
                w_start = 1.35
            elif m_cat in ("DOMESTIC_LEAGUE", "CONTINENTAL", "NATIONAL_TEAM"):
                w_start = 1.0
            else:
                w_start = 0.55

            past_lineup_samples += 1
            if is_same_comp:
                same_comp_samples += 1

            for pl_it in sxi_m:
                p_norm = _norm_player_name(pl_it["name"])
                if not p_norm:
                    continue
                slot_p = starter_appearances.setdefault(
                    p_norm,
                    {
                        "name": pl_it["name"],
                        "pos": pl_it.get("pos") or "",
                        "starts": 0,
                        "weighted_starts": 0.0,
                        "same_comp_starts": 0,
                        "fwd_starts": 0,
                    },
                )
                slot_p["starts"] += 1
                slot_p["weighted_starts"] = round(slot_p["weighted_starts"] + w_start, 3)
                if is_same_comp:
                    slot_p["same_comp_starts"] += 1
                if pl_it.get("pos") == "F":
                    slot_p["fwd_starts"] += 1
                if not slot_p["pos"] and pl_it.get("pos"):
                    slot_p["pos"] = pl_it["pos"]

    def _avg_metric(bucket: str, key: str, limit: int = 7) -> Optional[float]:
        vals = [x[bucket][key] for x in per_match_stats if key in x[bucket]][:limit]
        return round(sum(vals) / len(vals), 2) if vals else None

    sot_for = _avg_metric("own", "sot")
    sot_against = _avg_metric("opp", "sot")
    inside_for = _avg_metric("own", "insidebox")
    inside_against = _avg_metric("opp", "insidebox")
    shots_for = _avg_metric("own", "total_shots")
    shots_against = _avg_metric("opp", "total_shots")
    xg_for = _avg_metric("own", "xg")
    xg_against = _avg_metric("opp", "xg")
    poss_avg = _avg_metric("own", "possession")
    corners_for = _avg_metric("own", "corners")
    corners_against = _avg_metric("opp", "corners")
    saves_pg = _avg_metric("own", "saves")
    blocked_shots_pg = _avg_metric("own", "blocked_shots")
    fouls_pg = _avg_metric("own", "fouls")

    pass_acc_vals = [
        (x["own"]["passes_acc"] / x["own"]["passes_tot"]) * 100.0
        for x in per_match_stats
        if x["own"].get("passes_tot", 0.0) > 20.0 and "passes_acc" in x["own"]
    ]
    pass_acc_pct = round(sum(pass_acc_vals) / len(pass_acc_vals), 1) if pass_acc_vals else None
    red_cards_recent = int(sum(x["own"].get("red_cards", 0.0) for x in per_match_stats[:5]))

    sot_vals = [x["own"]["sot"] for x in per_match_stats if "sot" in x["own"]]
    sot_trend_delta = 0.0
    if len(sot_vals) >= 4:
        sot_trend_delta = round((sum(sot_vals[:2]) / 2.0) - (sum(sot_vals[2:]) / len(sot_vals[2:])), 2)

    conversion_rate: Optional[float] = None
    if sot_for and sot_for >= 1.0 and gf5 is not None:
        conversion_rate = round(gf5 / sot_for, 3)

    stat_sample_count = len(per_match_stats)

    # 3) Tactical Formation, Coach Bounce & Formation Shift Detection
    coach_info: Optional[Dict[str, Any]] = None
    if tid > 0:
        coach_info = store.get_general(f"coach_v22_{tid}", max_age_hours=96.0)
        if coach_info is None:
            raw_coach = store.get_request_cached("/coachs", {"team": tid})
            if raw_coach is None and client is not None and client.allow_network:
                raw_coach = client.request("/coachs", {"team": tid}, purpose="analysis", ttl_override=86400 * 3)
            if isinstance(raw_coach, list):
                coach_info = {"is_new_manager": _check_recent_coach_change(raw_coach, kickoff_ts)}
                store.set_general(f"coach_v22_{tid}", coach_info)
    is_new_manager = _check_recent_coach_change(coach_info, kickoff_ts)

    primary_formation = ""
    recent_formation = ""
    formation_changed = False
    tactical_shift_note = ""
    shift_gf_delta = 0.0
    shift_ga_delta = 0.0

    if formations_seq:
        recent_formation = formations_seq[0][0]
        counts: Dict[str, int] = {}
        for fm, _, _, _ in formations_seq:
            counts[fm] = counts.get(fm, 0) + 1
        primary_formation = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[0][0]
        if len(formations_seq) >= 3:
            latest_fm = formations_seq[0][0]
            older_fms = [x[0] for x in formations_seq[2:]]
            if older_fms and all(of != latest_fm for of in older_fms):
                new_rows = [x for x in formations_seq[:2] if x[0] == latest_fm]
                old_rows = formations_seq[2:]
                new_gf = sum(x[1] for x in new_rows) / len(new_rows)
                old_gf = sum(x[1] for x in old_rows) / len(old_rows)
                new_ga = sum(x[2] for x in new_rows) / len(new_rows)
                old_ga = sum(x[2] for x in old_rows) / len(old_rows)
                raw_gf_delta = round(new_gf - old_gf, 2)
                raw_ga_delta = round(new_ga - old_ga, 2)
                prev_main = older_fms[0]
                gf_meaningful = bool(
                    abs(round(new_gf, 1) - round(old_gf, 1)) >= 0.3
                    and not (round(old_gf, 1) == 0.0 and round(new_gf, 1) == 0.0)
                )
                ga_meaningful = bool(
                    abs(round(new_ga, 1) - round(old_ga, 1)) >= 0.4
                    and not (round(old_ga, 1) == 0.0 and round(new_ga, 1) == 0.0)
                )
                if gf_meaningful:
                    formation_changed = True
                    shift_gf_delta = raw_gf_delta
                    shift_ga_delta = raw_ga_delta
                    tactical_shift_note = f"전술변화({prev_main}→{latest_fm}, 득점 {old_gf:.1f}→{new_gf:.1f})"
                elif ga_meaningful:
                    formation_changed = True
                    shift_gf_delta = raw_gf_delta
                    shift_ga_delta = raw_ga_delta
                    tactical_shift_note = f"전술변화({prev_main}→{latest_fm}, 실점 {old_ga:.1f}→{new_ga:.1f})"

    backline_type = "3백" if recent_formation.startswith(("3-", "5-")) else ("4백" if recent_formation.startswith("4-") else "")
    if poss_avg is not None and sot_for is not None:
        if poss_avg >= 56.0 and sot_for >= 5.0:
            tactical_style = "점유·화력압도형"
        elif poss_avg >= 56.0 and sot_for < 3.6:
            tactical_style = "점유비효율·지공형"
        elif poss_avg <= 45.0 and sot_for >= 4.3:
            tactical_style = "직선역습·고효율타격형"
        elif (ga5 is not None and ga5 <= 0.85) and (gf5 is not None and gf5 <= 1.25):
            tactical_style = "수비블록·저득점잠그기형"
        elif (gf5 is not None and gf5 >= 1.7) and (ga5 is not None and ga5 >= 1.5):
            tactical_style = "맞불·공격개방형"
        else:
            tactical_style = "균형운영형"
    elif (ga5 is not None and ga5 <= 0.85) and (gf5 is not None and gf5 <= 1.20):
        tactical_style = "수비블록·저득점잠그기형"
    elif (gf5 is not None and gf5 >= 1.8) and (ga5 is not None and ga5 >= 1.5):
        tactical_style = "맞불·공격개방형"
    else:
        tactical_style = "일반운영형"

    # 4) Rest Days, Next Match Lookahead (including exact next competition category!) & Standings Motivation
    rest_days: Optional[float] = None
    if kickoff_ts and matches and matches[0]["timestamp"] > 0:
        diff_d = (kickoff_ts - matches[0]["timestamp"]) / 86400.0
        if 0.0 < diff_d < 60.0:
            rest_days = round(diff_d, 1)

    days_until_next: Optional[float] = None
    next_is_cup_or_intl = False
    next_league_name = ""
    next_comp_cat = ""
    if tid > 0 and kickoff_ts and kickoff_ts > time.time() - 7200:
        nf_rows = store.get_general(f"next_fixtures_v22_{tid}", max_age_hours=18.0)
        if nf_rows is None:
            nf_rows = store.get_request_cached("/fixtures", {"team": tid, "next": 3})
            if isinstance(nf_rows, list):
                store.set_general(f"next_fixtures_v22_{tid}", nf_rows)
        if nf_rows is None and client is not None and client.allow_network:
            fetched_nf = client.request("/fixtures", {"team": tid, "next": 3}, purpose="analysis", ttl_override=43200)
            if isinstance(fetched_nf, list):
                nf_rows = fetched_nf
                store.set_general(f"next_fixtures_v22_{tid}", fetched_nf)
        if isinstance(nf_rows, list):
            future_cands: List[Tuple[float, Dict[str, Any]]] = []
            for nfx in nf_rows:
                if not isinstance(nfx, dict):
                    continue
                fx_b = nfx.get("fixture") or {}
                nts = _sf(fx_b.get("timestamp")) or parse_kst_timestamp(fx_b.get("date"))
                if nts and nts > kickoff_ts + 7200:
                    future_cands.append((nts, nfx))
            if future_cands:
                future_cands.sort(key=lambda x: x[0])
                nxt_ts, nxt_obj = future_cands[0]
                diff_nxt = (nxt_ts - kickoff_ts) / 86400.0
                if 0.5 < diff_nxt < 30.0:
                    days_until_next = round(diff_nxt, 1)
                    n_lg = nxt_obj.get("league") or {}
                    n_lid = _si(n_lg.get("id"))
                    next_league_name = str(n_lg.get("name") or "").strip()
                    next_comp_cat = classify_competition_type(n_lid, next_league_name)
                    next_is_cup_or_intl = is_cup_or_international(n_lid, next_league_name)

    eff_standings = dict(standings_side or {})
    if (
        not eff_standings.get("rank")
        and tid > 0
        and today_comp_cat in ("DOMESTIC_LEAGUE", "DOMESTIC_CUP")
    ):
        dom_m = next(
            (m for m in last10 if m.get("comp_category") == "DOMESTIC_LEAGUE" and m.get("league_id")),
            None,
        )
        if dom_m is not None:
            dom_lid = int(dom_m["league_id"])
            dom_season = _si(dom_m.get("season")) or eff_season
            st_pair_h, _ = _resolve_standings_pair(
                dom_lid, int(dom_season), tid, None, False, store, client=client
            )
            if st_pair_h.get("rank"):
                eff_standings = st_pair_h

    st_rank = _si(eff_standings.get("rank"))
    st_total = _si(eff_standings.get("total_teams")) or 20
    st_pts = _si(eff_standings.get("points"))
    st_gd = _si(eff_standings.get("goals_diff"))
    st_desc = str(eff_standings.get("description") or "").lower()
    is_prom_rel_po = bool("승강" in league_name or ("po" in league_name.lower() and today_comp_cat != "CONTINENTAL"))
    motivation = "NORMAL"
    if st_rank:
        if "relegat" in st_desc or (st_total >= 12 and st_rank >= st_total - 3):
            motivation = "SURVIVAL"
        elif st_rank <= 3 or "champions" in st_desc or "promotion" in st_desc or "play-off" in st_desc or is_prom_rel_po:
            motivation = "TITLE_PROMOTION"
        elif st_total >= 16 and 8 <= st_rank <= st_total - 5 and not st_desc:
            motivation = "MIDTABLE"
    elif is_prom_rel_po:
        motivation = "TITLE_PROMOTION"

    # 5) Competition-Aware Core Best-11 Synthesis, Injuries & Confirmed XI Rotation Reason Diagnosis
    pxi: Dict[str, Any] = {}
    pxi_key = f"predicted_core_xi_v22_{tid}_{today_comp_cat}"
    if tid > 0:
        pxi = (
            store.get_general(pxi_key, max_age_hours=48.0)
            or store.get_general(f"predicted_core_xi_v22_{tid}", max_age_hours=48.0)
            or {}
        )

    if past_lineup_samples >= 2 and len(starter_appearances) >= 11:
        ranked_starters = sorted(
            starter_appearances.values(),
            key=lambda it: (it["weighted_starts"], it["same_comp_starts"], it["starts"], it["fwd_starts"]),
            reverse=True,
        )
        synth_core_11 = [
            {
                "name": it["name"],
                "pos": it["pos"],
                "starts": it["starts"],
                "same_comp_starts": it["same_comp_starts"],
            }
            for it in ranked_starters[:11]
        ]
        min_sc = max(1, (same_comp_samples + 1) // 2) if same_comp_samples >= 1 else 99
        same_comp_regulars = [
            it["name"]
            for it in ranked_starters
            if it["same_comp_starts"] >= min_sc
        ][:16]
        fwd_cands = [it for it in ranked_starters[:13] if it["fwd_starts"] >= max(1, past_lineup_samples // 2)]
        synth_ace = {"name": fwd_cands[0]["name"]} if fwd_cands else {}
        pxi = {
            "core_11": synth_core_11,
            "same_comp_regulars": same_comp_regulars,
            "same_comp_samples": same_comp_samples,
            "ace_striker": synth_ace,
            "sample_matches": past_lineup_samples,
        }
        if tid > 0:
            store.set_general(pxi_key, pxi)

    core_11_raw = pxi.get("core_11") or []
    core_norms = {
        _norm_player_name(p.get("name") if isinstance(p, dict) else p)
        for p in core_11_raw
        if _norm_player_name(p.get("name") if isinstance(p, dict) else p)
    }
    same_comp_norms = {
        _norm_player_name(nm)
        for nm in (pxi.get("same_comp_regulars") or [])
        if _norm_player_name(nm)
    }
    pxi_same_samples = _si(pxi.get("same_comp_samples"), same_comp_samples) or 0
    ace_info = pxi.get("ace_striker") if isinstance(pxi.get("ace_striker"), dict) else {}
    ace_name = str(ace_info.get("name") or "").strip()
    ace_norm = _norm_player_name(ace_name)

    inj_count = 0
    questionable_count = 0
    ace_missing = False
    missing_names: List[str] = []
    questionable_names: List[str] = []
    if isinstance(injuries_side, dict):
        recs = injuries_side.get("records") or injuries_side.get("players") or []
        questionable_recs = injuries_side.get("questionable_records") or []
        inj_count = _si(injuries_side.get("count"), len(recs)) or 0
        questionable_count = _si(injuries_side.get("questionable_count"), len(questionable_recs)) or 0
        ace_missing = bool(injuries_side.get("ace_missing"))
        for r in recs[:12]:
            if isinstance(r, dict):
                nm = str(r.get("name") or (r.get("player") or {}).get("name") or "").strip()
                if nm and nm not in missing_names:
                    missing_names.append(nm)
        for qr in questionable_recs[:8]:
            if isinstance(qr, dict):
                qnm = str(qr.get("name") or "").strip()
                if qnm and qnm not in questionable_names:
                    questionable_names.append(qnm)

    missing_norms = {_norm_player_name(nm) for nm in missing_names if _norm_player_name(nm)}
    key_injuries_count = len(missing_norms & core_norms) if core_norms else 0
    if ace_norm and ace_norm in missing_norms:
        ace_missing = True

    confirmed_xi = False
    confirmed_formation = ""
    starters_list: List[str] = []
    if isinstance(official_lineups, dict) and (
        official_lineups.get("confirmed") or official_lineups.get("partial_confirmed")
    ):
        det_side = (official_lineups.get("details") or {}).get(str(tid)) if tid > 0 else None
        if isinstance(det_side, dict):
            confirmed_formation = str(det_side.get("formation") or "").strip()
            starters_list = [str(r.get("name") or "").strip() for r in (det_side.get("start_xi") or []) if r.get("name")]
        if not starters_list and tid > 0 and isinstance(official_lineups.get(str(tid)), list):
            starters_list = [str(x) for x in official_lineups[str(tid)]]
        if len(starters_list) >= 11:
            confirmed_xi = True

    rotation_count: Optional[int] = None
    raw_lineup_diff: Optional[int] = None
    heavy_rotation = False
    moderate_rotation = False
    ace_starting: Optional[bool] = None
    rotation_context = "PREDICTED_XI"
    rotation_reason_ko = ""
    rotation_reason_short = ""

    if confirmed_xi:
        starter_norms = {_norm_player_name(nm) for nm in starters_list if _norm_player_name(nm)}
        if ace_norm:
            ace_starting = ace_norm in starter_norms
            ace_missing = not ace_starting

        if len(last_match_xi_norms) >= 11:
            raw_lineup_diff = max(0, 11 - len(starter_norms & last_match_xi_norms))

        if len(core_norms) >= 8:
            raw_core_diff = max(0, 11 - len(starter_norms & core_norms))
            if raw_lineup_diff is None:
                raw_lineup_diff = raw_core_diff

            # For Continental / National Team matches, dual-squad regulars who start in that competition
            # are legitimate first-choice starters, NOT weakened backups!
            if today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM") and same_comp_norms:
                valid_first_choice_norms = core_norms | same_comp_norms
                eff_rot = max(0, 11 - len(starter_norms & valid_first_choice_norms))
            elif (
                today_comp_cat == "CONTINENTAL"
                and pxi_same_samples == 0
                and last_match_comp_cat in ("DOMESTIC_LEAGUE", "DOMESTIC_CUP")
                and not ace_missing
                and (last_match_comp_cat == "DOMESTIC_CUP" or (rest_days is not None and rest_days >= 9.0))
            ):
                eff_rot = min(raw_core_diff, 2)
            else:
                eff_rot = raw_core_diff

            rotation_count = eff_rot
            if today_comp_cat == "CONTINENTAL" and max(raw_core_diff, raw_lineup_diff or 0) >= 3 and eff_rot <= 2:
                rotation_context = "CONTINENTAL_SQUAD_SPLIT"
                rotation_reason_ko = "대륙컵·자국리그 선발 이원화(외국인 쿼터·챔스 주력 가동)"
                rotation_reason_short = "챔스주력가동"
                heavy_rotation = False
                moderate_rotation = False
            elif (raw_lineup_diff or 0) >= 4 and eff_rot <= 2:
                rotation_context = "MAIN_XI_RETURN"
                rotation_reason_ko = "직전 컵대회·로테이션 이후 주전 베스트11 복귀"
                rotation_reason_short = "주전복귀"
                heavy_rotation = False
                moderate_rotation = False
            elif eff_rot >= 3:
                heavy_rotation = eff_rot >= 5
                moderate_rotation = 3 <= eff_rot <= 4
                rotation_context, rotation_reason_ko, rotation_reason_short = _diagnose_genuine_rotation_reason(
                    today_comp_cat=today_comp_cat,
                    next_comp_cat=next_comp_cat,
                    days_until_next=days_until_next,
                    rest_days=rest_days,
                    inj_count=inj_count,
                    key_injuries_count=key_injuries_count,
                    motivation=motivation,
                    is_new_manager=is_new_manager,
                    formation_changed=formation_changed,
                    ppg3=ppg3,
                )
            else:
                rotation_context = "MAIN_XI_ACTIVE"
                rotation_reason_ko = "주전 베스트11 정상 가동"
                rotation_reason_short = "주전정상"
        else:
            rotation_context = "CONFIRMED_NO_BASELINE"

        if confirmed_formation and recent_formation and confirmed_formation != recent_formation:
            formation_changed = True
            tactical_shift_note = f"당일선발 전술변화({recent_formation}→{confirmed_formation})"
        if confirmed_formation:
            recent_formation = confirmed_formation

    return {
        "team_id": tid or None,
        "name": local_name,
        "comp_category": today_comp_cat,
        "last_match_comp_category": last_match_comp_cat,
        "tier": round(own_tier, 3),
        "matches_collected": n10,
        "stat_matches_collected": stat_sample_count,
        "form_str": "".join(reversed(form_chars[:5])) if form_chars else "",
        "gf3": gf3,
        "ga3": ga3,
        "ppg3": ppg3,
        "gf5": gf5,
        "ga5": ga5,
        "ppg5": ppg5,
        "avg_total_goals_5": avg_total_goals_5,
        "gf10": gf10,
        "ga10": ga10,
        "ppg10": ppg10,
        "form_momentum": form_momentum,
        "opp_adj_goal_diff": round(sum(opp_adj_diffs[:6]) / len(opp_adj_diffs[:6]), 2) if opp_adj_diffs else None,
        "venue_matches": len(venue_gf),
        "venue_gf_pg": round(sum(v_slice_gf) / nv, 2) if nv > 0 else None,
        "venue_ga_pg": round(sum(v_slice_ga) / nv, 2) if nv > 0 else None,
        "venue_ppg": round(sum(v_slice_pts) / nv, 2) if nv > 0 else None,
        "venue_scored_rate": venue_scored_rate,
        "venue_scored_2plus_rate": venue_scored_2plus_rate,
        "venue_clean_sheet_rate": venue_clean_sheet_rate,
        "venue_conceded_2plus_rate": venue_conceded_2plus_rate,
        "venue_win_rate": venue_win_rate,
        "venue_unbeaten_rate": venue_unbeaten_rate,
        "conceded_streak": conceded_streak,
        "scored_streak": scored_streak,
        "scored_rate": round((n10 - failed_to_score) / n10, 2) if n10 > 0 else None,
        "clean_sheet_rate": round(clean_sheets / n10, 2) if n10 > 0 else None,
        "failed_to_score_rate": round(failed_to_score / n10, 2) if n10 > 0 else None,
        "scored_2plus_rate": round(scored_2plus / n10, 2) if n10 > 0 else None,
        "conceded_2plus_rate": round(conceded_2plus / n10, 2) if n10 > 0 else None,
        "scored_3plus_rate": round(scored_3plus / n10, 2) if n10 > 0 else None,
        "conceded_3plus_rate": round(conceded_3plus / n10, 2) if n10 > 0 else None,
        "btts_rate": round(btts_games / n10, 2) if n10 > 0 else None,
        "win_2plus_rate": round(win_2plus / n10, 2) if n10 > 0 else None,
        "loss_2plus_rate": round(loss_2plus / n10, 2) if n10 > 0 else None,
        "one_goal_margin_rate": round(one_goal_games / n10, 2) if n10 > 0 else None,
        "sot_for_pg": sot_for,
        "sot_against_pg": sot_against,
        "insidebox_for_pg": inside_for,
        "insidebox_against_pg": inside_against,
        "shots_for_pg": shots_for,
        "shots_against_pg": shots_against,
        "xg_for_pg": xg_for,
        "xg_against_pg": xg_against,
        "possession_avg": poss_avg,
        "pass_acc_pct": pass_acc_pct,
        "corners_for_pg": corners_for,
        "corners_against_pg": corners_against,
        "saves_pg": saves_pg,
        "blocked_shots_pg": blocked_shots_pg,
        "fouls_pg": fouls_pg,
        "red_cards_recent": red_cards_recent,
        "sot_trend_delta": sot_trend_delta,
        "conversion_rate": conversion_rate,
        "primary_formation": primary_formation,
        "recent_formation": recent_formation,
        "backline_type": backline_type,
        "tactical_style": tactical_style,
        "formation_changed": formation_changed,
        "tactical_shift_note": tactical_shift_note,
        "shift_gf_delta": shift_gf_delta,
        "shift_ga_delta": shift_ga_delta,
        "is_new_manager": is_new_manager,
        "rest_days": rest_days,
        "short_rest_fatigue": bool(rest_days is not None and rest_days <= 3.5),
        "days_until_next": days_until_next,
        "tight_next_schedule": bool(days_until_next is not None and days_until_next <= 4.0),
        "next_is_cup_or_intl": next_is_cup_or_intl,
        "next_league_name": next_league_name,
        "next_comp_category": next_comp_cat,
        "rank": st_rank,
        "total_teams": st_total if st_rank else None,
        "points": st_pts,
        "goals_diff": st_gd,
        "motivation": motivation,
        "injuries_count": inj_count,
        "questionable_count": questionable_count,
        "key_injuries_count": key_injuries_count,
        "ace_name": ace_name or None,
        "ace_missing": ace_missing,
        "missing_names": missing_names[:8],
        "questionable_names": questionable_names[:6],
        "core_11_ready": len(core_norms) >= 8,
        "confirmed_xi": confirmed_xi,
        "rotation_count": rotation_count,
        "raw_lineup_diff": raw_lineup_diff,
        "moderate_rotation": moderate_rotation,
        "heavy_rotation": heavy_rotation,
        "rotation_context": rotation_context,
        "rotation_reason_ko": rotation_reason_ko,
        "rotation_reason_short": rotation_reason_short,
        "ace_starting": ace_starting,
    }


# ---------------------------------------------------------------------------
# 5. Fixture Identity, Crest Pinpoint Search, Standings/Injuries & Master Dossier Builder
# ---------------------------------------------------------------------------
def _resolve_standings_pair(
    league_id: Optional[int],
    season: int,
    home_id: Optional[int],
    away_id: Optional[int],
    is_cup_intl: bool,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Ensure domestic league standings (`rank`, `points`, `motivation`) are populated for both teams."""
    if is_cup_intl or not league_id or not (home_id or away_id):
        return {}, {}

    lid = int(league_id)
    table_map: Optional[Dict[str, Dict[str, Any]]] = None
    for s_try in (season, season - 1):
        if s_try < 2020:
            continue
        ckey = f"standings_v22_{lid}_{s_try}"
        cached_map = store.get_general(ckey, max_age_hours=24.0)
        if isinstance(cached_map, dict):
            if cached_map.get("_empty"):
                continue
            if cached_map:
                table_map = cached_map
                break
        raw_st = store.get_request_cached("/standings", {"league": lid, "season": s_try})
        if raw_st is None and client is not None and client.allow_network:
            raw_st = client.request("/standings", {"league": lid, "season": s_try}, purpose="analysis", ttl_override=43200)
        if isinstance(raw_st, list) and not raw_st:
            store.set_general(ckey, {"_empty": True})
            continue
        if isinstance(raw_st, list) and raw_st:
            parsed_map: Dict[str, Dict[str, Any]] = {}
            for l_entry in raw_st:
                lg_obj = (l_entry.get("league") if isinstance(l_entry, dict) else None) or {}
                for group_rows in (lg_obj.get("standings") or []):
                    if not isinstance(group_rows, list):
                        continue
                    tot_t = len(group_rows)
                    for r in group_rows:
                        if not isinstance(r, dict):
                            continue
                        t_id = _si((r.get("team") or {}).get("id"))
                        rk = _si(r.get("rank"))
                        if t_id and rk:
                            parsed_map[str(t_id)] = {
                                "rank": rk,
                                "total_teams": tot_t,
                                "points": _si(r.get("points")),
                                "goals_diff": _si(r.get("goalsDiff")),
                                "description": str(r.get("description") or ""),
                                "form": str(r.get("form") or ""),
                                "league_id": lid,
                            }
            if parsed_map:
                store.set_general(ckey, parsed_map)
                table_map = parsed_map
                break

    h_st = dict(table_map[str(home_id)]) if (table_map and home_id and str(home_id) in table_map) else {}
    a_st = dict(table_map[str(away_id)]) if (table_map and away_id and str(away_id) in table_map) else {}
    return h_st, a_st


def _resolve_fixture_injuries(
    fixture_id: Optional[int],
    home_id: Optional[int],
    away_id: Optional[int],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
    *,
    kickoff_ts: Optional[float] = None,
) -> Tuple[Any, Any, bool]:
    """Fetch `/injuries` for `fixture_id`, cleanly separating confirmed absences from minor Questionable knocks."""
    fid = _si(fixture_id, 0) or 0
    if fid <= 0:
        return None, None, False

    mins_to_ko = ((kickoff_ts - time.time()) / 60.0) if kickoff_ts else 999.0
    max_age_h = 3.0 if (-30.0 <= mins_to_ko <= 360.0) else 12.0
    ttl_inj = 10800 if (-30.0 <= mins_to_ko <= 360.0) else 43200

    ckey = f"injuries_v22_{fid}"
    cached_inj = store.get_general(ckey, max_age_hours=max_age_h)
    if isinstance(cached_inj, dict) and cached_inj.get("observed"):
        return cached_inj.get("home"), cached_inj.get("away"), True

    raw_inj = store.get_request_cached("/injuries", {"fixture": fid})
    if raw_inj is None and client is not None and client.allow_network and mins_to_ko > -15.0:
        raw_inj = client.request("/injuries", {"fixture": fid}, purpose="analysis", ttl_override=ttl_inj)

    if isinstance(raw_inj, list):
        h_recs: List[Dict[str, str]] = []
        a_recs: List[Dict[str, str]] = []
        h_quest: List[Dict[str, str]] = []
        a_quest: List[Dict[str, str]] = []
        seen_h: set[str] = set()
        seen_a: set[str] = set()

        for row in raw_inj:
            if not isinstance(row, dict):
                continue
            t_id = _si((row.get("team") or {}).get("id"), 0) or 0
            pl = row.get("player") or {}
            nm = str(pl.get("name") or "").strip()
            tp = str(pl.get("type") or "").strip()
            rsn = str(pl.get("reason") or "").strip()
            if not nm:
                continue
            tp_low = tp.casefold()
            is_questionable = ("questionable" in tp_low or "doubtful" in tp_low) and "missing" not in tp_low
            rec_item = {"name": nm, "type": tp, "reason": rsn}

            if home_id and t_id == int(home_id) and nm not in seen_h:
                seen_h.add(nm)
                if is_questionable:
                    h_quest.append(rec_item)
                else:
                    h_recs.append(rec_item)
            elif away_id and t_id == int(away_id) and nm not in seen_a:
                seen_a.add(nm)
                if is_questionable:
                    a_quest.append(rec_item)
                else:
                    a_recs.append(rec_item)

        built = {
            "observed": True,
            "home": {"count": len(h_recs), "records": h_recs, "questionable_count": len(h_quest), "questionable_records": h_quest},
            "away": {"count": len(a_recs), "records": a_recs, "questionable_count": len(a_quest), "questionable_records": a_quest},
        }
        store.set_general(ckey, built)
        return built["home"], built["away"], True

    return None, None, False


def _search_team_via_api(
    ko_name: str,
    en_name: str,
    league_ko: str,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
) -> Optional[Dict[str, Any]]:
    """Pinpoint `/teams?search=` fallback so unlisted clubs resolve official ID + original API crest URL."""
    query = str(en_name or ko_name).strip()
    if len(query) < 3 or any(0xAC00 <= ord(ch) <= 0xD7A3 for ch in query):
        return None
    ckey = f"team_search_v22_{normalize_alias_key(query)}"
    cached = store.get_general(ckey, max_age_hours=168.0)
    if isinstance(cached, dict):
        return cached if cached.get("id") else None

    rows = store.get_request_cached("/teams", {"search": query})
    if rows is None and client is not None and client.allow_network:
        rows = client.request("/teams", {"search": query}, purpose="analysis", ttl_override=86400)
    if not isinstance(rows, list):
        return None

    best: Optional[Tuple[float, Dict[str, Any]]] = None
    for row in rows:
        tm = (row.get("team") if isinstance(row, dict) else None) or {}
        tid = _si(tm.get("id"), 0) or 0
        nm = str(tm.get("name") or "").strip()
        if tid <= 0 or not nm:
            continue
        if not is_gender_age_compatible(ko_name, league_ko, nm, ""):
            continue
        sim = max(phonetic_similarity(ko_name, nm), phonetic_similarity(en_name, nm))
        if normalize_alias_key(en_name) == normalize_alias_key(nm):
            sim = 1.0
        if sim >= 0.62 and (best is None or sim > best[0]):
            best = (sim, {"id": tid, "name": nm, "logo": str(tm.get("logo") or "")})

    found = best[1] if best is not None else {"id": None}
    store.set_general(ckey, found)
    return found if found.get("id") else None


def resolve_fixture_identity(
    match: Dict[str, Any],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
    smart_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Resolve verified `(fixture_id, home_id, away_id, league_id, season, original_logos, referee, venue)`."""
    home_ko = str(match.get("home") or "").strip()
    away_ko = str(match.get("away") or "").strip()
    league_ko = str(match.get("league") or "").strip()
    raw_t = str(match.get("match_time") or match.get("time") or "").strip()
    kts = parse_kst_timestamp(raw_t)

    smap = smart_map if smart_map is not None else load_clean_smart_mapping()
    h_stat = resolve_team_static(home_ko, league_ko)
    a_stat = resolve_team_static(away_ko, league_ko)

    for st_obj, ko_nm in ((h_stat, home_ko), (a_stat, away_ko)):
        if not st_obj["id"] and ko_nm in smap:
            sv = smap[ko_nm]
            if sv.get("id") and is_gender_age_compatible(ko_nm, league_ko, sv.get("name") or "", ""):
                st_obj["id"] = int(sv["id"])
                st_obj["logo"] = resolve_team_logo(ko_nm, st_obj["id"], sv.get("logo"), league_ko)

    dkey = shared_dossier_cache_key(home_ko, away_ko, kts, raw_t)
    cached_ident = store.get_general(f"fixture_ident_v22_{dkey}", max_age_hours=24.0)
    if not isinstance(cached_ident, dict):
        cached_ident = {}

    fid = _si(match.get("fixture_id") or match.get("api_fixture_id") or cached_ident.get("fixture_id"), 0) or 0
    hid = _si(cached_ident.get("home_id") or h_stat.get("id"), 0) or 0
    aid = _si(cached_ident.get("away_id") or a_stat.get("id"), 0) or 0
    lid = _si(cached_ident.get("league_id"))
    default_yr = datetime.fromtimestamp(kts, tz=KST).year if kts else datetime.now(KST).year
    season = _si(cached_ident.get("season")) or default_yr
    board_referee = str(cached_ident.get("referee") or "").strip()
    board_venue = str(cached_ident.get("venue") or "").strip()
    api_h_logo = str(cached_ident.get("home_logo") or "").strip()
    api_a_logo = str(cached_ident.get("away_logo") or "").strip()

    # Match against date fixture board: rescues unlisted opponents when one side's ID matches at exact kickoff!
    if kts is not None and (fid <= 0 or lid is None or hid <= 0 or aid <= 0):
        utc_dt = datetime.fromtimestamp(kts, tz=timezone.utc)
        date_keys = [
            utc_dt.strftime("%Y-%m-%d"),
            (utc_dt - timedelta(hours=4)).strftime("%Y-%m-%d"),
            (utc_dt + timedelta(hours=4)).strftime("%Y-%m-%d"),
        ]
        seen_dk: set[str] = set()
        h_en = h_stat["english_name"]
        a_en = a_stat["english_name"]
        best_cand: Optional[Tuple[float, Dict[str, Any]]] = None

        for dk in date_keys:
            if dk in seen_dk:
                continue
            seen_dk.add(dk)
            board = store.get_general(f"fixtures_by_date_v22_{dk}", max_age_hours=12.0)
            if board is None:
                board = store.get_request_cached("/fixtures", {"date": dk})
                if isinstance(board, list):
                    store.set_general(f"fixtures_by_date_v22_{dk}", board)
            if board is None and client is not None and client.allow_network:
                fetched_bd = client.request("/fixtures", {"date": dk}, purpose="analysis", ttl_override=21600)
                if isinstance(fetched_bd, list):
                    board = fetched_bd
                    store.set_general(f"fixtures_by_date_v22_{dk}", fetched_bd)
            for fx in (board or []):
                if not isinstance(fx, dict):
                    continue
                fx_info = fx.get("fixture") or {}
                if fid > 0 and _si(fx_info.get("id")) == fid:
                    best_cand = (2.0, fx)
                    break
                fx_ts = _sf(fx_info.get("timestamp"))
                if fx_ts is None or abs(fx_ts - kts) > 10800:
                    continue
                tms = fx.get("teams") or {}
                lg_b = fx.get("league") or {}
                api_h = tms.get("home") or {}
                api_a = tms.get("away") or {}
                api_hn = str(api_h.get("name") or "")
                api_an = str(api_a.get("name") or "")
                api_ln = str(lg_b.get("name") or "")
                if not is_gender_age_compatible(home_ko, league_ko, api_hn, api_ln):
                    continue
                if not is_gender_age_compatible(away_ko, league_ko, api_an, api_ln):
                    continue

                h_id_hit = bool(hid > 0 and _si(api_h.get("id")) == hid)
                a_id_hit = bool(aid > 0 and _si(api_a.get("id")) == aid)
                if h_id_hit and a_id_hit:
                    id_score = 1.60
                elif h_id_hit or a_id_hit:
                    # One team's exact official ID at the exact kickoff window uniquely identifies this match!
                    id_score = 0.88
                else:
                    id_score = 0.0

                sim_h = max(phonetic_similarity(home_ko, api_hn), phonetic_similarity(h_en, api_hn))
                sim_a = max(phonetic_similarity(away_ko, api_an), phonetic_similarity(a_en, api_an))
                score = max(id_score, 0.5 * sim_h + 0.5 * sim_a)
                if score >= 0.56 and (best_cand is None or score > best_cand[0]):
                    best_cand = (score, fx)
            if best_cand and best_cand[0] >= 1.60:
                break

        if best_cand is not None:
            fx_win = best_cand[1]
            fx_i = fx_win.get("fixture") or {}
            tms_w = fx_win.get("teams") or {}
            hm_w = tms_w.get("home") or {}
            aw_w = tms_w.get("away") or {}
            lg_w = fx_win.get("league") or {}

            fid = _si(fx_i.get("id"), fid) or 0
            hid = _si(hm_w.get("id"), hid) or 0
            aid = _si(aw_w.get("id"), aid) or 0
            lid = _si(lg_w.get("id")) or lid
            season = _si(lg_w.get("season")) or season
            board_referee = str(fx_i.get("referee") or board_referee or "").strip()
            vn_obj = fx_i.get("venue") if isinstance(fx_i.get("venue"), dict) else {}
            board_venue = str(vn_obj.get("name") or board_venue or "").strip()
            api_h_logo = str(hm_w.get("logo") or api_h_logo or "").strip()
            api_a_logo = str(aw_w.get("logo") or api_a_logo or "").strip()

            store.set_general(f"fixture_ident_v22_{dkey}", {
                "fixture_id": fid,
                "home_id": hid,
                "away_id": aid,
                "league_id": lid,
                "season": season,
                "referee": board_referee,
                "venue": board_venue,
                "home_logo": api_h_logo,
                "away_logo": api_a_logo,
            })

    # Pinpoint `/teams?search=` fallback if any non-national club still lacks ID/logo (prevents soccerball icon!)
    if hid <= 0 and not h_stat.get("is_national"):
        sr_h = _search_team_via_api(home_ko, h_stat["english_name"], league_ko, store, client)
        if sr_h and sr_h.get("id"):
            hid = int(sr_h["id"])
            api_h_logo = str(sr_h.get("logo") or api_h_logo or "")
    if aid <= 0 and not a_stat.get("is_national"):
        sr_a = _search_team_via_api(away_ko, a_stat["english_name"], league_ko, store, client)
        if sr_a and sr_a.get("id"):
            aid = int(sr_a["id"])
            api_a_logo = str(sr_a.get("logo") or api_a_logo or "")

    # Refresh referee at most once within 2h of kickoff if not yet assigned on date board
    if (
        fid > 0
        and not board_referee
        and not cached_ident.get("ref_checked")
        and kts
        and 0.0 <= (kts - time.time()) <= 7200.0
    ):
        fx_single = store.get_request_cached("/fixtures", {"id": fid})
        if fx_single is None and client is not None and client.allow_network:
            fx_single = client.request("/fixtures", {"id": fid}, purpose="analysis", ttl_override=10800)
        if isinstance(fx_single, list):
            if fx_single and isinstance(fx_single[0], dict):
                fxi0 = fx_single[0].get("fixture") or {}
                ref_now = str(fxi0.get("referee") or "").strip()
                if ref_now:
                    board_referee = ref_now
            store.set_general(f"fixture_ident_v22_{dkey}", {
                "fixture_id": fid,
                "home_id": hid,
                "away_id": aid,
                "league_id": lid,
                "season": season,
                "referee": board_referee,
                "venue": board_venue,
                "home_logo": api_h_logo,
                "away_logo": api_a_logo,
                "ref_checked": True,
            })

    h_logo = resolve_team_logo(home_ko, hid, api_h_logo or h_stat.get("logo"), league_ko)
    a_logo = resolve_team_logo(away_ko, aid, api_a_logo or a_stat.get("logo"), league_ko)

    return {
        "dossier_key": dkey,
        "fixture_id": fid or None,
        "home_id": hid or None,
        "away_id": aid or None,
        "league_id": lid,
        "season": season,
        "kickoff_ts": kts,
        "home_logo": h_logo,
        "away_logo": a_logo,
        "referee": board_referee,
        "venue": board_venue,
        "is_women": h_stat["is_women"] or a_stat["is_women"],
        "age_group": h_stat["age_group"] or a_stat["age_group"],
    }


def _extract_h2h_summary(
    home_id: Optional[int],
    away_id: Optional[int],
    kickoff_ts: Optional[float],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
) -> Dict[str, Any]:
    hid = _si(home_id, 0) or 0
    aid = _si(away_id, 0) or 0
    if hid <= 0 or aid <= 0:
        return {"available": False, "total": 0}

    lo_id, hi_id = min(hid, aid), max(hid, aid)
    ckey = f"h2h_raw_v22_{lo_id}_{hi_id}"
    raw_rows = store.get_general(ckey, max_age_hours=72.0)
    if raw_rows is None:
        raw_rows = store.get_request_cached("/fixtures/headtohead", {"h2h": f"{hid}-{aid}"})
        if isinstance(raw_rows, list):
            store.set_general(ckey, raw_rows)
    if raw_rows is None and client is not None and client.allow_network:
        raw_rows = client.request("/fixtures/headtohead", {"h2h": f"{hid}-{aid}"}, purpose="analysis", ttl_override=86400 * 2)
        if isinstance(raw_rows, list):
            store.set_general(ckey, raw_rows)

    if isinstance(raw_rows, list) and raw_rows:
        norm_h2h = _normalize_recent_fixture_list(raw_rows, before_ts=kickoff_ts)[:10]
        if norm_h2h:
            hw = dr = aw = h_2p = a_2p = btts = tot_g = 0
            for m in norm_h2h:
                hg, ag = m["home_goals"], m["away_goals"]
                cur_h_g = hg if m["home_id"] == hid else ag
                cur_a_g = ag if m["home_id"] == hid else hg
                tot_g += cur_h_g + cur_a_g
                if cur_h_g > 0 and cur_a_g > 0:
                    btts += 1
                if cur_h_g > cur_a_g:
                    hw += 1
                    if cur_h_g - cur_a_g >= 2:
                        h_2p += 1
                elif cur_a_g > cur_h_g:
                    aw += 1
                    if cur_a_g - cur_h_g >= 2:
                        a_2p += 1
                else:
                    dr += 1
            last_m = norm_h2h[0]
            lh_g = last_m["home_goals"] if last_m["home_id"] == hid else last_m["away_goals"]
            la_g = last_m["away_goals"] if last_m["home_id"] == hid else last_m["home_goals"]
            days_ago = round((kickoff_ts - last_m["timestamp"]) / 86400.0, 1) if (kickoff_ts and last_m["timestamp"]) else None
            n = len(norm_h2h)
            return {
                "available": True,
                "total": n,
                "home_wins": hw,
                "draws": dr,
                "away_wins": aw,
                "home_2plus_wins": h_2p,
                "away_2plus_wins": a_2p,
                "avg_goals": round(tot_g / n, 2),
                "btts_rate": round(btts / n, 2),
                "last_score_for_current_pair": f"{lh_g}:{la_g}",
                "days_since_last_h2h": days_ago,
                "immediate_rematch": bool(days_ago is not None and 0 < days_ago <= 14.0),
            }
    return {"available": False, "total": 0}


def extract_match_dossier(
    match: Dict[str, Any],
    *,
    store: Optional[RuntimeCacheStore] = None,
    client: Optional[ApiSportsClient] = None,
    smart_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Extract the full, clean-slate v22 pre-match evidence dossier for `logic_brain.py`."""
    own_store = store is None
    st = store or RuntimeCacheStore()
    try:
        # Imminent-Match & Toto-14 Quota Priority Guard:
        # When daily remaining quota enters conservation band (`<= 2,700`), defer cold network fetches
        # for distant matches (`> 30h` away) so today's fixtures, Toto 14, and Live Scores NEVER starve!
        eff_client = client
        if client is not None and client.allow_network:
            raw_ko_ts = parse_kst_timestamp(match.get("match_time") or match.get("time"))
            hrs_to_ko = ((raw_ko_ts - time.time()) / 3600.0) if raw_ko_ts is not None else 12.0
            is_toto14_item = str(match.get("id") or "").startswith("G011_") or bool(match.get("toto_match_id"))
            q_rem = client.get_quota_status()["remaining"]
            live_vault = min(max(int(API_LIVE_RESERVE or 1500), 1000), 1800)
            if q_rem <= live_vault or (q_rem <= live_vault + 1200 and hrs_to_ko > 30.0 and not is_toto14_item):
                eff_client = None

        ident = resolve_fixture_identity(match, st, client=eff_client, smart_map=smart_map)
        fid = ident["fixture_id"]
        hid = ident["home_id"]
        aid = ident["away_id"]
        lid = ident["league_id"]
        season = ident["season"]
        kts = ident["kickoff_ts"]
        home_ko = str(match.get("home") or "").strip()
        away_ko = str(match.get("away") or "").strip()
        league_ko = str(match.get("league") or "축구").strip()
        comp_category = classify_competition_type(lid, league_ko)
        is_cup_intl = comp_category != "DOMESTIC_LEAGUE" or is_cup_or_international(lid, league_ko)

        home_st, away_st = _resolve_standings_pair(
            lid, season, hid, aid, is_cup_intl, st, client=eff_client
        )

        home_inj, away_inj, injuries_observed = _resolve_fixture_injuries(
            fid, hid, aid, st, client=eff_client, kickoff_ts=kts
        )

        # Official lineups (uses `client` directly with `purpose="lineup"` so Confirmed XI works even in reserve mode!)
        lu_ev: Dict[str, Any] = {}
        if fid:
            cached_lu = st.get_general(f"lineups_v22_detailed_{fid}", max_age_hours=12.0)
            if isinstance(cached_lu, dict) and (cached_lu.get("confirmed") or cached_lu.get("partial_confirmed")):
                lu_ev = cached_lu
            if (not lu_ev or not lu_ev.get("confirmed")) and client is not None and client.allow_network and kts:
                mins_left = (kts - time.time()) / 60.0
                if -90.0 <= mins_left <= 65.0:
                    lu_rows = client.request("/fixtures/lineups", {"fixture": fid}, purpose="lineup", ttl_override=180)
                    if isinstance(lu_rows, list) and len(lu_rows) >= 1:
                        built_lu: Dict[str, Any] = {"confirmed": False, "partial_confirmed": False, "details": {}}
                        teams_with_11 = 0
                        for lr in lu_rows:
                            t_id = _si((lr.get("team") or {}).get("id"), 0) or 0
                            sxi = [
                                {
                                    "name": str((p.get("player") or {}).get("name") or "").strip(),
                                    "position": str((p.get("player") or {}).get("pos") or "").strip(),
                                }
                                for p in (lr.get("startXI") or [])
                                if (p.get("player") or {}).get("name")
                            ]
                            if len(sxi) >= 11:
                                teams_with_11 += 1
                            built_lu[str(t_id)] = [x["name"] for x in sxi]
                            built_lu["details"][str(t_id)] = {
                                "formation": str(lr.get("formation") or "").strip(),
                                "start_xi": sxi,
                            }
                        built_lu["confirmed"] = teams_with_11 >= 2
                        built_lu["partial_confirmed"] = teams_with_11 >= 1
                        if built_lu["confirmed"] or built_lu["partial_confirmed"]:
                            st.set_general(f"lineups_v22_detailed_{fid}", built_lu)
                            lu_ev = built_lu

        home_prof = build_team_deep_profile(
            side="home",
            team_id=hid,
            local_name=home_ko,
            league_name=league_ko,
            league_id=lid,
            kickoff_ts=kts,
            standings_side=home_st,
            injuries_side=home_inj,
            official_lineups=lu_ev,
            store=st,
            client=eff_client,
            season=season,
        )
        away_prof = build_team_deep_profile(
            side="away",
            team_id=aid,
            local_name=away_ko,
            league_name=league_ko,
            league_id=lid,
            kickoff_ts=kts,
            standings_side=away_st,
            injuries_side=away_inj,
            official_lineups=lu_ev,
            store=st,
            client=eff_client,
            season=season,
        )

        h2h_sum = _extract_h2h_summary(hid, aid, kts, st, client=eff_client)

        # Overseas Odds & Opening -> Latest Movement Tracking (Clean v22 snapshots)
        ov_open: Optional[Dict[str, Any]] = None
        ov_last: Optional[Dict[str, Any]] = None
        if fid:
            wm_open_cached = st.get_general(f"world_market_open_v22_{fid}")
            if isinstance(wm_open_cached, dict):
                ov_open = wm_open_cached

            wm_latest_cached, wm_age_sec = st.get_general_with_age(f"world_market_v22_{fid}")
            if isinstance(wm_latest_cached, dict):
                ov_last = wm_latest_cached
                if ov_open is None:
                    ov_open = wm_latest_cached
                    st.set_general(f"world_market_open_v22_{fid}", wm_latest_cached)

            mins_to_ko = ((kts - time.time()) / 60.0) if kts else 999.0
            if mins_to_ko > 720.0:
                refresh_age_limit = 21600.0  # >12h away: every 6 hours
            elif mins_to_ko > 180.0:
                refresh_age_limit = 10800.0  # 3h~12h away: every 3 hours
            elif mins_to_ko > 60.0:
                refresh_age_limit = 2700.0   # 1h~3h away: every 45 minutes
            else:
                refresh_age_limit = 900.0    # Final 60m before kickoff: every 15 minutes

            _, probe_age_sec = st.get_general_with_age(f"world_market_probe_v22_{fid}")
            empty_probe_cooldown = 3600.0 if mins_to_ko <= 180.0 else 10800.0
            recently_probed_empty = bool(ov_last is None and probe_age_sec is not None and probe_age_sec < empty_probe_cooldown)

            needs_fresh_odds = (
                mins_to_ko > -5.0
                and not recently_probed_empty
                and (
                    ov_last is None
                    or (
                        eff_client is not None
                        and eff_client.allow_network
                        and (wm_age_sec is None or wm_age_sec >= refresh_age_limit)
                    )
                )
            )
            if needs_fresh_odds:
                raw_odds = st.get_request_cached("/odds", {"fixture": fid}, allow_expired=False)
                if raw_odds is None and eff_client is not None and eff_client.allow_network:
                    ttl_o = int(refresh_age_limit)
                    raw_odds = eff_client.request("/odds", {"fixture": fid}, purpose="analysis", ttl_override=ttl_o)
                if isinstance(raw_odds, list):
                    parsed_ov = parse_overseas_odds_response(raw_odds)
                    if (
                        parsed_ov.get("1x2")
                        or parsed_ov.get("totals_by_line")
                        or parsed_ov.get("asian_handicap_by_line")
                        or parsed_ov.get("euro_handicap_by_line")
                    ):
                        if ov_open is None:
                            st.set_general(f"world_market_open_v22_{fid}", parsed_ov)
                            ov_open = parsed_ov
                        st.set_general(f"world_market_v22_{fid}", parsed_ov)
                        ov_last = parsed_ov
                    else:
                        st.set_general(f"world_market_probe_v22_{fid}", {"empty": True})

        ov_summary = summarize_overseas_market(ov_open, ov_last)

        referee = str(ident.get("referee") or "").strip()
        strict_ref = any(sr.lower() in referee.lower() for sr in STRICT_REFEREES) if referee else False
        venue_nm = str(ident.get("venue") or "").strip()
        weather = str(match.get("weather") or "").strip()
        bad_weather = any(w in weather.lower() for w in ("heavy rain", "snow", "storm", "thunder", "폭우", "폭설", "강풍"))

        h_has_form = home_prof["matches_collected"] >= 3 or home_prof["gf5"] is not None
        a_has_form = away_prof["matches_collected"] >= 3 or away_prof["gf5"] is not None
        h_has_shots = home_prof["sot_for_pg"] is not None
        a_has_shots = away_prof["sot_for_pg"] is not None
        both_shots_observed = bool(h_has_shots and a_has_shots)

        domains_applicable = 0
        domains_collected = 0
        domain_checklist: Dict[str, bool] = {}

        def _reg_dom(name: str, applicable: bool, collected: bool) -> None:
            nonlocal domains_applicable, domains_collected
            if applicable:
                domains_applicable += 1
                domain_checklist[name] = bool(collected)
                if collected:
                    domains_collected += 1

        _reg_dom("league_tier", True, bool(hid and aid))
        _reg_dom("home_recent_form", True, h_has_form)
        _reg_dom("away_recent_form", True, a_has_form)
        _reg_dom("home_venue_split", True, home_prof["venue_matches"] >= 2)
        _reg_dom("away_venue_split", True, away_prof["venue_matches"] >= 2)
        _reg_dom("home_shooting_quality", True, h_has_shots)
        _reg_dom("away_shooting_quality", True, a_has_shots)
        _reg_dom("tactical_formations", True, bool(home_prof["recent_formation"] or away_prof["recent_formation"]))
        _reg_dom("h2h_history", h2h_sum["available"], h2h_sum["available"])
        _reg_dom("domestic_standings", not is_cup_intl, bool(home_prof["rank"] and away_prof["rank"]))
        _reg_dom("schedule_rest", True, bool(home_prof["rest_days"] is not None and away_prof["rest_days"] is not None))
        _reg_dom(
            "lineup_or_injuries",
            True,
            bool(
                home_prof["confirmed_xi"]
                or away_prof["confirmed_xi"]
                or injuries_observed
                or home_prof["core_11_ready"]
                or away_prof["core_11_ready"]
            ),
        )
        _reg_dom("overseas_odds", True, ov_summary["available"])

        if not hid or not aid or (not h_has_form and not a_has_form):
            data_state = "DATA_PENDING"
            data_reason = "해외 API 팀 매핑 및 양 팀 최근 전적·실전 스탯 수집 대기 중입니다."
        elif not h_has_form or not a_has_form:
            missing_side_nm = home_ko if not h_has_form else away_ko
            data_state = "DATA_PENDING"
            data_reason = f"{missing_side_nm} 최근 경기 전적 수집 중입니다 (편측 데이터 픽 잠금 차단)."
        elif h_has_shots != a_has_shots:
            sparse_nm = home_ko if not h_has_shots else away_ko
            data_state = "PARTIAL_TEAM_SHOTS"
            data_reason = f"{sparse_nm} 세부 유효슈팅 미수신(전적·득실·전술·배당 기반 5단계 분석 적용)"
        else:
            data_state = "READY"
            data_reason = ""

        lineup_confirmed = bool(home_prof["confirmed_xi"] and away_prof["confirmed_xi"])
        partial_lineup = bool(home_prof["confirmed_xi"] or away_prof["confirmed_xi"])
        if lineup_confirmed or partial_lineup:
            lu_badge = "✅ 확정 선발 반영" if lineup_confirmed else "✅ 선발 명단 반영"
            rot_sides = []
            for tm_nm, prof_s in ((home_ko, home_prof), (away_ko, away_prof)):
                r_tag = f"·{prof_s['rotation_reason_short']}" if prof_s.get("rotation_reason_short") else ""
                if prof_s["heavy_rotation"]:
                    rot_sides.append(f"{tm_nm} 대거로테이션({prof_s['rotation_count']}명{r_tag})")
                elif prof_s["moderate_rotation"]:
                    rot_sides.append(f"{tm_nm} 부분로테이션({prof_s['rotation_count']}명{r_tag})")
            if rot_sides:
                lu_badge = f"⚠️ 확정 선발 · {'/'.join(rot_sides)}"
            elif (
                home_prof.get("rotation_context") == "CONTINENTAL_SQUAD_SPLIT"
                or away_prof.get("rotation_context") == "CONTINENTAL_SQUAD_SPLIT"
            ):
                lu_badge = "✅ 확정 선발 · 대륙컵 이원화 주력 가동"
            elif (
                home_prof.get("rotation_context") == "MAIN_XI_RETURN"
                or away_prof.get("rotation_context") == "MAIN_XI_RETURN"
            ):
                lu_badge = "✅ 확정 선발 · 주전 베스트11 복귀"
        elif data_state == "DATA_PENDING":
            lu_badge = "🔍 분석자료 수집 중"
        else:
            lu_badge = "🔮 예상 선발·전술 분석"

        return {
            "fixture_id": fid,
            "match_id": str(match.get("id") or ""),
            "home_ko": home_ko,
            "away_ko": away_ko,
            "league_ko": league_ko,
            "league_id": lid,
            "comp_category": comp_category,
            "season": season,
            "is_cup_or_intl": is_cup_intl,
            "kickoff_ts": kts,
            "home_logo": ident["home_logo"],
            "away_logo": ident["away_logo"],
            "home": home_prof,
            "away": away_prof,
            "tier_gap_home_minus_away": round(home_prof["tier"] - away_prof["tier"], 3),
            "both_shots_observed": both_shots_observed,
            "h2h": h2h_sum,
            "overseas": ov_summary,
            "environment": {
                "referee": referee,
                "strict_referee": strict_ref,
                "venue": venue_nm,
                "weather": weather,
                "bad_weather": bad_weather,
            },
            "lineup_confirmed": lineup_confirmed,
            "partial_lineup_confirmed": partial_lineup,
            "lineup_badge": lu_badge,
            "data_state": data_state,
            "data_reason": data_reason,
            "domains_applicable": domains_applicable,
            "domains_collected": domains_collected,
            "domain_checklist": domain_checklist,
        }
    finally:
        if own_store:
            st.close()


# ---------------------------------------------------------------------------
# 6. 15-Second Ultra-Fast Live Score & 90m Regulation Settlement Fetcher
# ---------------------------------------------------------------------------
_LIVE_SHORT_STATUSES = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "INT"}
_FINAL_SHORT_STATUSES = {"FT", "AET", "PEN"}


def _parse_score_fixture_row(fx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(fx, dict):
        return None
    fx_i = fx.get("fixture") or {}
    fid = _si(fx_i.get("id"))
    if not fid:
        return None
    st_obj = fx_i.get("status") or {}
    short = str(st_obj.get("short") or "").upper()
    elapsed = _si(st_obj.get("elapsed"))
    gl = fx.get("goals") or {}
    sc = fx.get("score") or {}
    ft = sc.get("fulltime") or {}
    # Betman Proto & Toto14 settle strictly on 90-minute regulation time (`score.fulltime`)!
    reg_h = _si(ft.get("home") if ft.get("home") is not None else (gl.get("home") if short == "FT" else None))
    reg_a = _si(ft.get("away") if ft.get("away") is not None else (gl.get("away") if short == "FT" else None))
    cur_h = _si(gl.get("home"), 0) or 0
    cur_a = _si(gl.get("away"), 0) or 0
    return {
        "fixture_id": fid,
        "status": short,
        "elapsed": elapsed,
        "is_live": short in _LIVE_SHORT_STATUSES,
        "final": short in _FINAL_SHORT_STATUSES,
        "live_score": f"{cur_h}:{cur_a}",
        "regulation_home": reg_h,
        "regulation_away": reg_a,
        "regulation_score": f"{reg_h}:{reg_a}" if (reg_h is not None and reg_a is not None) else None,
    }


def fetch_live_and_finished_scores(
    client: ApiSportsClient,
    fixture_ids: Sequence[int],
    *,
    ttl_override: int = 12,
    use_live_feed_first: bool = True,
) -> Dict[int, Dict[str, Any]]:
    """Fetch 15s real-time live scores + 90m finished regulation scores with minimal API calls."""
    clean_ids = sorted({int(x) for x in fixture_ids if x and int(x) > 0})
    if not clean_ids:
        return {}
    wanted = set(clean_ids)
    out: Dict[int, Dict[str, Any]] = {}

    if use_live_feed_first:
        live_rows = client.request(
            "/fixtures",
            {"live": "all"},
            purpose="live",
            ttl_override=max(8, min(int(ttl_override), 20)),
        )
        for fx in (live_rows or []):
            parsed = _parse_score_fixture_row(fx)
            if parsed and parsed["fixture_id"] in wanted:
                out[parsed["fixture_id"]] = parsed

    missing_ids = [fid for fid in clean_ids if fid not in out]
    batch_ttl = max(20, int(ttl_override)) if not use_live_feed_first else max(75, int(ttl_override))
    for start in range(0, len(missing_ids), 20):
        chunk = missing_ids[start : start + 20]
        rows = client.request(
            "/fixtures",
            {"ids": "-".join(str(i) for i in chunk)},
            purpose="live",
            ttl_override=batch_ttl,
        )
        for fx in (rows or []):
            parsed = _parse_score_fixture_row(fx)
            if parsed:
                out[parsed["fixture_id"]] = parsed
    return out

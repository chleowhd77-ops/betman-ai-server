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
import unicodedata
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
    GLOBAL_LEAGUE_TIERS,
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


_LATIN_CHAR_FOLD = str.maketrans({
    "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "ß": "ss",
    "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "đ": "d", "Đ": "d",
})


def _strip_accents_player(name: Any) -> str:
    raw = str(name or "").translate(_LATIN_CHAR_FOLD)
    decomposed = unicodedata.normalize("NFKD", raw)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _norm_player_name(name: Any) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", _strip_accents_player(name).casefold())


def _player_init_surname_key(name: Any) -> Tuple[str, bool]:
    tokens = re.findall(r"[a-z0-9가-힣]+", _strip_accents_player(name).casefold())
    if len(tokens) >= 2 and tokens[0][0].isalpha():
        rest = "".join(tokens[1:])
        if len(rest) >= 3:
            return f"{tokens[0][0]}_{rest}", (len(tokens[0]) == 1)
    return "", False


def _is_same_player_alias(name_a: Any, name_b: Any) -> bool:
    na = _norm_player_name(name_a)
    nb = _norm_player_name(name_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ika, aba = _player_init_surname_key(name_a)
    ikb, abb = _player_init_surname_key(name_b)
    return bool(ika and ika == ikb and (aba or abb))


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
_DOMESTIC_CUP_LEAGUE_IDS = {
    45, 46, 48, 528,
    143, 556,
    137, 547,
    81, 529,
    66, 526,
    90, 96, 97, 147, 206, 181, 185,
    101, 102, 295, 257,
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

    if lid in _DOMESTIC_CUP_LEAGUE_IDS:
        return "DOMESTIC_CUP"
    if lid > 0 and lid in GLOBAL_LEAGUE_TIERS:
        return "DOMESTIC_LEAGUE"
    if "챔피언십" in compact or "championship" in low or "efl챔" in compact:
        return "DOMESTIC_LEAGUE"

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

    if lid in _DOMESTIC_CUP_LEAGUE_IDS or is_cup_or_international(lid if lid > 0 else None, raw):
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

    if motivation in ("MIDTABLE", "LOW", "DEAD_RUBBER"):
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
def _effective_live_reserve_vault(now_ts: Optional[float] = None) -> int:
    """Compute time-proportional live/lineup/settlement reserve until next 00:00 UTC reset (min 300 floor)."""
    base_vault = min(max(int(API_LIVE_RESERVE or 1500), 1000), 1800)
    dt_utc = datetime.fromtimestamp(now_ts if now_ts is not None else time.time(), tz=timezone.utc)
    secs_elapsed = dt_utc.hour * 3600 + dt_utc.minute * 60 + dt_utc.second
    hrs_left = max(0.0, (86400 - secs_elapsed) / 3600.0)
    scaled = int(round(min(float(base_vault), hrs_left * 55.0)))
    return max(300, min(base_vault, scaled))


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
        is_empty = (isinstance(rows, list) and not rows) or (isinstance(rows, dict) and not rows)
        if path in ("/fixtures/statistics", "/fixtures/events", "/fixtures/players", "/players/squads", "/teams", "/leagues"):
            return 86400
        if path in ("/coachs", "/players/topscorers", "/players/topassists", "/teams/statistics", "/sidelined"):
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
                                clean_resp: Any = resp_rows if isinstance(resp_rows, (list, dict)) else []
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

        # 2) Time-Proportional Hard Quota Reserve (`OR` brake!) so 15s live scores, settlement & Confirmed XI NEVER starve
        q_stat = self.get_quota_status()
        is_live_purpose = purpose in ("live", "score", "lineup")
        live_vault = _effective_live_reserve_vault(now_ts)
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
            rows: Any = payload.get("response")
            if not isinstance(rows, (list, dict)):
                rows = []
            is_empty_rows = (isinstance(rows, list) and not rows) or (isinstance(rows, dict) and not rows)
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


def _parse_handicap_or_total_line(raw_label: Any) -> Optional[float]:
    """Parse single (`-0.5`, `+1.25`, `2.5`) AND split quarter-lines (`0/-0.5`->`-0.25`, `-0.5/1`->`-0.75`, `2.5/3`->`2.75`)."""
    txt = str(raw_label or "").strip()
    m_split = re.search(r"([+-]?\d+(?:\.\d+)?)\s*[/,]\s*([+-]?\d+(?:\.\d+)?)", txt)
    if m_split:
        s1, s2 = m_split.group(1), m_split.group(2)
        v1 = float(s1)
        v2 = float(s2)
        if v1 < 0.0 and not s2.startswith(("+", "-")) and v2 > 0.0:
            v2 = -v2
        elif s1.startswith("-") and v1 == 0.0 and not s2.startswith(("+", "-")) and v2 > 0.0:
            v2 = -v2
        return round(0.5 * (v1 + v2), 2)
    m_single = re.search(r"([+-]?\d+(?:\.\d+)?)", txt)
    return round(float(m_single.group(1)), 2) if m_single else None


def _is_valid_2way_overround(o1: Optional[float], o2: Optional[float]) -> bool:
    if not o1 or not o2 or o1 <= 1.0 or o2 <= 1.0:
        return False
    inv_sum = (1.0 / o1) + (1.0 / o2)
    return 0.96 <= inv_sum <= 1.24


def _is_valid_3way_overround(o1: Optional[float], od: Optional[float], o2: Optional[float]) -> bool:
    if not o1 or not od or not o2 or o1 <= 1.0 or od <= 1.0 or o2 <= 1.0:
        return False
    inv_sum = (1.0 / o1) + (1.0 / od) + (1.0 / o2)
    return 0.96 <= inv_sum <= 1.30


def parse_overseas_odds_response(odds_rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Extract median overseas 1X2, Asian 2-way Handicap, European 3-way Handicap, and U/O lines.

    - Supports split quarter-ball lines (`0/-0.5` -> `-0.25`, `-0.5/-1` -> `-0.75`, `2.5/3` -> `2.75`).
    - Auto-detects per-bookmaker sign convention (Team-Relative `Home -0.5 / Away +0.5` vs
      Home-Reference `Home -0.5 / Away -0.5`) via exact 2-way/3-way overround & monotonicity verification,
      preventing false `+1.5 / +2.5` tail-line collisions (`1.04` vs `1.04`).
    - Strictly skips half-time, corner, card, Odd/Even, and single-team markets.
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
                    if len(found) == 3 and _is_valid_3way_overround(found["home"], found["draw"], found["away"]):
                        for sd, od in found.items():
                            wdl[sd].append(od)

                elif bname.startswith(("goals over/under", "goals over under", "total goals")):
                    by_l: Dict[float, Dict[str, float]] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip().casefold()
                        sd = "under" if "under" in lbl else ("over" if "over" in lbl else "")
                        ln = _parse_handicap_or_total_line(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if sd and ln is not None and ln > 0.0 and od > 1.0:
                            by_l.setdefault(ln, {})[sd] = od
                    for ln, pair in by_l.items():
                        if _is_valid_2way_overround(pair.get("under"), pair.get("over")):
                            slot = tot_by_line.setdefault(ln, {"under": [], "over": []})
                            slot["under"].append(pair["under"])
                            slot["over"].append(pair["over"])

                elif "asian handicap" in bname:
                    raw_h: Dict[float, float] = {}
                    raw_a: Dict[float, float] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip()
                        low = lbl.casefold()
                        ln = _parse_handicap_or_total_line(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if ln is None or od <= 1.0:
                            continue
                        if low.startswith("home") or low.startswith("1 "):
                            raw_h[ln] = od
                        elif low.startswith("away") or low.startswith("2 "):
                            raw_a[ln] = od

                    if not raw_h or not raw_a:
                        continue

                    # Compare Team-Relative (`Home L` <-> `Away -L`) vs Home-Reference (`Home L` <-> `Away L`)
                    opp_sign_pairs: Dict[float, Tuple[float, float]] = {}
                    same_sign_pairs: Dict[float, Tuple[float, float]] = {}
                    opp_err = 0.0
                    same_err = 0.0
                    for h_ln, h_od in raw_h.items():
                        if abs(h_ln) < 1e-9:
                            a0 = raw_a.get(0.0)
                            if _is_valid_2way_overround(h_od, a0):
                                opp_sign_pairs[0.0] = (h_od, float(a0))
                                same_sign_pairs[0.0] = (h_od, float(a0))
                            continue
                        a_opp = raw_a.get(round(-h_ln, 2))
                        if _is_valid_2way_overround(h_od, a_opp):
                            opp_sign_pairs[h_ln] = (h_od, float(a_opp))
                            opp_err += abs(((1.0 / h_od) + (1.0 / float(a_opp))) - 1.06)
                        a_same = raw_a.get(h_ln)
                        if _is_valid_2way_overround(h_od, a_same):
                            same_sign_pairs[h_ln] = (h_od, float(a_same))
                            same_err += abs(((1.0 / h_od) + (1.0 / float(a_same))) - 1.06)

                    def _monotonic_ok(pairs_map: Dict[float, Tuple[float, float]]) -> bool:
                        s_lns = sorted(pairs_map.keys())
                        if len(s_lns) < 2:
                            return True
                        lo_ln, hi_ln = s_lns[0], s_lns[-1]
                        return (
                            pairs_map[lo_ln][0] > pairs_map[hi_ln][0]
                            and pairs_map[lo_ln][1] < pairs_map[hi_ln][1]
                        )

                    opp_mono = _monotonic_ok(opp_sign_pairs)
                    same_mono = _monotonic_ok(same_sign_pairs)
                    opp_n = sum(1 for k in opp_sign_pairs if abs(k) > 1e-9)
                    same_n = sum(1 for k in same_sign_pairs if abs(k) > 1e-9)

                    if opp_mono and not same_mono and opp_sign_pairs:
                        chosen_ah = opp_sign_pairs
                    elif same_mono and not opp_mono and same_sign_pairs:
                        chosen_ah = same_sign_pairs
                    elif opp_n > same_n:
                        chosen_ah = opp_sign_pairs
                    elif same_n > opp_n:
                        chosen_ah = same_sign_pairs
                    elif opp_n > 0 and same_n > 0:
                        chosen_ah = opp_sign_pairs if opp_err <= same_err else same_sign_pairs
                    else:
                        chosen_ah = opp_sign_pairs or same_sign_pairs

                    for ln, (h_od, a_od) in chosen_ah.items():
                        slot = ah_by_line.setdefault(ln, {"home": [], "away": []})
                        slot["home"].append(h_od)
                        slot["away"].append(a_od)

                elif any(bname.startswith(p) for p in ("handicap result", "3 way handicap", "3-way handicap", "european handicap")):
                    raw_eh_h: Dict[float, float] = {}
                    raw_eh_d: Dict[float, float] = {}
                    raw_eh_a: Dict[float, float] = {}
                    for v in values:
                        lbl = str(v.get("value") or "").strip()
                        low = lbl.casefold()
                        ln = _parse_handicap_or_total_line(lbl)
                        od = _sf(v.get("odd"), 0.0) or 0.0
                        if ln is None or od <= 1.0 or abs(ln) < 1e-9:
                            continue
                        if low.startswith("home"):
                            raw_eh_h[ln] = od
                        elif low.startswith("away"):
                            raw_eh_a[ln] = od
                        elif low.startswith(("draw", "tie")):
                            raw_eh_d[ln] = od

                    opp_eh: Dict[float, Tuple[float, float, float]] = {}
                    same_eh: Dict[float, Tuple[float, float, float]] = {}
                    for h_ln, h_od in raw_eh_h.items():
                        d_od = raw_eh_d.get(h_ln) or raw_eh_d.get(round(-h_ln, 2))
                        a_opp = raw_eh_a.get(round(-h_ln, 2))
                        if _is_valid_3way_overround(h_od, d_od, a_opp):
                            opp_eh[h_ln] = (h_od, float(d_od), float(a_opp))
                        a_same = raw_eh_a.get(h_ln)
                        if _is_valid_3way_overround(h_od, d_od, a_same):
                            same_eh[h_ln] = (h_od, float(d_od), float(a_same))

                    chosen_eh = opp_eh if len(opp_eh) >= len(same_eh) else same_eh
                    for ln, (h_od, d_od, a_od) in chosen_eh.items():
                        slot = eh_by_line.setdefault(ln, {"home": [], "draw": [], "away": []})
                        slot["home"].append(h_od)
                        slot["draw"].append(d_od)
                        slot["away"].append(a_od)

    out_1x2 = {sd: _median(wdl[sd]) for sd in ("home", "draw", "away")}
    has_1x2 = all(out_1x2[sd] is not None for sd in ("home", "draw", "away"))
    out_tot = {
        str(ln): {"line": ln, "under": mu, "over": mo}
        for ln, v in sorted(tot_by_line.items())
        if (mu := _median(v["under"])) and (mo := _median(v["over"])) and _is_valid_2way_overround(mu, mo)
    }
    out_ah = {
        str(ln): {"line": ln, "home": mh, "away": ma}
        for ln, v in sorted(ah_by_line.items())
        if (mh := _median(v["home"])) and (ma := _median(v["away"])) and _is_valid_2way_overround(mh, ma)
    }
    out_eh = {
        str(ln): {"line": ln, "home": mh, "draw": md, "away": ma}
        for ln, v in sorted(eh_by_line.items())
        if (mh := _median(v["home"])) and (md := _median(v["draw"])) and (ma := _median(v["away"])) and _is_valid_3way_overround(mh, md, ma)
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
    if len(clean_1x2) == 3 and not _is_valid_3way_overround(clean_1x2["home"], clean_1x2["draw"], clean_1x2["away"]):
        clean_1x2 = {}

    tot_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("totals_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            uu, uo = _sf(v.get("under")), _sf(v.get("over"))
            if ln and _is_valid_2way_overround(uu, uo):
                tot_map[round(ln, 2)] = {"under": round(float(uu), 3), "over": round(float(uo), 3)}

    eh_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("euro_handicap_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            hh, hd, ha = _sf(v.get("home")), _sf(v.get("draw")), _sf(v.get("away"))
            if ln is not None and _is_valid_3way_overround(hh, hd, ha):
                eh_map[round(ln, 2)] = {"home": round(float(hh), 3), "draw": round(float(hd), 3), "away": round(float(ha), 3)}

    ah_map: Dict[float, Dict[str, float]] = {}
    for k, v in (snap.get("asian_handicap_by_line") or {}).items():
        if isinstance(v, dict):
            ln = _sf(v.get("line") if v.get("line") is not None else k)
            hh, ha = _sf(v.get("home")), _sf(v.get("away"))
            if ln is not None and _is_valid_2way_overround(hh, ha):
                ah_map[round(ln, 2)] = {"home": round(float(hh), 3), "away": round(float(ha), 3)}

    return {
        "bookmaker_count": int(snap.get("bookmaker_count") or 0),
        "1x2": clean_1x2,
        "totals_by_line": tot_map,
        "euro_handicap_by_line": eh_map,
        "asian_handicap_by_line": ah_map,
    }


def _select_main_2way_line(
    line_map: Dict[float, Dict[str, float]],
    side_a: str,
    side_b: str,
    *,
    w1_ref: Optional[Dict[str, float]] = None,
) -> Optional[float]:
    """Select the true primary equilibrium line where de-vigged fair probability is closest to 50:50."""
    if not line_map:
        return None
    oh = (w1_ref or {}).get("home", 0.0)
    oa = (w1_ref or {}).get("away", 0.0)
    has_1x2_fav = bool(oh > 1.0 and oa > 1.0 and abs(oh - oa) >= 0.25)
    fav_is_home = bool(has_1x2_fav and oh < oa)
    fav_is_away = bool(has_1x2_fav and oa < oh)

    cands: List[Tuple[int, float, float, float]] = []
    for ln, pair in line_map.items():
        oa_val, ob_val = pair.get(side_a, 0.0), pair.get(side_b, 0.0)
        if not _is_valid_2way_overround(oa_val, ob_val):
            continue
        ps, _ = devig_probabilities([oa_val, ob_val])
        fair_gap = abs(ps[0] - 0.5)
        odd_gap = abs(oa_val - ob_val)
        polarity_penalty = 0
        if side_a == "home" and has_1x2_fav:
            if (fav_is_home and ln >= 0.75) or (fav_is_away and ln <= -0.75):
                polarity_penalty = 1
        cands.append((polarity_penalty, round(fair_gap, 4), round(odd_gap, 4), ln))

    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1], x[2], abs(x[3])))
    return cands[0][3]


def summarize_overseas_market(
    opening_raw: Any,
    latest_raw: Any,
) -> Dict[str, Any]:
    """Compute de-vigged overseas fair market shares, main Asian/Euro handicap lines, and genuine RLM."""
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

    lt_ah_map = lt.get("asian_handicap_by_line") or {}
    op_ah_map = op.get("asian_handicap_by_line") or {}
    fair_asian_hcap: Dict[float, Dict[str, float]] = {}
    for ln, pair in lt_ah_map.items():
        ps, _ = devig_probabilities([pair["home"], pair["away"]])
        fair_asian_hcap[ln] = {"home": ps[0], "away": ps[1]}

    main_ah_line = _select_main_2way_line(lt_ah_map, "home", "away", w1_ref=w1)
    opening_main_ah_line = _select_main_2way_line(op_ah_map, "home", "away", w1_ref=(op1 or w1))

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
        lt_ah = lt_ah_map.get(main_ah_line) or {}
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

    lt_tot_map = lt.get("totals_by_line") or {}
    op_tot_map = op.get("totals_by_line") or {}
    fair_totals: Dict[float, Dict[str, float]] = {}
    totals_drop_by_line: Dict[float, Dict[str, float]] = {}
    for ln, pair in lt_tot_map.items():
        ps, _ = devig_probabilities([pair["under"], pair["over"]])
        fair_totals[ln] = {"under": ps[0], "over": ps[1]}
        op_pair = op_tot_map.get(ln) or {}
        if op_pair:
            ln_dp: Dict[str, float] = {}
            for sd in ("under", "over"):
                if op_pair.get(sd) and pair.get(sd) and op_pair[sd] > 1.0:
                    ln_dp[sd] = round((op_pair[sd] - pair[sd]) / op_pair[sd], 4)
            if ln_dp:
                totals_drop_by_line[ln] = ln_dp

    main_tot_line = _select_main_2way_line(lt_tot_map, "under", "over")
    opening_main_tot_line = _select_main_2way_line(op_tot_map, "under", "over")
    totals_line_shift = (
        round(main_tot_line - opening_main_tot_line, 2)
        if (main_tot_line is not None and opening_main_tot_line is not None)
        else None
    )

    tot_drop_pct: Dict[str, float] = {}
    if main_tot_line is not None:
        tot_drop_pct = dict(totals_drop_by_line.get(main_tot_line) or {})

    # Genuine Reverse Line Movement (`RLM`):
    # 1) Opening 1X2 favorite drifts UPWARD (`open_fav_side in reverse_sides`) while money steams onto Underdog/Draw or AH shifts against favorite!
    # 2) 1X2 steam and Asian Handicap steam diverge in opposite team directions!
    open_oh = _sf(op1.get("home")) or 0.0
    open_oa = _sf(op1.get("away")) or 0.0
    open_fav_side = (
        "home" if (open_oh > 1.0 and open_oa > 1.0 and open_oh < open_oa)
        else ("away" if (open_oh > 1.0 and open_oa > 1.0 and open_oa < open_oh) else "neutral")
    )
    open_dog_side = "away" if open_fav_side == "home" else ("home" if open_fav_side == "away" else "neutral")

    fav_reverse_drift_rlm = bool(
        open_fav_side in ("home", "away")
        and open_fav_side in reverse_sides
        and (
            open_dog_side in steam_sides
            or "draw" in steam_sides
            or open_dog_side in ah_steam_sides
            or (open_fav_side == "home" and (ah_line_shift_home or 0.0) >= 0.25)
            or (open_fav_side == "away" and (ah_line_shift_home or 0.0) <= -0.25)
        )
    )
    market_divergence_rlm = bool(
        ("home" in steam_sides and "away" in ah_steam_sides)
        or ("away" in steam_sides and "home" in ah_steam_sides)
        or any(sd in ah_steam_sides and sd in reverse_sides for sd in ("home", "away"))
    )
    reverse_line_movement = bool(fav_reverse_drift_rlm or market_divergence_rlm)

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
        "asian_handicap_by_line": lt_ah_map,
        "fair_asian_hcap": fair_asian_hcap,
        "euro_handicap_by_line": lt.get("euro_handicap_by_line") or {},
        "fair_euro_hcap": fair_euro_hcap,
        "eh_drop_pct": eh_drop_pct,
        "main_totals_line": main_tot_line,
        "opening_main_totals_line": opening_main_tot_line,
        "totals_line_shift": totals_line_shift,
        "totals_by_line": lt_tot_map,
        "fair_totals": fair_totals,
        "totals_drop_pct": tot_drop_pct,
        "totals_drop_by_line": totals_drop_by_line,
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
        sc_blk = item.get("score") if isinstance(item.get("score"), dict) else {}
        ht_blk = sc_blk.get("halftime") if isinstance(sc_blk.get("halftime"), dict) else {}
        raw_hth = _si(item.get("ht_home_goals") if item.get("ht_home_goals") is not None else ht_blk.get("home"))
        raw_hta = _si(item.get("ht_away_goals") if item.get("ht_away_goals") is not None else ht_blk.get("away"))
        valid_ht = bool(
            raw_hth is not None
            and raw_hta is not None
            and 0 <= raw_hth <= goals[0]
            and 0 <= raw_hta <= goals[1]
        )

        cleaned.append({
            "fixture_id": fid,
            "timestamp": kts or 0.0,
            "home_id": _si(h_tm.get("id"), 0) or 0,
            "home_name": str(h_tm.get("name") or ""),
            "away_id": _si(a_tm.get("id"), 0) or 0,
            "away_name": str(a_tm.get("name") or ""),
            "home_goals": goals[0],
            "away_goals": goals[1],
            "ht_home_goals": raw_hth if valid_ht else None,
            "ht_away_goals": raw_hta if valid_ht else None,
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
        "offsides": "offsides",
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


def _classify_formation_family(fm_str: str) -> str:
    """Classify formation string into structural tactical family (`BACK3_5`, `BACK4_COMPACT`, `BACK4_HIGH_ATTACK`, `UNKNOWN`)."""
    nums = [int(x) for x in re.findall(r"\d+", str(fm_str or "").strip())]
    if len(nums) < 3:
        return "UNKNOWN"
    d_cnt = nums[0]
    a_cnt = nums[-1]
    fm_norm = "-".join(str(x) for x in nums)
    if d_cnt in (3, 5):
        return "BACK3_5"
    if d_cnt == 4:
        if fm_norm in ("4-4-2", "4-5-1", "4-1-4-1", "4-4-1-1", "4-2-2-2") or (len(nums) == 3 and a_cnt <= 2 and nums[1] >= 4):
            return "BACK4_COMPACT"
        return "BACK4_HIGH_ATTACK"
    return "UNKNOWN"


def _extract_past_lineup_bilateral_detail(
    lu_past: Any,
    tid: int,
) -> Tuple[str, List[Dict[str, str]], List[Dict[str, str]], str]:
    """Extract `(own_formation, own_start_xi, own_substitutes, opp_formation)` from cached or raw `/fixtures/lineups` (ZERO extra API calls)."""
    if tid <= 0 or not lu_past:
        return "", [], [], ""
    own_fmt = ""
    opp_fmt = ""
    own_sxi: List[Dict[str, str]] = []
    own_subs: List[Dict[str, str]] = []

    if isinstance(lu_past, dict) and "details" in lu_past:
        det_map = lu_past.get("details") or {}
        for k_tid, det_t in det_map.items():
            if not isinstance(det_t, dict):
                continue
            if str(k_tid) == str(tid):
                own_fmt = str(det_t.get("formation") or "").strip()
                own_sxi = [
                    {
                        "name": str(r.get("name") or "").strip(),
                        "pos": str(r.get("position") or r.get("pos") or "").strip().upper()[:1],
                    }
                    for r in (det_t.get("start_xi") or [])
                    if isinstance(r, dict) and r.get("name")
                ]
                own_subs = [
                    {
                        "name": str(r.get("name") or "").strip(),
                        "pos": str(r.get("position") or r.get("pos") or "").strip().upper()[:1],
                    }
                    for r in (det_t.get("substitutes") or [])
                    if isinstance(r, dict) and r.get("name")
                ]
            elif not opp_fmt:
                opp_fmt = str(det_t.get("formation") or "").strip()
        return own_fmt, own_sxi, own_subs, opp_fmt

    if isinstance(lu_past, list):
        for lt_row in lu_past:
            if not isinstance(lt_row, dict):
                continue
            row_tid = _si((lt_row.get("team") or {}).get("id"), 0) or 0
            if row_tid == tid:
                own_fmt = str(lt_row.get("formation") or "").strip()
                for p in (lt_row.get("startXI") or []):
                    pl = (p.get("player") if isinstance(p, dict) else None) or {}
                    nm = str(pl.get("name") or "").strip()
                    if nm:
                        own_sxi.append({"name": nm, "pos": str(pl.get("pos") or "").strip().upper()[:1]})
                for p in (lt_row.get("substitutes") or []):
                    pl = (p.get("player") if isinstance(p, dict) else None) or {}
                    nm = str(pl.get("name") or "").strip()
                    if nm:
                        own_subs.append({"name": nm, "pos": str(pl.get("pos") or "").strip().upper()[:1]})
            elif row_tid > 0 and not opp_fmt:
                opp_fmt = str(lt_row.get("formation") or "").strip()
        return own_fmt, own_sxi, own_subs, opp_fmt

    return "", [], [], ""


def _extract_past_lineup_team_detail(
    lu_past: Any,
    tid: int,
) -> Tuple[str, List[Dict[str, str]]]:
    """Backward-compatible wrapper returning `(formation, start_xi_list)`."""
    own_fmt, own_sxi, _, _ = _extract_past_lineup_bilateral_detail(lu_past, tid)
    return own_fmt, own_sxi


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


def _fetch_completed_fixture_goal_events(
    fid: int,
    match_ts: float,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
    *,
    allow_fetch: bool,
) -> Optional[List[Any]]:
    """Load completed fixture events for real goalscorer verification (permanent 7d cache; 6h retry if <48h empty)."""
    if fid <= 0:
        return None
    now_ts = time.time()
    is_recent_48h = bool(match_ts > 0.0 and (now_ts - match_ts) <= 48.0 * 3600.0)
    gkey = f"completed_fixture_events_v22_{fid}"

    cached_val, age_sec = store.get_general_with_age(gkey)
    if isinstance(cached_val, list):
        if cached_val:
            return cached_val
        if not is_recent_48h or (age_sec is not None and age_sec < 21600.0) or not allow_fetch:
            return cached_val

    if not is_recent_48h:
        req_cached = store.get_request_cached("/fixtures/events", {"fixture": fid})
        if isinstance(req_cached, list):
            store.set_general(gkey, req_cached)
            return req_cached

    if allow_fetch and client is not None and client.allow_network:
        emp_ttl = 21600 if is_recent_48h else 86400 * 7
        fetched_ev = client.request(
            "/fixtures/events",
            {"fixture": fid},
            purpose="analysis",
            ttl_override=86400 * 7,
            empty_ttl_override=emp_ttl,
        )
        if isinstance(fetched_ev, list):
            store.set_general(gkey, fetched_ev)
            return fetched_ev

    req_fallback = store.get_request_cached("/fixtures/events", {"fixture": fid})
    if isinstance(req_fallback, list):
        store.set_general(gkey, req_fallback)
        return req_fallback
    return cached_val if isinstance(cached_val, list) else None


def _resolve_league_topscorers_map(
    league_id: Optional[int],
    season: Optional[int],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch/cache `/players/topscorers` once per league-season (`{team_id_str: [{"name": ..., "goals": ...}]}`)."""
    lid = _si(league_id, 0) or 0
    yr = _si(season, 0) or 0
    if lid <= 0 or yr < 2020:
        return {}
    ckey = f"topscorers_v22_{lid}_{yr}"
    cached = store.get_general(ckey, max_age_hours=36.0)
    if isinstance(cached, dict):
        return {} if cached.get("_empty") else cached

    raw_ts = store.get_request_cached("/players/topscorers", {"league": lid, "season": yr})
    if raw_ts is None and client is not None and client.allow_network:
        q_rem = client.get_quota_status()["remaining"]
        live_vault = _effective_live_reserve_vault()
        if q_rem > live_vault:
            raw_ts = client.request(
                "/players/topscorers",
                {"league": lid, "season": yr},
                purpose="analysis",
                ttl_override=86400,
                empty_ttl_override=43200,
            )

    if isinstance(raw_ts, list):
        if not raw_ts:
            store.set_general(ckey, {"_empty": True})
            return {}
        by_team: Dict[str, List[Dict[str, Any]]] = {}
        for row in raw_ts:
            if not isinstance(row, dict):
                continue
            pl = row.get("player") if isinstance(row.get("player"), dict) else {}
            nm = str(pl.get("name") or "").strip()
            if not nm:
                continue
            for st_blk in (row.get("statistics") or []):
                if not isinstance(st_blk, dict):
                    continue
                t_id = _si((st_blk.get("team") or {}).get("id"), 0) or 0
                gls = _si((st_blk.get("goals") or {}).get("total"), 0) or 0
                pos_raw = str((st_blk.get("games") or {}).get("position") or "").strip().upper()[:1]
                if t_id > 0 and gls > 0:
                    by_team.setdefault(str(t_id), []).append({
                        "name": nm,
                        "goals": gls,
                        "pos": pos_raw,
                    })
        for tk in by_team:
            by_team[tk].sort(key=lambda x: x["goals"], reverse=True)
        if by_team:
            store.set_general(ckey, by_team)
            return by_team
    return {}


def _resolve_league_topassists_map(
    league_id: Optional[int],
    season: Optional[int],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch/cache `/players/topassists` once per league-season (`{team_id_str: [{"name": ..., "assists": ..., "key_passes": ...}]}`)."""
    lid = _si(league_id, 0) or 0
    yr = _si(season, 0) or 0
    if lid <= 0 or yr < 2020:
        return {}
    ckey = f"topassists_v23_{lid}_{yr}"
    cached = store.get_general(ckey, max_age_hours=36.0)
    if isinstance(cached, dict):
        return {} if cached.get("_empty") else cached

    raw_ta = store.get_request_cached("/players/topassists", {"league": lid, "season": yr})
    if raw_ta is None and client is not None and client.allow_network:
        q_rem = client.get_quota_status()["remaining"]
        live_vault = _effective_live_reserve_vault()
        if q_rem > live_vault:
            raw_ta = client.request(
                "/players/topassists",
                {"league": lid, "season": yr},
                purpose="analysis",
                ttl_override=86400,
                empty_ttl_override=43200,
            )

    if isinstance(raw_ta, list):
        if not raw_ta:
            store.set_general(ckey, {"_empty": True})
            return {}
        by_team: Dict[str, List[Dict[str, Any]]] = {}
        for row in raw_ta:
            if not isinstance(row, dict):
                continue
            pl = row.get("player") if isinstance(row.get("player"), dict) else {}
            nm = str(pl.get("name") or "").strip()
            if not nm:
                continue
            for st_blk in (row.get("statistics") or []):
                if not isinstance(st_blk, dict):
                    continue
                t_id = _si((st_blk.get("team") or {}).get("id"), 0) or 0
                ast_tot = _si((st_blk.get("goals") or {}).get("assists"), 0) or 0
                kp_tot = _si((st_blk.get("passes") or {}).get("key"), 0) or 0
                pos_raw = str((st_blk.get("games") or {}).get("position") or "").strip().upper()[:1]
                if t_id > 0 and (ast_tot > 0 or kp_tot > 0):
                    by_team.setdefault(str(t_id), []).append({
                        "name": nm,
                        "assists": ast_tot,
                        "key_passes": kp_tot,
                        "pos": pos_raw,
                    })
        for tk in by_team:
            by_team[tk].sort(key=lambda x: (x["assists"], x["key_passes"]), reverse=True)
        if by_team:
            store.set_general(ckey, by_team)
            return by_team
    return {}


def _fetch_completed_fixture_half_stats_rows(
    fid: int,
    match_ts: float,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
    *,
    allow_fetch: bool,
) -> Optional[List[Any]]:
    """Load completed 1st/2nd-half split shooting & xG stats (`/fixtures/statistics?half=true`) with permanent 7d cache."""
    if fid <= 0:
        return None
    now_ts = time.time()
    is_recent_48h = bool(match_ts > 0.0 and (now_ts - match_ts) <= 48.0 * 3600.0)
    gkey = f"completed_fixture_half_stats_v23_{fid}"

    cached_val, age_sec = store.get_general_with_age(gkey)
    if isinstance(cached_val, list):
        if cached_val:
            return cached_val
        if not is_recent_48h or (age_sec is not None and age_sec < 21600.0) or not allow_fetch:
            return cached_val

    if not is_recent_48h:
        req_cached = store.get_request_cached("/fixtures/statistics", {"fixture": fid, "half": "true"})
        if isinstance(req_cached, list):
            store.set_general(gkey, req_cached)
            return req_cached

    if allow_fetch and client is not None and client.allow_network:
        emp_ttl = 21600 if is_recent_48h else 86400 * 7
        fetched_hs = client.request(
            "/fixtures/statistics",
            {"fixture": fid, "half": "true"},
            purpose="analysis",
            ttl_override=86400 * 7,
            empty_ttl_override=emp_ttl,
        )
        if isinstance(fetched_hs, list):
            store.set_general(gkey, fetched_hs)
            return fetched_hs

    req_fallback = store.get_request_cached("/fixtures/statistics", {"fixture": fid, "half": "true"})
    if isinstance(req_fallback, list):
        store.set_general(gkey, req_fallback)
        return req_fallback
    return cached_val if isinstance(cached_val, list) else None


def _extract_bilateral_half_stats_for_team(
    raw_rows: Any,
    tid: int,
) -> Optional[Dict[str, Dict[str, float]]]:
    """Extract `{"own_1h", "own_2h", "opp_1h", "opp_2h"}` from `/fixtures/statistics?half=true`."""
    if not isinstance(raw_rows, list) or not raw_rows or tid <= 0:
        return None
    own_1h: Dict[str, float] = {}
    own_2h: Dict[str, float] = {}
    opp_1h: Dict[str, float] = {}
    opp_2h: Dict[str, float] = {}

    for tr in raw_rows:
        if not isinstance(tr, dict):
            continue
        tr_tid = _si((tr.get("team") or {}).get("id"), 0) or 0
        if tr_tid <= 0:
            continue
        s1_raw = tr.get("statistics_1h")
        s2_raw = tr.get("statistics_2h")
        if not isinstance(s1_raw, list) and not isinstance(s2_raw, list):
            # Some API responses nest half blocks inside `periods` or `halves`
            per_blk = tr.get("periods") or tr.get("halves") or {}
            if isinstance(per_blk, dict):
                s1_raw = per_blk.get("first") or per_blk.get("1h")
                s2_raw = per_blk.get("second") or per_blk.get("2h")
        if not isinstance(s1_raw, list) and not isinstance(s2_raw, list):
            continue
        p1 = _parse_stat_array(s1_raw or [])
        p2 = _parse_stat_array(s2_raw or [])
        if tr_tid == tid:
            own_1h, own_2h = p1, p2
        else:
            opp_1h, opp_2h = p1, p2

    has_half_shots = bool(
        (own_1h.get("total_shots", 0.0) + own_2h.get("total_shots", 0.0) + opp_1h.get("total_shots", 0.0) + opp_2h.get("total_shots", 0.0)) > 0.0
        or (own_1h.get("sot", 0.0) + own_2h.get("sot", 0.0) + opp_1h.get("sot", 0.0) + opp_2h.get("sot", 0.0)) > 0.0
    )
    if not has_half_shots:
        return None
    return {"own_1h": own_1h, "own_2h": own_2h, "opp_1h": opp_1h, "opp_2h": opp_2h}


def _fetch_completed_fixture_players_rows(
    fid: int,
    match_ts: float,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
    *,
    allow_fetch: bool,
) -> Optional[List[Any]]:
    """Load completed per-player match performance (`/fixtures/players`: rating, key passes, tackles, interceptions, duels, dribbles, saves)."""
    if fid <= 0:
        return None
    now_ts = time.time()
    is_recent_48h = bool(match_ts > 0.0 and (now_ts - match_ts) <= 48.0 * 3600.0)
    gkey = f"completed_fixture_players_v23_{fid}"

    cached_val, age_sec = store.get_general_with_age(gkey)
    if isinstance(cached_val, list):
        if cached_val:
            return cached_val
        if not is_recent_48h or (age_sec is not None and age_sec < 21600.0) or not allow_fetch:
            return cached_val

    if not is_recent_48h:
        req_cached = store.get_request_cached("/fixtures/players", {"fixture": fid})
        if isinstance(req_cached, list):
            store.set_general(gkey, req_cached)
            return req_cached

    if allow_fetch and client is not None and client.allow_network:
        emp_ttl = 21600 if is_recent_48h else 86400 * 7
        fetched_pl = client.request(
            "/fixtures/players",
            {"fixture": fid},
            purpose="analysis",
            ttl_override=86400 * 7,
            empty_ttl_override=emp_ttl,
        )
        if isinstance(fetched_pl, list):
            store.set_general(gkey, fetched_pl)
            return fetched_pl

    req_fallback = store.get_request_cached("/fixtures/players", {"fixture": fid})
    if isinstance(req_fallback, list):
        store.set_general(gkey, req_fallback)
        return req_fallback
    return cached_val if isinstance(cached_val, list) else None


def _resolve_team_season_statistics(
    team_id: Optional[int],
    league_id: Optional[int],
    season: Optional[int],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
) -> Dict[str, Any]:
    """Fetch/cache `/teams/statistics` (15-min goal/card timing distributions, full-season formation usage, penalty efficiency, streaks)."""
    tid = _si(team_id, 0) or 0
    lid = _si(league_id, 0) or 0
    yr = _si(season, 0) or 0
    if tid <= 0 or lid <= 0 or yr < 2020:
        return {}
    ckey = f"team_season_stats_v23_{tid}_{lid}_{yr}"
    cached = store.get_general(ckey, max_age_hours=24.0)
    if isinstance(cached, dict):
        return {} if cached.get("_empty") else cached

    raw_ts = store.get_request_cached("/teams/statistics", {"league": lid, "season": yr, "team": tid})
    if raw_ts is None and client is not None and client.allow_network:
        raw_ts = client.request(
            "/teams/statistics",
            {"league": lid, "season": yr, "team": tid},
            purpose="analysis",
            ttl_override=86400,
            empty_ttl_override=43200,
        )

    obj: Dict[str, Any] = {}
    if isinstance(raw_ts, dict):
        obj = raw_ts
    elif isinstance(raw_ts, list) and raw_ts and isinstance(raw_ts[0], dict):
        obj = raw_ts[0]

    if not obj or not isinstance(obj.get("fixtures"), dict):
        if raw_ts is not None:
            store.set_general(ckey, {"_empty": True})
        return {}

    gls_blk = obj.get("goals") if isinstance(obj.get("goals"), dict) else {}
    for_minute = ((gls_blk.get("for") or {}).get("minute") or {}) if isinstance(gls_blk.get("for"), dict) else {}
    agn_minute = ((gls_blk.get("against") or {}).get("minute") or {}) if isinstance(gls_blk.get("against"), dict) else {}

    def _sum_min_buckets(m_dict: Dict[str, Any], keys: Sequence[str]) -> int:
        tot = 0
        for bk in keys:
            cell = m_dict.get(bk)
            if isinstance(cell, dict):
                tot += _si(cell.get("total"), 0) or 0
        return tot

    all_bk_keys = ("0-15", "16-30", "31-45", "46-60", "61-75", "76-90", "91-105", "106-120")
    tot_gf_min = _sum_min_buckets(for_minute, all_bk_keys)
    tot_ga_min = _sum_min_buckets(agn_minute, all_bk_keys)
    early_15_gf = _sum_min_buckets(for_minute, ("0-15",))
    early_15_ga = _sum_min_buckets(agn_minute, ("0-15",))
    fh_min_gf = _sum_min_buckets(for_minute, ("0-15", "16-30", "31-45"))
    fh_min_ga = _sum_min_buckets(agn_minute, ("0-15", "16-30", "31-45"))
    sh_min_gf = _sum_min_buckets(for_minute, ("46-60", "61-75", "76-90", "91-105"))
    sh_min_ga = _sum_min_buckets(agn_minute, ("46-60", "61-75", "76-90", "91-105"))
    late_76_gf = _sum_min_buckets(for_minute, ("76-90", "91-105"))
    late_76_ga = _sum_min_buckets(agn_minute, ("76-90", "91-105"))

    lu_list = obj.get("lineups") if isinstance(obj.get("lineups"), list) else []
    fm_usage: List[Tuple[int, str]] = []
    for lr in lu_list:
        if isinstance(lr, dict):
            fm_s = str(lr.get("formation") or "").strip()
            pl_n = _si(lr.get("played"), 0) or 0
            if fm_s and pl_n > 0:
                fm_usage.append((pl_n, fm_s))
    fm_usage.sort(key=lambda x: x[0], reverse=True)
    season_main_fm = fm_usage[0][1] if fm_usage else ""
    season_main_fm_played = fm_usage[0][0] if fm_usage else 0

    pen_blk = obj.get("penalty") if isinstance(obj.get("penalty"), dict) else {}
    pen_scored = _si((pen_blk.get("scored") or {}).get("total"), 0) or 0
    pen_missed = _si((pen_blk.get("missed") or {}).get("total"), 0) or 0

    cards_blk = obj.get("cards") if isinstance(obj.get("cards"), dict) else {}
    yel_min = cards_blk.get("yellow") if isinstance(cards_blk.get("yellow"), dict) else {}
    red_min = cards_blk.get("red") if isinstance(cards_blk.get("red"), dict) else {}
    late_cards = _sum_min_buckets(yel_min, ("76-90", "91-105")) + 2 * _sum_min_buckets(red_min, ("61-75", "76-90", "91-105"))

    big_blk = obj.get("biggest") if isinstance(obj.get("biggest"), dict) else {}
    strk_blk = big_blk.get("streak") if isinstance(big_blk.get("streak"), dict) else {}

    parsed_ts = {
        "available": True,
        "tot_gf_min": tot_gf_min,
        "tot_ga_min": tot_ga_min,
        "early_15_gf": early_15_gf,
        "early_15_ga": early_15_ga,
        "fh_min_gf": fh_min_gf,
        "fh_min_ga": fh_min_ga,
        "sh_min_gf": sh_min_gf,
        "sh_min_ga": sh_min_ga,
        "late_76_gf": late_76_gf,
        "late_76_ga": late_76_ga,
        "season_main_fm": season_main_fm,
        "season_main_fm_played": season_main_fm_played,
        "pen_scored": pen_scored,
        "pen_missed": pen_missed,
        "late_cards_count": late_cards,
        "season_max_win_streak": _si(strk_blk.get("wins"), 0) or 0,
        "season_max_lose_streak": _si(strk_blk.get("loses"), 0) or 0,
    }
    store.set_general(ckey, parsed_ts)
    return parsed_ts


def _resolve_player_sidelined_days(
    player_id: Optional[int],
    ref_ts: Optional[float],
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient],
) -> Optional[int]:
    """Query `/sidelined?player=<id>` to determine how many days ago the current absence started (`None` if unknown)."""
    pid = _si(player_id, 0) or 0
    if pid <= 0:
        return None
    ckey = f"sidelined_v23_{pid}"
    cached = store.get_general(ckey, max_age_hours=72.0)
    rows: Optional[List[Any]] = None
    if isinstance(cached, list):
        rows = cached
    else:
        rows = store.get_request_cached("/sidelined", {"player": pid})
        if rows is None and client is not None and client.allow_network:
            rows = client.request(
                "/sidelined",
                {"player": pid},
                purpose="analysis",
                ttl_override=86400 * 3,
                empty_ttl_override=86400,
            )
        if isinstance(rows, list):
            store.set_general(ckey, rows[:10])

    if not isinstance(rows, list) or not rows:
        return None

    ref_dt = datetime.fromtimestamp(ref_ts or time.time(), tz=timezone.utc).date()
    best_days: Optional[int] = None
    for r in rows[:8]:
        if not isinstance(r, dict):
            continue
        st_s = str(r.get("start") or "")[:10]
        en_s = str(r.get("end") or "")[:10]
        if len(st_s) != 10:
            continue
        try:
            st_dt = datetime.strptime(st_s, "%Y-%m-%d").date()
        except ValueError:
            continue
        if st_dt > ref_dt + timedelta(days=2):
            continue
        if len(en_s) == 10:
            try:
                en_dt = datetime.strptime(en_s, "%Y-%m-%d").date()
                if en_dt < ref_dt - timedelta(days=5):
                    continue
            except ValueError:
                pass
        diff_d = max(0, (ref_dt - st_dt).days)
        if best_days is None or diff_d < best_days:
            best_days = diff_d
    return best_days


def _evaluate_table_motivation(
    st_entry: Dict[str, Any],
    *,
    table_comp_cat: str,
    is_prom_rel_po: bool,
) -> str:
    """Derive pure football table motivation from real zone descriptions & point gaps (ZERO `12-team` or `8th-place` walls)."""
    st_rank = _si(st_entry.get("rank"))
    if not st_rank:
        if is_prom_rel_po:
            return "TITLE_PROMOTION"
        if table_comp_cat == "CONTINENTAL":
            # Knockout stage Continental tie (when no group/league table entry applies)
            return "TITLE_PROMOTION"
        return "NORMAL"

    st_total = _si(st_entry.get("total_teams")) or 20
    st_pts = _si(st_entry.get("points"))
    played = _si(st_entry.get("played")) or 0
    st_desc = str(st_entry.get("description") or "").casefold()
    top_zone_min_pts = _si(st_entry.get("top_zone_min_pts"))
    danger_zone_max_pts = _si(st_entry.get("danger_zone_max_pts"))
    top_cutoff_rank = _si(st_entry.get("top_cutoff_rank")) or max(1, min(3, st_total // 4))
    releg_start_rank = _si(st_entry.get("releg_start_rank")) or (st_total - max(1, st_total // 6) + 1)

    is_pos_desc = bool(
        any(
            k in st_desc
            for k in (
                "champion", "promot", "play-off", "playoff", "play offs",
                "1/8", "1/16", "quarter", "semi", "next round", "knockout",
                "europa", "conference", "libertadores", "sudamericana", "afc", "final",
            )
        )
        and "relegat" not in st_desc
        and "eliminat" not in st_desc
    )
    is_rel_desc = "relegat" in st_desc
    is_elim_desc = "eliminat" in st_desc

    # A) Continental / National Team Group or League-Phase Table (NO relegation to lower division; top cutoff vs elimination!)
    if table_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM"):
        if is_elim_desc:
            return "DEAD_RUBBER"
        if is_pos_desc or st_rank <= top_cutoff_rank:
            return "TITLE_PROMOTION"
        if st_pts is not None and top_zone_min_pts is not None:
            gap_to_qual = top_zone_min_pts - st_pts
            if gap_to_qual <= 3:
                return "TITLE_PROMOTION"
            if (played >= 4 and gap_to_qual >= 5) or (played >= 5 and gap_to_qual >= 4):
                return "DEAD_RUBBER"
        return "NORMAL"

    # B) Domestic League Table (any league size: 6, 8, 10, 12, 14, 16, 18, 20, 24+ teams!)
    if is_prom_rel_po:
        return "TITLE_PROMOTION"
    if is_rel_desc or (st_total >= 6 and st_rank >= releg_start_rank):
        return "SURVIVAL"
    if (
        played >= 4
        and st_pts is not None
        and danger_zone_max_pts is not None
        and (st_pts - danger_zone_max_pts) <= 3
        and st_rank > max(3, st_total // 2)
    ):
        return "SURVIVAL"

    if is_pos_desc or st_rank <= top_cutoff_rank:
        return "TITLE_PROMOTION"
    if (
        played >= 3
        and st_pts is not None
        and top_zone_min_pts is not None
        and (top_zone_min_pts - st_pts) <= 3
    ):
        return "TITLE_PROMOTION"

    # True low-stakes complacent midtable ONLY when enough rounds have been played AND far from BOTH top & danger zones!
    if (
        played >= 8
        and not st_desc
        and st_pts is not None
        and top_zone_min_pts is not None
        and danger_zone_max_pts is not None
        and (top_zone_min_pts - st_pts) >= 6
        and (st_pts - danger_zone_max_pts) >= 6
    ):
        return "LOW"

    return "NORMAL"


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
        fx_raw = store.get_general(f"recent_fixtures_v23_{tid}", max_age_hours=24.0)
        if fx_raw is None:
            fx_raw = store.get_request_cached("/fixtures", {"team": tid, "last": 18})
            if isinstance(fx_raw, list):
                store.set_general(f"recent_fixtures_v23_{tid}", fx_raw)
        if fx_raw is None and client is not None and client.allow_network:
            fetched_fx = client.request("/fixtures", {"team": tid, "last": 18}, purpose="analysis", ttl_override=43200)
            if isinstance(fetched_fx, list):
                store.set_general(f"recent_fixtures_v23_{tid}", fetched_fx)
                fx_raw = fetched_fx
        if fx_raw is None:
            fx_raw = store.get_general(f"recent_fixtures_v22_{tid}", max_age_hours=24.0) or store.get_request_cached("/fixtures", {"team": tid, "last": 10})

    matches = _normalize_recent_fixture_list(fx_raw, before_ts=kickoff_ts)
    deep_pool = matches[:16]
    last10 = matches[:10]
    last5 = matches[:5]
    last3 = matches[:3]

    eff_season = _si(season) or (
        next((m.get("season") for m in last10 if m.get("season")), None)
        or (datetime.fromtimestamp(kickoff_ts, tz=KST).year if kickoff_ts else datetime.now(KST).year)
    )
    dom_m = next(
        (m for m in last10 if m.get("comp_category") == "DOMESTIC_LEAGUE" and m.get("league_id")),
        None,
    )
    dom_standings: Dict[str, Any] = {}
    if (
        tid > 0
        and dom_m is not None
        and today_comp_cat in ("DOMESTIC_LEAGUE", "DOMESTIC_CUP", "CONTINENTAL")
        and not (today_comp_cat == "DOMESTIC_LEAGUE" and (standings_side or {}).get("rank"))
    ):
        dom_lid_pre = int(dom_m["league_id"])
        dom_season_pre = _si(dom_m.get("season")) or eff_season
        st_pair_dom, _ = _resolve_standings_pair(
            dom_lid_pre, int(dom_season_pre), tid, None, False, store, client=client
        )
        if st_pair_dom.get("rank"):
            dom_standings = st_pair_dom

    primary_dom_lid_early = (
        int(dom_m["league_id"])
        if dom_m is not None
        else (int(league_id) if (league_id and today_comp_cat == "DOMESTIC_LEAGUE") else 0)
    )
    primary_dom_yr_early = (
        (_si(dom_m.get("season")) if dom_m is not None else None)
        or _si((standings_side or {}).get("season"))
        or int(eff_season)
    )
    prev_dom_standings: Dict[str, Any] = {}
    if tid > 0 and primary_dom_lid_early > 0 and primary_dom_yr_early >= 2020:
        prev_st_row, _ = _resolve_standings_pair(
            primary_dom_lid_early,
            int(primary_dom_yr_early) - 1,
            tid,
            None,
            False,
            store,
            client=client,
            exact_season_only=True,
        )
        if prev_st_row.get("rank"):
            prev_dom_standings = prev_st_row

    team_season_st: Dict[str, Any] = {}
    if tid > 0 and primary_dom_lid_early > 0:
        team_season_st = _resolve_team_season_statistics(
            tid, primary_dom_lid_early, int(primary_dom_yr_early), store, client
        )

    recent_lids = [m["league_id"] for m in matches if m.get("league_id")]
    st_lid = _si((standings_side or {}).get("league_id")) or _si(dom_standings.get("league_id"))
    if st_lid:
        recent_lids.insert(0, st_lid)
    own_tier = infer_team_tier(local_name, league_id=league_id, league_name=league_name, recent_league_ids=recent_lids)

    cached_tables_by_lid_yr: Dict[Tuple[int, int], Dict[str, Dict[str, Any]]] = {}

    def _lookup_opp_standing_for_year(opp_lid: Optional[int], opp_tid: int, yr_q: int) -> Dict[str, Any]:
        if not opp_lid or opp_tid <= 0 or yr_q < 2019:
            return {}
        lid_i = int(opp_lid)
        key_ly = (lid_i, yr_q)
        if key_ly not in cached_tables_by_lid_yr:
            c_tbl = store.get_general(f"standings_v22_{lid_i}_{yr_q}", max_age_hours=24.0 * 30.0)
            if not (isinstance(c_tbl, dict) and not c_tbl.get("_empty")) and lid_i == primary_dom_lid_early:
                _resolve_standings_pair(lid_i, yr_q, opp_tid, None, False, store, client=client, exact_season_only=True)
                c_tbl = store.get_general(f"standings_v22_{lid_i}_{yr_q}", max_age_hours=24.0 * 30.0)
            cached_tables_by_lid_yr[key_ly] = c_tbl if (isinstance(c_tbl, dict) and not c_tbl.get("_empty")) else {}
        row_opp = cached_tables_by_lid_yr[key_ly].get(str(opp_tid))
        return row_opp if isinstance(row_opp, dict) else {}

    own_cur_rk = _si((standings_side or dom_standings).get("rank"))
    own_cur_tot = _si((standings_side or dom_standings).get("total_teams")) or 20
    own_cur_pl = _si((standings_side or dom_standings).get("played")) or 0
    own_prev_rk = _si(prev_dom_standings.get("rank"))
    own_prev_tot = _si(prev_dom_standings.get("total_teams")) or 20
    own_emp_tier = own_tier
    if own_tier >= 0.91 and own_cur_rk and own_cur_pl >= 6 and own_cur_rk >= (own_cur_tot // 2):
        if not own_prev_rk or own_prev_rk > (own_prev_tot // 2):
            own_emp_tier = round(max(0.75, own_tier - 0.055), 3)

    def _evaluate_match_opponent_context(m_row: Dict[str, Any]) -> Tuple[bool, bool, float, bool, bool]:
        is_h_m = (tid > 0 and m_row["home_id"] == tid) or (
            tid <= 0 and normalize_alias_key(local_name) in normalize_alias_key(m_row["home_name"])
        )
        is_same_v = bool((side == "home" and is_h_m) or (side == "away" and not is_h_m))
        opp_tid_m = int(m_row["away_id"] if is_h_m else m_row["home_id"])
        opp_nm_m = str(m_row["away_name"] if is_h_m else m_row["home_name"])
        m_lid_i = _si(m_row.get("league_id"))
        m_ln_s = str(m_row.get("league_name") or "")
        m_cat_s = str(m_row.get("comp_category") or "DOMESTIC_LEAGUE")
        m_yr_i = _si(m_row.get("season")) or int(eff_season)

        raw_o_tier = infer_team_tier(
            opp_nm_m,
            league_id=m_lid_i,
            league_name=m_ln_s,
            recent_league_ids=([int(m_lid_i)] if m_lid_i else ()),
        )
        o_tier = raw_o_tier
        if m_cat_s == "CONTINENTAL":
            cont_floor = 0.85 if m_lid_i == 2 else (0.82 if m_lid_i == 3 else 0.79)
            o_tier = max(o_tier, cont_floor)

        o_st = _lookup_opp_standing_for_year(m_lid_i, opp_tid_m, m_yr_i) if m_cat_s == "DOMESTIC_LEAGUE" else {}
        o_prev_st = _lookup_opp_standing_for_year(m_lid_i, opp_tid_m, m_yr_i - 1) if m_cat_s == "DOMESTIC_LEAGUE" else {}
        if not o_st and o_prev_st:
            o_st = o_prev_st

        o_rk = _si(o_st.get("rank"))
        o_tot = _si(o_st.get("total_teams")) or 20
        o_pl = _si(o_st.get("played")) or 0
        o_pts = _si(o_st.get("points"))
        o_ppg = (o_pts / o_pl) if (o_pts is not None and o_pl >= 4) else None
        o_prev_rk = _si(o_prev_st.get("rank"))
        o_prev_tot = _si(o_prev_st.get("total_teams")) or o_tot
        o_top_cut = _si(o_st.get("top_cutoff_rank")) or max(3, o_tot // 4)
        o_rel_cut = _si(o_st.get("releg_start_rank")) or (o_tot - max(3, o_tot // 5) + 1)

        lg_base_tier = float(GLOBAL_LEAGUE_TIERS.get(int(m_lid_i), min(raw_o_tier, 0.88))) if m_lid_i else min(raw_o_tier, 0.88)

        if o_rk is not None and o_tot >= 8 and o_pl >= 5:
            is_table_top_elite = bool(o_rk <= max(4, o_tot // 5) or (o_ppg is not None and o_ppg >= 1.90))
            is_table_bottom_weak = bool(
                o_rk >= min(o_rel_cut, o_tot - max(3, o_tot // 4) + 1)
                or (o_ppg is not None and o_ppg <= 1.05)
            )
            is_fallen_big_name = bool(
                raw_o_tier >= 0.91
                and o_rk >= (o_tot // 2)
                and (o_ppg is None or o_ppg <= 1.50)
                and (not o_prev_rk or o_prev_rk >= (o_prev_tot // 2))
            )
            if is_table_top_elite:
                o_tier = max(o_tier, round(lg_base_tier + 0.04, 3))
            elif is_table_bottom_weak:
                o_tier = min(o_tier, round(max(0.68, lg_base_tier - 0.04), 3))
            elif is_fallen_big_name:
                o_tier = round(max(0.74, min(raw_o_tier - 0.055, lg_base_tier)), 3)

            tough_opp = bool(
                is_table_top_elite
                or o_rk <= max(5, o_top_cut)
                or (o_tier >= own_emp_tier + 0.08)
            )
            weak_opp = bool(
                not tough_opp
                and (
                    is_table_bottom_weak
                    or (o_tier <= own_emp_tier - 0.08)
                )
            )
        else:
            tough_opp = bool(
                m_cat_s == "CONTINENTAL"
                or o_tier >= own_emp_tier + 0.04
                or (own_emp_tier >= 0.90 and o_tier >= 0.94)
            )
            weak_opp = bool(
                not tough_opp
                and (o_tier <= own_emp_tier - 0.05)
            )
        return is_h_m, is_same_v, round(o_tier, 3), tough_opp, weak_opp

    # 1) Recent Results, Opponent Schedule Difficulty, Venue Split, Scoring Resistance & Streaks
    last_match_comp_cat = str(last10[0].get("comp_category") or "") if last10 else ""
    form_chars: List[str] = []
    gf_list: List[int] = []
    ga_list: List[int] = []
    pts_list: List[int] = []
    venue_gf: List[int] = []
    venue_ga: List[int] = []
    venue_pts: List[int] = []
    opp_adj_diffs: List[float] = []
    opp_tiers_list: List[float] = []
    tough_flags: List[bool] = []
    weak_flags: List[bool] = []
    non_elite_gf: List[int] = []
    non_elite_ga: List[int] = []
    non_elite_pts: List[int] = []
    vs_tough_gf: List[int] = []
    vs_tough_ga: List[int] = []
    vs_tough_pts: List[int] = []
    vs_peer_gf: List[int] = []
    vs_peer_ga: List[int] = []
    vs_peer_pts: List[int] = []
    vs_weak_gf: List[int] = []
    vs_weak_ga: List[int] = []
    vs_weak_pts: List[int] = []
    match_ctx_by_fid: Dict[int, Dict[str, Any]] = {}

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
    ht_gf_list: List[int] = []
    ht_ga_list: List[int] = []
    sh_gf_list: List[int] = []
    sh_ga_list: List[int] = []
    ht_clean_sheets = 0
    second_half_surge_cnt = 0
    second_half_collapse_cnt = 0

    for m in last10:
        is_h, is_same_v, opp_tier, is_tough_opp, is_weak_opp = _evaluate_match_opponent_context(m)
        gf = m["home_goals"] if is_h else m["away_goals"]
        ga = m["away_goals"] if is_h else m["home_goals"]
        ht_gf_m = m.get("ht_home_goals") if is_h else m.get("ht_away_goals")
        ht_ga_m = m.get("ht_away_goals") if is_h else m.get("ht_home_goals")
        if ht_gf_m is not None and ht_ga_m is not None:
            sh_gf_m = max(0, gf - int(ht_gf_m))
            sh_ga_m = max(0, ga - int(ht_ga_m))
            ht_gf_list.append(int(ht_gf_m))
            ht_ga_list.append(int(ht_ga_m))
            sh_gf_list.append(sh_gf_m)
            sh_ga_list.append(sh_ga_m)
            if int(ht_ga_m) == 0:
                ht_clean_sheets += 1
            if sh_gf_m > sh_ga_m:
                second_half_surge_cnt += 1
            if int(ht_gf_m) >= int(ht_ga_m) and sh_ga_m > sh_gf_m and gf <= ga:
                second_half_collapse_cnt += 1

        pts = 3 if gf > ga else (1 if gf == ga else 0)
        ch = "W" if gf > ga else ("D" if gf == ga else "L")
        form_chars.append(ch)
        gf_list.append(gf)
        ga_list.append(ga)
        pts_list.append(pts)
        opp_tiers_list.append(opp_tier)
        tough_flags.append(is_tough_opp)
        weak_flags.append(is_weak_opp)

        if m["fixture_id"] > 0:
            match_ctx_by_fid[m["fixture_id"]] = {
                "is_venue": is_same_v,
                "is_tough": is_tough_opp,
                "is_weak": is_weak_opp,
                "opp_tier": opp_tier,
            }

        if str(m.get("comp_category") or "") != "FRIENDLY" or today_comp_cat == "FRIENDLY":
            if is_tough_opp:
                vs_tough_gf.append(gf)
                vs_tough_ga.append(ga)
                vs_tough_pts.append(pts)
            else:
                non_elite_gf.append(gf)
                non_elite_ga.append(ga)
                non_elite_pts.append(pts)
                if is_weak_opp:
                    vs_weak_gf.append(gf)
                    vs_weak_ga.append(ga)
                    vs_weak_pts.append(pts)
                else:
                    vs_peer_gf.append(gf)
                    vs_peer_ga.append(ga)
                    vs_peer_pts.append(pts)

        tier_shift = opp_tier - own_tier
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

        if is_same_v:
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

    opp_tier_avg5 = round(sum(opp_tiers_list[:5]) / n5, 3) if n5 > 0 else None
    opp_tier_avg10 = round(sum(opp_tiers_list) / n10, 3) if n10 > 0 else opp_tier_avg5
    tough_opp_count5 = sum(1 for x in tough_flags[:5] if x)
    tough_opp_count10 = sum(1 for x in tough_flags if x)
    weak_opp_count5 = sum(1 for x in weak_flags[:5] if x)
    weak_opp_count10 = sum(1 for x in weak_flags if x)

    n_ne = len(non_elite_gf)
    non_elite_gf_pg = round(sum(non_elite_gf) / n_ne, 2) if n_ne > 0 else None
    non_elite_ga_pg = round(sum(non_elite_ga) / n_ne, 2) if n_ne > 0 else None
    non_elite_ppg = round(sum(non_elite_pts) / n_ne, 2) if n_ne > 0 else None

    n_vt = len(vs_tough_gf)
    vs_tough_gf_pg = round(sum(vs_tough_gf) / n_vt, 2) if n_vt > 0 else None
    vs_tough_ga_pg = round(sum(vs_tough_ga) / n_vt, 2) if n_vt > 0 else None
    vs_tough_ppg = round(sum(vs_tough_pts) / n_vt, 2) if n_vt > 0 else None

    n_vp = len(vs_peer_gf)
    vs_peer_wins = sum(1 for pt in vs_peer_pts if pt == 3)
    vs_peer_draws = sum(1 for pt in vs_peer_pts if pt == 1)
    vs_peer_losses = sum(1 for pt in vs_peer_pts if pt == 0)
    vs_peer_gf_pg = round(sum(vs_peer_gf) / n_vp, 2) if n_vp > 0 else None
    vs_peer_ga_pg = round(sum(vs_peer_ga) / n_vp, 2) if n_vp > 0 else None
    vs_peer_ppg = round(sum(vs_peer_pts) / n_vp, 2) if n_vp > 0 else None

    n_vw = len(vs_weak_gf)
    vs_weak_wins = sum(1 for pt in vs_weak_pts if pt == 3)
    vs_weak_gf_pg = round(sum(vs_weak_gf) / n_vw, 2) if n_vw > 0 else None
    vs_weak_ga_pg = round(sum(vs_weak_ga) / n_vw, 2) if n_vw > 0 else None
    vs_weak_ppg = round(sum(vs_weak_pts) / n_vw, 2) if n_vw > 0 else None

    n_ht = len(ht_gf_list)
    first_half_gf_pg = round(sum(ht_gf_list) / n_ht, 2) if n_ht > 0 else None
    first_half_ga_pg = round(sum(ht_ga_list) / n_ht, 2) if n_ht > 0 else None
    second_half_gf_pg = round(sum(sh_gf_list) / n_ht, 2) if n_ht > 0 else None
    second_half_ga_pg = round(sum(sh_ga_list) / n_ht, 2) if n_ht > 0 else None
    ht_clean_sheet_rate = round(ht_clean_sheets / n_ht, 2) if n_ht > 0 else None

    v_slice_gf = venue_gf
    v_slice_ga = venue_ga
    v_slice_pts = venue_pts
    nv = len(v_slice_gf)
    venue_wins = sum(1 for p in v_slice_pts if p == 3)
    venue_draws = sum(1 for p in v_slice_pts if p == 1)
    venue_losses = sum(1 for p in v_slice_pts if p == 0)
    venue_scored_rate = round(sum(1 for g in v_slice_gf if g >= 1) / nv, 2) if nv > 0 else None
    venue_scored_2plus_rate = round(sum(1 for g in v_slice_gf if g >= 2) / nv, 2) if nv > 0 else None
    venue_clean_sheet_rate = round(sum(1 for g in v_slice_ga if g == 0) / nv, 2) if nv > 0 else None
    venue_conceded_2plus_rate = round(sum(1 for g in v_slice_ga if g >= 2) / nv, 2) if nv > 0 else None
    venue_win_rate = round(venue_wins / nv, 2) if nv > 0 else None
    venue_unbeaten_rate = round((venue_wins + venue_draws) / nv, 2) if nv > 0 else None

    # 2) Full 10-Match + Same-Competition Supplement Shooting, Inside-Box, Saves & xG Recovery
    stat_by_fid: Dict[int, Dict[str, Any]] = {}
    own_sot_by_fid: Dict[int, Optional[float]] = {}
    checked_stat_fids: set[int] = set()
    uncached_stat_cands: List[Tuple[int, int]] = []

    for m_dp in deep_pool:
        if m_dp["fixture_id"] > 0 and m_dp["fixture_id"] not in match_ctx_by_fid:
            _, dp_same_v, dp_ot, dp_tough, dp_weak = _evaluate_match_opponent_context(m_dp)
            match_ctx_by_fid[m_dp["fixture_id"]] = {
                "is_venue": dp_same_v,
                "is_tough": dp_tough,
                "is_weak": dp_weak,
                "opp_tier": dp_ot,
            }

    for idx_m, m in enumerate(deep_pool):
        fid = m["fixture_id"]
        if fid <= 0:
            continue
        m_cat = str(m.get("comp_category") or "DOMESTIC_LEAGUE")
        if m_cat == "FRIENDLY" and today_comp_cat != "FRIENDLY":
            continue
        is_h = tid > 0 and m["home_id"] == tid
        gf = m["home_goals"] if is_h else m["away_goals"]
        ga = m["away_goals"] if is_h else m["home_goals"]
        m_ctx = match_ctx_by_fid.get(fid) or {}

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
                    "is_venue": bool(m_ctx.get("is_venue")),
                    "is_tough": bool(m_ctx.get("is_tough")),
                    "is_weak": bool(m_ctx.get("is_weak")),
                }
                own_sot_by_fid[fid] = pair_st[0].get("sot")
        else:
            same_lid = bool(league_id and m.get("league_id") == league_id)
            same_cat = m_cat == today_comp_cat
            s_prio = 0 if (idx_m < 10 and (same_lid or same_cat)) else (1 if idx_m < 10 else 2)
            uncached_stat_cands.append((s_prio, idx_m))

    if tid > 0 and client is not None and client.allow_network and uncached_stat_cands:
        uncached_stat_cands.sort(key=lambda pair: (pair[0], pair[1]))
        net_stat_fetches = 0
        for s_prio, idx_m in uncached_stat_cands:
            if len(stat_by_fid) >= 14 or net_stat_fetches >= 14:
                break
            m = deep_pool[idx_m]
            fid = m["fixture_id"]
            checked_stat_fids.add(fid)
            is_h = m["home_id"] == tid
            gf = m["home_goals"] if is_h else m["away_goals"]
            ga = m["away_goals"] if is_h else m["home_goals"]
            m_ctx = match_ctx_by_fid.get(fid) or {}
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
                    "is_venue": bool(m_ctx.get("is_venue")),
                    "is_tough": bool(m_ctx.get("is_tough")),
                    "is_weak": bool(m_ctx.get("is_weak")),
                }
                own_sot_by_fid[fid] = pair_st[0].get("sot")

    # Same-Competition Season Supplement: when domestic 2nd-tier / secondary leagues lack API stats in `last10`,
    # recover real official tournament stats & formations from earlier rounds of today's competition (`league_id`)!
    comp_extra_matches: List[Dict[str, Any]] = []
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
            cm_is_h, cm_same_v, _cm_ot, cm_tough, cm_weak = _evaluate_match_opponent_context(cm)
            gf = cm["home_goals"] if cm_is_h else cm["away_goals"]
            ga = cm["away_goals"] if cm_is_h else cm["home_goals"]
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
                    "is_venue": cm_same_v,
                    "is_tough": cm_tough,
                    "is_weak": cm_weak,
                }
                own_sot_by_fid[cfid] = pair_st[0].get("sot")

    per_match_stats: List[Dict[str, Any]] = sorted(
        stat_by_fid.values(), key=lambda x: float(x.get("ts") or 0.0), reverse=True
    )

    # 2-B) Deep Past Lineup & Formation Matchup Sampling across `deep_pool` (16 matches) + same-comp supplement
    combined_lu_pool: List[Dict[str, Any]] = list(deep_pool)
    seen_lu_fids = {m["fixture_id"] for m in deep_pool if m["fixture_id"] > 0}
    for cm in comp_extra_matches:
        if cm["fixture_id"] > 0 and cm["fixture_id"] not in seen_lu_fids:
            combined_lu_pool.append(cm)
            seen_lu_fids.add(cm["fixture_id"])

    lineup_by_idx: Dict[int, Tuple[str, List[Dict[str, str]], List[Dict[str, str]], str]] = {}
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
                fmt_c, sxi_c, subs_c, opp_fmt_c = _extract_past_lineup_bilateral_detail(lu_cached, tid)
                if fmt_c or sxi_c:
                    lineup_by_idx[idx_m] = (fmt_c, sxi_c, subs_c, opp_fmt_c)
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
            max_lu_calls = 14 if not lineup_by_idx else 12
            if len(lineup_by_idx) >= 15 or net_lineup_fetches >= max_lu_calls:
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
                fmt_f, sxi_f, subs_f, opp_fmt_f = _extract_past_lineup_bilateral_detail(fetched_lu_past, tid)
                if fmt_f or sxi_f:
                    lineup_by_idx[idx_m] = (fmt_f, sxi_f, subs_f, opp_fmt_f)

    formations_seq: List[Tuple[str, int, int, Optional[float]]] = []
    formation_matchup_log: List[Dict[str, Any]] = []
    starter_appearances: Dict[str, Dict[str, Any]] = {}
    sub_appearances: Dict[str, Dict[str, Any]] = {}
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
        fmt_m, sxi_m, subs_m, opp_fmt_m = lineup_by_idx[idx_m]

        if m_cat != "FRIENDLY" or today_comp_cat == "FRIENDLY":
            if fmt_m:
                formations_seq.append((fmt_m, gf, ga, own_sot_by_fid.get(m["fixture_id"])))
            if fmt_m or opp_fmt_m:
                st_m_row = stat_by_fid.get(m["fixture_id"])
                _, _, m_opp_t, _, _ = _evaluate_match_opponent_context(m)
                formation_matchup_log.append({
                    "own_fm": fmt_m,
                    "own_family": _classify_formation_family(fmt_m),
                    "opp_fm": opp_fmt_m,
                    "opp_family": _classify_formation_family(opp_fmt_m),
                    "gf": gf,
                    "ga": ga,
                    "pts": (3 if gf > ga else (1 if gf == ga else 0)),
                    "sot_for": (st_m_row["own"].get("sot") if st_m_row else None),
                    "sot_against": (st_m_row["opp"].get("sot") if st_m_row else None),
                    "xg_for": (st_m_row["own"].get("xg") if st_m_row else None),
                    "xg_against": (st_m_row["opp"].get("xg") if st_m_row else None),
                    "opp_tier": m_opp_t,
                })
            m_ts_app = float(m.get("timestamp") or 0.0)
            for sb_it in (subs_m or []):
                sb_norm = _norm_player_name(sb_it.get("name"))
                if not sb_norm:
                    continue
                sb_slot = sub_appearances.setdefault(
                    sb_norm,
                    {"name": sb_it["name"], "pos": sb_it.get("pos") or "", "bench_apps": 0, "last_seen_ts": 0.0},
                )
                sb_slot["bench_apps"] += 1
                if m_ts_app > float(sb_slot.get("last_seen_ts") or 0.0):
                    sb_slot["last_seen_ts"] = m_ts_app
                if not sb_slot["pos"] and sb_it.get("pos"):
                    sb_slot["pos"] = sb_it["pos"]

        if len(sxi_m) >= 11:
            if idx_m == 0 and last10 and m["fixture_id"] == last10[0]["fixture_id"]:
                last_match_xi_norms = {_norm_player_name(p["name"]) for p in sxi_m if _norm_player_name(p["name"])}
            if m_cat == "FRIENDLY" and today_comp_cat != "FRIENDLY":
                continue

            is_same_comp = bool((league_id and m.get("league_id") == league_id) or (m_cat == today_comp_cat))
            recency_decay = 1.0 if past_lineup_samples < 8 else 0.72
            if today_comp_cat == "FRIENDLY":
                w_start = 1.0 * recency_decay
            elif is_same_comp and today_comp_cat in ("CONTINENTAL", "DOMESTIC_LEAGUE", "NATIONAL_TEAM", "DOMESTIC_CUP"):
                w_start = 1.35 * recency_decay
            elif m_cat in ("DOMESTIC_LEAGUE", "CONTINENTAL", "NATIONAL_TEAM"):
                w_start = 1.0 * recency_decay
            else:
                w_start = 0.55 * recency_decay

            past_lineup_samples += 1
            if is_same_comp:
                same_comp_samples += 1

            m_ts_st = float(m.get("timestamp") or 0.0)
            for slot_idx, pl_it in enumerate(sxi_m):
                p_norm = _norm_player_name(pl_it["name"])
                if not p_norm:
                    continue
                slot_p = starter_appearances.setdefault(
                    p_norm,
                    {
                        "name": pl_it["name"],
                        "pos": pl_it.get("pos") or "",
                        "starts": 0,
                        "recent6_starts": 0,
                        "weighted_starts": 0.0,
                        "same_comp_starts": 0,
                        "fwd_starts": 0,
                        "frontline_starts": 0,
                        "last_start_ts": 0.0,
                    },
                )
                slot_p["starts"] += 1
                if past_lineup_samples <= 6:
                    slot_p["recent6_starts"] += 1
                if m_ts_st > float(slot_p.get("last_start_ts") or 0.0):
                    slot_p["last_start_ts"] = m_ts_st
                slot_p["weighted_starts"] = round(slot_p["weighted_starts"] + w_start, 3)
                if is_same_comp:
                    slot_p["same_comp_starts"] += 1
                if pl_it.get("pos") == "F":
                    slot_p["fwd_starts"] += 1
                if pl_it.get("pos") == "F" or (pl_it.get("pos") != "G" and pl_it.get("pos") != "D" and slot_idx >= 9):
                    slot_p["frontline_starts"] += 1
                if not slot_p["pos"] and pl_it.get("pos"):
                    slot_p["pos"] = pl_it["pos"]

    def _avg_metric(bucket: str, key: str, limit: int = 7) -> Optional[float]:
        vals = [x[bucket][key] for x in per_match_stats if key in x[bucket]][:limit]
        return round(sum(vals) / len(vals), 2) if vals else None

    def _avg_filtered_metric(rows_sub: Sequence[Dict[str, Any]], bucket: str, key: str, limit: int = 6) -> Optional[float]:
        vals = [x[bucket][key] for x in rows_sub if key in x[bucket]][:limit]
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
    yellow_cards_pg = _avg_metric("own", "yellow_cards")
    offsides_pg = _avg_metric("own", "offsides")
    outsidebox_for_pg = _avg_metric("own", "outsidebox")
    outsidebox_against_pg = _avg_metric("opp", "outsidebox")

    venue_stat_rows = [x for x in per_match_stats if x.get("is_venue")]
    venue_stat_matches = len(venue_stat_rows)
    venue_sot_for_pg = _avg_filtered_metric(venue_stat_rows, "own", "sot")
    venue_sot_against_pg = _avg_filtered_metric(venue_stat_rows, "opp", "sot")
    venue_insidebox_for_pg = _avg_filtered_metric(venue_stat_rows, "own", "insidebox")
    venue_xg_for_pg = _avg_filtered_metric(venue_stat_rows, "own", "xg")
    venue_xg_against_pg = _avg_filtered_metric(venue_stat_rows, "opp", "xg")

    non_elite_stat_rows = [x for x in per_match_stats if not x.get("is_tough")]
    non_elite_sot_for_pg = _avg_filtered_metric(non_elite_stat_rows, "own", "sot")
    non_elite_sot_against_pg = _avg_filtered_metric(non_elite_stat_rows, "opp", "sot")
    non_elite_xg_for_pg = _avg_filtered_metric(non_elite_stat_rows, "own", "xg")
    non_elite_xg_against_pg = _avg_filtered_metric(non_elite_stat_rows, "opp", "xg")

    vs_tough_stat_rows = [x for x in per_match_stats if x.get("is_tough")]
    vs_tough_sot_for_pg = _avg_filtered_metric(vs_tough_stat_rows, "own", "sot")
    vs_tough_sot_against_pg = _avg_filtered_metric(vs_tough_stat_rows, "opp", "sot")
    vs_tough_xg_for_pg = _avg_filtered_metric(vs_tough_stat_rows, "own", "xg")
    vs_tough_xg_against_pg = _avg_filtered_metric(vs_tough_stat_rows, "opp", "xg")

    vs_peer_stat_rows = [x for x in per_match_stats if not x.get("is_tough") and not x.get("is_weak")]
    vs_peer_sot_for_pg = _avg_filtered_metric(vs_peer_stat_rows, "own", "sot")
    vs_peer_sot_against_pg = _avg_filtered_metric(vs_peer_stat_rows, "opp", "sot")
    vs_peer_xg_for_pg = _avg_filtered_metric(vs_peer_stat_rows, "own", "xg")
    vs_peer_xg_against_pg = _avg_filtered_metric(vs_peer_stat_rows, "opp", "xg")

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

    sot_tracked_rows = [x for x in per_match_stats if "sot" in x["own"]][:7]
    tot_tracked_sot = sum(float(x["own"]["sot"]) for x in sot_tracked_rows)
    tot_tracked_gf = sum(float(x["gf"]) for x in sot_tracked_rows)
    conversion_rate: Optional[float] = None
    if sot_tracked_rows and tot_tracked_sot >= 1.0:
        conversion_rate = round(tot_tracked_gf / tot_tracked_sot, 3)

    stat_sample_count = len(per_match_stats)

    # 2-C) 1st-Half vs 2nd-Half Split Shooting & xG Extraction (`/fixtures/statistics?half=true`)
    half_stat_rows: List[Dict[str, Dict[str, float]]] = []
    if tid > 0 and per_match_stats:
        net_half_fetches = 0
        for st_row in per_match_stats[:6]:
            hfid = int(st_row["fid"])
            hts = float(st_row.get("ts") or 0.0)
            h_cached = _fetch_completed_fixture_half_stats_rows(hfid, hts, store, client, allow_fetch=False)
            if h_cached is None and client is not None and client.allow_network and net_half_fetches < 5:
                h_cached = _fetch_completed_fixture_half_stats_rows(hfid, hts, store, client, allow_fetch=True)
                net_half_fetches += 1
            parsed_hf = _extract_bilateral_half_stats_for_team(h_cached, tid)
            if parsed_hf is not None:
                half_stat_rows.append(parsed_hf)

    def _avg_half_metric(h_bucket: str, m_key: str) -> Optional[float]:
        vals_h = [r[h_bucket][m_key] for r in half_stat_rows if m_key in r[h_bucket]]
        return round(sum(vals_h) / len(vals_h), 2) if vals_h else None

    half_stat_matches = len(half_stat_rows)
    fh_sot_for_pg = _avg_half_metric("own_1h", "sot")
    sh_sot_for_pg = _avg_half_metric("own_2h", "sot")
    fh_sot_against_pg = _avg_half_metric("opp_1h", "sot")
    sh_sot_against_pg = _avg_half_metric("opp_2h", "sot")
    fh_xg_for_pg = _avg_half_metric("own_1h", "xg")
    sh_xg_for_pg = _avg_half_metric("own_2h", "xg")
    fh_xg_against_pg = _avg_half_metric("opp_1h", "xg")
    sh_xg_against_pg = _avg_half_metric("opp_2h", "xg")

    # 2-D) Per-Player Match Performance Extraction (`/fixtures/players`: Ratings, Key Passes, Tackles+Interceptions, Duels, Dribbles, Saves)
    raw_player_perf_by_norm: Dict[str, Dict[str, Any]] = {}
    player_stat_matches = 0
    if tid > 0 and combined_lu_pool:
        net_pl_fetches = 0
        for m_pl in combined_lu_pool[:8]:
            if str(m_pl.get("comp_category") or "") == "FRIENDLY" and today_comp_cat != "FRIENDLY":
                continue
            pfid = int(m_pl.get("fixture_id") or 0)
            if pfid <= 0:
                continue
            pts_m = float(m_pl.get("timestamp") or 0.0)
            pl_rows = _fetch_completed_fixture_players_rows(pfid, pts_m, store, client, allow_fetch=False)
            if pl_rows is None and client is not None and client.allow_network and net_pl_fetches < 6 and player_stat_matches < 6:
                pl_rows = _fetch_completed_fixture_players_rows(pfid, pts_m, store, client, allow_fetch=True)
                net_pl_fetches += 1
            if not isinstance(pl_rows, list) or not pl_rows:
                continue
            team_pl_blk = next(
                (tb for tb in pl_rows if isinstance(tb, dict) and _si((tb.get("team") or {}).get("id"), 0) == tid),
                None,
            )
            if not isinstance(team_pl_blk, dict):
                continue
            matched_any_pl = False
            for p_entry in (team_pl_blk.get("players") or []):
                if not isinstance(p_entry, dict):
                    continue
                p_meta = p_entry.get("player") if isinstance(p_entry.get("player"), dict) else {}
                p_nm_s = str(p_meta.get("name") or "").strip()
                p_nrm = _norm_player_name(p_nm_s)
                if not p_nrm:
                    continue
                st_arr = p_entry.get("statistics") if isinstance(p_entry.get("statistics"), list) else []
                if not st_arr or not isinstance(st_arr[0], dict):
                    continue
                st0 = st_arr[0]
                gm0 = st0.get("games") if isinstance(st0.get("games"), dict) else {}
                mins_pl = _si(gm0.get("minutes"), 0) or 0
                if mins_pl <= 0:
                    continue
                matched_any_pl = True
                rt_val = _sf(gm0.get("rating"))
                pos_pl = str(gm0.get("position") or "").strip().upper()[:1]
                ps0 = st0.get("passes") if isinstance(st0.get("passes"), dict) else {}
                tk0 = st0.get("tackles") if isinstance(st0.get("tackles"), dict) else {}
                dl0 = st0.get("duels") if isinstance(st0.get("duels"), dict) else {}
                dr0 = st0.get("dribbles") if isinstance(st0.get("dribbles"), dict) else {}
                gl0 = st0.get("goals") if isinstance(st0.get("goals"), dict) else {}

                kp_v = _si(ps0.get("key"), 0) or 0
                tkl_v = (_si(tk0.get("total"), 0) or 0) + (_si(tk0.get("interceptions"), 0) or 0) + (_si(tk0.get("blocks"), 0) or 0)
                duel_tot = _si(dl0.get("total"), 0) or 0
                duel_won = _si(dl0.get("won"), 0) or 0
                drib_succ = _si(dr0.get("success"), 0) or 0
                gk_sv = _si(gl0.get("saves"), 0) or 0

                pslot = raw_player_perf_by_norm.setdefault(
                    p_nrm,
                    {
                        "id": _si(p_meta.get("id"), 0) or 0,
                        "name": p_nm_s,
                        "pos": pos_pl,
                        "apps": 0,
                        "minutes": 0,
                        "ratings": [],
                        "key_passes": 0,
                        "def_actions": 0,
                        "duels_tot": 0,
                        "duels_won": 0,
                        "dribbles_won": 0,
                        "gk_saves": 0,
                        "last_played_ts": 0.0,
                    },
                )
                pslot["apps"] += 1
                pslot["minutes"] += mins_pl
                if rt_val is not None and 3.0 <= rt_val <= 10.0:
                    pslot["ratings"].append(rt_val)
                pslot["key_passes"] += kp_v
                pslot["def_actions"] += tkl_v
                pslot["duels_tot"] += duel_tot
                pslot["duels_won"] += duel_won
                pslot["dribbles_won"] += drib_succ
                pslot["gk_saves"] += gk_sv
                if pts_m > float(pslot.get("last_played_ts") or 0.0):
                    pslot["last_played_ts"] = pts_m
                if not pslot["pos"] and pos_pl:
                    pslot["pos"] = pos_pl
            if matched_any_pl:
                player_stat_matches += 1
        if player_stat_matches >= 6:
            pass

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
    post_shift_matches = 0
    post_shift_gf_pg: Optional[float] = None
    post_shift_ga_pg: Optional[float] = None
    post_shift_sot_pg: Optional[float] = None

    if formations_seq:
        recent_formation = formations_seq[0][0]
        counts: Dict[str, int] = {}
        for fm, _, _, _ in formations_seq:
            counts[fm] = counts.get(fm, 0) + 1
        primary_formation = (
            str(team_season_st.get("season_main_fm"))
            if (team_season_st.get("season_main_fm") and int(team_season_st.get("season_main_fm_played") or 0) >= 4)
            else sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[0][0]
        )
        if len(formations_seq) >= 3:
            latest_fm = formations_seq[0][0]
            consec_new: List[Tuple[str, int, int, Optional[float]]] = []
            for row_fm in formations_seq[:3]:
                if row_fm[0] == latest_fm:
                    consec_new.append(row_fm)
                else:
                    break
            prior_window = formations_seq[len(consec_new) : len(consec_new) + 5]
            prior_other = [x for x in prior_window if x[0] != latest_fm]
            if consec_new and len(prior_window) >= 2 and len(prior_other) >= max(2, len(prior_window) - 1):
                p_counts: Dict[str, int] = {}
                for pf_r in prior_other:
                    p_counts[pf_r[0]] = p_counts.get(pf_r[0], 0) + 1
                prev_main = sorted(p_counts.items(), key=lambda kv: kv[1], reverse=True)[0][0]
                new_gf = sum(x[1] for x in consec_new) / len(consec_new)
                old_gf = sum(x[1] for x in prior_other) / len(prior_other)
                new_ga = sum(x[2] for x in consec_new) / len(consec_new)
                old_ga = sum(x[2] for x in prior_other) / len(prior_other)
                new_sots = [float(x[3]) for x in consec_new if x[3] is not None]
                raw_gf_delta = round(new_gf - old_gf, 2)
                raw_ga_delta = round(new_ga - old_ga, 2)
                post_shift_matches = len(consec_new)
                post_shift_gf_pg = round(new_gf, 2)
                post_shift_ga_pg = round(new_ga, 2)
                post_shift_sot_pg = round(sum(new_sots) / len(new_sots), 2) if new_sots else None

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
    eff_gf_style = gf5 if gf5 is not None else gf10
    eff_ga_style = ga5 if ga5 is not None else ga10
    outside_for_pg = (
        round(shots_for - inside_for, 2)
        if (shots_for is not None and inside_for is not None and shots_for >= inside_for)
        else None
    )
    is_low_block_profile = bool(
        eff_ga_style is not None
        and eff_ga_style <= 0.95
        and (xg_against is None or xg_against <= 1.20)
        and (sot_against is None or sot_against <= 3.8)
        and (eff_gf_style is not None and eff_gf_style <= 1.30)
        and (avg_total_goals_5 is None or avg_total_goals_5 <= 2.35)
    )
    is_open_shootout_profile = bool(
        (
            eff_gf_style is not None
            and eff_ga_style is not None
            and eff_gf_style >= 1.45
            and eff_ga_style >= 1.40
            and (avg_total_goals_5 if avg_total_goals_5 is not None else (eff_gf_style + eff_ga_style)) >= 3.00
        )
        or (
            xg_for is not None
            and xg_against is not None
            and xg_for >= 1.50
            and xg_against >= 1.50
            and (avg_total_goals_5 if avg_total_goals_5 is not None else 3.00) >= 2.90
        )
    )
    venue_gf_pg_pre = round(sum(v_slice_gf) / nv, 2) if nv > 0 else None
    gauntlet_depressed_attack = bool(
        tough_opp_count5 >= 2
        and (
            (n_ne >= 2 and non_elite_gf_pg is not None and non_elite_gf_pg >= 1.50)
            or (nv >= 3 and venue_gf_pg_pre is not None and venue_gf_pg_pre >= 1.65)
            or (gf10 is not None and gf10 >= 1.55)
        )
    )
    if poss_avg is not None and sot_for is not None:
        sot_dominates = bool(
            sot_against is None
            or (sot_for - sot_against) >= 0.8
            or (gauntlet_depressed_attack and non_elite_sot_for_pg is not None and (non_elite_sot_against_pg is None or non_elite_sot_for_pg > non_elite_sot_against_pg))
        )
        box_leads_outside = bool(inside_for is None or outside_for_pg is None or inside_for > outside_for_pg)
        sterile_ball_holding = bool(
            poss_avg > 53.0
            and not gauntlet_depressed_attack
            and (
                (eff_gf_style is not None and eff_gf_style <= 1.15 and (xg_for is None or xg_for < 1.45))
                or (sot_against is not None and sot_for <= sot_against and (eff_gf_style is None or eff_gf_style <= 1.35))
                or (inside_for is not None and outside_for_pg is not None and outside_for_pg >= inside_for and (eff_gf_style is None or eff_gf_style <= 1.30))
                or (xg_for is not None and eff_gf_style is not None and (xg_for - eff_gf_style) >= 0.50 and eff_gf_style <= 1.20)
            )
        )
        clinical_counter_strike = bool(
            poss_avg < 48.0
            and (eff_gf_style is not None and eff_gf_style >= 1.15)
            and (eff_ga_style is None or eff_ga_style <= 1.35)
            and (
                (sot_against is not None and sot_for >= sot_against)
                or (conversion_rate is not None and conversion_rate >= 0.28 and sot_for >= 3.5)
                or (inside_for is not None and outside_for_pg is not None and inside_for > outside_for_pg and sot_for >= 3.8)
            )
        )
        if (
            poss_avg > 52.0
            and sot_dominates
            and box_leads_outside
            and ((eff_gf_style is not None and eff_gf_style >= 1.60) or (xg_for is not None and xg_for >= 1.60))
        ):
            tactical_style = "점유·화력압도형"
        elif sterile_ball_holding:
            tactical_style = "점유비효율·지공형"
        elif clinical_counter_strike:
            tactical_style = "직선역습·고효율타격형"
        elif is_low_block_profile:
            tactical_style = "수비블록·저득점잠그기형"
        elif is_open_shootout_profile:
            tactical_style = "맞불·공격개방형"
        else:
            tactical_style = "균형운영형"
    elif is_low_block_profile:
        tactical_style = "수비블록·저득점잠그기형"
    elif is_open_shootout_profile:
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
    if tid > 0 and kickoff_ts and kickoff_ts > time.time() - 48 * 3600:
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
                    next_is_cup_or_intl = bool(next_comp_cat != "DOMESTIC_LEAGUE")

    # Standings & Adaptive Point-Gap Motivation (`dom_m` & `dom_standings` already resolved above)

    tourn_standings = dict(standings_side or {})
    is_prom_rel_po = bool("승강" in league_name or ("po" in league_name.lower() and today_comp_cat != "CONTINENTAL"))

    if today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM"):
        if tourn_standings.get("rank"):
            motivation = _evaluate_table_motivation(
                tourn_standings, table_comp_cat=today_comp_cat, is_prom_rel_po=False
            )
            eff_standings = tourn_standings
        else:
            # Knockout stage Continental / National Team tie (every round is elimination advancement)
            motivation = "TITLE_PROMOTION" if today_comp_cat == "CONTINENTAL" else "NORMAL"
            eff_standings = dom_standings if dom_standings.get("rank") else {}
    elif today_comp_cat == "DOMESTIC_CUP":
        if tourn_standings.get("rank"):
            eff_standings = tourn_standings
            motivation = _evaluate_table_motivation(
                tourn_standings, table_comp_cat="CONTINENTAL", is_prom_rel_po=False
            )
        elif dom_standings.get("rank"):
            eff_standings = dom_standings
            motivation = _evaluate_table_motivation(
                dom_standings, table_comp_cat="DOMESTIC_LEAGUE", is_prom_rel_po=is_prom_rel_po
            )
        else:
            eff_standings = {}
            motivation = "NORMAL"
    elif today_comp_cat == "FRIENDLY":
        eff_standings = {}
        motivation = "LOW"
    else:
        eff_standings = tourn_standings if tourn_standings.get("rank") else dom_standings
        motivation = _evaluate_table_motivation(
            eff_standings, table_comp_cat="DOMESTIC_LEAGUE", is_prom_rel_po=is_prom_rel_po
        )

    raw_st_rank = _si(eff_standings.get("rank"))
    raw_st_total = _si(eff_standings.get("total_teams")) or (20 if raw_st_rank else None)
    st_pts = _si(eff_standings.get("points"))
    st_gd = _si(eff_standings.get("goals_diff"))

    # Guard: in Continental / National Team tables (>=6 teams), bottom-quintile ranks mean elimination (`DEAD_RUBBER`),
    # NOT domestic relegation survival! Never pass a bottom-quintile Continental table rank that would trigger domestic relegation text.
    eff_table_is_intl = bool(
        today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM")
        and eff_standings is tourn_standings
        and raw_st_rank is not None
        and raw_st_total is not None
    )
    if (
        eff_table_is_intl
        and raw_st_total >= 6
        and raw_st_rank >= raw_st_total - max(3, raw_st_total // 5)
    ):
        if dom_standings.get("rank"):
            dom_rk = _si(dom_standings.get("rank"))
            dom_tot = _si(dom_standings.get("total_teams")) or 20
            # Only expose domestic midtable standing when eliminated in Europe so domestic bottom rank doesn't mislabel today's Continental match
            if dom_rk and dom_rk < dom_tot - max(3, dom_tot // 5):
                st_rank = dom_rk
                st_total = dom_tot
                st_pts = _si(dom_standings.get("points"))
                st_gd = _si(dom_standings.get("goals_diff"))
            else:
                st_rank = None
                st_total = None
        else:
            st_rank = None
            st_total = None
    else:
        st_rank = raw_st_rank
        st_total = raw_st_total

    table_played = _si(eff_standings.get("played")) if st_rank else None
    top_z_pts = _si(eff_standings.get("top_zone_min_pts")) if st_rank else None
    dng_z_pts = _si(eff_standings.get("danger_zone_max_pts")) if st_rank else None
    pts_to_top_zone = (top_z_pts - st_pts) if (st_pts is not None and top_z_pts is not None) else None
    pts_above_danger_zone = (
        (st_pts - dng_z_pts)
        if (st_pts is not None and dng_z_pts is not None and not eff_table_is_intl)
        else None
    )

    split_st_src = (
        dom_standings
        if (dom_standings.get("home_played") is not None and today_comp_cat in ("DOMESTIC_CUP", "CONTINENTAL"))
        else eff_standings
    )
    season_played = _si(split_st_src.get("played"))
    season_gf_tot = _si(split_st_src.get("gf"))
    season_ga_tot = _si(split_st_src.get("ga"))
    season_gf_pg = round(season_gf_tot / season_played, 2) if (season_played and season_played > 0 and season_gf_tot is not None) else None
    season_ga_pg = round(season_ga_tot / season_played, 2) if (season_played and season_played > 0 and season_ga_tot is not None) else None

    sv_pref = "home" if side == "home" else "away"
    season_venue_played = _si(split_st_src.get(f"{sv_pref}_played"))
    sv_w = _si(split_st_src.get(f"{sv_pref}_win"))
    sv_d = _si(split_st_src.get(f"{sv_pref}_draw"))
    sv_l = _si(split_st_src.get(f"{sv_pref}_lose"))
    sv_gf = _si(split_st_src.get(f"{sv_pref}_gf"))
    sv_ga = _si(split_st_src.get(f"{sv_pref}_ga"))
    if season_venue_played and season_venue_played > 0:
        season_venue_wins = sv_w
        season_venue_draws = sv_d
        season_venue_losses = sv_l
        season_venue_gf_pg = round(sv_gf / season_venue_played, 2) if sv_gf is not None else None
        season_venue_ga_pg = round(sv_ga / season_venue_played, 2) if sv_ga is not None else None
        season_venue_ppg = (
            round((sv_w * 3 + sv_d) / season_venue_played, 2)
            if (sv_w is not None and sv_d is not None)
            else None
        )
        season_venue_win_rate = round(sv_w / season_venue_played, 2) if sv_w is not None else None
        season_venue_unbeaten_rate = (
            round((sv_w + sv_d) / season_venue_played, 2)
            if (sv_w is not None and sv_d is not None)
            else None
        )
    else:
        season_venue_wins = None
        season_venue_draws = None
        season_venue_losses = None
        season_venue_gf_pg = None
        season_venue_ga_pg = None
        season_venue_ppg = None
        season_venue_win_rate = None
        season_venue_unbeaten_rate = None

    # 5) Squad Player-Alias Resolver (merges abbreviated `O. El Hilali` & full `Omar El Hilali` into 1 player)
    ik_to_roster: Dict[str, List[Tuple[str, bool]]] = {}
    for p_n_k, p_obj_k in {**sub_appearances, **starter_appearances}.items():
        ik_k, ab_k = _player_init_surname_key(p_obj_k.get("name"))
        if ik_k:
            slot_ik = ik_to_roster.setdefault(ik_k, [])
            if all(ex_n != p_n_k for ex_n, _ in slot_ik):
                slot_ik.append((p_n_k, ab_k))
    unique_roster_ik_map: Dict[str, Tuple[str, bool]] = {
        ik_k: n_list[0] for ik_k, n_list in ik_to_roster.items() if len(n_list) == 1
    }

    def _canon_pnorm(raw_nm: Any) -> str:
        base_n = _norm_player_name(raw_nm)
        if not base_n:
            return ""
        if base_n in starter_appearances or base_n in sub_appearances:
            return base_n
        ik_c, ab_c = _player_init_surname_key(raw_nm)
        if ik_c and ik_c in unique_roster_ik_map:
            ros_norm, ros_ab = unique_roster_ik_map[ik_c]
            if ab_c or ros_ab:
                return ros_norm
        return base_n

    def _append_unique_player(target_lst: List[str], cand_nm: str) -> bool:
        clean_c = str(cand_nm or "").strip()
        if not clean_c:
            return False
        c_cn = _canon_pnorm(clean_c)
        for idx_ex, ex_nm in enumerate(target_lst):
            if _is_same_player_alias(clean_c, ex_nm) or (c_cn and c_cn == _canon_pnorm(ex_nm)):
                if "." in ex_nm and "." not in clean_c and len(clean_c) > len(ex_nm):
                    target_lst[idx_ex] = clean_c
                return False
        target_lst.append(clean_c)
        return True

    # Parse Injuries, Disciplinary Suspensions & Confirmed XI
    inj_count = 0
    questionable_count = 0
    ace_missing = False
    missing_names: List[str] = []
    missing_pid_by_norm: Dict[str, int] = {}
    suspended_names: List[str] = []
    questionable_names: List[str] = []
    if isinstance(injuries_side, dict):
        recs = injuries_side.get("records") or injuries_side.get("players") or []
        questionable_recs = injuries_side.get("questionable_records") or []
        ace_missing = bool(injuries_side.get("ace_missing"))
        dup_inj_removed = 0
        for r in recs[:16]:
            if isinstance(r, dict):
                nm = str(r.get("name") or (r.get("player") or {}).get("name") or "").strip()
                r_pid = _si(r.get("id") or (r.get("player") or {}).get("id"), 0) or 0
                rsn_txt = f"{r.get('type') or ''} {r.get('reason') or ''}".casefold()
                if nm and r_pid > 0:
                    missing_pid_by_norm[_canon_pnorm(nm)] = r_pid
                if nm and not _append_unique_player(missing_names, nm):
                    dup_inj_removed += 1
                if nm and any(tok in rsn_txt for tok in ("suspend", "yellow", "red card", "card", "disciplinary", "ban")):
                    _append_unique_player(suspended_names, nm)
        for qr in questionable_recs[:8]:
            if isinstance(qr, dict):
                qnm = str(qr.get("name") or "").strip()
                if qnm and not any(_is_same_player_alias(qnm, mn) or _canon_pnorm(qnm) == _canon_pnorm(mn) for mn in missing_names):
                    _append_unique_player(questionable_names, qnm)
        raw_inj_cnt = max(0, (_si(injuries_side.get("count"), len(recs)) or 0) - dup_inj_removed)
        inj_count = max(raw_inj_cnt, len(missing_names))
        questionable_count = len(questionable_names)

    missing_norms = {_canon_pnorm(nm) for nm in missing_names if _canon_pnorm(nm)}
    quest_norms = {_canon_pnorm(nm) for nm in questionable_names if _canon_pnorm(nm)}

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
    today_starter_norms = {_canon_pnorm(nm) for nm in starters_list if _canon_pnorm(nm)}

    # 5-B) Real Goalscorer & Card Suspension/Accumulation Evidence (`/fixtures/events` + `/players/topscorers`)
    recent_goals_by_norm: Dict[str, Dict[str, Any]] = {}
    recent_yellows_by_norm: Dict[str, Dict[str, Any]] = {}
    prev_elig_fid = 0
    if today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM") and league_id:
        prev_elig_m = next((m for m in combined_lu_pool if m.get("league_id") == league_id and m.get("fixture_id", 0) > 0), None)
        prev_elig_fid = int(prev_elig_m["fixture_id"]) if prev_elig_m else 0
    elif today_comp_cat in ("DOMESTIC_LEAGUE", "DOMESTIC_CUP"):
        prev_elig_m = next((m for m in last10 if m.get("comp_category") in ("DOMESTIC_LEAGUE", "DOMESTIC_CUP") and m.get("fixture_id", 0) > 0), None)
        prev_elig_fid = int(prev_elig_m["fixture_id"]) if prev_elig_m else 0

    if tid > 0 and combined_lu_pool:
        q_ok_for_events = bool(
            client is not None
            and client.allow_network
            and client.get_quota_status()["remaining"] > _effective_live_reserve_vault()
        )
        net_ev_fetches = 0
        event_target_matches: List[Tuple[int, Dict[str, Any], bool]] = []
        for idx_em, em in enumerate(combined_lu_pool[:10]):
            if str(em.get("comp_category") or "") == "FRIENDLY" and today_comp_cat != "FRIENDLY":
                continue
            efid_chk = int(em.get("fixture_id") or 0)
            if efid_chk <= 0:
                continue
            is_h_em = em["home_id"] == tid
            gf_em = em["home_goals"] if is_h_em else em["away_goals"]
            st_em = stat_by_fid.get(efid_chk)
            had_red_stat = bool(st_em and st_em["own"].get("red_cards", 0.0) >= 1.0)
            is_prev_elig = bool(efid_chk == prev_elig_fid)
            need_net_if_uncached = bool(
                gf_em > 0
                or had_red_stat
                or (is_prev_elig and st_em is None)
            )
            if gf_em > 0 or is_prev_elig or st_em is not None:
                event_target_matches.append((idx_em, em, need_net_if_uncached))

        for idx_em, em, allow_net_ev in event_target_matches:
            efid = em["fixture_id"]
            em_ts = float(em.get("timestamp") or 0.0)
            ev_rows = _fetch_completed_fixture_goal_events(efid, em_ts, store, client, allow_fetch=False)
            if ev_rows is None and allow_net_ev and q_ok_for_events and net_ev_fetches < 8:
                ev_rows = _fetch_completed_fixture_goal_events(efid, em_ts, store, client, allow_fetch=True)
                net_ev_fetches += 1
            for ev in (ev_rows or []):
                if not isinstance(ev, dict):
                    continue
                if _si((ev.get("team") or {}).get("id"), 0) != tid:
                    continue
                ev_tp = str(ev.get("type") or "").strip().casefold()
                det_low = str(ev.get("detail") or "").strip().casefold()
                pl_nm = str((ev.get("player") or {}).get("name") or "").strip()
                pl_norm = _canon_pnorm(pl_nm)

                if ev_tp == "goal":
                    if "missed" in det_low or "own goal" in det_low:
                        continue
                    if pl_norm:
                        g_slot = recent_goals_by_norm.setdefault(pl_norm, {"name": pl_nm, "goals": 0, "assists": 0})
                        g_slot["goals"] += 1
                    as_nm = str((ev.get("assist") or {}).get("name") or "").strip()
                    as_norm = _canon_pnorm(as_nm)
                    if as_norm:
                        a_slot = recent_goals_by_norm.setdefault(as_norm, {"name": as_nm, "goals": 0, "assists": 0})
                        a_slot["assists"] += 1
                elif ev_tp == "card" and pl_norm:
                    if "red card" in det_low or "second yellow" in det_low:
                        if efid == prev_elig_fid and not confirmed_xi:
                            _append_unique_player(suspended_names, pl_nm)
                            added_new_miss = _append_unique_player(missing_names, pl_nm)
                            missing_norms.add(pl_norm)
                            if added_new_miss:
                                inj_count = max(inj_count + 1, len(missing_names))
                            else:
                                inj_count = max(inj_count, len(missing_names))
                    elif "yellow" in det_low and idx_em < 5:
                        y_slot = recent_yellows_by_norm.setdefault(pl_norm, {"name": pl_nm, "yellows": 0})
                        y_slot["yellows"] += 1

    season_goals_by_norm: Dict[str, Dict[str, Any]] = {}
    if tid > 0:
        primary_dom_lid = int(dom_m["league_id"]) if dom_m is not None else (int(league_id) if league_id else 0)
        primary_dom_yr = (_si(dom_m.get("season")) if dom_m is not None else None) or eff_season
        for ts_lid, ts_yr in ((primary_dom_lid, primary_dom_yr), (_si(league_id, 0) or 0, eff_season)):
            if ts_lid <= 0:
                continue
            ts_map = _resolve_league_topscorers_map(ts_lid, ts_yr, store, client)
            for sc_it in (ts_map.get(str(tid)) or []):
                sc_norm = _canon_pnorm(sc_it.get("name"))
                if not sc_norm:
                    continue
                prev_g = (season_goals_by_norm.get(sc_norm) or {}).get("goals", 0)
                if int(sc_it.get("goals") or 0) > prev_g:
                    season_goals_by_norm[sc_norm] = {
                        "name": str(sc_it.get("name") or "").strip(),
                        "goals": int(sc_it.get("goals") or 0),
                        "pos": str(sc_it.get("pos") or "").strip().upper()[:1],
                    }

    season_assists_by_norm: Dict[str, Dict[str, Any]] = {}
    if tid > 0:
        primary_dom_lid_a = int(dom_m["league_id"]) if dom_m is not None else (int(league_id) if league_id else 0)
        primary_dom_yr_a = (_si(dom_m.get("season")) if dom_m is not None else None) or eff_season
        for ta_lid, ta_yr in ((primary_dom_lid_a, primary_dom_yr_a), (_si(league_id, 0) or 0, eff_season)):
            if ta_lid <= 0:
                continue
            ta_map = _resolve_league_topassists_map(ta_lid, ta_yr, store, client)
            for as_it in (ta_map.get(str(tid)) or []):
                as_cn = _canon_pnorm(as_it.get("name"))
                if not as_cn:
                    continue
                prev_ast = (season_assists_by_norm.get(as_cn) or {}).get("assists", -1)
                if int(as_it.get("assists") or 0) > prev_ast:
                    season_assists_by_norm[as_cn] = {
                        "name": str(as_it.get("name") or "").strip(),
                        "assists": int(as_it.get("assists") or 0),
                        "key_passes": int(as_it.get("key_passes") or 0),
                        "pos": str(as_it.get("pos") or "").strip().upper()[:1],
                    }

    # Canonicalize `raw_player_perf_by_norm` keys via `_canon_pnorm` so lineup/injury/player-stats align 100%
    player_perf_by_norm: Dict[str, Dict[str, Any]] = {}
    for raw_pn, pobj in raw_player_perf_by_norm.items():
        cn_p = _canon_pnorm(pobj.get("name")) or raw_pn
        dest = player_perf_by_norm.get(cn_p)
        if dest is None:
            player_perf_by_norm[cn_p] = dict(pobj)
        else:
            dest["apps"] += pobj["apps"]
            dest["minutes"] += pobj["minutes"]
            dest["ratings"] = list(dest["ratings"]) + list(pobj["ratings"])
            dest["key_passes"] += pobj["key_passes"]
            dest["def_actions"] += pobj["def_actions"]
            dest["duels_tot"] += pobj["duels_tot"]
            dest["duels_won"] += pobj["duels_won"]
            dest["dribbles_won"] += pobj["dribbles_won"]
            dest["gk_saves"] += pobj["gk_saves"]
            dest["last_played_ts"] = max(float(dest.get("last_played_ts") or 0.0), float(pobj.get("last_played_ts") or 0.0))

    # 5-C) Competition-Aware Core Best-11 & Goal-Proven Ace Striker Synthesis
    pxi: Dict[str, Any] = {}
    pxi_key = f"predicted_core_xi_v22_{tid}_{today_comp_cat}"
    if tid > 0:
        pxi = (
            store.get_general(pxi_key, max_age_hours=48.0)
            or store.get_general(f"predicted_core_xi_v22_{tid}", max_age_hours=48.0)
            or {}
        )

    def _select_goal_proven_ace(ranked_st: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        active_roster_norms = (
            set(starter_appearances.keys())
            | set(recent_goals_by_norm.keys())
            | missing_norms
            | quest_norms
            | today_starter_norms
        )
        all_cand_norms = set(starter_appearances.keys()) | set(recent_goals_by_norm.keys()) | set(season_goals_by_norm.keys())
        scorer_cands: List[Tuple[Tuple[float, ...], str]] = []
        non_def_has_2plus = False
        for c_norm in all_cand_norms:
            st_it = starter_appearances.get(c_norm)
            rg_it = recent_goals_by_norm.get(c_norm)
            sg_it = season_goals_by_norm.get(c_norm)
            pos_c = (st_it["pos"] if st_it and st_it.get("pos") else (sg_it["pos"] if sg_it else ""))
            rec_g = int(rg_it["goals"]) if rg_it else 0
            sea_g = int(sg_it["goals"]) if sg_it else 0
            if pos_c not in ("G", "D") and (rec_g >= 2 or sea_g >= 4):
                non_def_has_2plus = True

        for c_norm in all_cand_norms:
            # Guard against transferred-out players in `topscorers` who aren't in recent lineups, recent goals, today's XI, or injury list
            if c_norm not in active_roster_norms:
                continue
            st_it = starter_appearances.get(c_norm)
            rg_it = recent_goals_by_norm.get(c_norm)
            sg_it = season_goals_by_norm.get(c_norm)
            nm_c = (
                (st_it["name"] if st_it else "")
                or (rg_it["name"] if rg_it else "")
                or (sg_it["name"] if sg_it else "")
            )
            pos_c = (st_it["pos"] if st_it and st_it.get("pos") else (sg_it["pos"] if sg_it else ""))
            if pos_c == "G" or not nm_c:
                continue
            rec_g = int(rg_it["goals"]) if rg_it else 0
            rec_a = int(rg_it["assists"]) if rg_it else 0
            sea_g = int(sg_it["goals"]) if sg_it else 0
            if rec_g <= 0 and sea_g < 3:
                continue
            if pos_c == "D" and (non_def_has_2plus or (rec_g < 3 and sea_g < 6)):
                continue
            w_st = float(st_it["weighted_starts"]) if st_it else 0.0
            fl_st = int(st_it.get("frontline_starts", 0)) if st_it else 0
            pos_rk = 2.0 if pos_c == "F" else (1.5 if fl_st > 0 else (1.0 if pos_c != "D" else 0.0))
            score_key = (
                float(rec_g * 3 + min(sea_g, 15)),
                float(rec_g),
                float(sea_g),
                pos_rk,
                w_st,
                float(rec_a),
            )
            scorer_cands.append((score_key, nm_c))

        if scorer_cands:
            scorer_cands.sort(key=lambda x: x[0], reverse=True)
            return {"name": scorer_cands[0][1]}

        min_reg_starts = max(1, past_lineup_samples // 2) if past_lineup_samples > 0 else 1
        fwd_cands = [it for it in ranked_st[:14] if it.get("fwd_starts", 0) >= min_reg_starts]
        if fwd_cands:
            return {"name": fwd_cands[0]["name"]}
        fl_cands = [it for it in ranked_st[:14] if it.get("frontline_starts", 0) >= min_reg_starts]
        if fl_cands:
            return {"name": fl_cands[0]["name"]}
        return {}

    if past_lineup_samples >= 2 and len(starter_appearances) >= 11:
        ranked_starters = sorted(
            starter_appearances.values(),
            key=lambda it: (
                it["weighted_starts"],
                it["same_comp_starts"],
                it["starts"],
                it["fwd_starts"],
                it.get("frontline_starts", 0),
            ),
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
        synth_ace = _select_goal_proven_ace(ranked_starters)
        pxi = {
            "core_11": synth_core_11,
            "same_comp_regulars": same_comp_regulars,
            "same_comp_samples": same_comp_samples,
            "ace_striker": synth_ace,
            "sample_matches": past_lineup_samples,
        }
        if tid > 0:
            store.set_general(pxi_key, pxi)
    elif not (pxi.get("ace_striker") or {}).get("name") and (recent_goals_by_norm or season_goals_by_norm):
        fallback_ace = _select_goal_proven_ace([])
        if fallback_ace:
            pxi = dict(pxi)
            pxi["ace_striker"] = fallback_ace

    core_11_raw = pxi.get("core_11") or []
    core_norms = {
        _canon_pnorm(p.get("name") if isinstance(p, dict) else p)
        for p in core_11_raw
        if _canon_pnorm(p.get("name") if isinstance(p, dict) else p)
    }
    same_comp_norms = {
        _canon_pnorm(nm)
        for nm in (pxi.get("same_comp_regulars") or [])
        if _canon_pnorm(nm)
    }
    ace_info = pxi.get("ace_striker") if isinstance(pxi.get("ace_striker"), dict) else {}
    ace_name = str(ace_info.get("name") or "").strip()
    ace_norm = _canon_pnorm(ace_name)

    key_injuries_count = len(missing_norms & core_norms) if core_norms else 0
    if ace_norm and ace_norm in missing_norms:
        ace_missing = True

    core_pos_by_norm: Dict[str, str] = {}
    core_frontline_norms: set[str] = set()
    for cp in core_11_raw:
        if not isinstance(cp, dict):
            continue
        cnm_n = _canon_pnorm(cp.get("name"))
        if not cnm_n:
            continue
        st_app = starter_appearances.get(cnm_n) or {}
        sg_app = season_goals_by_norm.get(cnm_n) or {}
        c_pos = str(cp.get("pos") or st_app.get("pos") or sg_app.get("pos") or "").strip().upper()[:1]
        core_pos_by_norm[cnm_n] = c_pos
        if c_pos == "F" or int(st_app.get("frontline_starts") or 0) > 0:
            core_frontline_norms.add(cnm_n)

    core_gk_norms = {k for k, v in core_pos_by_norm.items() if v == "G"}
    core_def_norms = {k for k, v in core_pos_by_norm.items() if v == "D"}
    gk_key_missing = bool(core_gk_norms & missing_norms)
    def_key_missing_count = len(core_def_norms & missing_norms)
    att_key_missing_count = len(core_frontline_norms & missing_norms)

    distinct_scorers_recent = sum(1 for v in recent_goals_by_norm.values() if int(v.get("goals") or 0) >= 1)
    if distinct_scorers_recent == 0 and season_goals_by_norm:
        distinct_scorers_recent = sum(1 for v in season_goals_by_norm.values() if int(v.get("goals") or 0) >= 2)
    ace_recent_goals = int((recent_goals_by_norm.get(ace_norm) or {}).get("goals") or 0) if ace_norm else 0
    ace_season_goals = int((season_goals_by_norm.get(ace_norm) or {}).get("goals") or 0) if ace_norm else 0
    tot_recent_tracked_g = sum(int(v.get("goals") or 0) for v in recent_goals_by_norm.values())
    tot_season_tracked_g = sum(int(v.get("goals") or 0) for v in season_goals_by_norm.values())
    if ace_norm and tot_recent_tracked_g >= 3 and ace_recent_goals > 0:
        ace_goal_share: Optional[float] = round(ace_recent_goals / tot_recent_tracked_g, 2)
    elif ace_norm and tot_season_tracked_g >= 4 and ace_season_goals > 0:
        ace_goal_share = round(ace_season_goals / tot_season_tracked_g, 2)
    else:
        ace_goal_share = None

    other_season_max_g = max(
        [int(v.get("goals") or 0) for k, v in season_goals_by_norm.items() if k != ace_norm],
        default=0,
    )
    one_man_scoring_dependency = bool(
        ace_norm
        and (
            (tot_recent_tracked_g >= 4 and ace_recent_goals * 2 >= tot_recent_tracked_g and distinct_scorers_recent <= 3)
            or (ace_season_goals >= 6 and other_season_max_g <= 2 and distinct_scorers_recent <= 3)
        )
    )

    rotation_count: Optional[int] = None
    raw_lineup_diff: Optional[int] = None
    heavy_rotation = False
    moderate_rotation = False
    ace_starting: Optional[bool] = None
    rotation_context = "PREDICTED_XI"
    rotation_reason_ko = ""
    rotation_reason_short = ""

    if confirmed_xi:
        starter_norms = today_starter_norms
        if ace_norm:
            ace_starting = ace_norm in starter_norms
            ace_missing = not ace_starting
        if len(core_norms) >= 8:
            valid_reg_pool = (core_norms | same_comp_norms) if (today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM") and same_comp_norms) else core_norms
            if core_gk_norms and not ((core_gk_norms | (same_comp_norms & core_gk_norms)) & starter_norms):
                gk_key_missing = True
            def_key_missing_count = max(
                def_key_missing_count,
                len(core_def_norms - (starter_norms & valid_reg_pool)),
            )
            att_key_missing_count = max(
                att_key_missing_count,
                len(core_frontline_norms - (starter_norms & valid_reg_pool)),
            )

        if len(last_match_xi_norms) >= 11:
            raw_lineup_diff = max(0, 11 - len(starter_norms & last_match_xi_norms))

        if len(core_norms) >= 8:
            raw_core_diff = max(0, 11 - len(starter_norms & core_norms))
            if raw_lineup_diff is None:
                raw_lineup_diff = raw_core_diff

            # Genuine dual-squad competition regulars (`same_comp_norms` proven in earlier rounds of this competition)
            # count as legitimate starters; artificial `min(raw_core_diff, 2)` suppression when `same_comp_samples == 0` is REMOVED!
            if today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM") and same_comp_norms:
                valid_first_choice_norms = core_norms | same_comp_norms
                eff_rot = max(0, 11 - len(starter_norms & valid_first_choice_norms))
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

        if confirmed_formation:
            prev_fm = recent_formation
            if prev_fm and confirmed_formation != prev_fm:
                if primary_formation and confirmed_formation == primary_formation:
                    # Returning to the team's primary formation after a brief detour is NOT an experimental shift
                    formation_changed = False
                    tactical_shift_note = ""
                    shift_gf_delta = 0.0
                    shift_ga_delta = 0.0
                else:
                    base_fm = primary_formation or prev_fm
                    formation_changed = True
                    tactical_shift_note = f"당일선발 전술변화({base_fm}→{confirmed_formation})"
            recent_formation = confirmed_formation
            backline_type = (
                "3백"
                if recent_formation.startswith(("3-", "5-"))
                else ("4백" if recent_formation.startswith("4-") else backline_type)
            )

    # 5-D) Pre-Match Predicted Starting XI Synthesis (Formation-Matched 11 Players) & Lineup Power Retention
    exp_fm_for_xi = confirmed_formation if (confirmed_xi and confirmed_formation) else (recent_formation or primary_formation or "4-4-2")
    fm_digits_xi = [int(x) for x in re.findall(r"\d+", exp_fm_for_xi)]
    def_target_xi = fm_digits_xi[0] if (len(fm_digits_xi) >= 3 and 3 <= fm_digits_xi[0] <= 5) else 4
    att_target_xi = fm_digits_xi[-1] if (len(fm_digits_xi) >= 3 and 1 <= fm_digits_xi[-1] <= 4) else 2
    mid_target_xi = max(2, 10 - def_target_xi - att_target_xi)

    expected_xi_names: List[str] = []
    expected_xi_norms: set[str] = set()
    if confirmed_xi:
        expected_xi_names = list(starters_list[:11])
        expected_xi_norms = set(today_starter_norms)
    elif starter_appearances or sub_appearances:
        pool_by_norm: Dict[str, Dict[str, Any]] = {}
        for p_norm, st_it in starter_appearances.items():
            if p_norm in missing_norms:
                continue
            sg_pos = (season_goals_by_norm.get(p_norm) or {}).get("pos") or ""
            pool_by_norm[p_norm] = {
                "norm": p_norm,
                "name": st_it["name"],
                "pos": st_it.get("pos") or sg_pos or "M",
                "healthy": (0 if p_norm in quest_norms else 1),
                "weighted_starts": float(st_it.get("weighted_starts") or 0.0),
                "same_comp_starts": int(st_it.get("same_comp_starts") or 0),
                "starts": int(st_it.get("starts") or 0),
                "frontline": int(st_it.get("frontline_starts") or 0),
                "bench_apps": int((sub_appearances.get(p_norm) or {}).get("bench_apps") or 0),
            }
        for sb_norm, sb_it in sub_appearances.items():
            if sb_norm in missing_norms or sb_norm in pool_by_norm:
                continue
            sg_pos = (season_goals_by_norm.get(sb_norm) or {}).get("pos") or ""
            pool_by_norm[sb_norm] = {
                "norm": sb_norm,
                "name": sb_it["name"],
                "pos": sb_it.get("pos") or sg_pos or "M",
                "healthy": (0 if sb_norm in quest_norms else 1),
                "weighted_starts": 0.0,
                "same_comp_starts": 0,
                "starts": 0,
                "frontline": 0,
                "bench_apps": int(sb_it.get("bench_apps") or 0),
            }

        ranked_pool = sorted(
            pool_by_norm.values(),
            key=lambda c: (
                c["healthy"],
                c["weighted_starts"],
                c["same_comp_starts"],
                c["starts"],
                c["bench_apps"],
                int((recent_goals_by_norm.get(c["norm"]) or {}).get("goals") or 0),
            ),
            reverse=True,
        )

        def _pick_xi(cand_obj: Dict[str, Any]) -> None:
            expected_xi_norms.add(cand_obj["norm"])
            expected_xi_names.append(cand_obj["name"])

        for c in ranked_pool:
            if c["pos"] == "G":
                _pick_xi(c)
                break
        for c in ranked_pool:
            if len([n for n in expected_xi_norms if (pool_by_norm.get(n) or {}).get("pos") == "D"]) >= def_target_xi:
                break
            if c["norm"] not in expected_xi_norms and c["pos"] == "D":
                _pick_xi(c)
        att_picked = 0
        for c in ranked_pool:
            if att_picked >= att_target_xi:
                break
            if c["norm"] not in expected_xi_norms and (c["pos"] == "F" or c["frontline"] > 0):
                _pick_xi(c)
                att_picked += 1
        mid_picked = 0
        for c in ranked_pool:
            if mid_picked >= mid_target_xi or len(expected_xi_names) >= 11:
                break
            if c["norm"] not in expected_xi_norms and c["pos"] == "M":
                _pick_xi(c)
                mid_picked += 1
        for c in ranked_pool:
            if len(expected_xi_names) >= 11:
                break
            if c["norm"] not in expected_xi_norms and c["pos"] != "G":
                _pick_xi(c)

    predicted_xi_ready = bool(len(expected_xi_names) >= 11)
    valid_reg_xi_pool = (
        (core_norms | same_comp_norms)
        if (today_comp_cat in ("CONTINENTAL", "NATIONAL_TEAM") and same_comp_norms)
        else core_norms
    )
    if predicted_xi_ready and len(core_norms) >= 8:
        expected_core_starters_active: Optional[int] = len(expected_xi_norms & valid_reg_xi_pool)
        expected_missing_core_count = max(0, 11 - expected_core_starters_active)
    else:
        expected_core_starters_active = None
        expected_missing_core_count = key_injuries_count

    untested_backup_starters_count = (
        sum(
            1
            for n in expected_xi_norms
            if int((starter_appearances.get(n) or {}).get("starts") or 0) <= 1
        )
        if (predicted_xi_ready and past_lineup_samples >= 3)
        else 0
    )
    expected_xi_questionable_count = len(expected_xi_norms & quest_norms) if predicted_xi_ready else 0

    suspended_norms = {_canon_pnorm(nm) for nm in suspended_names if _canon_pnorm(nm)}
    suspended_count = len(suspended_names)
    key_suspended_count = len(suspended_norms & core_norms) if core_norms else 0

    yellow_trouble_names = [
        recent_yellows_by_norm[n]["name"]
        for n in (expected_xi_norms if predicted_xi_ready else core_norms)
        if int((recent_yellows_by_norm.get(n) or {}).get("yellows") or 0) >= 2
    ][:6]
    yellow_trouble_starters_count = len(yellow_trouble_names)

    expected_xi_recent_goals = sum(int((recent_goals_by_norm.get(n) or {}).get("goals") or 0) for n in expected_xi_norms)
    missing_recent_goals = sum(int((recent_goals_by_norm.get(n) or {}).get("goals") or 0) for n in missing_norms)
    expected_xi_season_goals = sum(int((season_goals_by_norm.get(n) or {}).get("goals") or 0) for n in expected_xi_norms)
    missing_season_goals = sum(int((season_goals_by_norm.get(n) or {}).get("goals") or 0) for n in missing_norms)

    # 5-E) Previous-Season Status (`season - 1`), `/teams/statistics` 15-Min Dynamics, Playmaker, Ratings & `/sidelined` Fresh-vs-Long-Term Absence Split
    prev_season_rank = _si(prev_dom_standings.get("rank"))
    prev_season_total_teams = _si(prev_dom_standings.get("total_teams")) if prev_season_rank else None
    prev_pl = _si(prev_dom_standings.get("played")) or 0
    prev_pts = _si(prev_dom_standings.get("points"))
    prev_gd = _si(prev_dom_standings.get("goals_diff"))
    prev_season_ppg = round(prev_pts / prev_pl, 2) if (prev_pl >= 10 and prev_pts is not None) else None
    prev_season_gd_pg = round(prev_gd / prev_pl, 2) if (prev_pl >= 10 and prev_gd is not None) else None

    ts_gf_tot = int(team_season_st.get("tot_gf_min") or 0)
    ts_ga_tot = int(team_season_st.get("tot_ga_min") or 0)
    early_15_gf_share = round(int(team_season_st["early_15_gf"]) / ts_gf_tot, 2) if ts_gf_tot >= 6 else None
    early_15_ga_share = round(int(team_season_st["early_15_ga"]) / ts_ga_tot, 2) if ts_ga_tot >= 6 else None
    late_76_gf_share = round(int(team_season_st["late_76_gf"]) / ts_gf_tot, 2) if ts_gf_tot >= 6 else None
    late_76_ga_share = round(int(team_season_st["late_76_ga"]) / ts_ga_tot, 2) if ts_ga_tot >= 6 else None
    season_sh_gf_share = round(int(team_season_st["sh_min_gf"]) / ts_gf_tot, 2) if ts_gf_tot >= 6 else None
    season_sh_ga_share = round(int(team_season_st["sh_min_ga"]) / ts_ga_tot, 2) if ts_ga_tot >= 6 else None
    season_main_formation = str(team_season_st.get("season_main_fm") or "")
    season_penalties_scored = int(team_season_st.get("pen_scored") or 0)
    season_penalties_missed = int(team_season_st.get("pen_missed") or 0)

    # Playmaker / Top Assist Creator Status (`/players/topassists` + recent match key passes/assists)
    pm_cands: List[Tuple[Tuple[float, ...], str, str, int]] = []
    active_squad_norms_pm = (
        set(starter_appearances.keys())
        | set(sub_appearances.keys())
        | set(player_perf_by_norm.keys())
        | set(recent_goals_by_norm.keys())
        | missing_norms
        | today_starter_norms
    )
    for pm_n in (set(season_assists_by_norm.keys()) | set(player_perf_by_norm.keys()) | set(recent_goals_by_norm.keys())):
        if pm_n not in active_squad_norms_pm:
            continue
        sa_it = season_assists_by_norm.get(pm_n) or {}
        pp_it = player_perf_by_norm.get(pm_n) or {}
        rg_it = recent_goals_by_norm.get(pm_n) or {}
        st_it = starter_appearances.get(pm_n) or {}
        sea_ast = int(sa_it.get("assists") or 0)
        rec_ast = int(rg_it.get("assists") or 0)
        rec_kp = int(pp_it.get("key_passes") or 0)
        sea_kp = int(sa_it.get("key_passes") or 0)
        if sea_ast <= 0 and rec_ast <= 0 and rec_kp < 4:
            continue
        nm_pm = str(sa_it.get("name") or pp_it.get("name") or rg_it.get("name") or st_it.get("name") or "").strip()
        if not nm_pm:
            continue
        pm_score = (
            float(sea_ast * 3 + rec_ast * 3 + min(rec_kp, 15)),
            float(sea_ast + rec_ast),
            float(max(rec_kp, sea_kp)),
            float(st_it.get("weighted_starts") or 0.0),
        )
        pm_cands.append((pm_score, pm_n, nm_pm, max(sea_ast, rec_ast)))
    pm_cands.sort(key=lambda x: x[0], reverse=True)
    top_playmaker_norm = pm_cands[0][1] if pm_cands else ""
    top_playmaker_name = pm_cands[0][2] if pm_cands else None
    top_playmaker_assists = pm_cands[0][3] if pm_cands else 0
    top_playmaker_missing = bool(
        top_playmaker_norm
        and (
            (confirmed_xi and top_playmaker_norm not in today_starter_norms)
            or (not confirmed_xi and top_playmaker_norm in missing_norms)
        )
    )

    # `/fixtures/players` XI Rating, Key-Pass Creation, Defensive Actions & Duel Win Rate
    xi_ratings_all: List[float] = []
    xi_kp_pg_sum = 0.0
    xi_def_pg_sum = 0.0
    for xn in expected_xi_norms:
        pp = player_perf_by_norm.get(xn)
        if not pp or pp["apps"] <= 0:
            continue
        if pp["ratings"]:
            xi_ratings_all.append(sum(pp["ratings"]) / len(pp["ratings"]))
        xi_kp_pg_sum += pp["key_passes"] / pp["apps"]
        xi_def_pg_sum += pp["def_actions"] / pp["apps"]

    miss_key_ratings: List[float] = []
    miss_kp_pg_sum = 0.0
    miss_def_pg_sum = 0.0
    for mn_k in missing_norms:
        pp_m = player_perf_by_norm.get(mn_k)
        is_reg_m = bool(mn_k in core_norms or int((starter_appearances.get(mn_k) or {}).get("starts") or 0) >= 2)
        if not pp_m or pp_m["apps"] <= 0:
            continue
        if is_reg_m and pp_m["ratings"]:
            miss_key_ratings.append(sum(pp_m["ratings"]) / len(pp_m["ratings"]))
        if is_reg_m:
            miss_kp_pg_sum += pp_m["key_passes"] / pp_m["apps"]
            miss_def_pg_sum += pp_m["def_actions"] / pp_m["apps"]

    tot_duels_team = sum(int(v["duels_tot"]) for v in player_perf_by_norm.values())
    won_duels_team = sum(int(v["duels_won"]) for v in player_perf_by_norm.values())
    tot_drib_team = sum(int(v["dribbles_won"]) for v in player_perf_by_norm.values())

    expected_xi_avg_rating = round(sum(xi_ratings_all) / len(xi_ratings_all), 2) if len(xi_ratings_all) >= 5 else None
    missing_key_avg_rating = round(sum(miss_key_ratings) / len(miss_key_ratings), 2) if miss_key_ratings else None
    expected_xi_key_passes_pg = round(xi_kp_pg_sum, 2) if player_stat_matches >= 2 else None
    missing_key_passes_pg = round(miss_kp_pg_sum, 2) if player_stat_matches >= 2 else None
    expected_xi_def_actions_pg = round(xi_def_pg_sum, 2) if player_stat_matches >= 2 else None
    missing_def_actions_pg = round(miss_def_pg_sum, 2) if player_stat_matches >= 2 else None
    team_duel_win_rate = round(won_duels_team / tot_duels_team, 3) if tot_duels_team >= 40 else None
    dribbles_won_pg = round(tot_drib_team / player_stat_matches, 2) if player_stat_matches >= 2 else None

    # `/sidelined` + Last-Appearance Date Split: Fresh Key Loss (<= 16 days) vs Adapted Long-Term Absence (>= 28 days / 0 recent starts)!
    ref_ko_ts = kickoff_ts or time.time()
    fresh_missing_names: List[str] = []
    long_term_missing_names: List[str] = []
    fresh_key_missing_count = 0
    long_term_absent_count = 0
    sidelined_calls = 0

    for mn_raw in missing_names:
        mn_cn = _canon_pnorm(mn_raw)
        if not mn_cn:
            continue
        st_rec = starter_appearances.get(mn_cn) or {}
        sb_rec = sub_appearances.get(mn_cn) or {}
        pp_rec = player_perf_by_norm.get(mn_cn) or {}
        last_seen_ts = max(
            float(st_rec.get("last_start_ts") or 0.0),
            float(sb_rec.get("last_seen_ts") or 0.0),
            float(pp_rec.get("last_played_ts") or 0.0),
        )
        days_since_played = ((ref_ko_ts - last_seen_ts) / 86400.0) if (last_seen_ts > 0.0 and ref_ko_ts > last_seen_ts) else None
        rec6_starts = int(st_rec.get("recent6_starts") or 0)
        is_important_p = bool(
            mn_cn in core_norms
            or mn_cn == ace_norm
            or mn_cn == top_playmaker_norm
            or rec6_starts >= 2
            or int((season_goals_by_norm.get(mn_cn) or {}).get("goals") or 0) >= 3
            or int((season_assists_by_norm.get(mn_cn) or {}).get("assists") or 0) >= 3
        )

        sidelined_days: Optional[int] = None
        cand_pid = missing_pid_by_norm.get(mn_cn) or int(pp_rec.get("id") or 0)
        if cand_pid > 0 and sidelined_calls < 5 and (is_important_p or days_since_played is None):
            sidelined_days = _resolve_player_sidelined_days(cand_pid, ref_ko_ts, store, client)
            sidelined_calls += 1

        eff_absent_days = float(sidelined_days) if sidelined_days is not None else days_since_played
        is_long_term_out = bool(
            (eff_absent_days is not None and eff_absent_days >= 25.0 and rec6_starts <= 1)
            or (eff_absent_days is None and past_lineup_samples >= 6 and int(st_rec.get("starts") or 0) == 0 and int(sb_rec.get("bench_apps") or 0) == 0)
        )
        is_fresh_out = bool(
            not is_long_term_out
            and (
                mn_cn in suspended_norms
                or (eff_absent_days is not None and eff_absent_days <= 16.0)
                or rec6_starts >= 3
            )
        )

        if is_long_term_out:
            long_term_absent_count += 1
            long_term_missing_names.append(mn_raw)
        elif is_fresh_out and is_important_p:
            fresh_key_missing_count += 1
            fresh_missing_names.append(mn_raw)

    return {
        "_formation_matchup_log": formation_matchup_log,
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
        "opp_tier_avg5": opp_tier_avg5,
        "opp_tier_avg10": opp_tier_avg10,
        "tough_opp_count5": tough_opp_count5,
        "tough_opp_count10": tough_opp_count10,
        "weak_opp_count5": weak_opp_count5,
        "weak_opp_count10": weak_opp_count10,
        "non_elite_matches": n_ne,
        "non_elite_gf_pg": non_elite_gf_pg,
        "non_elite_ga_pg": non_elite_ga_pg,
        "non_elite_ppg": non_elite_ppg,
        "non_elite_sot_for_pg": non_elite_sot_for_pg,
        "non_elite_sot_against_pg": non_elite_sot_against_pg,
        "non_elite_xg_for_pg": non_elite_xg_for_pg,
        "non_elite_xg_against_pg": non_elite_xg_against_pg,
        "vs_tough_matches": n_vt,
        "vs_tough_gf_pg": vs_tough_gf_pg,
        "vs_tough_ga_pg": vs_tough_ga_pg,
        "vs_tough_ppg": vs_tough_ppg,
        "vs_tough_sot_for_pg": vs_tough_sot_for_pg,
        "vs_tough_sot_against_pg": vs_tough_sot_against_pg,
        "vs_tough_xg_for_pg": vs_tough_xg_for_pg,
        "vs_tough_xg_against_pg": vs_tough_xg_against_pg,
        "ht_matches": n_ht,
        "first_half_gf_pg": first_half_gf_pg,
        "first_half_ga_pg": first_half_ga_pg,
        "second_half_gf_pg": second_half_gf_pg,
        "second_half_ga_pg": second_half_ga_pg,
        "ht_clean_sheet_rate": ht_clean_sheet_rate,
        "second_half_surge_cnt": second_half_surge_cnt,
        "second_half_collapse_cnt": second_half_collapse_cnt,
        "venue_stat_matches": venue_stat_matches,
        "venue_sot_for_pg": venue_sot_for_pg,
        "venue_sot_against_pg": venue_sot_against_pg,
        "venue_insidebox_for_pg": venue_insidebox_for_pg,
        "venue_xg_for_pg": venue_xg_for_pg,
        "venue_xg_against_pg": venue_xg_against_pg,
        "venue_matches": nv,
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
        "yellow_cards_pg": yellow_cards_pg,
        "offsides_pg": offsides_pg,
        "outsidebox_for_pg": outsidebox_for_pg,
        "outsidebox_against_pg": outsidebox_against_pg,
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
        "short_rest_fatigue": bool(
            rest_days is not None
            and (
                rest_days <= 3.9
                or (rest_days <= 4.4 and last_match_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP"))
                or (rest_days <= 4.3 and side == "away" and days_until_next is not None and days_until_next <= 4.3)
            )
        ),
        "days_until_next": days_until_next,
        "tight_next_schedule": bool(
            days_until_next is not None
            and (
                days_until_next <= 4.0
                or (days_until_next <= 4.6 and next_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP"))
            )
        ),
        "next_is_cup_or_intl": next_is_cup_or_intl,
        "next_league_name": next_league_name,
        "next_comp_category": next_comp_cat,
        "rank": st_rank,
        "total_teams": st_total if st_rank else None,
        "points": st_pts,
        "goals_diff": st_gd,
        "table_played": table_played,
        "pts_to_top_zone": pts_to_top_zone,
        "pts_above_danger_zone": pts_above_danger_zone,
        "season_played": season_played,
        "season_gf_pg": season_gf_pg,
        "season_ga_pg": season_ga_pg,
        "season_venue_played": season_venue_played,
        "season_venue_gf_pg": season_venue_gf_pg,
        "season_venue_ga_pg": season_venue_ga_pg,
        "season_venue_ppg": season_venue_ppg,
        "season_venue_win_rate": season_venue_win_rate,
        "season_venue_unbeaten_rate": season_venue_unbeaten_rate,
        "motivation": motivation,
        "injuries_count": inj_count,
        "questionable_count": questionable_count,
        "key_injuries_count": key_injuries_count,
        "gk_key_missing": gk_key_missing,
        "def_key_missing_count": def_key_missing_count,
        "att_key_missing_count": att_key_missing_count,
        "ace_name": ace_name or None,
        "ace_missing": ace_missing,
        "ace_recent_goals": ace_recent_goals,
        "ace_season_goals": ace_season_goals,
        "ace_goal_share": ace_goal_share,
        "distinct_scorers_recent": distinct_scorers_recent,
        "one_man_scoring_dependency": one_man_scoring_dependency,
        "venue_wins": venue_wins,
        "venue_draws": venue_draws,
        "venue_losses": venue_losses,
        "season_venue_wins": season_venue_wins,
        "season_venue_draws": season_venue_draws,
        "season_venue_losses": season_venue_losses,
        "suspended_count": suspended_count,
        "key_suspended_count": key_suspended_count,
        "suspended_names": suspended_names[:6],
        "yellow_trouble_starters_count": yellow_trouble_starters_count,
        "yellow_trouble_names": yellow_trouble_names,
        "predicted_xi_ready": predicted_xi_ready,
        "expected_formation": exp_fm_for_xi,
        "expected_xi_names": expected_xi_names[:11],
        "expected_core_starters_active": expected_core_starters_active,
        "expected_missing_core_count": expected_missing_core_count,
        "untested_backup_starters_count": untested_backup_starters_count,
        "expected_xi_questionable_count": expected_xi_questionable_count,
        "expected_xi_recent_goals": expected_xi_recent_goals,
        "missing_recent_goals": missing_recent_goals,
        "expected_xi_season_goals": expected_xi_season_goals,
        "missing_season_goals": missing_season_goals,
        "vs_opp_fm_target": "",
        "vs_opp_fm_family": "UNKNOWN",
        "vs_exact_fm_matches": 0,
        "vs_exact_fm_wins": 0,
        "vs_exact_fm_draws": 0,
        "vs_exact_fm_losses": 0,
        "vs_exact_fm_gf_pg": None,
        "vs_exact_fm_ga_pg": None,
        "vs_opp_shape_matches": 0,
        "vs_opp_shape_wins": 0,
        "vs_opp_shape_draws": 0,
        "vs_opp_shape_losses": 0,
        "vs_opp_shape_ppg": None,
        "vs_opp_shape_gf_pg": None,
        "vs_opp_shape_ga_pg": None,
        "vs_opp_shape_sot_for_pg": None,
        "vs_opp_shape_sot_against_pg": None,
        "vs_opp_shape_opp_tier": None,
        "pair_shape_matches": 0,
        "pair_shape_wins": 0,
        "pair_shape_draws": 0,
        "pair_shape_losses": 0,
        "pair_shape_ppg": None,
        "pair_shape_gf_pg": None,
        "pair_shape_ga_pg": None,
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
        "prev_season_rank": prev_season_rank,
        "prev_season_total_teams": prev_season_total_teams,
        "prev_season_ppg": prev_season_ppg,
        "prev_season_gd_pg": prev_season_gd_pg,
        "early_15_gf_share": early_15_gf_share,
        "early_15_ga_share": early_15_ga_share,
        "late_76_gf_share": late_76_gf_share,
        "late_76_ga_share": late_76_ga_share,
        "season_sh_gf_share": season_sh_gf_share,
        "season_sh_ga_share": season_sh_ga_share,
        "season_main_formation": season_main_formation,
        "season_penalties_scored": season_penalties_scored,
        "season_penalties_missed": season_penalties_missed,
        "half_stat_matches": half_stat_matches,
        "fh_sot_for_pg": fh_sot_for_pg,
        "sh_sot_for_pg": sh_sot_for_pg,
        "fh_sot_against_pg": fh_sot_against_pg,
        "sh_sot_against_pg": sh_sot_against_pg,
        "fh_xg_for_pg": fh_xg_for_pg,
        "sh_xg_for_pg": sh_xg_for_pg,
        "fh_xg_against_pg": fh_xg_against_pg,
        "sh_xg_against_pg": sh_xg_against_pg,
        "player_stat_matches": player_stat_matches,
        "expected_xi_avg_rating": expected_xi_avg_rating,
        "missing_key_avg_rating": missing_key_avg_rating,
        "expected_xi_key_passes_pg": expected_xi_key_passes_pg,
        "missing_key_passes_pg": missing_key_passes_pg,
        "expected_xi_def_actions_pg": expected_xi_def_actions_pg,
        "missing_def_actions_pg": missing_def_actions_pg,
        "team_duel_win_rate": team_duel_win_rate,
        "dribbles_won_pg": dribbles_won_pg,
        "top_playmaker_name": top_playmaker_name,
        "top_playmaker_assists": top_playmaker_assists,
        "top_playmaker_missing": top_playmaker_missing,
        "fresh_key_missing_count": fresh_key_missing_count,
        "long_term_absent_count": long_term_absent_count,
        "fresh_missing_names": fresh_missing_names[:6],
        "long_term_missing_names": long_term_missing_names[:6],
        "vs_peer_matches": n_vp,
        "vs_peer_wins": vs_peer_wins,
        "vs_peer_draws": vs_peer_draws,
        "vs_peer_losses": vs_peer_losses,
        "vs_peer_gf_pg": vs_peer_gf_pg,
        "vs_peer_ga_pg": vs_peer_ga_pg,
        "vs_peer_ppg": vs_peer_ppg,
        "vs_peer_sot_for_pg": vs_peer_sot_for_pg,
        "vs_peer_sot_against_pg": vs_peer_sot_against_pg,
        "vs_peer_xg_for_pg": vs_peer_xg_for_pg,
        "vs_peer_xg_against_pg": vs_peer_xg_against_pg,
        "vs_weak_matches": n_vw,
        "vs_weak_wins": vs_weak_wins,
        "vs_weak_gf_pg": vs_weak_gf_pg,
        "vs_weak_ga_pg": vs_weak_ga_pg,
        "vs_weak_ppg": vs_weak_ppg,
        "post_shift_matches": post_shift_matches,
        "post_shift_gf_pg": post_shift_gf_pg,
        "post_shift_ga_pg": post_shift_ga_pg,
        "post_shift_sot_pg": post_shift_sot_pg,
    }


# ---------------------------------------------------------------------------
# 5. Fixture Identity, Crest Pinpoint Search, Standings/Injuries & Master Dossier Builder
# ---------------------------------------------------------------------------
def _resolve_standings_pair(
    league_id: Optional[int],
    season: int,
    home_id: Optional[int],
    away_id: Optional[int],
    is_friendly_only: bool,
    store: RuntimeCacheStore,
    client: Optional[ApiSportsClient] = None,
    *,
    exact_season_only: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Resolve League / Continental League-Phase / Group standings + exact point-zone cutoffs (`top_zone_min_pts`, `danger_zone_max_pts`)."""
    if is_friendly_only or not league_id or not (home_id or away_id):
        return {}, {}

    lid = int(league_id)
    table_map: Optional[Dict[str, Dict[str, Any]]] = None
    seasons_to_try = (season,) if exact_season_only else (season, season - 1)
    for s_try in seasons_to_try:
        if s_try < 2019:
            continue
        ckey = f"standings_v22_{lid}_{s_try}"
        max_h = (24.0 * 30.0) if (exact_season_only or s_try < season) else 24.0
        cached_map = store.get_general(ckey, max_age_hours=max_h)
        if isinstance(cached_map, dict):
            if cached_map.get("_empty"):
                continue
            # Upgrade legacy cached standings rows that lack `top_zone_min_pts` if raw request cache is available
            sample_v = next((v for v in cached_map.values() if isinstance(v, dict)), None)
            if sample_v and "top_cutoff_rank" in sample_v and "home_played" in sample_v:
                table_map = cached_map
                break
            raw_check = store.get_request_cached("/standings", {"league": lid, "season": s_try})
            if not isinstance(raw_check, list):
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
                    if not isinstance(group_rows, list) or not group_rows:
                        continue
                    tot_t = len(group_rows)
                    pos_pts: List[int] = []
                    pos_ranks: List[int] = []
                    rel_pts: List[int] = []
                    rel_ranks: List[int] = []
                    pts_by_rk: Dict[int, int] = {}

                    for r in group_rows:
                        if not isinstance(r, dict):
                            continue
                        rk_i = _si(r.get("rank"))
                        pt_i = _si(r.get("points"))
                        ds_i = str(r.get("description") or "").casefold()
                        if rk_i is not None and pt_i is not None:
                            pts_by_rk[rk_i] = pt_i
                            if (
                                any(
                                    k in ds_i
                                    for k in (
                                        "champion", "promot", "play-off", "playoff", "play offs",
                                        "1/8", "1/16", "quarter", "semi", "next round", "knockout",
                                        "europa", "conference", "libertadores", "sudamericana", "afc", "final",
                                    )
                                )
                                and "relegat" not in ds_i
                                and "eliminat" not in ds_i
                            ):
                                pos_pts.append(pt_i)
                                pos_ranks.append(rk_i)
                            if "relegat" in ds_i:
                                rel_pts.append(pt_i)
                                rel_ranks.append(rk_i)

                    fallback_top_rk = max(1, min(3, tot_t // 4)) if tot_t < 28 else 24
                    fallback_rel_rk = max(2, tot_t - max(1, tot_t // 6) + 1)
                    top_cutoff_rk = max(pos_ranks) if pos_ranks else fallback_top_rk
                    releg_start_rk = min(rel_ranks) if rel_ranks else fallback_rel_rk

                    top_zone_min_pts = (
                        min(pos_pts)
                        if pos_pts
                        else pts_by_rk.get(top_cutoff_rk, min(pts_by_rk.values()) if pts_by_rk else None)
                    )
                    danger_zone_max_pts = (
                        max(rel_pts)
                        if rel_pts
                        else pts_by_rk.get(releg_start_rk, min(pts_by_rk.values()) if pts_by_rk else None)
                    )

                    for r in group_rows:
                        if not isinstance(r, dict):
                            continue
                        t_id = _si((r.get("team") or {}).get("id"))
                        rk = _si(r.get("rank"))
                        if t_id and rk:
                            all_blk = r.get("all") if isinstance(r.get("all"), dict) else {}
                            all_gls = all_blk.get("goals") if isinstance(all_blk.get("goals"), dict) else {}
                            hm_blk = r.get("home") if isinstance(r.get("home"), dict) else {}
                            hm_gls = hm_blk.get("goals") if isinstance(hm_blk.get("goals"), dict) else {}
                            aw_blk = r.get("away") if isinstance(r.get("away"), dict) else {}
                            aw_gls = aw_blk.get("goals") if isinstance(aw_blk.get("goals"), dict) else {}
                            parsed_map[str(t_id)] = {
                                "rank": rk,
                                "total_teams": tot_t,
                                "points": _si(r.get("points")),
                                "goals_diff": _si(r.get("goalsDiff")),
                                "played": _si(all_blk.get("played")),
                                "win": _si(all_blk.get("win")),
                                "draw": _si(all_blk.get("draw")),
                                "lose": _si(all_blk.get("lose")),
                                "gf": _si(all_gls.get("for")),
                                "ga": _si(all_gls.get("against")),
                                "home_played": _si(hm_blk.get("played")),
                                "home_win": _si(hm_blk.get("win")),
                                "home_draw": _si(hm_blk.get("draw")),
                                "home_lose": _si(hm_blk.get("lose")),
                                "home_gf": _si(hm_gls.get("for")),
                                "home_ga": _si(hm_gls.get("against")),
                                "away_played": _si(aw_blk.get("played")),
                                "away_win": _si(aw_blk.get("win")),
                                "away_draw": _si(aw_blk.get("draw")),
                                "away_lose": _si(aw_blk.get("lose")),
                                "away_gf": _si(aw_gls.get("for")),
                                "away_ga": _si(aw_gls.get("against")),
                                "description": str(r.get("description") or ""),
                                "form": str(r.get("form") or ""),
                                "league_id": lid,
                                "top_cutoff_rank": top_cutoff_rk,
                                "releg_start_rank": releg_start_rk,
                                "top_zone_min_pts": top_zone_min_pts,
                                "danger_zone_max_pts": danger_zone_max_pts,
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
            pid_inj = _si(pl.get("id"), 0) or 0
            nm = str(pl.get("name") or "").strip()
            tp = str(pl.get("type") or "").strip()
            rsn = str(pl.get("reason") or "").strip()
            if not nm:
                continue
            tp_low = tp.casefold()
            is_questionable = ("questionable" in tp_low or "doubtful" in tp_low) and "missing" not in tp_low
            rec_item: Dict[str, Any] = {"id": pid_inj, "name": nm, "type": tp, "reason": rsn}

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
    *,
    purpose: str = "analysis",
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
        rows = client.request("/teams", {"search": query}, purpose=purpose, ttl_override=86400)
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
    *,
    purpose: str = "analysis",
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
    api_league_name = str(cached_ident.get("api_league_name") or "").strip()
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
                fetched_bd = client.request("/fixtures", {"date": dk}, purpose=purpose, ttl_override=21600)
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
            api_league_name = str(lg_w.get("name") or api_league_name or "").strip()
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
                "api_league_name": api_league_name,
                "season": season,
                "referee": board_referee,
                "venue": board_venue,
                "home_logo": api_h_logo,
                "away_logo": api_a_logo,
            })

    # Pinpoint `/teams?search=` fallback if any non-national club still lacks ID/logo (prevents soccerball icon!)
    if hid <= 0 and not h_stat.get("is_national"):
        sr_h = _search_team_via_api(home_ko, h_stat["english_name"], league_ko, store, client, purpose=purpose)
        if sr_h and sr_h.get("id"):
            hid = int(sr_h["id"])
            api_h_logo = str(sr_h.get("logo") or api_h_logo or "")
    if aid <= 0 and not a_stat.get("is_national"):
        sr_a = _search_team_via_api(away_ko, a_stat["english_name"], league_ko, store, client, purpose=purpose)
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
                "api_league_name": api_league_name,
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
        "api_league_name": api_league_name,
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
            rec_tot = rec_hw = rec_dr = rec_aw = 0
            sv_tot = sv_hw = sv_dr = sv_aw = 0
            sv_hg_sum = sv_ag_sum = 0
            u25_cnt = o25_cnt = cs_h_cnt = cs_a_cnt = 0
            ref_h2h_ts = kickoff_ts or time.time()

            for m in norm_h2h:
                hg, ag = m["home_goals"], m["away_goals"]
                is_same_host = bool(m["home_id"] == hid)
                cur_h_g = hg if is_same_host else ag
                cur_a_g = ag if is_same_host else hg
                m_tot_g = cur_h_g + cur_a_g
                tot_g += m_tot_g
                if m_tot_g <= 2:
                    u25_cnt += 1
                else:
                    o25_cnt += 1
                if cur_a_g == 0:
                    cs_h_cnt += 1
                if cur_h_g == 0:
                    cs_a_cnt += 1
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

                m_ts = float(m.get("timestamp") or 0.0)
                if m_ts <= 0.0 or (ref_h2h_ts - m_ts) <= 1280.0 * 86400.0:
                    rec_tot += 1
                    if cur_h_g > cur_a_g:
                        rec_hw += 1
                    elif cur_a_g > cur_h_g:
                        rec_aw += 1
                    else:
                        rec_dr += 1

                if is_same_host:
                    sv_tot += 1
                    sv_hg_sum += cur_h_g
                    sv_ag_sum += cur_a_g
                    if cur_h_g > cur_a_g:
                        sv_hw += 1
                    elif cur_a_g > cur_h_g:
                        sv_aw += 1
                    else:
                        sv_dr += 1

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
                "recent_total": rec_tot,
                "recent_home_wins": rec_hw,
                "recent_draws": rec_dr,
                "recent_away_wins": rec_aw,
                "same_venue_total": sv_tot,
                "same_venue_home_wins": sv_hw,
                "same_venue_draws": sv_dr,
                "same_venue_away_wins": sv_aw,
                "same_venue_home_gf_pg": round(sv_hg_sum / sv_tot, 2) if sv_tot > 0 else None,
                "same_venue_away_gf_pg": round(sv_ag_sum / sv_tot, 2) if sv_tot > 0 else None,
                "avg_goals": round(tot_g / n, 2),
                "btts_rate": round(btts / n, 2),
                "under25_rate": round(u25_cnt / n, 2),
                "over25_rate": round(o25_cnt / n, 2),
                "home_clean_sheet_rate": round(cs_h_cnt / n, 2),
                "away_clean_sheet_rate": round(cs_a_cnt / n, 2),
                "last_score_for_current_pair": f"{lh_g}:{la_g}",
                "days_since_last_h2h": days_ago,
                "immediate_rematch": bool(days_ago is not None and 0 < days_ago <= 14.0),
            }
    return {"available": False, "total": 0}


def _attach_opponent_formation_matchup(own_prof: Dict[str, Any], opp_fm: str) -> None:
    """Cross-match `own_prof`'s past formation battle log against today's opponent formation (`opp_fm`) with ZERO extra API calls."""
    log_rows: List[Dict[str, Any]] = list(own_prof.pop("_formation_matchup_log", []) or [])
    clean_opp_fm = str(opp_fm or "").strip()
    opp_fam = _classify_formation_family(clean_opp_fm)
    own_fm_today = str(own_prof.get("expected_formation") or own_prof.get("recent_formation") or own_prof.get("primary_formation") or "").strip()
    own_fam_today = _classify_formation_family(own_fm_today)

    own_prof["vs_opp_fm_target"] = clean_opp_fm
    own_prof["vs_opp_fm_family"] = opp_fam
    if not log_rows or opp_fam == "UNKNOWN":
        return

    exact_rows = [r for r in log_rows if clean_opp_fm and r.get("opp_fm") == clean_opp_fm]
    if exact_rows:
        n_ex = len(exact_rows)
        own_prof["vs_exact_fm_matches"] = n_ex
        own_prof["vs_exact_fm_wins"] = sum(1 for r in exact_rows if r["gf"] > r["ga"])
        own_prof["vs_exact_fm_draws"] = sum(1 for r in exact_rows if r["gf"] == r["ga"])
        own_prof["vs_exact_fm_losses"] = sum(1 for r in exact_rows if r["gf"] < r["ga"])
        own_prof["vs_exact_fm_gf_pg"] = round(sum(r["gf"] for r in exact_rows) / n_ex, 2)
        own_prof["vs_exact_fm_ga_pg"] = round(sum(r["ga"] for r in exact_rows) / n_ex, 2)

    shape_rows = [r for r in log_rows if r.get("opp_family") == opp_fam]
    if shape_rows:
        n_sh = len(shape_rows)
        sot_f_vals = [float(r["sot_for"]) for r in shape_rows if r.get("sot_for") is not None]
        sot_a_vals = [float(r["sot_against"]) for r in shape_rows if r.get("sot_against") is not None]
        tier_vals = [float(r["opp_tier"]) for r in shape_rows if r.get("opp_tier") is not None]
        own_prof["vs_opp_shape_matches"] = n_sh
        own_prof["vs_opp_shape_wins"] = sum(1 for r in shape_rows if r["gf"] > r["ga"])
        own_prof["vs_opp_shape_draws"] = sum(1 for r in shape_rows if r["gf"] == r["ga"])
        own_prof["vs_opp_shape_losses"] = sum(1 for r in shape_rows if r["gf"] < r["ga"])
        own_prof["vs_opp_shape_ppg"] = round(sum(r["pts"] for r in shape_rows) / n_sh, 2)
        own_prof["vs_opp_shape_gf_pg"] = round(sum(r["gf"] for r in shape_rows) / n_sh, 2)
        own_prof["vs_opp_shape_ga_pg"] = round(sum(r["ga"] for r in shape_rows) / n_sh, 2)
        own_prof["vs_opp_shape_sot_for_pg"] = round(sum(sot_f_vals) / len(sot_f_vals), 2) if sot_f_vals else None
        own_prof["vs_opp_shape_sot_against_pg"] = round(sum(sot_a_vals) / len(sot_a_vals), 2) if sot_a_vals else None
        own_prof["vs_opp_shape_opp_tier"] = round(sum(tier_vals) / len(tier_vals), 3) if tier_vals else None

    if own_fam_today != "UNKNOWN":
        pair_rows = [r for r in shape_rows if r.get("own_family") == own_fam_today]
        if pair_rows:
            n_pr = len(pair_rows)
            own_prof["pair_shape_matches"] = n_pr
            own_prof["pair_shape_wins"] = sum(1 for r in pair_rows if r["gf"] > r["ga"])
            own_prof["pair_shape_draws"] = sum(1 for r in pair_rows if r["gf"] == r["ga"])
            own_prof["pair_shape_losses"] = sum(1 for r in pair_rows if r["gf"] < r["ga"])
            own_prof["pair_shape_ppg"] = round(sum(r["pts"] for r in pair_rows) / n_pr, 2)
            own_prof["pair_shape_gf_pg"] = round(sum(r["gf"] for r in pair_rows) / n_pr, 2)
            own_prof["pair_shape_ga_pg"] = round(sum(r["ga"] for r in pair_rows) / n_pr, 2)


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
        # Mode B — 24h Same-Day Full-Depth Priority + Surplus Next-Day Expansion Guard:
        # - Reserve `1,500` calls strictly for 15s Live Scores, Settlement & Confirmed XI watchers.
        # - Every match kicking off within 24h (`hrs_to_ko <= 24.5`) and Toto 14 receives 100% full API depth all the way down to `1,500`.
        # - Matches >24.5h away are analyzed in full when remaining quota has surplus (`> 3,500`), and deferred on heavy weekend slates (`<= 3,500`).
        eff_client = client
        hrs_to_ko = 12.0
        deferred_by_sameday_priority = False
        if client is not None and client.allow_network:
            raw_ko_ts = parse_kst_timestamp(match.get("match_time") or match.get("time"))
            hrs_to_ko = ((raw_ko_ts - time.time()) / 3600.0) if raw_ko_ts is not None else 12.0
            is_toto14_item = str(match.get("id") or "").startswith("G011_") or bool(match.get("toto_match_id"))
            q_rem = client.get_quota_status()["remaining"]
            live_vault = _effective_live_reserve_vault()
            sameday_surplus_gate = max(live_vault + 2000, 3500)
            if q_rem <= live_vault:
                eff_client = None
            elif hrs_to_ko > 24.5 and not is_toto14_item and q_rem <= sameday_surplus_gate:
                eff_client = None
                deferred_by_sameday_priority = True

        ident_client = (
            client
            if (eff_client is None and client is not None and client.allow_network and hrs_to_ko <= 36.0)
            else eff_client
        )
        ident_purpose = "lineup" if (eff_client is None and ident_client is not None) else "analysis"
        ident = resolve_fixture_identity(
            match, st, client=ident_client, smart_map=smart_map, purpose=ident_purpose
        )
        fid = ident["fixture_id"]
        hid = ident["home_id"]
        aid = ident["away_id"]
        lid = ident["league_id"]
        api_league_nm = str(ident.get("api_league_name") or "").strip()
        season = ident["season"]
        kts = ident["kickoff_ts"]
        home_ko = str(match.get("home") or "").strip()
        away_ko = str(match.get("away") or "").strip()
        league_ko = str(match.get("league") or "축구").strip()
        eff_comp_label = f"{league_ko} {api_league_nm}".strip() if api_league_nm else league_ko
        comp_category = classify_competition_type(lid, eff_comp_label)
        is_cup_intl = bool(comp_category != "DOMESTIC_LEAGUE")

        home_st, away_st = _resolve_standings_pair(
            lid, season, hid, aid, (comp_category == "FRIENDLY"), st, client=eff_client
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
                            subs_live = [
                                {
                                    "name": str((p.get("player") or {}).get("name") or "").strip(),
                                    "position": str((p.get("player") or {}).get("pos") or "").strip(),
                                }
                                for p in (lr.get("substitutes") or [])
                                if (p.get("player") or {}).get("name")
                            ]
                            built_lu[str(t_id)] = [x["name"] for x in sxi]
                            built_lu["details"][str(t_id)] = {
                                "formation": str(lr.get("formation") or "").strip(),
                                "start_xi": sxi,
                                "substitutes": subs_live,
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
            league_name=eff_comp_label,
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
            league_name=eff_comp_label,
            league_id=lid,
            kickoff_ts=kts,
            standings_side=away_st,
            injuries_side=away_inj,
            official_lineups=lu_ev,
            store=st,
            client=eff_client,
            season=season,
        )

        home_exp_fm = str(home_prof.get("expected_formation") or home_prof.get("recent_formation") or home_prof.get("primary_formation") or "")
        away_exp_fm = str(away_prof.get("expected_formation") or away_prof.get("recent_formation") or away_prof.get("primary_formation") or "")
        _attach_opponent_formation_matchup(home_prof, away_exp_fm)
        _attach_opponent_formation_matchup(away_prof, home_exp_fm)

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
        env_in = match.get("environment") if isinstance(match.get("environment"), dict) else {}
        cached_weather_obj = st.get_general(f"weather_v22_{fid}", max_age_hours=6.0) if fid else None
        cached_weather_str = (
            str(cached_weather_obj.get("weather") or "").strip()
            if isinstance(cached_weather_obj, dict)
            else str(cached_weather_obj or "").strip()
        )
        weather = str(
            match.get("weather")
            or match.get("weather_desc")
            or match.get("weather_ko")
            or env_in.get("weather")
            or cached_weather_str
            or ""
        ).strip()
        w_low = weather.casefold()
        bad_weather = bool(
            any(
                w in w_low
                for w in (
                    "heavy rain", "downpour", "torrential", "snow", "blizzard",
                    "storm", "thunder", "gale", "strong wind", "waterlogged",
                    "폭우", "호우", "장대비", "폭설", "강설", "눈보라", "강풍", "태풍", "뇌우", "악천후",
                )
            )
            and "light rain" not in w_low
            and "약한 비" not in w_low
        )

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
            data_reason = (
                "당일(24시간 내) 경기 우선 심층분석 가동 중 — 킥오프 24시간 전 자동 풀데이터 오픈됩니다."
                if deferred_by_sameday_priority
                else "해외 API 팀 매핑 및 양 팀 최근 전적·실전 스탯 수집 대기 중입니다."
            )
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
            pred_alerts: List[str] = []
            for tm_nm, prof_s in ((home_ko, home_prof), (away_ko, away_prof)):
                fresh_c = int(prof_s.get("fresh_key_missing_count") or 0)
                miss_core = int(prof_s.get("expected_missing_core_count") or 0)
                susp_c = int(prof_s.get("key_suspended_count") or 0)
                if fresh_c >= 2 or (miss_core >= 3 and fresh_c >= 1) or susp_c >= 1:
                    cnt_show = fresh_c if fresh_c >= 2 else max(fresh_c, miss_core)
                    s_tag = f"·징계{susp_c}" if susp_c > 0 else ""
                    pred_alerts.append(f"{tm_nm} 핵심{cnt_show}명이탈{s_tag}")
            if pred_alerts:
                lu_badge = f"🔮 예상베스트11 · {'/'.join(pred_alerts)}"
            else:
                lu_badge = "🔮 예상베스트11·심층 분석"

        return {
            "fixture_id": fid,
            "match_id": str(match.get("id") or ""),
            "home_ko": home_ko,
            "away_ko": away_ko,
            "league_ko": league_ko,
            "api_league_name": api_league_nm,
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

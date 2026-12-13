# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Basketball Real-Stats, Pace/Quarter/Fatigue & Overseas Odds Collector (`basketball_stats.py`).

Fully Isolated from Soccer Cache & Quota (`basketball_cache.db`, `basketball_api_quota.json`, `basketball_smart_mapping.json`):
- Enforces API-SPORTS Basketball (`v1.basketball.api-sports.io`) daily 7,500-call quota guard:
  * Immediately halts pre-game deep stat/odds polling whenever `provider_remaining <= 1500` OR `local_used >= 6000`,
    reserving remaining calls strictly for 15-second live quarter score updates.
  * Caches empty responses (`[]`) with separate negative-cache TTLs (45m for recent <48h delayed boxscores,
    7d for older unprovided leagues, differential TTL for `/odds`) so empty responses NEVER leak calls or poison stats for 365d.
  * Permanently caches non-empty finished historical games (`FT` / `AOT`) team & player boxscores (`365 days`).
  * Skips deep pre-game/odds polling on sale-blocked, already-started, and finished fixtures.
  * Applies kickoff-distance differential refresh intervals for `/odds` (>12h: 6h, 3~12h: 3h, 1~3h: 45m, <=60m: 15m).
- Extracts full 5-step basketball causal factors:
  * Multi-season domestic + cup/international game history (`NBA Cup` <-> `NBA`, `EASL` <-> domestic leagues).
  * Quarter-by-quarter scoring (`Q1~Q4`, 1st-half pace, 4th-quarter clutch margin, overtime rate).
  * Score-verified 2PT-split vs Total-FG boxscore reconstruction so KBL/WKBL/EASL/NBA possessions & OffRtg/DefRtg never drop.
  * True schedule compression windows (`B2B <=31h`, `Road B2B`, `3-in-4 <=82h`, `4-in-6 <=130h`, both-side OT fatigue).
  * NBA starter/bench scoring depth, core ace availability & heavy-minute load, standings motivation, H2H, and overseas spread/total movement.
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

import config
from config import KST, WORK_DIR, normalize_alias_key
from market_collector import atomic_write_json, parse_kst_kickoff, parse_kst_timestamp, read_json_safe

BASKETBALL_API_BASE: str = "https://v1.basketball.api-sports.io"
BASKETBALL_CACHE_DB_PATH: Path = WORK_DIR / "basketball_cache.db"
BASKETBALL_QUOTA_PATH: Path = WORK_DIR / "basketball_api_quota.json"
BASKETBALL_SMART_MAP_PATH: Path = WORK_DIR / "basketball_smart_mapping.json"
BASKETBALL_CLEAN_SLATE_VERSION: str = "dj_pure_basketball_v43"
BASKETBALL_CLEAN_SLATE_MARKER: Path = WORK_DIR / ".dj_basketball_clean_slate_version"

BASKETBALL_DAILY_LIMIT: int = 7500
BASKETBALL_RESERVE_FLOOR: int = 1500
BASKETBALL_LOCAL_PREGAME_CAP: int = BASKETBALL_DAILY_LIMIT - BASKETBALL_RESERVE_FLOOR  # 6000

FINISHED_STATUSES = {"FT", "AOT", "AET"}
LIVE_STATUSES = {"Q1", "Q2", "Q3", "Q4", "OT", "OT1", "OT2", "OT3", "BT", "HT"}
SKIP_PAST_STATUSES = {"CANC", "POST", "PST", "SUSP", "ABD", "AWD", "WO", "VOID"}

# Parent domestic league mapping for cup / continental competitions
PARENT_DOMESTIC_LEAGUE: Dict[int, int] = {
    422: 12,  # NBA Cup -> NBA Regular Season
}

# League tier & regulation profile (used for cross-league cup/EASL calibration & pace scaling)
LEAGUE_META_BY_ID: Dict[int, Dict[str, Any]] = {
    12: {"name_ko": "NBA", "tier": 0.98, "minutes": 48, "std_total": 226.5, "comp_cat": "DOMESTIC_LEAGUE"},
    422: {"name_ko": "NBA컵", "tier": 0.98, "minutes": 48, "std_total": 224.5, "comp_cat": "DOMESTIC_CUP"},
    20: {"name_ko": "NBA-G리그", "tier": 0.72, "minutes": 48, "std_total": 222.5, "comp_cat": "DOMESTIC_LEAGUE"},
    120: {"name_ko": "유로리그", "tier": 0.88, "minutes": 40, "std_total": 164.5, "comp_cat": "CONTINENTAL"},
    194: {"name_ko": "유로컵", "tier": 0.82, "minutes": 40, "std_total": 166.5, "comp_cat": "CONTINENTAL"},
    117: {"name_ko": "스페인ACB", "tier": 0.84, "minutes": 40, "std_total": 167.5, "comp_cat": "DOMESTIC_LEAGUE"},
    2: {"name_ko": "호주NBL", "tier": 0.78, "minutes": 40, "std_total": 178.5, "comp_cat": "DOMESTIC_LEAGUE"},
    91: {"name_ko": "KBL", "tier": 0.70, "minutes": 40, "std_total": 159.5, "comp_cat": "DOMESTIC_LEAGUE"},
    92: {"name_ko": "WKBL", "tier": 0.62, "minutes": 40, "std_total": 131.5, "comp_cat": "DOMESTIC_LEAGUE"},
    386: {"name_ko": "남농EASL", "tier": 0.72, "minutes": 40, "std_total": 165.5, "comp_cat": "CONTINENTAL"},
    55: {"name_ko": "일본B리그", "tier": 0.72, "minutes": 40, "std_total": 161.5, "comp_cat": "DOMESTIC_LEAGUE"},
}

# Exact Betman / Wisetoto Korean -> API-SPORTS English team aliases (synced 1:1 with `config.BASKETBALL_TEAM_NAME_MAP`)
BASKETBALL_TEAM_ALIASES: Dict[str, List[str]] = {
    # NBA (30 Teams)
    "애틀호크": ["Atlanta Hawks"],
    "애틀랜타": ["Atlanta Hawks"],
    "보스셀틱": ["Boston Celtics"],
    "보스턴": ["Boston Celtics"],
    "브루네츠": ["Brooklyn Nets"],
    "브루클린": ["Brooklyn Nets"],
    "샬럿호네": ["Charlotte Hornets"],
    "샬럿": ["Charlotte Hornets"],
    "시카불스": ["Chicago Bulls"],
    "시카고": ["Chicago Bulls"],
    "클리캐벌": ["Cleveland Cavaliers"],
    "클리블랜": ["Cleveland Cavaliers"],
    "클리블랜드": ["Cleveland Cavaliers"],
    "댈러매버": ["Dallas Mavericks"],
    "댈러스": ["Dallas Mavericks"],
    "덴버너기": ["Denver Nuggets"],
    "덴버너게": ["Denver Nuggets"],
    "덴버너겟": ["Denver Nuggets"],
    "덴버": ["Denver Nuggets"],
    "디트피스": ["Detroit Pistons"],
    "디트로이": ["Detroit Pistons"],
    "디트로이트": ["Detroit Pistons"],
    "골든워리": ["Golden State Warriors"],
    "골든스테": ["Golden State Warriors"],
    "골든스테이트": ["Golden State Warriors"],
    "휴스로키": ["Houston Rockets"],
    "휴스로케": ["Houston Rockets"],
    "휴스로켓": ["Houston Rockets"],
    "휴스턴": ["Houston Rockets"],
    "인디페이": ["Indiana Pacers"],
    "인디애나": ["Indiana Pacers"],
    "la클리퍼": ["Los Angeles Clippers", "LA Clippers"],
    "클리퍼스": ["Los Angeles Clippers", "LA Clippers"],
    "la레이커": ["Los Angeles Lakers", "LA Lakers"],
    "레이커스": ["Los Angeles Lakers", "LA Lakers"],
    "멤피그리": ["Memphis Grizzlies"],
    "멤피스": ["Memphis Grizzlies"],
    "마이히트": ["Miami Heat"],
    "마이애미": ["Miami Heat"],
    "밀워벅스": ["Milwaukee Bucks"],
    "밀워키": ["Milwaukee Bucks"],
    "미네울브": ["Minnesota Timberwolves"],
    "미네소타": ["Minnesota Timberwolves"],
    "뉴올펠리": ["New Orleans Pelicans"],
    "뉴올리언": ["New Orleans Pelicans"],
    "뉴올리언스": ["New Orleans Pelicans"],
    "뉴욕닉스": ["New York Knicks"],
    "뉴욕": ["New York Knicks"],
    "오클썬더": ["Oklahoma City Thunder"],
    "오클라호": ["Oklahoma City Thunder"],
    "오클라호마": ["Oklahoma City Thunder"],
    "올랜매직": ["Orlando Magic"],
    "올랜도": ["Orlando Magic"],
    "필라세븐": ["Philadelphia 76ers"],
    "필라76s": ["Philadelphia 76ers"],
    "필라76": ["Philadelphia 76ers"],
    "필라델피": ["Philadelphia 76ers"],
    "필라델피아": ["Philadelphia 76ers"],
    "피닉선즈": ["Phoenix Suns"],
    "피닉스": ["Phoenix Suns"],
    "포틀트레": ["Portland Trail Blazers"],
    "포틀블레": ["Portland Trail Blazers"],
    "포틀랜드": ["Portland Trail Blazers"],
    "새크킹스": ["Sacramento Kings"],
    "새크라멘": ["Sacramento Kings"],
    "새크라멘토": ["Sacramento Kings"],
    "샌안스퍼": ["San Antonio Spurs"],
    "샌안토니": ["San Antonio Spurs"],
    "샌안토니오": ["San Antonio Spurs"],
    "토론랩터": ["Toronto Raptors"],
    "토론토": ["Toronto Raptors"],
    "유타재즈": ["Utah Jazz"],
    "유타": ["Utah Jazz"],
    "워싱위저": ["Washington Wizards"],
    "워싱턴": ["Washington Wizards"],
    # KBL (10 Teams)
    "서울삼성": ["Seoul Thunders", "Samsung Thunders", "Seoul Samsung Thunders"],
    "삼성썬더": ["Seoul Thunders", "Samsung Thunders", "Seoul Samsung Thunders"],
    "서울sk": ["Seoul Knights", "SK Knights", "Seoul SK Knights"],
    "sk나이츠": ["Seoul Knights", "SK Knights", "Seoul SK Knights"],
    "창원lg": ["Changwon Sakers", "LG Sakers", "Changwon LG Sakers"],
    "lg세이커": ["Changwon Sakers", "LG Sakers", "Changwon LG Sakers"],
    "울산모비": ["Mobis Phoebus", "Ulsan Mobis", "Hyundai Mobis", "Ulsan Hyundai Mobis Phoebus"],
    "현대모비": ["Mobis Phoebus", "Ulsan Mobis", "Ulsan Hyundai Mobis Phoebus"],
    "울산현대모비스": ["Mobis Phoebus", "Ulsan Mobis", "Ulsan Hyundai Mobis Phoebus"],
    "부산kcc": ["KCC Egis", "Busan KCC", "Busan KCC Egis"],
    "전주kcc": ["KCC Egis", "Busan KCC", "Busan KCC Egis"],
    "kcc이지": ["KCC Egis", "Busan KCC Egis"],
    "수원kt": ["Suwon KT", "KT Sonicboom", "Sonicboom", "Suwon KT Sonicboom"],
    "부산kt": ["Suwon KT", "KT Sonicboom", "Sonicboom"],
    "kt소닉붐": ["Suwon KT", "KT Sonicboom", "Sonicboom", "Suwon KT Sonicboom"],
    "원주db": ["Wonju DB", "DB Promy", "Wonju DB Promy"],
    "db프로미": ["Wonju DB", "DB Promy", "Wonju DB Promy"],
    "안양정관": ["Anyang JungKwanJang", "Anyang KGC", "JungKwanJang", "Anyang Jung Kwan Jang Red Boosters"],
    "안양정관장": ["Anyang JungKwanJang", "Anyang KGC", "JungKwanJang", "Anyang Jung Kwan Jang Red Boosters"],
    "안양kgc": ["Anyang JungKwanJang", "Anyang KGC"],
    "정관장": ["Anyang JungKwanJang", "JungKwanJang"],
    "고양소노": ["Goyang Sono", "Sono Skygunners", "Goyang Sono Skygunners", "Goyang Carrot", "Goyang Orion"],
    "소노스카": ["Goyang Sono", "Sono Skygunners", "Goyang Sono Skygunners"],
    "한국가스": ["Daegu Pegasus", "Korea Gas", "KOGAS Pegasus", "Daegu KOGAS Pegasus", "Pegasus"],
    "대구한국": ["Daegu Pegasus", "Korea Gas", "Daegu KOGAS Pegasus"],
    "대구한국가스": ["Daegu Pegasus", "Korea Gas", "Daegu KOGAS Pegasus"],
    "대구가스": ["Daegu Pegasus", "Korea Gas", "Daegu KOGAS Pegasus"],
    "가스공사": ["Daegu Pegasus", "Korea Gas", "Daegu KOGAS Pegasus"],
    # WKBL (6 Teams)
    "bnk썸": ["Busan BNK Sum W", "BNK Sum W", "BNK Sum", "Busan BNK Sum"],
    "부산bnk": ["Busan BNK Sum W", "BNK Sum W", "Busan BNK Sum"],
    "하나은행": ["Hana Bank W", "Bucheon Hana 1Q W", "Hana 1Q W", "Bucheon Hana Bank"],
    "하나원큐": ["Hana Bank W", "Bucheon Hana 1Q W", "Hana 1Q W", "Bucheon Hana Bank"],
    "부천하나": ["Hana Bank W", "Bucheon Hana 1Q W", "Bucheon Hana Bank"],
    "청주kb": ["KB Stars W", "Cheongju KB Stars W", "Cheongju KB Stars"],
    "kb스타즈": ["KB Stars W", "Cheongju KB Stars W", "Cheongju KB Stars"],
    "우리은행": ["Woori Wibee W", "Asan Woori Bank W", "Woori Bank W", "Asan Woori Bank Wibee"],
    "아산우리": ["Woori Wibee W", "Asan Woori Bank W", "Woori Bank W", "Asan Woori Bank Wibee"],
    "삼성생명": ["Samsung Blue Minx W", "Yongin Samsung W", "Samsung Life W", "Yongin Samsung Life Blueminx"],
    "용인삼성": ["Samsung Blue Minx W", "Yongin Samsung W", "Yongin Samsung Life Blueminx"],
    "신한은행": ["Shinhan S-Birds W", "Incheon Shinhan W", "Incheon Shinhan Bank S-Birds"],
    "인천신한": ["Shinhan S-Birds W", "Incheon Shinhan W", "Incheon Shinhan Bank S-Birds"],
    # EASL & B.League / Asian Clubs
    "알바도쿄": ["Alvark", "Alvark Tokyo"],
    "알바크도": ["Alvark", "Alvark Tokyo"],
    "류큐골든": ["Ryukyu", "Ryukyu Golden Kings"],
    "류큐": ["Ryukyu", "Ryukyu Golden Kings"],
    "아브라위": ["Abra Weavers", "Abra"],
    "아브라위버": ["Abra Weavers", "Abra"],
    "아브라위버스": ["Abra Weavers", "Abra"],
    "타이베푸": ["Fubon Braves", "Taipei Fubon Braves"],
    "푸본브레": ["Fubon Braves", "Taipei Fubon Braves"],
    "나가벨카": ["Nagasaki", "Nagasaki Velca"],
    "나가사키": ["Nagasaki", "Nagasaki Velca"],
    "치바제츠": ["Chiba Jets", "Chiba"],
    "우츠노미": ["Utsunomiya Brex", "Utsunomiya"],
    "히로시마": ["Hiroshima Dragonflies", "Hiroshima"],
    "히로시마d": ["Hiroshima Dragonflies", "Hiroshima"],
    "산엔네오": ["San-en NeoPhoenix", "San-en"],
    "가와사키": ["Kawasaki Brave Thunders", "Kawasaki"],
    "가와사키b": ["Kawasaki Brave Thunders", "Kawasaki"],
    "뉴타이베": ["New Taipei Kings"],
    "타오위안": ["Taoyuan Pilots", "Pauian Pilots", "Taoyuan Pauian Pilots"],
    "타오위안p": ["Taoyuan Pilots", "Pauian Pilots", "Taoyuan Pauian Pilots"],
    "메랄코볼": ["Meralco Bolts", "Meralco"],
    "산미구엘": ["San Miguel Beermen", "San Miguel"],
    "산미겔비": ["San Miguel Beermen", "San Miguel"],
    "히네브라": ["Barangay Ginebra", "Ginebra", "Barangay Ginebra San Miguel"],
    "지네브라": ["Barangay Ginebra", "Ginebra", "Barangay Ginebra San Miguel"],
    "홍콩이스": ["Hong Kong Eastern", "Eastern"],
    "마카오블": ["Macau Black Bears"],
}

_PROTECTED_MEMBER_PREFIXES: Tuple[str, ...] = ("users.db", "members.db")
_BK_LEGACY_JSON_NAMES: Tuple[str, ...] = (
    "basketball_dashboard.json",
    "basketball_dashboard_data.json",
    "basketball_manager_picks.json",
    "basketball_manager_investment_picks.json",
    "basketball_locks.json",
    "basketball_locked_initial_picks.json",
    "basketball_locked_picks.json",
    "basketball_live_scores.json",
    "basketball_smart_mapping.json",
)
_BK_LEGACY_DB_STEMS: Tuple[str, ...] = (
    "basketball_predictions.db",
    "dj_v22_basketball_predictions.db",
)


def ensure_basketball_clean_slate(
    target_work_dir: Optional[Path] = None,
    target_data_dir: Optional[Path] = None,
) -> List[str]:
    """One-time v43 Basketball clean-slate reset (Rule 2.1~2.3):
    - Preserves `users.db` / `members.db` completely and preserves `basketball_api_quota.json` + valid historical boxscores.
    - Purges legacy basketball predictions/locks/dashboards, contaminated smart mappings, and stale `[]` cache rows.
    """
    wdir = Path(target_work_dir) if target_work_dir else WORK_DIR
    ddir = Path(target_data_dir) if target_data_dir else getattr(config, "DATA_DIR", wdir)
    marker = wdir / ".dj_basketball_clean_slate_version"
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8", errors="ignore").strip() == BASKETBALL_CLEAN_SLATE_VERSION:
            return []
    except OSError:
        pass

    removed: List[str] = []

    def _unlink_safe(fp: Path) -> None:
        low_nm = fp.name.lower()
        if any(low_nm.startswith(pref) for pref in _PROTECTED_MEMBER_PREFIXES):
            return
        if low_nm in (".env", "brand_logo.png", "brand_logo.svg", "basketball_api_quota.json"):
            return
        try:
            if fp.is_file() or fp.is_symlink():
                fp.unlink()
                removed.append(str(fp))
        except OSError:
            pass

    for folder in (wdir, ddir):
        if not isinstance(folder, Path) or not folder.is_dir():
            continue
        for j_nm in _BK_LEGACY_JSON_NAMES:
            _unlink_safe(folder / j_nm)
        for db_stem in _BK_LEGACY_DB_STEMS:
            for suf in ("", "-wal", "-shm", "-journal"):
                _unlink_safe(folder / f"{db_stem}{suf}")

    # Purge only empty `[]` rows inside `basketball_cache.db` (keep non-empty 365-day historical boxscores intact!)
    bk_cache_fp = wdir / "basketball_cache.db"
    if bk_cache_fp.is_file():
        try:
            con = sqlite3.connect(str(bk_cache_fp), timeout=10.0)
            con.execute("DELETE FROM api_cache WHERE TRIM(payload_json) IN ('[]', '{}', 'null')")
            con.commit()
            con.close()
            removed.append(f"{bk_cache_fp}:empty_rows")
        except Exception:
            pass

    try:
        wdir.mkdir(parents=True, exist_ok=True)
        marker.write_text(BASKETBALL_CLEAN_SLATE_VERSION + "\n", encoding="utf-8")
    except OSError:
        pass
    return removed


# ---------------------------------------------------------------------------
# 1. API Key, SQLite Cache & Quota Firewall (`1,500` Safety Reserve)
# ---------------------------------------------------------------------------
def _resolve_api_key() -> str:
    for attr in ("API_SPORTS_KEY", "FOOTBALL_API_KEY", "APISPORTS_KEY", "API_KEY"):
        val = getattr(config, attr, None)
        if isinstance(val, str) and len(val.strip()) >= 16:
            return val.strip()
    for attr in dir(config):
        if "KEY" in attr.upper():
            val = getattr(config, attr, None)
            if isinstance(val, str) and len(val.strip()) >= 20:
                return val.strip()
    for env_k in ("API_SPORTS_KEY", "FOOTBALL_API_KEY"):
        ev = os.environ.get(env_k, "").strip()
        if len(ev) >= 16:
            return ev
    return ""


def _norm_en(text: Any) -> str:
    return re.sub(r"[^a-z0-9가-힣]+", "", str(text or "").casefold())


def _norm_ko(text: Any) -> str:
    base = normalize_alias_key(text)
    return re.sub(r"[^a-z0-9가-힣]+", "", str(base or "").casefold())


def _f(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        fv = float(val)
        return fv if math.isfinite(fv) else default
    except (TypeError, ValueError):
        return default


def _fn(val: Any, default: float = 0.0) -> float:
    res = _f(val, default)
    return float(res) if res is not None else default


def _parse_minutes_str(raw_min: Any) -> float:
    s = str(raw_min or "").strip()
    if not s:
        return 0.0
    if ":" in s:
        parts = s.split(":")
        try:
            return float(parts[0]) + float(parts[1]) / 60.0
        except (TypeError, ValueError):
            return 0.0
    return _fn(s, 0.0)


def _infer_primary_hyphen_season(dt: Optional[datetime] = None) -> str:
    ref = dt or datetime.now(KST)
    if ref.month >= 9:
        return f"{ref.year}-{ref.year + 1}"
    return f"{ref.year - 1}-{ref.year}"


def _normalize_bk_status_short(raw_status: Any) -> str:
    st = str(raw_status or "NS").strip().upper()
    if st in ("OT1", "OT2", "OT3"):
        return "OT"
    if st == "AET":
        return "AOT"
    if st == "PST":
        return "POST"
    return st


class BasketballApiCache:
    """SQLite cache + strict 1,500-reserve API-BASKETBALL client with separate negative-cache TTL for empty `[]`."""

    def __init__(self, db_path: Path = BASKETBALL_CACHE_DB_PATH, quota_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.quota_path = Path(quota_path) if quota_path is not None else BASKETBALL_QUOTA_PATH
        self.api_key = _resolve_api_key()
        self.session = requests.Session()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=20.0)
        con.execute("PRAGMA busy_timeout=20000;")
        con.execute("PRAGMA journal_mode=WAL;")
        con.execute("PRAGMA synchronous=NORMAL;")
        return con

    def _init_db(self) -> None:
        with self._connect() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS api_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS odds_opening (
                    game_id INTEGER PRIMARY KEY,
                    opening_json TEXT NOT NULL,
                    recorded_at REAL NOT NULL
                )
                """
            )

    def load_quota_state(self) -> Dict[str, Any]:
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        st = read_json_safe(self.quota_path, {})
        if not isinstance(st, dict) or st.get("utc_day") != today_utc:
            return {
                "utc_day": today_utc,
                "local_used": 0,
                "provider_remaining": BASKETBALL_DAILY_LIMIT,
                "remaining": BASKETBALL_DAILY_LIMIT,
                "daily_limit": BASKETBALL_DAILY_LIMIT,
                "reserve_protected": False,
                "updated_at": datetime.now(KST).isoformat(timespec="seconds"),
            }
        st.setdefault("remaining", st.get("provider_remaining", BASKETBALL_DAILY_LIMIT))
        return st

    def _save_quota_state(self, st: Dict[str, Any]) -> None:
        rem = int(st.get("provider_remaining", BASKETBALL_DAILY_LIMIT))
        used = int(st.get("local_used", 0))
        st["remaining"] = rem
        st["reserve_protected"] = bool(rem <= BASKETBALL_RESERVE_FLOOR or used >= BASKETBALL_LOCAL_PREGAME_CAP)
        st["updated_at"] = datetime.now(KST).isoformat(timespec="seconds")
        try:
            atomic_write_json(self.quota_path, st)
        except Exception:
            pass

    def is_pregame_quota_available(self) -> bool:
        st = self.load_quota_state()
        rem = int(st.get("provider_remaining", BASKETBALL_DAILY_LIMIT))
        used = int(st.get("local_used", 0))
        return not (rem <= BASKETBALL_RESERVE_FLOOR or used >= BASKETBALL_LOCAL_PREGAME_CAP)

    def get_cached(
        self,
        cache_key: str,
        max_age_sec: float,
        *,
        empty_max_age_sec: Optional[float] = None,
    ) -> Tuple[bool, Any]:
        now_ts = time.time()
        with self._connect() as con:
            row = con.execute(
                "SELECT payload_json, fetched_at FROM api_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return False, None
        payload_s, fetched_at = row
        try:
            parsed = json.loads(payload_s)
        except Exception:
            return False, None

        is_empty_payload = (parsed == [] or parsed == {} or parsed is None)
        eff_ttl = (
            float(empty_max_age_sec)
            if (is_empty_payload and empty_max_age_sec is not None)
            else float(max_age_sec)
        )
        if (now_ts - float(fetched_at)) <= eff_ttl:
            return True, parsed
        return False, None

    def get_stale_cached(self, cache_key: str) -> Tuple[bool, Any]:
        with self._connect() as con:
            row = con.execute("SELECT payload_json FROM api_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if not row:
            return False, None
        try:
            return True, json.loads(row[0])
        except Exception:
            return False, None

    def set_cached(self, cache_key: str, payload: Any) -> None:
        now_ts = time.time()
        text = json.dumps(payload, ensure_ascii=False)
        with self._connect() as con:
            con.execute(
                "INSERT OR REPLACE INTO api_cache (cache_key, payload_json, fetched_at) VALUES (?, ?, ?)",
                (cache_key, text, now_ts),
            )

    def get_or_save_opening_odds(self, game_id: int, current_summary: Dict[str, Any]) -> Dict[str, Any]:
        with self._connect() as con:
            row = con.execute("SELECT opening_json FROM odds_opening WHERE game_id = ?", (int(game_id),)).fetchone()
            if row:
                try:
                    return json.loads(row[0])
                except Exception:
                    pass
            con.execute(
                "INSERT OR REPLACE INTO odds_opening (game_id, opening_json, recorded_at) VALUES (?, ?, ?)",
                (int(game_id), json.dumps(current_summary, ensure_ascii=False), time.time()),
            )
        return current_summary

    def request_api(
        self,
        endpoint: str,
        params: Dict[str, Any],
        *,
        ttl_sec: float,
        empty_ttl_sec: Optional[float] = None,
        is_live_poll: bool = False,
        allow_network: bool = True,
    ) -> Any:
        param_key = "&".join(f"{k}={params[k]}" for k in sorted(params.keys()))
        cache_key = f"{endpoint}?{param_key}"

        if ttl_sec > 0:
            hit, val = self.get_cached(cache_key, ttl_sec, empty_max_age_sec=empty_ttl_sec)
            if hit:
                return val

        if not allow_network or not self.api_key:
            _, stale = self.get_stale_cached(cache_key)
            return stale if stale is not None else []

        if not is_live_poll and not self.is_pregame_quota_available():
            _, stale = self.get_stale_cached(cache_key)
            return stale if stale is not None else []

        url = f"{BASKETBALL_API_BASE}/{endpoint.lstrip('/')}"
        try:
            resp = self.session.get(
                url,
                headers={"x-apisports-key": self.api_key},
                params=params,
                timeout=14,
            )
            st = self.load_quota_state()
            st["local_used"] = int(st.get("local_used", 0)) + 1
            hdr_rem = resp.headers.get("x-ratelimit-requests-remaining") or resp.headers.get("X-RateLimit-Requests-Remaining")
            hdr_lim = resp.headers.get("x-ratelimit-requests-limit") or resp.headers.get("X-RateLimit-Requests-Limit")
            if hdr_rem is not None and str(hdr_rem).isdigit():
                st["provider_remaining"] = int(hdr_rem)
            else:
                st["provider_remaining"] = max(0, int(st.get("daily_limit", BASKETBALL_DAILY_LIMIT)) - int(st["local_used"]))
            if hdr_lim is not None and str(hdr_lim).isdigit():
                st["daily_limit"] = int(hdr_lim)
            self._save_quota_state(st)

            resp.raise_for_status()
            body = resp.json()
            errors = body.get("errors")
            if errors:
                _, stale = self.get_stale_cached(cache_key)
                return stale if stale is not None else []

            data = body.get("response")
            if data is None:
                data = []
            if ttl_sec > 0:
                self.set_cached(cache_key, data)
            return data
        except Exception:
            _, stale = self.get_stale_cached(cache_key)
            return stale if stale is not None else []


# ---------------------------------------------------------------------------
# 2. Fixture Matching & Smart Team Mapping (`basketball_smart_mapping.json`)
# ---------------------------------------------------------------------------
def _load_smart_map() -> Dict[str, Dict[str, Any]]:
    raw = read_json_safe(BASKETBALL_SMART_MAP_PATH, {})
    return raw if isinstance(raw, dict) else {}


def _save_smart_map(mapping: Dict[str, Dict[str, Any]]) -> None:
    try:
        atomic_write_json(BASKETBALL_SMART_MAP_PATH, mapping)
    except Exception:
        pass


def _expected_league_hints(league_ko: str) -> List[int]:
    s = str(league_ko or "").upper().replace(" ", "")
    if "WKBL" in s or "여농" in s:
        return [92]
    if "KBL" in s:
        return [91]
    if "EASL" in s or "동아시" in s:
        return [386]
    if "NBA" in s:
        return [12, 422]
    if "B리그" in s or "일농" in s:
        return [55]
    if "유로리그" in s:
        return [120]
    if "유로컵" in s:
        return [194]
    if "ACB" in s or "스페인" in s:
        return [117]
    if "NBL" in s or "호주" in s:
        return [2]
    return []


def _team_match_score(
    ko_name: str,
    api_team_name: str,
    api_team_id: int,
    smart_map: Dict[str, Dict[str, Any]],
    league_ko: str = "",
) -> float:
    k_norm = _norm_ko(ko_name)
    en_norm = _norm_en(api_team_name)
    if not k_norm or not en_norm:
        return 0.0

    cached = smart_map.get(k_norm)
    if isinstance(cached, dict) and int(cached.get("team_id") or 0) == int(api_team_id) and int(api_team_id) > 0:
        return 1.0

    candidates: List[str] = []
    translate_fn = getattr(config, "translate_basketball_team_name", None)
    if callable(translate_fn):
        try:
            tr_en = str(translate_fn(ko_name, league_ko) or "").strip()
            if tr_en and tr_en != str(ko_name).strip():
                candidates.append(tr_en)
        except Exception:
            pass

    for alias_k, en_list in BASKETBALL_TEAM_ALIASES.items():
        ak = _norm_ko(alias_k)
        if ak == k_norm or (len(ak) >= 3 and (ak in k_norm or k_norm in ak)):
            candidates.extend(en_list)

    best = 0.0
    for cand_en in candidates:
        ce = _norm_en(cand_en)
        if not ce:
            continue
        if ce == en_norm:
            return 0.99
        if len(ce) >= 4 and (ce in en_norm or en_norm in ce):
            best = max(best, 0.93)
        else:
            best = max(best, SequenceMatcher(None, ce, en_norm).ratio() * 0.90)

    ascii_tokens = re.findall(r"[a-z0-9]{2,}", str(ko_name or "").casefold())
    for tok in ascii_tokens:
        if tok not in ("fc", "bc", "bk") and tok in en_norm:
            best = max(best, 0.86)

    return best


def _parse_api_game_ts(game_obj: Dict[str, Any]) -> Optional[float]:
    ts = game_obj.get("timestamp")
    if ts is not None:
        try:
            return float(ts)
        except (TypeError, ValueError):
            pass
    dt_s = str(game_obj.get("date") or "").strip()
    if dt_s:
        return parse_kst_timestamp(dt_s)
    return None


def match_betman_game_to_api(
    bm_match: Dict[str, Any],
    date_games_pool: Sequence[Dict[str, Any]],
    smart_map: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Match a Betman Basketball fixture to its exact API-BASKETBALL game object without false 0-score slot pollution."""
    home_ko = str(bm_match.get("home") or "").strip()
    away_ko = str(bm_match.get("away") or "").strip()
    league_ko = str(bm_match.get("league") or "").strip()
    bm_ts = parse_kst_timestamp(bm_match.get("match_time") or bm_match.get("time"))
    if not home_ko or not away_ko or bm_ts is None:
        return None

    hint_lids = set(_expected_league_hints(league_ko))
    is_women_ko = ("WKBL" in league_ko.upper()) or ("여" in league_ko) or home_ko.endswith("W")

    best_game: Optional[Dict[str, Any]] = None
    best_pair_scores: Tuple[float, float, float] = (0.0, 0.0, 999.0)
    best_total_score = 0.0

    same_slot_hint_games: List[Tuple[Dict[str, Any], float, float, float]] = []

    for g in date_games_pool:
        if not isinstance(g, dict):
            continue
        gts = _parse_api_game_ts(g)
        if gts is None:
            continue
        diff_min = abs(gts - bm_ts) / 60.0
        if diff_min > 150.0:
            continue

        lg = g.get("league") or {}
        lid = int(lg.get("id") or 0)
        lname = str(lg.get("name") or "")
        if hint_lids == {12, 422} and lid == 20:
            continue
        if hint_lids and lid not in hint_lids:
            continue
        is_women_api = ("women" in lname.lower()) or lname.endswith(" W") or lid == 92
        if is_women_ko != is_women_api and (hint_lids or is_women_ko or is_women_api):
            continue

        teams = g.get("teams") or {}
        th = teams.get("home") or {}
        ta = teams.get("away") or {}
        h_sc = _team_match_score(home_ko, str(th.get("name") or ""), int(th.get("id") or 0), smart_map, league_ko)
        a_sc = _team_match_score(away_ko, str(ta.get("name") or ""), int(ta.get("id") or 0), smart_map, league_ko)

        time_bonus = 0.16 if diff_min <= 15.0 else (0.08 if diff_min <= 45.0 else 0.0)
        lg_bonus = 0.12 if (hint_lids and lid in hint_lids) else 0.0

        if diff_min <= 15.0 and hint_lids and lid in hint_lids:
            same_slot_hint_games.append((g, h_sc, a_sc, diff_min))

        if h_sc >= 0.72 and a_sc >= 0.72:
            tot = h_sc + a_sc + time_bonus + lg_bonus
            if tot > best_total_score:
                best_total_score = tot
                best_game = g
                best_pair_scores = (h_sc, a_sc, diff_min)
        elif (h_sc >= 0.88 and a_sc >= 0.32 and diff_min <= 25.0) or (a_sc >= 0.88 and h_sc >= 0.32 and diff_min <= 25.0):
            tot = h_sc + a_sc + time_bonus + lg_bonus
            if tot > best_total_score:
                best_total_score = tot
                best_game = g
                best_pair_scores = (h_sc, a_sc, diff_min)

    if best_game is None and same_slot_hint_games:
        anchored = [x for x in same_slot_hint_games if max(x[1], x[2]) >= 0.85]
        if len(anchored) == 1:
            best_game, h_a, a_a, d_a = anchored[0]
            best_pair_scores = (h_a, a_a, d_a)

    if best_game is not None:
        teams = best_game.get("teams") or {}
        th = teams.get("home") or {}
        ta = teams.get("away") or {}
        win_h_sc, win_a_sc, win_diff_min = best_pair_scores
        unique_exact_slot = (len(same_slot_hint_games) == 1 and win_diff_min <= 15.0)
        changed = False
        for ko_nm, tobj, own_sc, mate_sc in (
            (home_ko, th, win_h_sc, win_a_sc),
            (away_ko, ta, win_a_sc, win_h_sc),
        ):
            if not (own_sc >= 0.72 or (unique_exact_slot and mate_sc >= 0.90)):
                continue
            kn = _norm_ko(ko_nm)
            tid = int(tobj.get("id") or 0)
            if kn and tid > 0 and smart_map.get(kn, {}).get("team_id") != tid:
                smart_map[kn] = {
                    "ko": ko_nm,
                    "team_id": tid,
                    "en": str(tobj.get("name") or ""),
                    "logo": tobj.get("logo"),
                }
                changed = True
        if changed:
            _save_smart_map(smart_map)

    return best_game


# ---------------------------------------------------------------------------
# 3. Team History, Boxscore Four-Factors, Quarter Splits, Fatigue & Overseas Odds
# ---------------------------------------------------------------------------
def _extract_score_parts(score_side: Any) -> Dict[str, Optional[int]]:
    sc = score_side if isinstance(score_side, dict) else {}

    def _iv(k: str) -> Optional[int]:
        v = sc.get(k)
        if v is None or v == "":
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    q1, q2, q3, q4 = _iv("quarter_1"), _iv("quarter_2"), _iv("quarter_3"), _iv("quarter_4")
    ot = _iv("over_time")
    tot = _iv("total")
    if tot is None and q1 is not None:
        tot = sum(x for x in (q1, q2, q3, q4, ot) if x is not None)
    fh = (q1 + q2) if (q1 is not None and q2 is not None) else None
    sh = (q3 + q4) if (q3 is not None and q4 is not None) else None
    return {"q1": q1, "q2": q2, "q3": q3, "q4": q4, "ot": ot, "total": tot, "fh": fh, "sh": sh}


def _odds_ttl_for_kickoff(hrs_to_ko: float) -> float:
    """Rule 2.4 differential refresh interval for `/odds`."""
    if hrs_to_ko > 12.0:
        return 6 * 3600.0
    if hrs_to_ko > 3.0:
        return 3 * 3600.0
    if hrs_to_ko > 1.0:
        return 45 * 60.0
    return 15 * 60.0


def summarize_basketball_overseas_odds(
    cache: BasketballApiCache,
    game_id: int,
    hrs_to_ko: float,
    betman_main_spread: Optional[float] = None,
    betman_main_total: Optional[float] = None,
    *,
    allow_network: bool = True,
) -> Dict[str, Any]:
    """Summarize overseas bookmakers' Moneyline, Point Spread, Full-Time Totals & 1st-Half lines + opening drift."""
    ttl = _odds_ttl_for_kickoff(hrs_to_ko) if allow_network else 24 * 3600.0
    raw = cache.request_api(
        "odds",
        {"game": int(game_id)},
        ttl_sec=ttl,
        empty_ttl_sec=ttl,
        allow_network=allow_network,
    )
    if not isinstance(raw, list) or not raw:
        return {"available": False, "bookmakers_count": 0}

    bms = (raw[0].get("bookmakers") or []) if isinstance(raw[0], dict) else []
    if not bms:
        return {"available": False, "bookmakers_count": 0}

    ml_home: List[float] = []
    ml_away: List[float] = []
    spread_quotes: Dict[float, Dict[str, List[float]]] = {}
    total_quotes: Dict[float, Dict[str, List[float]]] = {}
    fh_total_quotes: Dict[float, Dict[str, List[float]]] = {}
    fh_spread_quotes: Dict[float, Dict[str, List[float]]] = {}

    for bm in bms:
        for bet in (bm.get("bets") or []):
            bid = int(bet.get("id") or 0)
            bname = str(bet.get("name") or "")
            vals = bet.get("values") or []

            if bid == 2 or bname == "Home/Away":
                for v in vals:
                    lbl = str(v.get("value") or "").strip().lower()
                    od = _f(v.get("odd"))
                    if od and od > 1.0:
                        if lbl == "home":
                            ml_home.append(od)
                        elif lbl == "away":
                            ml_away.append(od)

            elif bid == 1 and not ml_home and not ml_away:
                for v in vals:
                    lbl = str(v.get("value") or "").strip().lower()
                    od = _f(v.get("odd"))
                    if od and od > 1.0:
                        if lbl == "home":
                            ml_home.append(od)
                        elif lbl == "away":
                            ml_away.append(od)

            elif bid in (3, 10) or bname in ("Asian Handicap", "Asian Handicap First Half"):
                target_map = spread_quotes if bid == 3 else fh_spread_quotes
                pending_home_line: Optional[float] = None
                for v in vals:
                    val_s = str(v.get("value") or "").strip()
                    od = _f(v.get("odd"))
                    if not od or od <= 1.0:
                        continue
                    m_sp = re.match(r"^(Home|Away)\s*([+-]?\d+(?:\.\d+)?)$", val_s, flags=re.I)
                    if not m_sp:
                        continue
                    side_w = m_sp.group(1).lower()
                    num_v = float(m_sp.group(2))
                    if side_w == "home":
                        h_line = round(num_v, 2)
                        pending_home_line = h_line
                        target_map.setdefault(h_line, {"home": [], "away": []})["home"].append(od)
                    else:
                        if pending_home_line is not None and abs(abs(num_v) - abs(pending_home_line)) < 1e-6:
                            h_line = pending_home_line
                        else:
                            h_line = round(-num_v, 2)
                        target_map.setdefault(h_line, {"home": [], "away": []})["away"].append(od)

            elif bid in (4, 5) or bname in ("Over/Under", "Over/Under 1st Half"):
                target_tmap = total_quotes if bid == 4 else fh_total_quotes
                for v in vals:
                    val_s = str(v.get("value") or "").strip()
                    od = _f(v.get("odd"))
                    if not od or od <= 1.0:
                        continue
                    m_tot = re.match(r"^(Over|Under)\s*(\d+(?:\.\d+)?)$", val_s, flags=re.I)
                    if not m_tot:
                        continue
                    dir_w = m_tot.group(1).lower()
                    ln_v = round(float(m_tot.group(2)), 2)
                    target_tmap.setdefault(ln_v, {"over": [], "under": []})[dir_w].append(od)

    avg_ml_h = round(sum(ml_home) / len(ml_home), 3) if ml_home else None
    avg_ml_a = round(sum(ml_away) / len(ml_away), 3) if ml_away else None

    def _pick_main_line(
        qmap: Dict[float, Dict[str, List[float]]],
        k1: str,
        k2: str,
        ref_line: Optional[float] = None,
    ) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        valid_lines = [
            (
                ln,
                sum(d[k1]) / len(d[k1]),
                sum(d[k2]) / len(d[k2]),
                len(d[k1]) + len(d[k2]),
            )
            for ln, d in qmap.items()
            if d[k1] and d[k2]
        ]
        if not valid_lines:
            return None, None, None
        valid_lines.sort(
            key=lambda x: (
                abs(x[1] - x[2])
                - min(x[3], 12) * 0.02
                + (min(abs(x[0] - ref_line) * 0.015, 0.08) if ref_line is not None else 0.0)
            )
        )
        best_ln, o1, o2, _ = valid_lines[0]
        return best_ln, round(o1, 3), round(o2, 3)

    main_sp, sp_h_odd, sp_a_odd = _pick_main_line(spread_quotes, "home", "away", betman_main_spread)
    main_tot, tot_o_odd, tot_u_odd = _pick_main_line(total_quotes, "over", "under", betman_main_total)
    fh_tot, fh_o_odd, fh_u_odd = _pick_main_line(fh_total_quotes, "over", "under", None)
    fh_sp, fh_sp_h, fh_sp_a = _pick_main_line(fh_spread_quotes, "home", "away", None)

    also_betman_sp_odds: Dict[str, Optional[float]] = {"home": None, "away": None}
    if betman_main_spread is not None and betman_main_spread in spread_quotes:
        sq = spread_quotes[betman_main_spread]
        if sq["home"] and sq["away"]:
            also_betman_sp_odds = {
                "home": round(sum(sq["home"]) / len(sq["home"]), 3),
                "away": round(sum(sq["away"]) / len(sq["away"]), 3),
            }

    cur_snap = {
        "ml_home": avg_ml_h,
        "ml_away": avg_ml_a,
        "main_spread": main_sp,
        "spread_home_odd": sp_h_odd,
        "spread_away_odd": sp_a_odd,
        "main_total": main_tot,
        "total_over_odd": tot_o_odd,
        "total_under_odd": tot_u_odd,
    }
    open_snap = cache.get_or_save_opening_odds(game_id, cur_snap)

    steam_sides: List[str] = []
    reverse_sides: List[str] = []
    spread_steam_sides: List[str] = []

    for side_k, cur_k in (("home", "ml_home"), ("away", "ml_away")):
        co = _f(cur_snap.get(cur_k))
        oo = _f(open_snap.get(cur_k))
        if co and oo and oo > 1.0:
            rel_chg = (co - oo) / oo
            if rel_chg <= -0.035:
                steam_sides.append(side_k)
            elif rel_chg >= 0.045:
                reverse_sides.append(side_k)

    sp_shift_home = 0.0
    if main_sp is not None and open_snap.get("main_spread") is not None:
        sp_shift_home = round(float(main_sp) - float(open_snap["main_spread"]), 2)
        if sp_shift_home <= -1.0:
            spread_steam_sides.append("home")
        elif sp_shift_home >= 1.0:
            spread_steam_sides.append("away")

    if not spread_steam_sides and sp_h_odd and sp_a_odd:
        if open_snap.get("spread_home_odd") and (sp_h_odd - float(open_snap["spread_home_odd"])) <= -0.05:
            spread_steam_sides.append("home")
        elif open_snap.get("spread_away_odd") and (sp_a_odd - float(open_snap["spread_away_odd"])) <= -0.05:
            spread_steam_sides.append("away")

    tot_shift = 0.0
    tot_steam = "neutral"
    if main_tot is not None and open_snap.get("main_total") is not None:
        tot_shift = round(float(main_tot) - float(open_snap["main_total"]), 2)
        if tot_shift >= 1.5:
            tot_steam = "over"
        elif tot_shift <= -1.5:
            tot_steam = "under"
    if tot_steam == "neutral" and tot_o_odd and tot_u_odd:
        if tot_o_odd + 0.07 < tot_u_odd:
            tot_steam = "over"
        elif tot_u_odd + 0.07 < tot_o_odd:
            tot_steam = "under"

    return {
        "available": True,
        "bookmakers_count": len(bms),
        "odds_ml": {"home": avg_ml_h, "away": avg_ml_a},
        "main_spread_line": main_sp,
        "spread_odds": {"home": sp_h_odd, "away": sp_a_odd},
        "betman_line_overseas_odds": also_betman_sp_odds,
        "spread_shift_home": sp_shift_home,
        "main_totals_line": main_tot,
        "totals_odds": {"over": tot_o_odd, "under": tot_u_odd},
        "totals_line_shift": tot_shift,
        "tot_steam": tot_steam,
        "first_half_totals_line": fh_tot,
        "first_half_totals_odds": {"over": fh_o_odd, "under": fh_u_odd},
        "first_half_spread_line": fh_sp,
        "first_half_spread_odds": {"home": fh_sp_h, "away": fh_sp_a},
        "steam_sides": steam_sides,
        "reverse_drift_sides": reverse_sides,
        "spread_steam_sides": spread_steam_sides,
    }


def _fetch_team_season_games(
    cache: BasketballApiCache,
    team_id: int,
    fixture_season: Any,
    ref_dt: datetime,
) -> List[Dict[str, Any]]:
    """Fetch & merge domestic regular-season (`2026-2027`) + cup/international season (`2026` / `2027`) games."""
    primary_season = _infer_primary_hyphen_season(ref_dt)
    seasons_to_query: List[str] = [primary_season]
    fx_s = str(fixture_season or "").strip()
    if fx_s and fx_s not in seasons_to_query:
        seasons_to_query.append(fx_s)

    by_id: Dict[int, Dict[str, Any]] = {}
    for s_str in seasons_to_query:
        rows = cache.request_api(
            "games",
            {"team": int(team_id), "season": s_str},
            ttl_sec=2 * 3600.0,
            empty_ttl_sec=6 * 3600.0,
        )
        if isinstance(rows, list):
            for g in rows:
                if isinstance(g, dict) and g.get("id"):
                    by_id[int(g["id"])] = g

    if not by_id and str(ref_dt.year) not in seasons_to_query:
        rows = cache.request_api(
            "games",
            {"team": int(team_id), "season": str(ref_dt.year)},
            ttl_sec=3 * 3600.0,
            empty_ttl_sec=6 * 3600.0,
        )
        if isinstance(rows, list):
            for g in rows:
                if isinstance(g, dict) and g.get("id"):
                    by_id[int(g["id"])] = g

    all_games = list(by_id.values())
    all_games.sort(key=lambda g: _parse_api_game_ts(g) or 0.0)
    return all_games


def _fetch_standings_map(
    cache: BasketballApiCache,
    league_id: int,
    season_str: str,
) -> Dict[int, Dict[str, Any]]:
    """Flatten nested conference/group standings from `/standings` into `{team_id: info}`."""
    raw = cache.request_api(
        "standings",
        {"league": int(league_id), "season": str(season_str)},
        ttl_sec=4 * 3600.0,
        empty_ttl_sec=12 * 3600.0,
    )
    out: Dict[int, Dict[str, Any]] = {}
    if not isinstance(raw, list):
        return out
    for group_list in raw:
        entries = group_list if isinstance(group_list, list) else ([group_list] if isinstance(group_list, dict) else [])
        group_total = len(entries)
        for row in entries:
            if not isinstance(row, dict):
                continue
            tm = row.get("team") or {}
            tid = int(tm.get("id") or 0)
            if tid <= 0:
                continue
            gms = row.get("games") or {}
            win_o = gms.get("win") or {}
            lose_o = gms.get("lose") or {}
            pts_o = row.get("points") or {}
            played = int(gms.get("played") or 0)
            wins = int(win_o.get("total") or 0)
            losses = int(lose_o.get("total") or 0)
            win_pct = _fn(win_o.get("percentage"), (wins / played) if played > 0 else 0.5)
            pf = _fn(pts_o.get("for"), 0.0)
            pa = _fn(pts_o.get("against"), 0.0)
            out[tid] = {
                "rank": int(row.get("position") or 0),
                "total_teams": group_total if group_total > 1 else 10,
                "group_name": str((row.get("group") or {}).get("name") or ""),
                "played": played,
                "wins": wins,
                "losses": losses,
                "win_pct": round(win_pct, 3),
                "season_pf_pg": round(pf / played, 2) if played > 0 else None,
                "season_pa_pg": round(pa / played, 2) if played > 0 else None,
                "description": str(row.get("description") or ""),
            }
    return out


def _reconstruct_total_fg_from_boxscore(
    fgm: float,
    fga: float,
    tpm: float,
    tpa: float,
    ftm: float,
    actual_pts: float,
    reg_minutes: int,
) -> Tuple[float, float]:
    """Resolve API-BASKETBALL feed ambiguity (`field_goals` = 2PT-only vs Total-FG) by verifying against `actual_pts`."""
    if tpa <= 0.0:
        return fgm, fga
    if actual_pts > 0.0:
        pts_if_2pt_only = 2.0 * fgm + 3.0 * tpm + ftm
        pts_if_total_fg = 2.0 * fgm + tpm + ftm
        err_2pt = abs(pts_if_2pt_only - actual_pts)
        err_tot = abs(pts_if_total_fg - actual_pts)
        if tpm > 0.0 and (err_2pt + 1.5 < err_tot):
            return fgm + tpm, fga + tpa
        if tpm > 0.0 and (err_tot + 1.5 < err_2pt):
            return fgm, fga
    min_total_fga = 58.0 if reg_minutes == 48 else 46.0
    if fgm < tpm or fga < tpa or fga < min_total_fga:
        return fgm + tpm, fga + tpa
    return fgm, fga


def build_basketball_team_profile(
    cache: BasketballApiCache,
    *,
    team_id: int,
    team_ko: str,
    team_en: str,
    team_logo: Optional[str],
    side: str,
    kickoff_ts: float,
    fixture_league_id: int,
    fixture_season: str,
    standings_memo: Optional[Dict[Tuple[int, str], Dict[int, Dict[str, Any]]]] = None,
    season_games_memo: Optional[Dict[Tuple[int, str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Build deep 5-step causal basketball profile for a single team before `kickoff_ts`."""
    ref_dt = datetime.fromtimestamp(kickoff_ts, tz=KST)
    sg_key = (int(team_id), str(fixture_season or ""))
    if season_games_memo is not None and sg_key in season_games_memo:
        all_games = season_games_memo[sg_key]
    else:
        all_games = _fetch_team_season_games(cache, team_id, fixture_season, ref_dt)
        if season_games_memo is not None:
            season_games_memo[sg_key] = all_games

    past_games: List[Dict[str, Any]] = []
    future_games: List[Dict[str, Any]] = []
    for g in all_games:
        gts = _parse_api_game_ts(g)
        if gts is None:
            continue
        st_short = _normalize_bk_status_short((g.get("status") or {}).get("short"))
        if gts < kickoff_ts - 600:
            if st_short in FINISHED_STATUSES:
                sc = g.get("scores") or {}
                ht = _extract_score_parts(sc.get("home"))["total"]
                at = _extract_score_parts(sc.get("away"))["total"]
                if ht is not None and at is not None:
                    past_games.append(g)
        elif gts > kickoff_ts + 3600 and st_short not in SKIP_PAST_STATUSES:
            future_games.append(g)

    recent_10 = past_games[-10:]
    recent_5 = past_games[-5:]

    dom_lid = PARENT_DOMESTIC_LEAGUE.get(fixture_league_id, fixture_league_id)
    dom_season = _infer_primary_hyphen_season(ref_dt)
    if fixture_league_id == 386 and recent_10:
        non_easl = [
            (int((g.get("league") or {}).get("id") or 0), str((g.get("league") or {}).get("season") or dom_season))
            for g in recent_10
            if int((g.get("league") or {}).get("id") or 0) not in (0, 386)
        ]
        if non_easl:
            dom_lid, dom_season = non_easl[-1]

    lg_meta = LEAGUE_META_BY_ID.get(dom_lid) or LEAGUE_META_BY_ID.get(fixture_league_id) or {
        "name_ko": "농구",
        "tier": 0.70,
        "minutes": 40,
        "std_total": 162.5,
        "comp_cat": "DOMESTIC_LEAGUE",
    }
    fx_meta = LEAGUE_META_BY_ID.get(fixture_league_id) or lg_meta
    reg_minutes = int(fx_meta.get("minutes") or 40)

    if len(recent_10) < 3:
        return {
            "team_id": team_id,
            "team_ko": team_ko,
            "team_en": team_en,
            "logo": team_logo,
            "tier": float(lg_meta["tier"]),
            "comp_category": str(fx_meta["comp_cat"]),
            "reg_minutes": reg_minutes,
            "matches_collected": len(recent_10),
        }

    pts_for_list: List[int] = []
    pts_ag_list: List[int] = []
    margins: List[int] = []
    venue_pf: List[int] = []
    venue_pa: List[int] = []
    venue_wins = 0
    fh_pf_list: List[int] = []
    fh_pa_list: List[int] = []
    q1_pf_list: List[int] = []
    q2_pf_list: List[int] = []
    q3_pf_list: List[int] = []
    q4_pf_list: List[int] = []
    q4_pa_list: List[int] = []
    ot_count = 0
    form_chars: List[str] = []

    for g in recent_10:
        th_id = int(((g.get("teams") or {}).get("home") or {}).get("id") or 0)
        is_home_g = (th_id == team_id)
        sc = g.get("scores") or {}
        my_sc = _extract_score_parts(sc.get("home") if is_home_g else sc.get("away"))
        op_sc = _extract_score_parts(sc.get("away") if is_home_g else sc.get("home"))
        pf = int(my_sc["total"] or 0)
        pa = int(op_sc["total"] or 0)
        diff = pf - pa
        pts_for_list.append(pf)
        pts_ag_list.append(pa)
        margins.append(diff)
        form_chars.append("W" if diff > 0 else "L")

        st_s = _normalize_bk_status_short((g.get("status") or {}).get("short"))
        if st_s == "AOT" or (my_sc["ot"] is not None and my_sc["ot"] > 0) or (op_sc["ot"] is not None and op_sc["ot"] > 0):
            ot_count += 1

        if (side == "home" and is_home_g) or (side == "away" and not is_home_g):
            venue_pf.append(pf)
            venue_pa.append(pa)
            if diff > 0:
                venue_wins += 1

        if my_sc["fh"] is not None and op_sc["fh"] is not None:
            fh_pf_list.append(my_sc["fh"])
            fh_pa_list.append(op_sc["fh"])
        if my_sc["q1"] is not None:
            q1_pf_list.append(my_sc["q1"])
        if my_sc["q2"] is not None:
            q2_pf_list.append(my_sc["q2"])
        if my_sc["q3"] is not None:
            q3_pf_list.append(my_sc["q3"])
        if my_sc["q4"] is not None and op_sc["q4"] is not None:
            q4_pf_list.append(my_sc["q4"])
            q4_pa_list.append(op_sc["q4"])

    n10 = len(pts_for_list)
    pf5_slice = pts_for_list[-5:]
    pa5_slice = pts_ag_list[-5:]
    m5_slice = margins[-5:]
    n5 = len(pf5_slice)

    pf10 = round(sum(pts_for_list) / n10, 2)
    pa10 = round(sum(pts_ag_list) / n10, 2)
    pf5 = round(sum(pf5_slice) / n5, 2)
    pa5 = round(sum(pa5_slice) / n5, 2)
    net10 = round(pf10 - pa10, 2)
    net5 = round(pf5 - pa5, 2)

    v_n = len(venue_pf)
    v_pf = round(sum(venue_pf) / v_n, 2) if v_n >= 2 else pf5
    v_pa = round(sum(venue_pa) / v_n, 2) if v_n >= 2 else pa5
    v_win_rate = round(venue_wins / v_n, 3) if v_n >= 2 else round(sum(1 for x in m5_slice if x > 0) / n5, 3)

    close_5pt_rate = round(sum(1 for d in margins if abs(d) <= 5) / n10, 3)
    win_6plus_rate = round(sum(1 for d in margins if d >= 6) / n10, 3)
    win_10plus_rate = round(sum(1 for d in margins if d >= 10) / n10, 3)
    loss_6plus_rate = round(sum(1 for d in margins if d <= -6) / n10, 3)
    loss_10plus_rate = round(sum(1 for d in margins if d <= -10) / n10, 3)
    ot_rate = round(ot_count / n10, 3)

    win_streak = 0
    for ch in reversed(form_chars):
        if ch == "W":
            win_streak += 1
        else:
            break
    lose_streak = 0
    for ch in reversed(form_chars):
        if ch == "L":
            lose_streak += 1
        else:
            break

    fh_pf = round(sum(fh_pf_list) / len(fh_pf_list), 2) if fh_pf_list else round(pf5 * 0.495, 2)
    fh_pa = round(sum(fh_pa_list) / len(fh_pa_list), 2) if fh_pa_list else round(pa5 * 0.495, 2)
    q4_pf = round(sum(q4_pf_list) / len(q4_pf_list), 2) if q4_pf_list else round(pf5 * 0.25, 2)
    q4_pa = round(sum(q4_pa_list) / len(q4_pa_list), 2) if q4_pa_list else round(pa5 * 0.25, 2)
    q4_net = round(q4_pf - q4_pa, 2)

    last_g = recent_10[-1]
    last_ts = _parse_api_game_ts(last_g) or (kickoff_ts - 72 * 3600)
    rest_hours = max(8.0, round((kickoff_ts - last_ts) / 3600.0, 1))
    rest_days = round(rest_hours / 24.0, 2)
    is_b2b = bool(rest_hours <= 31.0)

    last_home_id = int(((last_g.get("teams") or {}).get("home") or {}).get("id") or 0)
    prev_was_away = (last_home_id != team_id)
    is_road_b2b = bool(is_b2b and side == "away")
    prev_sc = last_g.get("scores") or {}
    prev_ot = bool(
        _normalize_bk_status_short((last_g.get("status") or {}).get("short")) == "AOT"
        or (_extract_score_parts(prev_sc.get("home"))["ot"] or 0) > 0
        or (_extract_score_parts(prev_sc.get("away"))["ot"] or 0) > 0
    )

    games_last_4n = sum(
        1 for g in recent_10
        if (kickoff_ts - 82.0 * 3600.0) <= (_parse_api_game_ts(g) or 0.0) < kickoff_ts
    )
    games_last_6n = sum(
        1 for g in recent_10
        if (kickoff_ts - 130.0 * 3600.0) <= (_parse_api_game_ts(g) or 0.0) < kickoff_ts
    )
    three_in_four = bool(games_last_4n >= 2)
    four_in_six = bool(games_last_6n >= 3)

    road_trip_streak = 0
    if side == "away":
        road_trip_streak = 1
        for g in reversed(recent_10):
            hid = int(((g.get("teams") or {}).get("home") or {}).get("id") or 0)
            if hid != team_id:
                road_trip_streak += 1
            else:
                break

    next_is_b2b = False
    if future_games:
        nxt_ts = _parse_api_game_ts(future_games[0])
        if nxt_ts is not None and (nxt_ts - kickoff_ts) <= 32 * 3600:
            next_is_b2b = True

    fg_pcts: List[float] = []
    fg3_m: List[float] = []
    fg3_a: List[float] = []
    fg3_pcts: List[float] = []
    ft_a: List[float] = []
    ft_pcts: List[float] = []
    reb_for: List[float] = []
    reb_ag: List[float] = []
    oreb_list: List[float] = []
    ast_list: List[float] = []
    tov_list: List[float] = []
    stl_list: List[float] = []
    blk_list: List[float] = []
    poss_list: List[float] = []
    off_rtgs: List[float] = []
    def_rtgs: List[float] = []

    now_wall = time.time()
    min_valid_poss = 72.0 if reg_minutes == 48 else (48.0 if dom_lid == 92 else 52.0)

    for g in recent_5:
        gid = int(g.get("id") or 0)
        if gid <= 0:
            continue
        gts_box = _parse_api_game_ts(g) or 0.0
        emp_box_ttl = 45 * 60.0 if (gts_box > 0.0 and (now_wall - gts_box) <= 48.0 * 3600.0) else 7 * 86400.0
        tstats = cache.request_api(
            "games/statistics/teams",
            {"id": gid},
            ttl_sec=365 * 86400.0,
            empty_ttl_sec=emp_box_ttl,
        )
        if not isinstance(tstats, list) or len(tstats) < 2:
            continue
        my_st = next((x for x in tstats if int((x.get("team") or {}).get("id") or 0) == team_id), None)
        op_st = next((x for x in tstats if int((x.get("team") or {}).get("id") or 0) != team_id), None)
        if not my_st or not op_st:
            continue

        th_id_g = int(((g.get("teams") or {}).get("home") or {}).get("id") or 0)
        is_h_g = (th_id_g == team_id)
        sc_g = g.get("scores") or {}
        g_pf = _fn(_extract_score_parts(sc_g.get("home") if is_h_g else sc_g.get("away"))["total"], 0.0)
        g_pa = _fn(_extract_score_parts(sc_g.get("away") if is_h_g else sc_g.get("home"))["total"], 0.0)

        fg_o = my_st.get("field_goals") or {}
        tp_o = my_st.get("threepoint_goals") or {}
        ft_o = my_st.get("freethrows_goals") or {}
        rb_o = my_st.get("rebounds") or {}
        op_rb_o = op_st.get("rebounds") or {}

        raw_fga = _fn(fg_o.get("attempts"), 0.0)
        raw_fgm = _fn(fg_o.get("total"), 0.0)
        tpa = _fn(tp_o.get("attempts"), 0.0)
        tpm = _fn(tp_o.get("total"), 0.0)
        fta = _fn(ft_o.get("attempts"), 0.0)
        ftm = _fn(ft_o.get("total"), 0.0)

        tot_fgm, tot_fga = _reconstruct_total_fg_from_boxscore(
            raw_fgm, raw_fga, tpm, tpa, ftm, g_pf, reg_minutes
        )
        fgp = (tot_fgm / tot_fga * 100.0) if tot_fga > 0 else _f(fg_o.get("percentage"))
        tpp = _f(tp_o.get("percentage")) or ((tpm / tpa * 100.0) if tpa > 0 else None)
        ftp = _f(ft_o.get("percentage")) or ((ftm / fta * 100.0) if fta > 0 else None)

        rb_tot = _f(rb_o.get("total"))
        rb_off = _fn(rb_o.get("offence"), 0.0)
        op_rb_tot = _f(op_rb_o.get("total"))
        tov_v = _f(my_st.get("turnovers"))
        ast_v = _f(my_st.get("assists"))
        stl_v = _f(my_st.get("steals"))
        blk_v = _f(my_st.get("blocks"))

        if fgp is not None:
            fg_pcts.append(fgp)
        if tpa > 0:
            fg3_m.append(tpm)
            fg3_a.append(tpa)
        if tpp is not None:
            fg3_pcts.append(tpp)
        if fta > 0:
            ft_a.append(fta)
        if ftp is not None:
            ft_pcts.append(ftp)
        if rb_tot is not None:
            reb_for.append(rb_tot)
            oreb_list.append(rb_off)
        if op_rb_tot is not None:
            reb_ag.append(op_rb_tot)
        if ast_v is not None:
            ast_list.append(ast_v)
        if tov_v is not None:
            tov_list.append(tov_v)
        if stl_v is not None:
            stl_list.append(stl_v)
        if blk_v is not None:
            blk_list.append(blk_v)

        if tot_fga > 0 and tov_v is not None:
            poss = tot_fga + 0.44 * fta - rb_off + tov_v
            if poss >= min_valid_poss:
                poss_list.append(poss)
                if g_pf > 0 and g_pa > 0:
                    off_rtgs.append(g_pf / poss * 100.0)
                    def_rtgs.append(g_pa / poss * 100.0)

    ace_name = ""
    ace_ppg: Optional[float] = None
    ace_missing_recent = False
    ace_heavy_b2b_load = False
    second_star_missing = False
    bench_pts_pg: Optional[float] = None

    if dom_lid == 12 and len(recent_5) >= 3:
        player_games_map: Dict[str, List[Tuple[int, float, float]]] = {}
        bench_totals: List[float] = []
        sampled_gids: List[int] = []
        for g in recent_5[-4:]:
            gid = int(g.get("id") or 0)
            if gid <= 0:
                continue
            gts_p = _parse_api_game_ts(g) or 0.0
            emp_p_ttl = 45 * 60.0 if (gts_p > 0.0 and (now_wall - gts_p) <= 48.0 * 3600.0) else 7 * 86400.0
            pstats = cache.request_api(
                "games/statistics/players",
                {"id": gid},
                ttl_sec=365 * 86400.0,
                empty_ttl_sec=emp_p_ttl,
            )
            if not isinstance(pstats, list) or not pstats:
                continue
            my_rows = [r for r in pstats if int((r.get("team") or {}).get("id") or 0) == team_id]
            if not my_rows:
                continue
            sampled_gids.append(gid)
            b_pts = 0.0
            for r in my_rows:
                pnm = str((r.get("player") or {}).get("name") or "").strip()
                mins = _parse_minutes_str(r.get("minutes"))
                pts = _fn(r.get("points"), 0.0)
                if str(r.get("type") or "").lower() != "starters":
                    b_pts += pts
                if pnm and mins >= 2.0:
                    player_games_map.setdefault(pnm, []).append((gid, pts, mins))
            bench_totals.append(b_pts)

        if bench_totals:
            bench_pts_pg = round(sum(bench_totals) / len(bench_totals), 1)

        if len(sampled_gids) >= 2 and player_games_map:
            last_sampled_gid = sampled_gids[-1]
            ranked_scorers = sorted(
                [
                    (pnm, sum(x[1] for x in logs) / len(logs), logs)
                    for pnm, logs in player_games_map.items()
                    if len(logs) >= 1
                ],
                key=lambda x: x[1],
                reverse=True,
            )
            if ranked_scorers and ranked_scorers[0][1] >= 17.5:
                ace_name, ace_avg, ace_logs = ranked_scorers[0]
                ace_ppg = round(ace_avg, 1)
                last_ace_log = next((x for x in ace_logs if x[0] == last_sampled_gid), None)
                if last_ace_log is None and len(sampled_gids) >= 3 and len(ace_logs) >= 2:
                    ace_missing_recent = True
                elif last_ace_log is not None and is_b2b and last_ace_log[2] >= 36.5:
                    ace_heavy_b2b_load = True

            if len(ranked_scorers) >= 2 and ranked_scorers[1][1] >= 15.5:
                _, _, s2_logs = ranked_scorers[1]
                if not any(x[0] == last_sampled_gid for x in s2_logs) and len(sampled_gids) >= 3 and len(s2_logs) >= 2:
                    second_star_missing = True

    st_key = (int(dom_lid), str(dom_season))
    if standings_memo is not None and st_key in standings_memo:
        st_map = standings_memo[st_key]
    else:
        st_map = _fetch_standings_map(cache, dom_lid, dom_season)
        if standings_memo is not None:
            standings_memo[st_key] = st_map

    st_info = st_map.get(team_id) or {}
    rank = int(st_info.get("rank") or 0)
    total_teams = int(st_info.get("total_teams") or (15 if dom_lid == 12 else 10))
    season_win_pct = _fn(st_info.get("win_pct"), round(sum(1 for d in margins if d > 0) / n10, 3))

    motivation = "NORMAL"
    if fixture_league_id in (422, 386, 120, 194):
        motivation = "CUP_TOURNAMENT"
    elif rank > 0 and total_teams >= 6:
        if rank <= 2 or (dom_lid == 12 and 5 <= rank <= 10):
            motivation = "PLAYOFF_SEED_PUSH"
        elif dom_lid != 12 and (total_teams // 2 - 1) <= rank <= (total_teams // 2 + 2):
            motivation = "PLAYOFF_CUTLINE"
        elif rank >= total_teams - 1 and season_win_pct <= 0.30:
            motivation = "TANK_OR_SLUMP"

    avg_reb_for = round(sum(reb_for) / len(reb_for), 1) if reb_for else None
    avg_reb_ag = round(sum(reb_ag) / len(reb_ag), 1) if reb_ag else None
    reb_margin = round(avg_reb_for - avg_reb_ag, 2) if (avg_reb_for is not None and avg_reb_ag is not None) else None
    avg_ast = round(sum(ast_list) / len(ast_list), 1) if ast_list else None
    avg_tov = round(sum(tov_list) / len(tov_list), 1) if tov_list else None

    return {
        "team_id": team_id,
        "team_ko": team_ko,
        "team_en": team_en,
        "logo": team_logo,
        "domestic_league_id": dom_lid,
        "tier": float(lg_meta["tier"]),
        "comp_category": str(fx_meta["comp_cat"]),
        "reg_minutes": reg_minutes,
        "matches_collected": n10,
        "stat_matches_collected": len(poss_list),
        "form_str": "".join(form_chars[-5:]),
        "win_streak": win_streak,
        "lose_streak": lose_streak,
        "pf5": pf5,
        "pa5": pa5,
        "pf10": pf10,
        "pa10": pa10,
        "net5": net5,
        "net10": net10,
        "venue_matches": v_n,
        "venue_pf": v_pf,
        "venue_pa": v_pa,
        "venue_win_rate": v_win_rate,
        "first_half_pf": fh_pf,
        "first_half_pa": fh_pa,
        "first_half_margin": round(fh_pf - fh_pa, 2),
        "q1_pf": round(sum(q1_pf_list) / len(q1_pf_list), 1) if q1_pf_list else None,
        "q2_pf": round(sum(q2_pf_list) / len(q2_pf_list), 1) if q2_pf_list else None,
        "q3_pf": round(sum(q3_pf_list) / len(q3_pf_list), 1) if q3_pf_list else None,
        "q4_pf": q4_pf,
        "q4_pa": q4_pa,
        "q4_net_margin": q4_net,
        "close_5pt_rate": close_5pt_rate,
        "win_6plus_rate": win_6plus_rate,
        "win_10plus_rate": win_10plus_rate,
        "loss_6plus_rate": loss_6plus_rate,
        "loss_10plus_rate": loss_10plus_rate,
        "ot_rate": ot_rate,
        "pace_poss": round(sum(poss_list) / len(poss_list), 1) if poss_list else None,
        "off_rtg": round(sum(off_rtgs) / len(off_rtgs), 1) if off_rtgs else None,
        "def_rtg": round(sum(def_rtgs) / len(def_rtgs), 1) if def_rtgs else None,
        "fg_pct": round(sum(fg_pcts) / len(fg_pcts), 1) if fg_pcts else None,
        "fg3_made_pg": round(sum(fg3_m) / len(fg3_m), 1) if fg3_m else None,
        "fg3_att_pg": round(sum(fg3_a) / len(fg3_a), 1) if fg3_a else None,
        "fg3_pct": round(sum(fg3_pcts) / len(fg3_pcts), 1) if fg3_pcts else None,
        "ft_att_pg": round(sum(ft_a) / len(ft_a), 1) if ft_a else None,
        "ft_pct": round(sum(ft_pcts) / len(ft_pcts), 1) if ft_pcts else None,
        "reb_for_pg": avg_reb_for,
        "reb_against_pg": avg_reb_ag,
        "reb_margin_pg": reb_margin,
        "oreb_pg": round(sum(oreb_list) / len(oreb_list), 1) if oreb_list else None,
        "ast_pg": avg_ast,
        "tov_pg": avg_tov,
        "stl_pg": round(sum(stl_list) / len(stl_list), 1) if stl_list else None,
        "blk_pg": round(sum(blk_list) / len(blk_list), 1) if blk_list else None,
        "ast_to_tov": round(avg_ast / max(avg_tov, 1.0), 2) if (avg_ast is not None and avg_tov is not None) else None,
        "rest_hours": rest_hours,
        "rest_days": rest_days,
        "is_b2b": is_b2b,
        "is_road_b2b": is_road_b2b,
        "prev_was_away": prev_was_away,
        "prev_game_ot": prev_ot,
        "three_in_four": three_in_four,
        "four_in_six": four_in_six,
        "road_trip_streak": road_trip_streak,
        "next_is_b2b": next_is_b2b,
        "ace_name": ace_name,
        "ace_ppg": ace_ppg,
        "ace_missing_recent": ace_missing_recent,
        "ace_heavy_b2b_load": ace_heavy_b2b_load,
        "second_star_missing": second_star_missing,
        "bench_pts_pg": bench_pts_pg,
        "rank": rank,
        "total_teams": total_teams,
        "season_win_pct": season_win_pct,
        "season_pf_pg": st_info.get("season_pf_pg"),
        "season_pa_pg": st_info.get("season_pa_pg"),
        "motivation": motivation,
    }


def _summarize_basketball_h2h(
    cache: BasketballApiCache,
    home_id: int,
    away_id: int,
    kickoff_ts: float,
) -> Dict[str, Any]:
    h2h_key = f"{min(home_id, away_id)}-{max(home_id, away_id)}"
    rows = cache.request_api(
        "games",
        {"h2h": h2h_key},
        ttl_sec=12 * 3600.0,
        empty_ttl_sec=24 * 3600.0,
    )
    if not isinstance(rows, list) or not rows:
        return {"total": 0, "home_wins": 0, "away_wins": 0}

    finished: List[Tuple[float, int, int]] = []
    for g in rows:
        if not isinstance(g, dict):
            continue
        gts = _parse_api_game_ts(g)
        if gts is None or gts >= kickoff_ts - 300:
            continue
        st_s = _normalize_bk_status_short((g.get("status") or {}).get("short"))
        if st_s not in FINISHED_STATUSES:
            continue
        th_id = int(((g.get("teams") or {}).get("home") or {}).get("id") or 0)
        sc = g.get("scores") or {}
        ht = _extract_score_parts(sc.get("home"))["total"]
        at = _extract_score_parts(sc.get("away"))["total"]
        if ht is None or at is None:
            continue
        if th_id == home_id:
            finished.append((gts, ht, at))
        else:
            finished.append((gts, at, ht))

    finished.sort(key=lambda x: x[0])
    recent_h2h = finished[-6:]
    if not recent_h2h:
        return {"total": 0, "home_wins": 0, "away_wins": 0}

    hw = sum(1 for _, hp, ap in recent_h2h if hp > ap)
    aw = sum(1 for _, hp, ap in recent_h2h if ap > hp)
    avg_tot = round(sum(hp + ap for _, hp, ap in recent_h2h) / len(recent_h2h), 1)
    avg_margin = round(sum(hp - ap for _, hp, ap in recent_h2h) / len(recent_h2h), 1)
    last_ts, l_hp, l_ap = recent_h2h[-1]
    immediate_rematch = bool((kickoff_ts - last_ts) <= 14 * 86400)

    return {
        "total": len(recent_h2h),
        "home_wins": hw,
        "away_wins": aw,
        "avg_total_pts": avg_tot,
        "avg_home_margin": avg_margin,
        "immediate_rematch": immediate_rematch,
        "last_score_for_current_pair": f"{l_hp}:{l_ap}",
    }


# ---------------------------------------------------------------------------
# 4. Master Dossier Builder & 15-Second Live Score Poller
# ---------------------------------------------------------------------------
def build_basketball_round_dossiers(
    proto_matches: Sequence[Dict[str, Any]],
    w5l_matches: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    now_ts: Optional[float] = None,
    cache_instance: Optional[BasketballApiCache] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Collect & build full causal dossiers for all active Basketball Proto & `승5패 14` matches.

    Prioritizes `승5패 14` and today's imminent upcoming matches first per Rule 2.4,
    and halts deep pre-game/odds polling on sale-blocked, started, or finished fixtures.
    """
    if cache_instance is None:
        ensure_basketball_clean_slate()

    ref_now = float(now_ts) if now_ts is not None else time.time()
    cache = cache_instance if cache_instance is not None else BasketballApiCache()
    smart_map = _load_smart_map()

    date_set: set[str] = set()
    all_items: List[Tuple[str, Dict[str, Any]]] = []
    for m in (w5l_matches or []):
        if isinstance(m, dict):
            all_items.append(("w5l", m))
    for m in (proto_matches or []):
        if isinstance(m, dict):
            all_items.append(("proto", m))

    has_pregame_quota = cache.is_pregame_quota_available()
    for _, m in all_items:
        if m.get("sale_blocked"):
            continue
        dt = parse_kst_kickoff(m.get("match_time") or m.get("time"))
        if dt is not None:
            date_set.add(dt.strftime("%Y-%m-%d"))
            if has_pregame_quota:
                if dt.hour <= 3:
                    date_set.add((dt - timedelta(days=1)).strftime("%Y-%m-%d"))
                elif dt.hour >= 21:
                    date_set.add((dt + timedelta(days=1)).strftime("%Y-%m-%d"))

    if not date_set:
        today_s = datetime.fromtimestamp(ref_now, tz=KST).strftime("%Y-%m-%d")
        date_set.add(today_s)

    date_games_pool: List[Dict[str, Any]] = []
    seen_gids: set[int] = set()
    today_kst_str = datetime.fromtimestamp(ref_now, tz=KST).strftime("%Y-%m-%d")
    for d_str in sorted(date_set):
        ttl_d = 120.0 if d_str == today_kst_str else 900.0
        g_rows = cache.request_api(
            "games",
            {"date": d_str, "timezone": "Asia/Seoul"},
            ttl_sec=ttl_d,
            empty_ttl_sec=ttl_d,
        )
        if isinstance(g_rows, list):
            for g in g_rows:
                if isinstance(g, dict) and g.get("id") and int(g["id"]) not in seen_gids:
                    seen_gids.add(int(g["id"]))
                    date_games_pool.append(g)

    def _prio_key(pair: Tuple[str, Dict[str, Any]]) -> Tuple[int, float]:
        kind, m = pair
        kts = parse_kst_timestamp(m.get("match_time") or m.get("time")) or (ref_now + 999999.0)
        is_past = bool(kts <= ref_now)
        is_blocked = bool(m.get("sale_blocked"))
        is_pending_odds = bool(m.get("odds_pending")) and kind == "proto"
        if is_blocked or is_past:
            bucket = 3
        elif kind == "w5l":
            bucket = 0
        elif is_pending_odds:
            bucket = 2
        else:
            bucket = 1
        return (bucket, float(kts))

    all_items.sort(key=_prio_key)

    proto_dossiers: Dict[str, Dict[str, Any]] = {}
    w5l_dossiers: Dict[str, Dict[str, Any]] = {}
    built_by_gid: Dict[int, Dict[str, Any]] = {}
    team_profile_memo: Dict[Tuple[int, str, str], Dict[str, Any]] = {}
    standings_memo: Dict[Tuple[int, str], Dict[int, Dict[str, Any]]] = {}
    season_games_memo: Dict[Tuple[int, str], List[Dict[str, Any]]] = {}

    for kind, m in all_items:
        mid = str(m.get("id") or "")
        home_ko = str(m.get("home") or "").strip()
        away_ko = str(m.get("away") or "").strip()
        league_ko = str(m.get("league") or "농구").strip()
        kts = parse_kst_timestamp(m.get("match_time") or m.get("time")) or ref_now

        if bool(m.get("sale_blocked")) and kind == "proto":
            blocked_dos = {
                "match_id": mid,
                "fixture_id": None,
                "home_ko": home_ko,
                "away_ko": away_ko,
                "league_ko": league_ko,
                "kickoff_ts": kts,
                "home_logo": None,
                "away_logo": None,
                "data_state": "SALE_BLOCKED",
                "data_reason": "베트맨 발매차단·판매중지 상태 경기입니다.",
                "lineup_badge": "🏀 베트맨 발매차단",
            }
            proto_dossiers[mid] = blocked_dos
            continue

        api_game = match_betman_game_to_api(m, date_games_pool, smart_map)
        if api_game is None:
            empty_dos = {
                "match_id": mid,
                "fixture_id": None,
                "home_ko": home_ko,
                "away_ko": away_ko,
                "league_ko": league_ko,
                "kickoff_ts": kts,
                "home_logo": None,
                "away_logo": None,
                "data_state": "DATA_PENDING",
                "data_reason": "실시간 농구 API 일정·구단 매핑 확인 대기 중입니다.",
                "lineup_badge": "🏀 실전 로테이션·매치업 분석",
            }
            if kind == "w5l":
                w5l_dossiers[mid] = empty_dos
            else:
                proto_dossiers[mid] = empty_dos
            continue

        gid = int(api_game["id"])
        st_obj = api_game.get("status") or {}
        st_short = _normalize_bk_status_short(st_obj.get("short"))
        timer_s = str(st_obj.get("timer") or "").strip()
        sc_obj = api_game.get("scores") or {}
        h_sc_parts = _extract_score_parts(sc_obj.get("home"))
        a_sc_parts = _extract_score_parts(sc_obj.get("away"))
        teams = api_game.get("teams") or {}
        th = teams.get("home") or {}
        ta = teams.get("away") or {}
        h_logo = th.get("logo")
        a_logo = ta.get("logo")
        live_snap = {
            "status_short": st_short,
            "timer": timer_s,
            "home_pts": h_sc_parts["total"],
            "away_pts": a_sc_parts["total"],
            "home_quarters": h_sc_parts,
            "away_quarters": a_sc_parts,
        }

        if gid in built_by_gid:
            cached_dos = dict(built_by_gid[gid])
            cached_dos["match_id"] = mid
            cached_dos["home_ko"] = home_ko
            cached_dos["away_ko"] = away_ko
            cached_dos["league_ko"] = league_ko
            bm_sp = _f(m.get("handi_base"))
            bm_tot = _f(m.get("uo_base"))
            if kind == "proto" and (bm_sp is not None or bm_tot is not None) and cached_dos.get("data_state") == "READY":
                cached_dos["overseas"] = summarize_basketball_overseas_odds(
                    cache,
                    gid,
                    max(0.0, (kts - ref_now) / 3600.0),
                    betman_main_spread=bm_sp,
                    betman_main_total=bm_tot,
                    allow_network=False,
                )
            if kind == "w5l":
                w5l_dossiers[mid] = cached_dos
            else:
                proto_dossiers[mid] = cached_dos
            continue

        is_finished_or_void = bool(
            st_short in FINISHED_STATUSES
            or st_short in SKIP_PAST_STATUSES
            or (ref_now - kts) > 4.0 * 3600.0
        )
        if is_finished_or_void:
            fin_dos = {
                "match_id": mid,
                "sport": "basketball",
                "fixture_id": gid,
                "home_ko": home_ko,
                "away_ko": away_ko,
                "league_ko": league_ko,
                "kickoff_ts": kts,
                "home_logo": h_logo,
                "away_logo": a_logo,
                "data_state": "DATA_PENDING",
                "data_reason": "이미 종료·마감된 경기로 신규 사전 분석 API 호출을 생략합니다.",
                "lineup_badge": "🏀 경기 종료·정산 구간",
                "live_snapshot": live_snap,
            }
            built_by_gid[gid] = fin_dos
            if kind == "w5l":
                w5l_dossiers[mid] = dict(fin_dos)
            else:
                proto_dossiers[mid] = dict(fin_dos)
            continue

        lg = api_game.get("league") or {}
        lid = int(lg.get("id") or 0)
        lseason = str(lg.get("season") or _infer_primary_hyphen_season())
        hid = int(th.get("id") or 0)
        aid = int(ta.get("id") or 0)
        ko_day_key = datetime.fromtimestamp(kts, tz=KST).strftime("%Y-%m-%d")

        hp_mkey = (hid, "home", ko_day_key)
        if hp_mkey in team_profile_memo:
            hp = dict(team_profile_memo[hp_mkey])
            hp["team_ko"] = home_ko
        else:
            hp = build_basketball_team_profile(
                cache,
                team_id=hid,
                team_ko=home_ko,
                team_en=str(th.get("name") or ""),
                team_logo=h_logo,
                side="home",
                kickoff_ts=kts,
                fixture_league_id=lid,
                fixture_season=lseason,
                standings_memo=standings_memo,
                season_games_memo=season_games_memo,
            )
            team_profile_memo[hp_mkey] = hp

        ap_mkey = (aid, "away", ko_day_key)
        if ap_mkey in team_profile_memo:
            ap = dict(team_profile_memo[ap_mkey])
            ap["team_ko"] = away_ko
        else:
            ap = build_basketball_team_profile(
                cache,
                team_id=aid,
                team_ko=away_ko,
                team_en=str(ta.get("name") or ""),
                team_logo=a_logo,
                side="away",
                kickoff_ts=kts,
                fixture_league_id=lid,
                fixture_season=lseason,
                standings_memo=standings_memo,
                season_games_memo=season_games_memo,
            )
            team_profile_memo[ap_mkey] = ap

        if int(hp.get("matches_collected") or 0) < 3 or int(ap.get("matches_collected") or 0) < 3:
            pend_dos = {
                "match_id": mid,
                "fixture_id": gid,
                "home_ko": home_ko,
                "away_ko": away_ko,
                "league_ko": league_ko,
                "kickoff_ts": kts,
                "home_logo": h_logo,
                "away_logo": a_logo,
                "data_state": "DATA_PENDING",
                "data_reason": "양 팀 시즌 최소 3경기 이상 실전 득실·쿼터 데이터 수집 대기 중입니다.",
                "lineup_badge": "🏀 실전 데이터 수집 대기",
                "live_snapshot": live_snap,
            }
            if kind == "w5l":
                w5l_dossiers[mid] = pend_dos
            else:
                proto_dossiers[mid] = pend_dos
            continue

        h2h = _summarize_basketball_h2h(cache, hid, aid, kts)
        is_already_inplay = bool(st_short in LIVE_STATUSES or kts <= ref_now)
        hrs_to_ko = max(0.0, (kts - ref_now) / 3600.0)
        ov = summarize_basketball_overseas_odds(
            cache,
            gid,
            hrs_to_ko,
            betman_main_spread=_f(m.get("handi_base")),
            betman_main_total=_f(m.get("uo_base")),
            allow_network=(not is_already_inplay),
        )

        b2b_tags = []
        if hp.get("is_b2b"):
            b2b_tags.append(f"{home_ko} B2B연전")
        if ap.get("is_b2b"):
            b2b_tags.append(f"{away_ko} {'원정 ' if ap.get('is_road_b2b') else ''}B2B연전")
        if hp.get("ace_missing_recent"):
            b2b_tags.append(f"{home_ko} 주포결장체크")
        if ap.get("ace_missing_recent"):
            b2b_tags.append(f"{away_ko} 주포결장체크")

        lu_badge = ("⚡ " + " · ".join(b2b_tags[:2])) if b2b_tags else "🏀 주전 로테이션·쿼터 템포 검증"
        fx_meta = LEAGUE_META_BY_ID.get(lid) or LEAGUE_META_BY_ID.get(int(hp.get("domestic_league_id") or 91)) or {}

        dossier_obj: Dict[str, Any] = {
            "match_id": mid,
            "sport": "basketball",
            "fixture_id": gid,
            "api_league_id": lid,
            "api_season": lseason,
            "comp_category": str(fx_meta.get("comp_cat") or hp.get("comp_category") or "DOMESTIC_LEAGUE"),
            "reg_minutes": int(fx_meta.get("minutes") or hp.get("reg_minutes") or 40),
            "std_league_total": float(fx_meta.get("std_total") or 162.5),
            "home_ko": home_ko,
            "away_ko": away_ko,
            "league_ko": league_ko,
            "kickoff_ts": kts,
            "home_logo": h_logo,
            "away_logo": a_logo,
            "data_state": "READY",
            "both_boxscores_observed": bool(
                int(hp.get("stat_matches_collected") or 0) >= 2 and int(ap.get("stat_matches_collected") or 0) >= 2
            ),
            "tier_gap_home_minus_away": round(float(hp.get("tier") or 0.7) - float(ap.get("tier") or 0.7), 3),
            "lineup_badge": lu_badge,
            "home": hp,
            "away": ap,
            "h2h": h2h,
            "overseas": ov,
            "live_snapshot": live_snap,
        }
        built_by_gid[gid] = dossier_obj
        if kind == "w5l":
            w5l_dossiers[mid] = dict(dossier_obj)
        else:
            proto_dossiers[mid] = dict(dossier_obj)

    quota_meta = cache.load_quota_state()
    return proto_dossiers, w5l_dossiers, quota_meta


def fetch_basketball_live_scores_by_dates(date_strs: Sequence[str]) -> Dict[int, Dict[str, Any]]:
    """Lightweight 15-second live score poller (`is_live_poll=True` so it remains active inside reserve protection)."""
    cache = BasketballApiCache()
    live_map: Dict[int, Dict[str, Any]] = {}
    for d_str in sorted(set(date_strs)):
        rows = cache.request_api(
            "games",
            {"date": d_str, "timezone": "Asia/Seoul"},
            ttl_sec=12.0,
            empty_ttl_sec=12.0,
            is_live_poll=True,
        )
        if not isinstance(rows, list):
            continue
        for g in rows:
            if not isinstance(g, dict) or not g.get("id"):
                continue
            gid = int(g["id"])
            st_obj = g.get("status") or {}
            st_short = _normalize_bk_status_short(st_obj.get("short"))
            timer_s = str(st_obj.get("timer") or "").strip()
            sc = g.get("scores") or {}
            hq = _extract_score_parts(sc.get("home"))
            aq = _extract_score_parts(sc.get("away"))

            if st_short in LIVE_STATUSES:
                state = "LIVE"
                badge = f"{st_short} {timer_s}".strip() if st_short not in ("HT", "BT") else ("하프타임" if st_short == "HT" else "쿼터휴식")
            elif st_short in FINISHED_STATUSES:
                state = "FT"
                badge = "연장종료" if st_short == "AOT" else "종료"
            elif st_short in SKIP_PAST_STATUSES:
                state = "VOID"
                badge = "취소·연기"
            else:
                state = "UPCOMING"
                badge = "예정"

            q_parts = []
            for qi, qk in enumerate(("q1", "q2", "q3", "q4"), start=1):
                if hq[qk] is not None and aq[qk] is not None:
                    q_parts.append(f"{qi}Q {hq[qk]}:{aq[qk]}")
            if hq["ot"] is not None and aq["ot"] is not None and (hq["ot"] > 0 or aq["ot"] > 0):
                q_parts.append(f"OT {hq['ot']}:{aq['ot']}")

            live_map[gid] = {
                "fixture_id": gid,
                "state": state,
                "status_short": st_short,
                "timer": timer_s,
                "status_ko": badge,
                "home_score": hq["total"],
                "away_score": aq["total"],
                "first_half_home": hq["fh"],
                "first_half_away": aq["fh"],
                "quarter_summary_ko": " · ".join(q_parts),
                "home_quarters": hq,
                "away_quarters": aq,
            }
    return live_map

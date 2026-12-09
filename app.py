# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Multi-Sport (Soccer & Basketball) 5-Stage Causal Logic & 15s Live Web App.

Clean modular v22 Web Application:
- Top Sport Switcher (`⚽ 축구` / `🏀 농구`) driving Proto LIVE, Today's TOP3, Manager Picks,
  Toto 14 (`승무패 14` / `승5패 14`), 15s live score/quarter tracking, and Unified Scorecard.
- Unified Single `채점 노트`: strictly settled (`FINISHED`) matches only for `오늘의 TOP3`,
  `프로토 LIVE`, and `승무패 14` / `승5패 14` — zero manager-pick duplication, zero upcoming/live
  pick leaks, zero percentage (`%`) badges, and no-wrap odds average badges.
- Private Manager Investment Pick review ledger isolated strictly inside Admin Center (`⚙️ 회원·운영 관리`).
- KST (`한국 표준시`) timestamp conversion across all status bars and admin diagnostics.
"""
from __future__ import annotations

import base64
import hmac
import html
import inspect
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import streamlit as st

import collector as _col
import config as _cfg
from collector import (
    ACTIVE_PLAY_WINDOW_HOURS,
    DASHBOARD_JSON_PATH,
    LIVE_SCORES_PATH,
    LOCKED_PICKS_PATH,
    MANAGER_JSON_PATH,
    grade_pick_label,
    run_live_cycle,
    run_master_cycle,
    run_score_cycle,
)
from config import (
    AI_PREDICTIONS_DB,
    DEFAULT_LOGO,
    KST,
    WORK_DIR,
    connect_sqlite,
    ensure_clean_version_slate,
)
from logic_brain import ENGINE_VERSION
from market_collector import parse_kst_kickoff, parse_kst_timestamp, read_json_safe
from member_system import (
    ROLE_ADMIN,
    ROLE_FREE,
    ROLE_GUEST,
    ROLE_LABELS,
    ROLE_PAID,
    ROLE_PREMIUM,
    ROLE_TIER3,
    admin_reset_user_password,
    authenticate_session,
    authenticate_user,
    bootstrap_admin,
    can_write_board,
    change_own_password,
    create_login_session,
    create_member_inquiry,
    create_notice,
    create_post,
    delete_post,
    get_access_profile,
    get_all_admin_user_notes,
    get_club_quota_status,
    get_post_image,
    init_member_db,
    list_active_notices,
    list_member_inquiries,
    list_notices,
    list_posts,
    list_support_requests,
    list_users,
    normalize_role,
    refresh_user_access,
    register_user,
    reply_member_inquiry,
    request_supporter,
    review_support_request,
    revoke_login_session,
    set_admin_user_note,
    set_club_quota_settings,
    set_notice_visibility,
    set_post_visibility,
    set_user_role,
    set_user_status,
    update_post,
)

try:
    import basketball_brain as _bk_brain
    BASKETBALL_ENGINE_VERSION: str = str(
        getattr(_bk_brain, "BASKETBALL_ENGINE_VERSION", None)
        or getattr(_bk_brain, "ENGINE_VERSION", None)
        or ENGINE_VERSION
    )
except Exception:
    BASKETBALL_ENGINE_VERSION = ENGINE_VERSION

st.set_page_config(
    page_title="D.J SPORTS ANALYTICS",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="collapsed",
)

AUTH_QUERY_KEY: str = "dj_auth"
BRAND_LOGO_PATH: Path = WORK_DIR / "brand_logo.png"

_BASKETBALL_SVG_RAW: str = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
    "<circle cx='32' cy='32' r='29' fill='#141D30' stroke='#D4AF37' stroke-width='3'/>"
    "<path d='M3 32h58M32 3v58M12 12c11 11 11 29 0 40M52 12c-11 11-11 29 0 40' "
    "fill='none' stroke='#D4AF37' stroke-width='2.6' stroke-linecap='round'/>"
    "</svg>"
)
DEFAULT_BASKETBALL_LOGO: str = "data:image/svg+xml;base64," + base64.b64encode(
    _BASKETBALL_SVG_RAW.encode("utf-8")
).decode("ascii")


def _resolve_module_path(
    explicit_names: Sequence[str],
    keyword_tokens: Sequence[str],
    suffix: str,
    fallback_filenames: Sequence[str],
) -> Path:
    for mod in (_col, _cfg):
        for nm in explicit_names:
            val = getattr(mod, nm, None)
            if isinstance(val, Path):
                return val
            if isinstance(val, str) and val.strip():
                return Path(val.strip())
    for mod in (_col, _cfg):
        for attr_k, attr_v in vars(mod).items():
            ku = attr_k.upper()
            if not ("BASKETBALL" in ku or ku.startswith("BK_")):
                continue
            if all(tok in ku for tok in keyword_tokens):
                p_cand = attr_v if isinstance(attr_v, Path) else (Path(attr_v) if isinstance(attr_v, str) else None)
                if p_cand is not None and str(p_cand).lower().endswith(suffix.lower()):
                    return p_cand
    for fn in fallback_filenames:
        cand = WORK_DIR / fn
        if cand.is_file():
            return cand
    return WORK_DIR / fallback_filenames[0]


BASKETBALL_DASHBOARD_JSON_PATH: Path = _resolve_module_path(
    ("BASKETBALL_DASHBOARD_JSON_PATH", "BK_DASHBOARD_JSON_PATH"),
    ("DASHBOARD",),
    ".json",
    ("basketball_dashboard_data.json",),
)
BASKETBALL_MANAGER_JSON_PATH: Path = _resolve_module_path(
    ("BASKETBALL_MANAGER_JSON_PATH", "BK_MANAGER_JSON_PATH"),
    ("MANAGER",),
    ".json",
    ("basketball_manager_investment_picks.json", "basketball_manager_picks.json"),
)
BASKETBALL_LIVE_SCORES_PATH: Path = _resolve_module_path(
    ("BASKETBALL_LIVE_SCORES_PATH", "BK_LIVE_SCORES_PATH"),
    ("LIVE",),
    ".json",
    ("basketball_live_scores.json",),
)
BASKETBALL_LOCKED_PICKS_PATH: Path = _resolve_module_path(
    ("BASKETBALL_LOCKED_PICKS_PATH", "BK_LOCKED_PICKS_PATH"),
    ("LOCK",),
    ".json",
    ("basketball_locked_initial_picks.json", "basketball_locked_picks.json"),
)
BASKETBALL_PREDICTIONS_DB: Path = _resolve_module_path(
    ("BASKETBALL_PREDICTIONS_DB", "BASKETBALL_AI_PREDICTIONS_DB", "BASKETBALL_DB_PATH", "BK_PREDICTIONS_DB"),
    ("DB",),
    ".db",
    ("dj_v22_basketball_predictions.db", "basketball_predictions.db"),
)
BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS: float = float(
    getattr(_col, "BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS", 3.5) or 3.5
)

_SCORE_GRAIN_LABELS: Dict[str, str] = {
    # Soccer score grains
    "BLOWOUT_ROUT": "다득점 대승 결",
    "CLEAN_2GOAL_WIN": "2골 차 완승 결",
    "FIREPOWER_2GOAL_WIN": "화력 압도 완승 결",
    "CONTESTED_1GOAL_WIN": "상대 저항 1골 차 승부 결",
    "HIGH_SCORING_1GOAL_WIN": "난타전 1골 차 승부 결",
    "SNIPER_1GOAL_MARGIN": "1골 차 스나이퍼 결",
    "FAV_BUBBLE_DIRECT_UPSET": "정배 균열 역배 직격 결",
    "FAV_BUBBLE_PLUS_SHIELD": "정배 거품·플핸 저항 결",
    "TIGHT_DEADLOCK_DRAW": "저득점 잠그기·무승부 결",
    "BALANCED_CONTEST": "공수 백중 접전 결",
    # Basketball score grains
    "BLOWOUT_SPREAD_COVER": "두 자릿수 완승 마핸 결",
    "DOUBLE_DIGIT_BLOWOUT": "두 자릿수 완승 마핸 결",
    "SOLID_MARGIN_COVER": "2~3포제션 주도 완승 결",
    "SOLID_SPREAD_COVER": "2~3포제션 주도 완승 결",
    "COMFORTABLE_WIN": "주도권 우위 안정 승부 결",
    "CLUTCH_ONE_POSSESSION": "4Q 원포제션 클러치 접전 결",
    "TIGHT_CLUTCH_WIN": "4Q 클러치 접전 승부 결",
    "TIGHT_FIVE_MARGIN": "5점 차 이내 초접전 결",
    "PACE_SHOOTOUT_OVER": "하이페이스 다득점 오버 결",
    "HIGH_PACE_SHOOTOUT": "하이페이스 다득점 난타 결",
    "GRIND_DEFENSE_UNDER": "하프코트 저득점 수비 결",
    "LOW_PACE_DEFENSE": "저페이스 수비 제어 결",
    "B2B_FATIGUE_UPSET": "백투백 체력저하 역배 결",
    "FAV_FATIGUE_UPSET": "정배 체력균열 역배 결",
    "PLUS_SPREAD_SHIELD": "원포제션 플핸 저항 결",
    "DOG_SPREAD_RESIST": "언더독 플핸 버티기 결",
}


def _humanize_score_grain(raw_grain: Any) -> str:
    g = str(raw_grain or "").strip()
    if not g:
        return ""
    if g in _SCORE_GRAIN_LABELS:
        return _SCORE_GRAIN_LABELS[g]
    if re.search(r"[가-힣]", g):
        return g
    return ""


# ---------------------------------------------------------------------------
# 1. Fast Mtime-Cached Feed Reader & Built-in 15s Silent Live/DB Watcher
# ---------------------------------------------------------------------------
_FEED_MEM_CACHE: Dict[str, Tuple[int, int, Any]] = {}


def _watched_paths() -> Tuple[Path, ...]:
    base = [
        DASHBOARD_JSON_PATH,
        MANAGER_JSON_PATH,
        LIVE_SCORES_PATH,
        LOCKED_PICKS_PATH,
        AI_PREDICTIONS_DB,
        Path(f"{AI_PREDICTIONS_DB}-wal"),
        BASKETBALL_DASHBOARD_JSON_PATH,
        BASKETBALL_MANAGER_JSON_PATH,
        BASKETBALL_LIVE_SCORES_PATH,
        BASKETBALL_LOCKED_PICKS_PATH,
        BASKETBALL_PREDICTIONS_DB,
        Path(f"{BASKETBALL_PREDICTIONS_DB}-wal"),
    ]
    seen: set[str] = set()
    uniq: List[Path] = []
    for p in base:
        ks = str(p)
        if ks not in seen:
            seen.add(ks)
            uniq.append(p)
    return tuple(uniq)


def load_cached_json(path: Path, default: Any = None) -> Any:
    key = str(path)
    try:
        st_info = path.stat()
        sig = (st_info.st_mtime_ns, st_info.st_size)
    except OSError:
        return default
    cached = _FEED_MEM_CACHE.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return cached[2]
    val = read_json_safe(path, default)
    if val is not None:
        _FEED_MEM_CACHE[key] = (sig[0], sig[1], val)
        return val
    return default


def _current_watch_signature() -> Tuple[Tuple[str, int, int], ...]:
    sig_list: List[Tuple[str, int, int]] = []
    for p in _watched_paths():
        try:
            s = p.stat()
            sig_list.append((p.name, s.st_mtime_ns, s.st_size))
        except OSError:
            sig_list.append((p.name, 0, 0))
    return tuple(sig_list)


_frag_decorator = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None)
_supports_run_every = False
if _frag_decorator is not None:
    try:
        _supports_run_every = "run_every" in inspect.signature(_frag_decorator).parameters
    except Exception:
        _supports_run_every = False

if _frag_decorator is not None and _supports_run_every:
    @_frag_decorator(run_every=timedelta(seconds=15))
    def mount_silent_live_watcher() -> None:
        cur = _current_watch_signature()
        prev = st.session_state.get("_dj_watch_sig")
        if prev is None:
            st.session_state["_dj_watch_sig"] = cur
            return
        if cur != prev:
            st.session_state["_dj_watch_sig"] = cur
            st.rerun()
else:
    def mount_silent_live_watcher() -> None:
        st.session_state["_dj_watch_sig"] = _current_watch_signature()


def _format_kst_datetime_str(raw_val: Any, fallback_path: Optional[Path] = None) -> str:
    """Convert UTC/ISO/naive timestamps into accurate Korean Standard Time (`YYYY-MM-DD HH:MM:SS KST`)."""
    s = str(raw_val or "").strip()
    if s:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST")
            now_kst = datetime.now(KST)
            as_kst = dt.replace(tzinfo=KST)
            as_utc_to_kst = dt.replace(tzinfo=timezone.utc).astimezone(KST)
            chosen = (
                as_utc_to_kst
                if abs((now_kst - as_utc_to_kst).total_seconds()) + 60.0 < abs((now_kst - as_kst).total_seconds())
                else as_kst
            )
            return chosen.strftime("%Y-%m-%d %H:%M:%S KST")
        except Exception:
            pass
    if fallback_path is not None:
        try:
            mt = fallback_path.stat().st_mtime
            return datetime.fromtimestamp(mt, tz=KST).strftime("%Y-%m-%d %H:%M:%S KST")
        except OSError:
            pass
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def _sport_paths(sport_mode: str) -> Dict[str, Any]:
    if sport_mode == "basketball":
        return {
            "sport": "basketball",
            "label_ko": "농구",
            "icon": "🏀",
            "logic_ko": "농구논리",
            "toto_tab_label": "승5패 14",
            "toto_full_title": "농구토토 승5패 14경기",
            "final_period_label": "최종(연장포함) 스코어",
            "dashboard_path": BASKETBALL_DASHBOARD_JSON_PATH,
            "manager_path": BASKETBALL_MANAGER_JSON_PATH,
            "live_path": BASKETBALL_LIVE_SCORES_PATH,
            "locks_path": BASKETBALL_LOCKED_PICKS_PATH,
            "db_path": BASKETBALL_PREDICTIONS_DB,
            "active_window_hours": BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS,
            "engine_version": BASKETBALL_ENGINE_VERSION,
        }
    return {
        "sport": "soccer",
        "label_ko": "축구",
        "icon": "⚽",
        "logic_ko": "축구논리",
        "toto_tab_label": "승무패 14",
        "toto_full_title": "축구토토 승무패 14경기",
        "final_period_label": "정규 90분 스코어",
        "dashboard_path": DASHBOARD_JSON_PATH,
        "manager_path": MANAGER_JSON_PATH,
        "live_path": LIVE_SCORES_PATH,
        "locks_path": LOCKED_PICKS_PATH,
        "db_path": AI_PREDICTIONS_DB,
        "active_window_hours": ACTIVE_PLAY_WINDOW_HOURS,
        "engine_version": ENGINE_VERSION,
    }


def _load_sport_live_scores(sport_mode: str) -> Dict[str, Any]:
    base_live = load_cached_json(LIVE_SCORES_PATH, {}) or {}
    if sport_mode != "basketball":
        return base_live if isinstance(base_live, dict) else {}
    bk_live = load_cached_json(BASKETBALL_LIVE_SCORES_PATH, {}) or {}
    merged: Dict[str, Any] = {}
    if isinstance(base_live, dict):
        merged.update(base_live)
    if isinstance(bk_live, dict):
        merged.update(bk_live)
    return merged


def _run_sport_cycles(sport_mode: str, *, run_master: bool = False) -> Dict[str, Any]:
    res_out: Dict[str, Any] = {}
    if sport_mode == "basketball":
        fn_master = getattr(_col, "run_basketball_master_cycle", None)
        fn_live = getattr(_col, "run_basketball_live_cycle", None)
        fn_score = getattr(_col, "run_basketball_score_cycle", None)
        if run_master and callable(fn_master):
            res_out["master"] = fn_master(allow_network=True)
        if callable(fn_live):
            res_out["live"] = fn_live(allow_network=True)
        if callable(fn_score):
            res_out["score"] = fn_score(allow_network=True)
        elif not run_master and callable(fn_master):
            res_out["master"] = fn_master(allow_network=True)
    else:
        if run_master:
            res_out["master"] = run_master_cycle(allow_network=True)
        res_out["live"] = run_live_cycle(allow_network=True)
        res_out["score"] = run_score_cycle(allow_network=True)
    _FEED_MEM_CACHE.clear()
    return res_out


def _grade_pick_any_sport(raw_pick: Any, hg: int, ag: int, sport_mode: str = "soccer") -> Optional[int]:
    """Grade official pick labels cleanly across both Soccer and Basketball (Proto, Handicap, U/O, Toto14, W5L14)."""
    p = str(raw_pick or "").strip()
    if not p:
        return None
    if sport_mode == "basketball":
        fn_bk = getattr(_col, "grade_basketball_pick_label", None)
        if callable(fn_bk):
            try:
                res_b = fn_bk(p, hg, ag)
                if res_b is not None:
                    return int(res_b)
            except Exception:
                pass
        # Basketball `승5패` single & multi marks (`승`, `5`, `⑤`, `패`, `승+5`, `5+패`)
        norm_p = p.replace("⑤", "5").replace(" ", "")
        if re.fullmatch(r"[승5패](?:[+/][승5패])*", norm_p):
            diff = hg - ag
            actual_mk = "승" if diff >= 6 else ("패" if diff <= -6 else "5")
            parts = [x for x in re.split(r"[+/]", norm_p) if x]
            return 1 if actual_mk in parts else 0

    try:
        res_s = grade_pick_label(p, hg, ag)
        if res_s is not None:
            return int(res_s)
    except Exception:
        pass

    # Universal fallback grader for 1X2 / 2-way ML / Handicap / Totals
    if p == "일반 승":
        return 1 if hg > ag else 0
    if p == "일반 패":
        return 1 if ag > hg else 0
    if p == "일반 무":
        return 1 if hg == ag else 0
    m_hc = re.search(r"([+-]?\d+(?:\.\d+)?)\s*핸디(승|무|패)", p)
    if m_hc:
        ln = float(m_hc.group(1))
        side = m_hc.group(2)
        adj = hg + ln - ag
        if abs(ln - round(ln)) > 1e-9:
            if side == "승":
                return 1 if adj > 0 else 0
            if side == "패":
                return 1 if adj < 0 else 0
        else:
            if side == "승":
                return 1 if adj > 1e-9 else 0
            if side == "무":
                return 1 if abs(adj) <= 1e-9 else 0
            if side == "패":
                return 1 if adj < -1e-9 else 0
    m_uo = re.search(r"(\d+(?:\.\d+)?)\s*(언더|오버)", p)
    if m_uo:
        ln = float(m_uo.group(1))
        tot = hg + ag
        if abs(tot - ln) <= 1e-9:
            return None
        return (1 if tot < ln else 0) if m_uo.group(2) == "언더" else (1 if tot > ln else 0)
    return None


# ---------------------------------------------------------------------------
# 2. Environment Secrets, Brand Helpers & Unified Dark-Gold VIP CSS Theme
# ---------------------------------------------------------------------------
def get_private_setting(*names: str) -> str:
    for nm in names:
        val = os.getenv(nm, "").strip()
        if val:
            return val
        try:
            s_val = str(st.secrets.get(nm, "")).strip()
            if s_val:
                return s_val
        except Exception:
            pass
    return ""


ADMIN_BOOTSTRAP_USERNAME: str = get_private_setting("DJ_ADMIN_USERNAME", "ADMIN_ID")
ADMIN_BOOTSTRAP_TOKEN: str = get_private_setting("DJ_ADMIN_BOOTSTRAP_TOKEN", "ADMIN_PASSWORD")


def image_data_uri(path: Path) -> str:
    if not path.is_file():
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
    return f"data:{mime};base64,{encoded}"


def inject_vip_lounge_css() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;600;700;800;900&display=swap');
        :root {
            --dj-bg: #060911;
            --dj-surface: #0B101D;
            --dj-surface-2: #11192B;
            --dj-border: #1E293B;
            --dj-gold: #D4AF37;
            --dj-gold-soft: #F3E5AB;
            --dj-ice: #38BDF8;
            --dj-green: #10B981;
            --dj-red: #EF4444;
        }
        html, body, .stApp, [data-testid="stAppViewContainer"], .main {
            background: radial-gradient(circle at 18% 0%, #0F172A 0%, #060911 65%) !important;
            color: #F8FAFC !important;
            font-family: 'Noto Sans KR', sans-serif !important;
        }
        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #090E1A 0%, #060911 100%) !important;
            border-right: 1px solid #1C273D !important;
        }
        .block-container {
            max-width: 1040px !important;
            padding-top: 1.8rem !important;
            padding-bottom: 3rem !important;
            margin: 0 auto !important;
        }
        /* Buttons */
        .stButton > button, button[kind="secondary"], [data-testid="baseButton-secondary"], [data-testid="stPopoverButton"] {
            background: linear-gradient(180deg, #141D30 0%, #0C1322 100%) !important;
            color: #E2E8F0 !important;
            border: 1px solid #26344E !important;
            border-radius: 10px !important;
            font-weight: 800 !important;
        }
        .stButton > button:hover, [data-testid="stPopoverButton"]:hover {
            border-color: rgba(212, 175, 55, 0.68) !important;
            color: #FFF3C4 !important;
        }
        button[kind="primary"], [data-testid="baseButton-primary"] {
            background: linear-gradient(135deg, #D4AF37 0%, #AA8220 100%) !important;
            color: #070B14 !important;
            border: 1px solid #F3E5AB !important;
            font-weight: 900 !important;
        }
        button[kind="primary"] *, [data-testid="baseButton-primary"] * {
            color: #070B14 !important;
            font-weight: 900 !important;
        }
        /* Tabs */
        [data-baseweb="tab-list"] {
            background: #0B101D !important;
            border: 1px solid #1C273D !important;
            border-radius: 12px !important;
            padding: 5px !important;
            gap: 4px !important;
        }
        [data-baseweb="tab"] {
            background: transparent !important;
            color: #8B9BB4 !important;
            border-radius: 9px !important;
            padding: 8px 14px !important;
            font-weight: 800 !important;
            font-size: 14.5px !important;
        }
        [data-baseweb="tab"][aria-selected="true"] {
            background: linear-gradient(135deg, rgba(212,175,55,0.24), rgba(212,175,55,0.08)) !important;
            color: #F3E5AB !important;
            border: 1px solid rgba(212,175,55,0.48) !important;
        }
        [data-baseweb="tab-highlight"], [data-baseweb="tab-border"] { display: none !important; }
        /* Hero & Status Bar */
        .brand-shell {
            background: linear-gradient(135deg, #0D1526 0%, #090D18 100%);
            border: 1px solid rgba(212, 175, 55, 0.34);
            border-radius: 16px;
            padding: 22px 24px;
            margin-bottom: 12px;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.42);
        }
        .brand-row { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
        .brand-mark {
            width: 58px; height: 58px; border-radius: 14px;
            background: linear-gradient(135deg, #D4AF37, #8A6615);
            color: #070B14; font-weight: 900; font-size: 22px;
            display: flex; align-items: center; justify-content: center;
            object-fit: contain; flex-shrink: 0;
        }
        .brand-kicker { color: #E5C158; font-size: 11px; font-weight: 900; letter-spacing: 1.8px; }
        .brand-title { color: #FFFFFF; font-size: 28px; font-weight: 900; letter-spacing: -0.5px; margin-top: 2px; }
        .brand-title span {
            background: linear-gradient(135deg, #FFF3C4 0%, #D4AF37 60%, #AA8220 100%);
            -webkit-background-clip: text; -webkit-text-fill-color: transparent;
        }
        .brand-copy { color: #94A3B8; font-size: 13px; margin-top: 5px; line-height: 1.5; }
        .brand-trust { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
        .brand-trust span {
            background: rgba(212, 175, 55, 0.12); color: #F3E5AB;
            border: 1px solid rgba(212, 175, 55, 0.30);
            border-radius: 999px; padding: 3px 10px; font-size: 11.5px; font-weight: 700;
        }
        .status-grid, .ledger-summary-grid {
            display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 16px;
        }
        .status-cell, .ledger-summary-box {
            background: #0B101D; border: 1px solid #1C273D; border-radius: 12px;
            padding: 13px 16px;
        }
        .status-cell { text-align: center; }
        .status-cell small { display: block; color: #8B9BB4; font-size: 11.5px; font-weight: 700; }
        .status-cell strong { display: block; color: #F8FAFC; font-size: 16px; font-weight: 900; margin-top: 3px; }
        .status-cell strong.accent { color: #E5C158; }
        .ledger-summary-box .ls-kicker { color: #8B9BB4; font-size: 12px; font-weight: 800; }
        .ledger-summary-box .ls-main { color: #F8FAFC; font-size: 21px; font-weight: 900; margin: 5px 0 6px 0; white-space: nowrap; }
        .ledger-summary-box .ls-meta { display: flex; flex-wrap: wrap; gap: 8px; color: #94A3B8; font-size: 12px; font-weight: 700; }
        .ledger-summary-box .ls-meta span { white-space: nowrap; display: inline-block; }
        .join-strip, .notice-strip {
            background: linear-gradient(90deg, rgba(212,175,55,0.12), rgba(15,23,42,0.85));
            border: 1px solid rgba(212,175,55,0.35); border-radius: 12px;
            padding: 13px 16px; margin-bottom: 12px; font-size: 13px; color: #E2E8F0;
        }
        .join-strip strong { display: block; color: #F3E5AB; font-size: 14.5px; margin-bottom: 3px; }
        .section-intro {
            background: linear-gradient(90deg, rgba(212,175,55,0.11) 0%, rgba(12,18,32,0.45) 100%);
            border-left: 4px solid #D4AF37; border-radius: 10px;
            padding: 14px 18px; margin: 10px 0 16px 0;
        }
        .section-intro h2 { color: #F8FAFC !important; font-size: 20px !important; font-weight: 900 !important; margin: 0 !important; }
        .section-intro p { color: #94A3B8 !important; font-size: 13px !important; margin: 4px 0 0 0 !important; }
        /* Unified Match, Manager & Toto14 Cards */
        .match-card, .vip-sniper-card, .vip-toto-card, .vip-lock-card, .vip-ledger-row {
            background: linear-gradient(180deg, #0D1424 0%, #090E1A 100%);
            border: 1px solid #1E293B; border-radius: 14px;
            padding: 20px 22px; margin-bottom: 14px;
            box-shadow: 0 6px 20px rgba(0, 0, 0, 0.32);
        }
        .top3-glow {
            border: 1.5px solid rgba(212, 175, 55, 0.68) !important;
            box-shadow: 0 0 22px rgba(212, 175, 55, 0.14) !important;
        }
        .vip-gold-tag {
            background: rgba(212, 175, 55, 0.16); color: #F3E5AB;
            border: 1px solid rgba(212, 175, 55, 0.45);
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 800;
            white-space: nowrap;
        }
        .vip-ice-tag {
            background: rgba(56, 189, 248, 0.13); color: #7DD3FC;
            border: 1px solid rgba(56, 189, 248, 0.36);
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 800;
            white-space: nowrap;
        }
        .vip-green-tag {
            background: rgba(16, 185, 129, 0.16); color: #6EE7B7;
            border: 1px solid rgba(16, 185, 129, 0.48);
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 900;
            white-space: nowrap;
        }
        .vip-red-tag {
            background: rgba(239, 68, 68, 0.16); color: #FCA5A5;
            border: 1px solid rgba(239, 68, 68, 0.48);
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 900;
            white-space: nowrap;
        }
        .vip-subtle-tag {
            background: #11192B; color: #94A3B8; border: 1px solid #223049;
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
            white-space: nowrap;
        }
        .vs-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin: 12px 0 14px 0; }
        .team-box { flex: 1; display: flex; align-items: center; gap: 12px; min-width: 0; }
        .team-box.home { justify-content: flex-end; text-align: right; }
        .team-box.away { justify-content: flex-start; text-align: left; }
        .team-logo { width: 44px; height: 44px; object-fit: contain; flex-shrink: 0; }
        .team-name-text { color: #F8FAFC; font-size: 18px; font-weight: 900; overflow-wrap: anywhere; }
        .team-sub-meta { color: #8B9BB4; font-size: 11.5px; font-weight: 700; margin-top: 2px; }
        .center-time-box { width: 136px; text-align: center; flex-shrink: 0; }
        .live-score-txt { color: #E5C158; font-size: 24px; font-weight: 900; letter-spacing: 1px; }
        .market-table {
            width: 100%; border-collapse: collapse; margin: 10px 0 12px 0;
            background: #080C16; border: 1px solid #1A2438; border-radius: 10px; overflow: hidden;
            font-size: 12.5px;
        }
        .market-table th, .market-table td {
            padding: 7px 10px; border-bottom: 1px solid #151E30; text-align: center;
        }
        .market-table th { background: #0E1628; color: #94A3B8; font-weight: 800; }
        .market-table td.mk-lbl { text-align: left; color: #E5C158; font-weight: 800; width: 28%; }
        .domain-chip-row { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 10px 0; }
        .domain-chip { background: #0B1221; border: 1px solid #1E2D47; color: #CBD5E1; border-radius: 8px; padding: 3px 9px; font-size: 11.3px; font-weight: 700; }
        /* Toto14 / W5L14 */
        .vip-toto-summary {
            background: linear-gradient(135deg, rgba(212,175,55,0.14), rgba(12,18,32,0.96) 65%);
            border: 1px solid rgba(212,175,55,0.40); border-radius: 14px;
            padding: 16px 20px; margin-bottom: 14px;
        }
        .vip-wdl-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 8px; }
        .vip-wdl-box {
            background: #070B14; border: 1px solid #1B263B; border-radius: 10px;
            padding: 9px 8px; text-align: center; color: #94A3B8;
        }
        .vip-wdl-box.primary {
            background: linear-gradient(135deg, rgba(212,175,55,0.28), rgba(212,175,55,0.08));
            border: 1.5px solid #D4AF37; color: #FFF3C4;
        }
        .vip-wdl-box.secondary {
            background: linear-gradient(135deg, rgba(56,189,248,0.22), rgba(56,189,248,0.06));
            border: 1.5px solid #38BDF8; color: #E0F2FE;
        }
        /* Admin Table & Back-to-top */
        .admin-stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 14px; }
        .admin-stat-box { background: #0B101D; border: 1px solid #1E293B; border-radius: 11px; padding: 12px 14px; }
        .admin-tbl-wrap { overflow-x: auto; border: 1px solid #1E293B; border-radius: 10px; margin-bottom: 14px; }
        .admin-tbl { width: 100%; border-collapse: collapse; font-size: 12.8px; }
        .admin-tbl th { background: #0F172A; color: #94A3B8; padding: 9px 12px; text-align: left; }
        .admin-tbl td { padding: 8px 12px; border-top: 1px solid #1A2438; color: #E2E8F0; }
        .back-to-top-wrap { position: fixed; right: 18px; bottom: 20px; z-index: 999; }
        .back-to-top {
            background: #0C1322 !important; color: #E5C158 !important;
            border: 1px solid rgba(212, 175, 55, 0.55) !important;
            padding: 8px 13px; border-radius: 999px; font-size: 12px; font-weight: 900;
            text-decoration: none !important; box-shadow: 0 4px 14px rgba(0,0,0,0.5);
        }
        @media (max-width: 680px) {
            .status-grid, .ledger-summary-grid { grid-template-columns: 1fr; }
            .admin-stat-grid { grid-template-columns: repeat(2, 1fr); }
            .team-name-text { font-size: 15px; }
            .center-time-box { width: 104px; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# 3. Session State & Query-Param Token Authentication
# ---------------------------------------------------------------------------
def read_auth_query_token() -> str:
    try:
        val = st.query_params.get(AUTH_QUERY_KEY, "")
        if isinstance(val, list):
            return str(val[0] if val else "").strip()
        return str(val or "").strip()
    except Exception:
        return ""


def write_auth_query_token(token: str) -> None:
    if not token:
        return
    try:
        st.query_params[AUTH_QUERY_KEY] = token
    except Exception:
        pass


def clear_auth_query_token() -> None:
    try:
        if AUTH_QUERY_KEY in st.query_params:
            del st.query_params[AUTH_QUERY_KEY]
    except Exception:
        pass


def apply_user_session(user: Dict[str, Any], auth_token: str = "") -> None:
    st.session_state["logged_in"] = True
    st.session_state["user_id"] = int(user["id"])
    st.session_state["username"] = str(user["username"])
    st.session_state["display_name"] = str(user.get("display_name") or user["username"])
    st.session_state["role"] = normalize_role(user.get("role"))
    st.session_state["supporter_expires_at"] = user.get("supporter_expires_at")
    if auth_token:
        st.session_state["auth_token"] = auth_token


def begin_user_session(user: Dict[str, Any]) -> None:
    token = create_login_session(int(user["id"])) or ""
    apply_user_session(user, token)
    if token:
        write_auth_query_token(token)


def restore_or_refresh_session() -> None:
    for k, default in (
        ("logged_in", False),
        ("user_id", None),
        ("username", ""),
        ("display_name", ""),
        ("role", ROLE_GUEST),
        ("auth_token", ""),
        ("supporter_expires_at", None),
        ("dj_sport_mode", "soccer"),
    ):
        st.session_state.setdefault(k, default)

    if st.session_state["logged_in"] and st.session_state["user_id"]:
        refreshed = refresh_user_access(int(st.session_state["user_id"]))
        if refreshed:
            apply_user_session(refreshed, st.session_state.get("auth_token", ""))
            return
        st.session_state["logged_in"] = False
        st.session_state["role"] = ROLE_GUEST

    q_tok = read_auth_query_token()
    if q_tok:
        restored = authenticate_session(q_tok)
        if restored:
            apply_user_session(restored, q_tok)
        else:
            clear_auth_query_token()


def format_membership_expiry(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return raw[:16]


def submit_registration(
    username: str,
    display_name: str,
    password: str,
    password_check: str,
    adult_ok: bool,
    service_ok: bool,
    privacy_ok: bool,
) -> Tuple[bool, str]:
    if password != password_check:
        return False, "비밀번호와 비밀번호 확인이 일치하지 않습니다."
    if not (adult_ok and service_ok and privacy_ok):
        return False, "필수 약관 및 만 19세 이상 확인에 모두 동의해주세요."
    return register_user(username, password, display_name)


# ---------------------------------------------------------------------------
# 4. Card Formatting, Finished-Match Live Guard & Multi-Market Components
# ---------------------------------------------------------------------------
def _logo_img_html(url: Any, size: int = 44, *, sport_mode: str = "soccer") -> str:
    fallback_logo = DEFAULT_BASKETBALL_LOGO if sport_mode == "basketball" else DEFAULT_LOGO
    u = str(url or "").strip()
    if not (u.startswith("http") or u.startswith("data:image/")):
        u = fallback_logo
    fb = html.escape(fallback_logo)
    return (
        f"<img class='team-logo' src='{html.escape(u)}' alt='' loading='lazy' "
        f"onerror=\"this.onerror=null;this.src='{fb}';\" "
        f"style='width:{size}px;height:{size}px;object-fit:contain;'/>"
    )


def _format_kickoff_short(card: Dict[str, Any]) -> str:
    raw_t = card.get("match_time") or card.get("time") or card.get("kickoff_at") or ""
    dt = parse_kst_kickoff(raw_t)
    if dt is not None:
        wd = ("월", "화", "수", "목", "금", "토", "일")[dt.weekday()]
        return f"{dt.month:02d}.{dt.day:02d}({wd}) {dt.strftime('%H:%M')}"
    return str(raw_t)[:16]


def _resolve_live_info(card: Dict[str, Any], live_scores: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mid = str(card.get("id") or card.get("match_id") or "")
    fid = str(card.get("api_fixture_id") or card.get("fixture_id") or card.get("api_game_id") or "")
    if mid and isinstance(live_scores.get(mid), dict):
        return live_scores[mid]
    if fid and fid != "0" and isinstance(live_scores.get(fid), dict):
        return live_scores[fid]
    if fid and fid != "0" and isinstance(live_scores.get(f"bk_{fid}"), dict):
        return live_scores[f"bk_{fid}"]
    if isinstance(card.get("live"), dict):
        return card["live"]
    return None


def _is_card_finished(
    card: Dict[str, Any],
    live_scores: Dict[str, Any],
    now_ts: float,
    *,
    sport_mode: str = "soccer",
) -> bool:
    """Real-time UI guard: exclude any match that hit full-time (`FT`/`AOT`) or passed active play window."""
    lv = _resolve_live_info(card, live_scores)
    if isinstance(lv, dict) and lv.get("final") is True:
        return True
    win_hrs = BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS if sport_mode == "basketball" else ACTIVE_PLAY_WINDOW_HOURS
    kts = card.get("kickoff_ts") or card.get("kickoff_timestamp") or parse_kst_timestamp(
        card.get("match_time") or card.get("time") or card.get("kickoff_at")
    )
    if kts is not None and (now_ts - float(kts)) > win_hrs * 3600.0:
        return True
    return False


def _render_domain_chips_html(badges: Any, limit: int = 5) -> str:
    chips: List[str] = []
    for db_it in (badges or [])[:limit]:
        if not isinstance(db_it, dict):
            continue
        d_lbl = str(db_it.get("label") or "").strip()
        d_det = str(db_it.get("detail") or "").strip()
        if d_lbl and d_det:
            chips.append(
                f"<span class='domain-chip'><span style='color:#E5C158;'>{html.escape(d_lbl)}</span> "
                f"{html.escape(d_det)}</span>"
            )
    return f"<div class='domain-chip-row'>{''.join(chips)}</div>" if chips else ""


def _build_all_markets_table_html(card: Dict[str, Any], *, sport_mode: str = "soccer") -> str:
    """Render ALL open Betman markets without omission for both Soccer and Basketball."""
    um = card.get("ui_display_meta") or {}
    odds = card.get("odds") or {}
    oh = odds.get("h") if odds.get("h") is not None else (card.get("odd_h") if card.get("odd_h") is not None else um.get("odd_h"))
    od = odds.get("d") if odds.get("d") is not None else (card.get("odd_d") if card.get("odd_d") is not None else um.get("odd_d"))
    oa = odds.get("a") if odds.get("a") is not None else (card.get("odd_a") if card.get("odd_a") is not None else um.get("odd_a"))

    h_markets = card.get("handicap_markets") or um.get("handicap_markets") or []
    h_base_fb = card.get("handi_base") if card.get("handi_base") not in (None, "", 0) else um.get("handi_base")
    if not h_markets and h_base_fb not in (None, "", 0):
        h_markets = [{
            "line": h_base_fb,
            "home": card.get("handi_h") if card.get("handi_h") is not None else um.get("handi_h"),
            "draw": card.get("handi_d") if card.get("handi_d") is not None else um.get("handi_d"),
            "away": card.get("handi_a") if card.get("handi_a") is not None else um.get("handi_a"),
        }]

    t_markets = card.get("totals_markets") or um.get("totals_markets") or []
    u_base_fb = card.get("uo_base") if card.get("uo_base") not in (None, "", 0) else um.get("uo_base")
    if not t_markets and u_base_fb not in (None, "", 0):
        t_markets = [{
            "line": u_base_fb,
            "under": card.get("uo_under") if card.get("uo_under") is not None else um.get("uo_under"),
            "over": card.get("uo_over") if card.get("uo_over") is not None else um.get("uo_over"),
        }]

    w5l_mkt = card.get("w5l_market") or um.get("w5l_market")

    def _fmt_o(v: Any) -> str:
        try:
            fv = float(v)
            return f"{fv:.2f}" if fv > 1.0 else "-"
        except (TypeError, ValueError):
            return "-"

    rows: List[str] = []
    if sport_mode == "basketball":
        if any(_fmt_o(x) != "-" for x in (oh, oa)):
            rows.append(
                f"<tr><td class='mk-lbl'>일반 승·패</td>"
                f"<td>승 <b>{_fmt_o(oh)}</b></td>"
                f"<td><span style='color:#64748B;'>2택(연장포함)</span></td>"
                f"<td>패 <b>{_fmt_o(oa)}</b></td></tr>"
            )
        if isinstance(w5l_mkt, dict) and any(_fmt_o(w5l_mkt.get(k)) != "-" for k in ("home", "five", "away")):
            rows.append(
                f"<tr><td class='mk-lbl'>프로토 승⑤패</td>"
                f"<td>승 <b>{_fmt_o(w5l_mkt.get('home'))}</b></td>"
                f"<td>⑤ <b>{_fmt_o(w5l_mkt.get('five'))}</b></td>"
                f"<td>패 <b>{_fmt_o(w5l_mkt.get('away'))}</b></td></tr>"
            )
    else:
        if any(_fmt_o(x) != "-" for x in (oh, od, oa)):
            rows.append(
                f"<tr><td class='mk-lbl'>일반 승무패</td>"
                f"<td>승 <b>{_fmt_o(oh)}</b></td><td>무 <b>{_fmt_o(od)}</b></td><td>패 <b>{_fmt_o(oa)}</b></td></tr>"
            )

    for hm in h_markets:
        if not isinstance(hm, dict) or hm.get("line") is None:
            continue
        ln = float(hm["line"])
        l_str = f"{int(round(ln)):+d}" if abs(ln - round(ln)) < 1e-9 else f"{ln:+.1f}"
        is_2w = bool(sport_mode == "basketball" or hm.get("is_two_way") or abs(ln - round(ln)) > 1e-9 or hm.get("draw") is None)
        d_cell = "<span style='color:#64748B;'>2택(무없음)</span>" if is_2w else f"무 <b>{_fmt_o(hm.get('draw'))}</b>"
        rows.append(
            f"<tr><td class='mk-lbl'>핸디캡 H {l_str}</td>"
            f"<td>핸승 <b>{_fmt_o(hm.get('home'))}</b></td><td>{d_cell}</td><td>핸패 <b>{_fmt_o(hm.get('away'))}</b></td></tr>"
        )

    for tm in t_markets:
        if not isinstance(tm, dict) or tm.get("line") is None:
            continue
        ln = float(tm["line"])
        l_str = f"{int(round(ln))}" if abs(ln - round(ln)) < 1e-9 else f"{ln:.1f}"
        rows.append(
            f"<tr><td class='mk-lbl'>언더/오버 {l_str}</td>"
            f"<td>언더 <b>{_fmt_o(tm.get('under'))}</b></td><td>기준 {l_str}</td><td>오버 <b>{_fmt_o(tm.get('over'))}</b></td></tr>"
        )

    if not rows:
        return ""
    return "<table class='market-table'><tbody>" + "".join(rows) + "</tbody></table>"


def _format_live_state_label(lv: Dict[str, Any], *, sport_mode: str = "soccer") -> Tuple[str, str, str]:
    """Return `(score_display, status_label, status_color)` for active live or finished Soccer & Basketball matches."""
    raw_sc = str(
        lv.get("regulation_score")
        if (lv.get("final") and lv.get("regulation_score") and sport_mode != "basketball")
        else (lv.get("final_score") or lv.get("score") or "0 : 0")
    ).strip()
    if ":" in raw_sc and " : " not in raw_sc:
        raw_sc = raw_sc.replace(":", " : ")
    if lv.get("final"):
        return raw_sc, "경기 종료", "#94A3B8"

    st_sh = str(lv.get("status") or "").upper()
    timer_txt = str(lv.get("timer") or lv.get("clock") or "").strip()
    el = lv.get("elapsed")

    if sport_mode == "basketball" or st_sh in ("Q1", "Q2", "Q3", "Q4", "1Q", "2Q", "3Q", "4Q", "OT", "AOT"):
        q_map = {
            "Q1": "1쿼터", "1Q": "1쿼터",
            "Q2": "2쿼터", "2Q": "2쿼터",
            "HT": "하프타임",
            "Q3": "3쿼터", "3Q": "3쿼터",
            "Q4": "4쿼터", "4Q": "4쿼터",
            "OT": "연장전(OT)",
            "BT": "쿼터 휴식",
        }
        if st_sh in q_map:
            t_suf = f" {timer_txt}" if timer_txt else (f" {el}분" if el and st_sh not in ("HT", "BT") else "")
            return raw_sc, f"🔴 LIVE · {q_map[st_sh]}{t_suf}", "#EF4444"
        ev_raw = str(lv.get("event") or "").strip()
        if ev_raw:
            return raw_sc, f"🔴 LIVE · {ev_raw}", "#EF4444"
        return raw_sc, "🔴 LIVE · 쿼터 진행중", "#EF4444"

    if st_sh == "HT":
        return raw_sc, "🔴 LIVE · 하프타임", "#EF4444"
    if st_sh == "1H":
        return raw_sc, f"🔴 LIVE · 전반 {el or 1}분", "#EF4444"
    if st_sh == "2H":
        return raw_sc, f"🔴 LIVE · 후반 {el or 46}분", "#EF4444"
    if st_sh in ("ET", "BT", "P"):
        return raw_sc, f"🔴 LIVE · 연장({st_sh})", "#EF4444"
    if el:
        return raw_sc, f"🔴 LIVE · {el}분", "#EF4444"
    return raw_sc, "🔴 LIVE · 진행중", "#EF4444"


def render_proto_match_card(
    card: Dict[str, Any],
    live_scores: Dict[str, Any],
    *,
    highlight_top_rank: Optional[int] = None,
    sport_mode: str = "soccer",
) -> None:
    sp = _sport_paths(sport_mode)
    um = card.get("ui_display_meta") or {}
    hm = str(card.get("home") or "")
    aw = str(card.get("away") or "")
    lg = str(card.get("league") or sp["label_ko"])
    mid = str(card.get("id") or card.get("match_id") or "")
    ko_txt = _format_kickoff_short(card)
    kts = card.get("kickoff_ts") or parse_kst_timestamp(card.get("match_time") or card.get("time"))
    has_started = bool(kts is not None and float(kts) <= time.time())

    lv = _resolve_live_info(card, live_scores)
    if lv and (lv.get("is_live") or lv.get("final") or has_started) and (lv.get("score") or lv.get("regulation_score") or lv.get("final_score")):
        sc_disp, st_lbl, st_color = _format_live_state_label(lv, sport_mode=sport_mode)
        center_html = (
            f"<div class='live-score-txt'>{html.escape(sc_disp)}</div>"
            f"<span style='color:{st_color};font-size:11px;font-weight:900;'>{html.escape(st_lbl)}</span>"
        )
        if sport_mode == "basketball" and lv.get("quarters"):
            center_html += (
                f"<div style='color:#8B9BB4;font-size:10.5px;font-weight:700;margin-top:2px;'>"
                f"{html.escape(str(lv['quarters']))}</div>"
            )
    else:
        dl_badge = (
            "<span style='color:#EF4444;font-size:11px;font-weight:900;'>🔴 LIVE · 진행중</span>"
            if has_started
            else "<span style='color:#10B981;font-size:11px;font-weight:800;'>발매예정</span>"
        )
        center_html = f"<div style='color:#CBD5E1;font-size:13px;font-weight:800;margin-bottom:4px;'>{html.escape(ko_txt)}</div>{dl_badge}"

    h_meta_parts = [x for x in (um.get("h_rank_html"), card.get("home_form") or um.get("home_form")) if x]
    a_meta_parts = [x for x in (um.get("a_rank_html"), card.get("away_form") or um.get("away_form")) if x]

    exp_sc = str(card.get("expected_score") or "").strip()
    exp_label = f"유력결 {exp_sc}" if (exp_sc and exp_sc != "-" and ":" in exp_sc) else ""

    top_cls = "match-card top3-glow" if highlight_top_rank else "match-card"
    top_chip = f"<span class='vip-gold-tag'>🏆 오늘의 TOP #{highlight_top_rank}</span>" if highlight_top_rank else ""
    lock_chip = "<span class='vip-subtle-tag'>🔒 초기픽 고정</span>" if card.get("locked_initial_pick") else ""
    default_lu_txt = "🏀 로스터·백투백·매치업 분석" if sport_mode == "basketball" else "🔮 예상 선발·전술 분석"
    lu_txt = str(card.get("lineup_verification_badge") or default_lu_txt).strip()
    lu_chip = f"<span class='vip-subtle-tag'>{html.escape(lu_txt)}</span>" if lu_txt else ""
    st_b_clean = str(card.get("stat_badge") or "").strip()
    stat_chip = (
        f"<span class='vip-ice-tag'>{html.escape(st_b_clean)}</span>"
        if (st_b_clean and st_b_clean != exp_label)
        else ""
    )

    alert_html = ""
    if card.get("sudden_lineup_alert"):
        al_clean = str(card["sudden_lineup_alert"]).strip()
        alert_html = (
            f"<div style='background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);"
            f"color:#FCA5A5;border-radius:9px;padding:8px 12px;font-size:12.5px;font-weight:800;margin-bottom:10px;'>"
            f"{html.escape(al_clean)}</div>"
        )

    mkt_tbl = _build_all_markets_table_html(card, sport_mode=sport_mode)
    dom_row_html = _render_domain_chips_html(card.get("domain_badges"), limit=5)

    pick_txt = card.get("prob_pick") or card.get("pick")
    odd_v = float(card.get("prob_odd") or card.get("odd") or 0.0)
    rsn_txt = str(card.get("reason") or card.get("pick_gate_reason") or "").strip()
    grain_lbl = _humanize_score_grain(card.get("score_grain"))

    if pick_txt:
        odd_tag = f" · {odd_v:.2f}배" if odd_v > 1.0 else ""
        right_parts = [p for p in (grain_lbl, exp_label) if p]
        right_tag = html.escape(" · ".join(right_parts)) if right_parts else "정석 타점 확정"
        pick_box_html = (
            f"<div style='background:linear-gradient(135deg,rgba(212,175,55,0.18),rgba(15,23,42,0.92));"
            f"border:1px solid rgba(212,175,55,0.48);border-radius:11px;padding:13px 16px;margin-top:8px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div><span style='color:#E5C158;font-size:12px;font-weight:900;'>📌 DJ 5단계 순수 {html.escape(sp['logic_ko'])} 공식픽</span>"
            f"<div style='color:#FFF3C4;font-size:18px;font-weight:900;margin-top:2px;'>{html.escape(str(pick_txt))}{odd_tag}</div></div>"
            f"<span class='vip-gold-tag'>{right_tag}</span></div>"
            f"<div style='color:#CBD5E1;font-size:12.6px;margin-top:8px;line-height:1.55;'>{html.escape(rsn_txt)}</div>"
            f"</div>"
        )
    else:
        gate_state = str(card.get("pick_gate_state") or card.get("status") or "").upper()
        gate_ko = "스탯 수집 대기" if gate_state == "DATA_PENDING" else "기준점 오픈 대기"
        pick_box_html = (
            f"<div style='background:#0B101D;border:1px dashed #334155;border-radius:11px;padding:13px 16px;margin-top:8px;'>"
            f"<b style='color:#94A3B8;'>⏳ 공식픽 확정 대기 ({html.escape(gate_ko)})</b>"
            f"<div style='color:#64748B;font-size:12.5px;margin-top:4px;'>{html.escape(rsn_txt)}</div></div>"
        )

    st.markdown(
        f"<div class='{top_cls}'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
        f"<span style='color:#94A3B8;font-size:12.5px;font-weight:800;'>#{html.escape(mid)} · {html.escape(lg)}</span>"
        f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{top_chip}{lock_chip}{stat_chip}{lu_chip}</div></div>"
        f"<div class='vs-row'>"
        f"<div class='team-box home'><div><div class='team-name-text'>{html.escape(hm)}</div>"
        f"<div class='team-sub-meta'>{html.escape(' · '.join(h_meta_parts))}</div></div>"
        f"{_logo_img_html(card.get('home_logo') or um.get('home_logo'), sport_mode=sport_mode)}</div>"
        f"<div class='center-time-box'>{center_html}</div>"
        f"<div class='team-box away'>{_logo_img_html(card.get('away_logo') or um.get('away_logo'), sport_mode=sport_mode)}"
        f"<div><div class='team-name-text'>{html.escape(aw)}</div>"
        f"<div class='team-sub-meta'>{html.escape(' · '.join(a_meta_parts))}</div></div></div>"
        f"</div>"
        f"{alert_html}"
        f"{mkt_tbl}"
        f"{dom_row_html}"
        f"{pick_box_html}"
        f"</div>",
        unsafe_allow_html=True,
    )

    tsum = card.get("tactical_summary") or {}
    if sport_mode == "basketball":
        h_ppg = tsum.get("home_ppg") if tsum.get("home_ppg") is not None else (tsum.get("home_pts") or card.get("home_ppg"))
        a_ppg = tsum.get("away_ppg") if tsum.get("away_ppg") is not None else (tsum.get("away_pts") or card.get("away_ppg"))
        h_opp = tsum.get("home_opp_ppg") if tsum.get("home_opp_ppg") is not None else (tsum.get("home_pts_against") or card.get("home_opp_ppg"))
        a_opp = tsum.get("away_opp_ppg") if tsum.get("away_opp_ppg") is not None else (tsum.get("away_pts_against") or card.get("away_opp_ppg"))
        pace_v = tsum.get("expected_pace") or tsum.get("pace") or card.get("expected_pace")
        exp_tot = tsum.get("expected_total") or card.get("expected_total")
        if any(x is not None and x != "" for x in (h_ppg, a_ppg, h_opp, a_opp, pace_v, exp_tot, card.get("board_intent_ko"))):
            with st.expander(f"🏀 {hm} vs {aw} · 평균 득실 · 페이스 · 리바운드 · 백투백 정밀 지표", expanded=False):
                c1, c2, c3 = st.columns(3)
                hp_s = f"{float(h_ppg):.1f}" if h_ppg is not None else "-"
                ap_s = f"{float(a_ppg):.1f}" if a_ppg is not None else "-"
                ho_s = f"{float(h_opp):.1f}" if h_opp is not None else "-"
                ao_s = f"{float(a_opp):.1f}" if a_opp is not None else "-"
                c1.metric("평균 득점 (홈 : 원정)", f"{hp_s} : {ap_s}")
                c2.metric("평균 실점 (홈 : 원정)", f"{ho_s} : {ao_s}")
                if exp_tot is not None:
                    c3.metric("예상 총점 합계", f"{float(exp_tot):.1f}점")
                elif pace_v is not None:
                    c3.metric("예상 경기 페이스", f"{pace_v}")
                else:
                    c3.metric("예상 스코어 결", exp_sc or "-")
                if card.get("board_intent_ko"):
                    st.caption(f"🎯 **기준점 해독:** {card['board_intent_ko']}")
                bk_ctx = []
                if tsum.get("home_rest_days") is not None or tsum.get("away_rest_days") is not None:
                    bk_ctx.append(f"휴식일 {tsum.get('home_rest_days') or '-'}일 vs {tsum.get('away_rest_days') or '-'}일")
                if tsum.get("home_reb") is not None or tsum.get("away_reb") is not None:
                    bk_ctx.append(f"리바운드 {tsum.get('home_reb') or '-'} vs {tsum.get('away_reb') or '-'}")
                if bk_ctx:
                    st.caption("🧭 **일정·골밑 점검:** " + " · ".join(bk_ctx))
    elif any(tsum.get(k) is not None and tsum.get(k) != "" for k in ("home_sot", "away_sot", "home_formation", "away_formation")):
        with st.expander(f"📊 {hm} vs {aw} · 실전 유효슈팅 · 수비허용 · 선방 · 전술 포메이션 정밀 지표", expanded=False):
            c1, c2, c3 = st.columns(3)
            hsot = f"{tsum['home_sot']:.1f}" if tsum.get("home_sot") is not None else "미수신"
            asot = f"{tsum['away_sot']:.1f}" if tsum.get("away_sot") is not None else "미수신"
            hbox = f"{tsum['home_insidebox']:.1f}" if tsum.get("home_insidebox") is not None else "-"
            abox = f"{tsum['away_insidebox']:.1f}" if tsum.get("away_insidebox") is not None else "-"
            hsot_ag = f"{tsum['home_sot_against']:.1f}" if tsum.get("home_sot_against") is not None else "-"
            asot_ag = f"{tsum['away_sot_against']:.1f}" if tsum.get("away_sot_against") is not None else "-"
            hxg = f"{tsum['home_xg']:.2f}" if tsum.get("home_xg") is not None else "-"
            axg = f"{tsum['away_xg']:.2f}" if tsum.get("away_xg") is not None else "-"
            hsav = f"{tsum['home_saves']:.1f}" if tsum.get("home_saves") is not None else "-"
            asav = f"{tsum['away_saves']:.1f}" if tsum.get("away_saves") is not None else "-"
            c1.metric(
                "경기당 유효슈팅 (홈 : 원정)",
                f"{hsot} : {asot}",
                help=f"박스 내 슈팅 {hbox} : {abox} / 수비 허용 유효슈팅 {hsot_ag} : {asot_ag}",
            )
            c2.metric(
                "실전 기대득점 xG",
                f"{hxg} : {axg}",
                help=f"종합 기대득실 {card.get('lambda_home') or '-'} : {card.get('mu_away') or '-'} · GK선방 {hsav} : {asav}",
            )
            h_fm = tsum.get("home_formation") or "-"
            a_fm = tsum.get("away_formation") or "-"
            c3.metric(
                "주력·당일 포메이션",
                f"{h_fm} vs {a_fm}",
                help=f"{tsum.get('home_style') or ''} / {tsum.get('away_style') or ''}",
            )
            if card.get("board_intent_ko"):
                st.caption(f"🎯 **기준점 해독:** {card['board_intent_ko']}")
            shifts = [s for s in (tsum.get("home_shift"), tsum.get("away_shift")) if s]
            if shifts:
                st.caption("⚡ **전술 변화 감지:** " + " / ".join(shifts))
            extra_ctx = []
            if tsum.get("home_saves") is not None or tsum.get("away_saves") is not None:
                extra_ctx.append(f"골키퍼 선방 {hsav}회 vs {asav}회")
            if tsum.get("home_rest_days") is not None or tsum.get("away_rest_days") is not None:
                extra_ctx.append(f"휴식일 {tsum.get('home_rest_days') or '-'}일 vs {tsum.get('away_rest_days') or '-'}일")
            if tsum.get("home_rotation") is not None or tsum.get("away_rotation") is not None:
                extra_ctx.append(
                    f"선발 교체인원 {tsum.get('home_rotation') if tsum.get('home_rotation') is not None else '-'}명 vs "
                    f"{tsum.get('away_rotation') if tsum.get('away_rotation') is not None else '-'}명"
                )
            if extra_ctx:
                st.caption("🧭 **선방·일정·로테이션 점검:** " + " · ".join(extra_ctx))


def _extract_manager_list(manager_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    for key in ("owner_private_slate", "manager_picks", "picks", "slate"):
        val = manager_data.get(key)
        if isinstance(val, list):
            return val
    return []


def _collect_active_manager_slate(
    manager_data: Dict[str, Any],
    live_scores: Dict[str, Any],
    now_ts: float,
    *,
    sport_mode: str = "soccer",
) -> List[Dict[str, Any]]:
    """Merge active upcoming & in-play (`LIVE`) Manager TOP 10 picks from feed + lock ledger without omission."""
    sp = _sport_paths(sport_mode)
    merged_by_mid: Dict[str, Dict[str, Any]] = {}

    for p in _extract_manager_list(manager_data):
        if not isinstance(p, dict) or _is_card_finished(p, live_scores, now_ts, sport_mode=sport_mode):
            continue
        mid = str(p.get("match_id") or p.get("id") or "").strip()
        pk_val = p.get("raw_pick") or p.get("pick") or p.get("label")
        if mid and pk_val:
            item = dict(p)
            item.setdefault("raw_pick", pk_val)
            merged_by_mid[mid] = item

    locks_doc = load_cached_json(sp["locks_path"], {}) or {}
    mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
    expected_eng = sp["engine_version"]
    for mid_lk, v_lk in mgr_locks.items():
        if not isinstance(v_lk, dict):
            continue
        pk_val = v_lk.get("raw_pick") or v_lk.get("pick") or v_lk.get("label")
        if not pk_val:
            continue
        if sport_mode == "soccer" and v_lk.get("engine_version") and v_lk.get("engine_version") != expected_eng:
            continue
        mid = str(v_lk.get("match_id") or mid_lk or "").strip()
        if not mid or mid in merged_by_mid or _is_card_finished(v_lk, live_scores, now_ts, sport_mode=sport_mode):
            continue
        item = dict(v_lk)
        item.setdefault("raw_pick", pk_val)
        merged_by_mid[mid] = item

    out_list = list(merged_by_mid.values())
    out_list.sort(
        key=lambda x: (
            int(x.get("owner_rank") or x.get("rank") or 99),
            -float(x.get("conviction_score") or 0.0),
        )
    )
    return out_list[:10]


def render_manager_section(
    manager_data: Dict[str, Any],
    viewer_role: str,
    live_scores: Optional[Dict[str, Any]] = None,
    *,
    sport_mode: str = "soccer",
) -> None:
    sp = _sport_paths(sport_mode)
    role = normalize_role(viewer_role)
    ls_map = live_scores if isinstance(live_scores, dict) else {}
    now_ts = time.time()
    slate = _collect_active_manager_slate(manager_data, ls_map, now_ts, sport_mode=sport_mode)

    if role == ROLE_ADMIN:
        c_head, c_btn = st.columns([3, 1])
        c_head.caption(
            f"대표님 전용 5단계 순수 {sp['logic_ko']} 단독 승부처 · 초기 공식픽 영구 고정 · "
            f"진행 중(LIVE) 실시간 유지 및 종료 시 [⚙️ 회원·운영 관리] 비공개 원장으로 자동 정산"
        )
        if c_btn.button("⚡ 실시간 수집·재분석", key=f"adm_run_master_now_{sport_mode}", type="primary", use_container_width=True):
            with st.spinner(f"{sp['label_ko']} 베트맨 전 마켓 + 실전 스탯·배당흐름 실시간 점검 및 채점 동기화 중..."):
                cyc = _run_sport_cycles(sport_mode, run_master=True)
                res = cyc.get("master") or {}
            st.success(
                f"{sp['label_ko']} 동기화 완료: 프로토 {res.get('proto_count', 0)}경기 · 관리자픽 {res.get('manager_count', 0)}경기"
            )
            st.rerun()

    if not slate:
        st.info(f"현재 예정·진행 중인 {sp['label_ko']} 관리자 투자픽이 없습니다.")
        return

    limit = 10 if role == ROLE_ADMIN else (2 if role == ROLE_PREMIUM else (1 if role == ROLE_TIER3 else 0))
    visible = slate[:limit]

    for idx, p in enumerate(visible, start=1):
        hm = html.escape(str(p.get("home") or ""))
        aw = html.escape(str(p.get("away") or ""))
        lg = html.escape(str(p.get("league") or p.get("competition") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(p))
        pk = html.escape(str(p.get("raw_pick") or p.get("pick") or p.get("label") or "-"))
        od = float(p.get("odd") or p.get("decimal_odds") or 0.0)
        role_ko = html.escape(str(p.get("role_ko") or f"핵심 단독 타점 #{idx:02d}").strip())
        exp_sc = str(p.get("expected_score") or "").strip()
        exp_lbl_raw = f"유력결 {exp_sc}" if (exp_sc and ":" in exp_sc) else ""
        raw_stat_b = str(p.get("stat_badge") or "양팀 실전스탯 검증").strip()
        stat_b = html.escape(raw_stat_b if raw_stat_b != exp_lbl_raw else "양팀 실전스탯 검증")
        rsn = html.escape(str(p.get("reason") or p.get("precision_reason_ko") or p.get("ai_note") or "").strip())
        lu_b = html.escape(str(p.get("lineup_verification_badge") or "").strip())
        grain_lbl = _humanize_score_grain(p.get("score_grain"))
        dom_row_html = _render_domain_chips_html(p.get("domain_badges"), limit=5)

        kts_m = p.get("kickoff_timestamp") or p.get("kickoff_ts") or parse_kst_timestamp(
            p.get("match_time") or p.get("kickoff_at")
        )
        has_started_m = bool(kts_m is not None and float(kts_m) <= now_ts)

        lv_m = _resolve_live_info(p, ls_map)
        if lv_m and (lv_m.get("is_live") or has_started_m) and not lv_m.get("final") and (lv_m.get("score") or lv_m.get("regulation_score") or lv_m.get("final_score")):
            sc_m, st_m, col_m = _format_live_state_label(lv_m, sport_mode=sport_mode)
            center_m_html = (
                f"<div class='live-score-txt'>{html.escape(sc_m)}</div>"
                f"<span style='color:{col_m};font-size:11px;font-weight:900;'>{html.escape(st_m)}</span>"
            )
        elif has_started_m:
            center_m_html = (
                f"<div style='color:#CBD5E1;font-size:13px;font-weight:800;margin-bottom:4px;'>{tm}</div>"
                f"<span style='color:#EF4444;font-size:11px;font-weight:900;'>🔴 LIVE · 진행중</span>"
            )
        else:
            center_m_html = (
                f"<div style='color:#CBD5E1;font-size:13px;font-weight:800;margin-bottom:4px;'>{tm}</div>"
                f"<span style='color:#E5C158;font-size:11px;font-weight:800;'>단독 승부처</span>"
            )

        alert_m_html = ""
        if p.get("sudden_lineup_alert"):
            al_m_clean = str(p["sudden_lineup_alert"]).strip()
            alert_m_html = (
                f"<div style='background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);"
                f"color:#FCA5A5;border-radius:9px;padding:8px 12px;font-size:12.5px;font-weight:800;margin-bottom:10px;'>"
                f"{html.escape(al_m_clean)}</div>"
            )

        right_parts = [pt for pt in (grain_lbl, exp_lbl_raw) if pt]
        right_chip = (
            f"<span class='vip-gold-tag'>{html.escape(' · '.join(right_parts))}</span>"
            if right_parts else (f"<span class='vip-subtle-tag'>{lu_b}</span>" if lu_b else "<span class='vip-gold-tag'>단독 최적 타점</span>")
        )
        lu_top_chip = f"<span class='vip-subtle-tag'>{lu_b}</span>" if lu_b else ""
        lock_top_chip = "<span class='vip-subtle-tag'>🔒 초기픽 고정</span>"
        od_str = f" · {od:.2f}배" if od > 1.0 else ""

        st.markdown(
            f"<div class='vip-sniper-card' style='border-top:2px solid #D4AF37;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div style='display:flex;gap:6px;align-items:center;flex-wrap:wrap;'>"
            f"<span class='vip-gold-tag'>PICK #{idx:02d} · {role_ko}</span>"
            f"<span style='color:#94A3B8;font-size:12px;font-weight:700;'>{lg}</span></div>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>"
            f"{lock_top_chip}<span class='vip-ice-tag'>{stat_b}</span>{lu_top_chip}</div></div>"
            f"<div class='vs-row'>"
            f"<div class='team-box home'><div class='team-name-text'>{hm}</div>{_logo_img_html(p.get('home_logo'), 42, sport_mode=sport_mode)}</div>"
            f"<div class='center-time-box'>{center_m_html}</div>"
            f"<div class='team-box away'>{_logo_img_html(p.get('away_logo'), 42, sport_mode=sport_mode)}<div class='team-name-text'>{aw}</div></div>"
            f"</div>"
            f"{alert_m_html}"
            f"{dom_row_html}"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;"
            f"background:linear-gradient(135deg,rgba(212,175,55,0.18),rgba(8,12,22,0.95));"
            f"border:1px solid rgba(212,175,55,0.46);border-radius:11px;padding:12px 16px;margin-top:6px;'>"
            f"<div><span style='color:#E5C158;font-size:12px;font-weight:900;'>🎯 관리자 단독 최적 타점</span>"
            f"<div style='color:#FFF3C4;font-size:18.5px;font-weight:900;margin-top:2px;'>{pk}{od_str}</div></div>"
            f"{right_chip}</div>"
            f"<div style='color:#CBD5E1;font-size:12.6px;margin-top:9px;line-height:1.55;'>{rsn}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    if role == ROLE_TIER3 and len(slate) >= 2:
        st.markdown(
            "<div class='vip-lock-card' style='text-align:center;'>"
            "<div style='color:#E5C158;font-size:11.5px;font-weight:900;'>VIP EXCLUSIVE #02</div>"
            "<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 관리자 2순위 단독 승부처는 4차 VIP회원 전용입니다</h4>"
            "<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 4차 VIP회원 업그레이드를 신청하실 수 있습니다.</p></div>",
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# 5. Single Unified Finished-Only Public Scorecard & Admin-Only Manager Review Ledger
# ---------------------------------------------------------------------------
def _load_settled_public_ledger(
    sport_mode: str,
    live_scores: Dict[str, Any],
) -> Dict[str, List[Dict[str, Any]]]:
    """Load strictly FINISHED (`정산 완료`) entries for `top3`, `proto`, and `toto14` (ZERO upcoming/live leaks)."""
    sp = _sport_paths(sport_mode)
    db_path: Path = sp["db_path"]
    locks_doc = load_cached_json(sp["locks_path"], {}) or {}
    proto_locks = locks_doc.get("proto_locks") if isinstance(locks_doc.get("proto_locks"), dict) else {}
    top3_locks = locks_doc.get("top3_locks") if isinstance(locks_doc.get("top3_locks"), dict) else {}
    toto_locks = (
        locks_doc.get("w5l14_locks")
        if (sport_mode == "basketball" and isinstance(locks_doc.get("w5l14_locks"), dict))
        else (locks_doc.get("toto14_locks") if isinstance(locks_doc.get("toto14_locks"), dict) else {})
    )

    proto_settled: List[Dict[str, Any]] = []
    top3_settled: List[Dict[str, Any]] = []
    toto_settled: List[Dict[str, Any]] = []
    seen_mids: set[str] = set()

    raw_rows: List[Dict[str, Any]] = []
    if db_path.is_file():
        try:
            with connect_sqlite(db_path, readonly=True) as conn:
                tables = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "predictions" in tables:
                    for row in conn.execute("SELECT * FROM predictions ORDER BY id DESC LIMIT 500").fetchall():
                        raw_rows.append(dict(row))
        except Exception:
            pass

    for r in raw_rows:
        mid = str(r.get("match_id") or "").strip()
        if not mid or mid in seen_mids:
            continue
        is_toto = bool(int(r.get("is_toto14") or 0) == 1)
        act_res = str(r.get("actual_result") or "").upper()
        act_sc = str(r.get("actual_score") or "").replace(" ", "").strip()
        if act_sc == "-:-":
            act_sc = ""

        lv = _resolve_live_info(
            {"id": mid, "api_fixture_id": r.get("api_fixture_id")},
            live_scores,
        )
        if (act_res != "FINISHED" or not act_sc) and isinstance(lv, dict) and lv.get("final") is True:
            cand_sc = str(
                lv.get("final_score")
                if sport_mode == "basketball"
                else (lv.get("regulation_score") or lv.get("score") or "")
            ).replace(" ", "").strip()
            if re.match(r"^\d+:\d+$", cand_sc):
                act_sc = cand_sc
                act_res = "FINISHED"

        m_sc = re.match(r"^(\d+):(\d+)$", act_sc) if (act_res == "FINISHED" and act_sc) else None
        if not m_sc:
            # Strict Finished-Only Rule: upcoming and in-play games NEVER enter the public scorecard
            continue

        seen_mids.add(mid)
        hg, ag = int(m_sc.group(1)), int(m_sc.group(2))
        kts = r.get("kickoff_ts") or parse_kst_timestamp(r.get("match_time")) or 0.0

        if is_toto:
            tlk = toto_locks.get(mid) if isinstance(toto_locks.get(mid), dict) else {}
            single_mk = str(r.get("prob_pick") or tlk.get("primary_mark") or "").strip()
            ticket_mk = str(r.get("ev_pick") or tlk.get("ticket_pick") or single_mk).strip()
            hit_single = r.get("is_correct_prob")
            if hit_single is None:
                hit_single = _grade_pick_any_sport(single_mk, hg, ag, sport_mode=sport_mode)
            hit_ticket = r.get("is_correct_ev")
            if hit_ticket is None:
                hit_ticket = _grade_pick_any_sport(ticket_mk, hg, ag, sport_mode=sport_mode)
            exp_sc = str(tlk.get("expected_score") or r.get("expected_score") or "").strip()
            toto_settled.append({
                "id": int(r.get("id") or 0),
                "match_id": mid,
                "league": str(r.get("league") or sp["label_ko"]),
                "home": str(r.get("home_team") or ""),
                "away": str(r.get("away_team") or ""),
                "match_time": str(r.get("match_time") or ""),
                "kickoff_ts": float(kts or 0.0),
                "single_pick": single_mk,
                "ticket_pick": ticket_mk,
                "expected_score": exp_sc,
                "final_score": f"{hg}:{ag}",
                "hit_single": int(hit_single) if hit_single is not None else None,
                "hit": int(hit_ticket) if hit_ticket is not None else (int(hit_single) if hit_single is not None else None),
                "reason": str(r.get("ai_note") or tlk.get("reason_ko") or "").strip(),
            })
        else:
            plk = proto_locks.get(mid) if isinstance(proto_locks.get(mid), dict) else {}
            t3_info = top3_locks.get(mid) if isinstance(top3_locks.get(mid), dict) else None
            pk = str(r.get("prob_pick") or plk.get("raw_pick") or "").strip()
            if not pk:
                continue
            odd_v = float(plk.get("decimal_odds") or plk.get("odd") or r.get("decimal_odds") or 0.0)
            if odd_v <= 1.0:
                if pk == "일반 승" and r.get("odd_h"):
                    odd_v = float(r.get("odd_h") or 0.0)
                elif pk == "일반 무" and r.get("odd_d"):
                    odd_v = float(r.get("odd_d") or 0.0)
                elif pk == "일반 패" and r.get("odd_a"):
                    odd_v = float(r.get("odd_a") or 0.0)
            hit_p = r.get("is_correct_prob")
            if hit_p is None:
                hit_p = _grade_pick_any_sport(pk, hg, ag, sport_mode=sport_mode)
            exp_sc = str(
                plk.get("expected_score")
                or ((t3_info or {}).get("expected_score") if t3_info else "")
                or r.get("expected_score")
                or ""
            ).strip()
            top3_rk = int((t3_info or {}).get("top3_rank") or 0) if t3_info is not None else 0
            entry = {
                "id": int(r.get("id") or 0),
                "match_id": mid,
                "league": str(r.get("league") or sp["label_ko"]),
                "home": str(r.get("home_team") or ""),
                "away": str(r.get("away_team") or ""),
                "match_time": str(r.get("match_time") or ""),
                "kickoff_ts": float(kts or 0.0),
                "raw_pick": pk,
                "decimal_odds": odd_v,
                "expected_score": exp_sc,
                "final_score": f"{hg}:{ag}",
                "hit": int(hit_p) if hit_p is not None else None,
                "top3_rank": top3_rk,
                "reason": str(r.get("ai_note") or plk.get("reason") or "").strip(),
            }
            proto_settled.append(entry)
            if t3_info is not None:
                top3_settled.append(entry)

    sort_fn = lambda x: (float(x.get("kickoff_ts") or 0.0), int(x.get("id") or 0))
    proto_settled.sort(key=sort_fn, reverse=True)
    top3_settled.sort(key=sort_fn, reverse=True)
    toto_settled.sort(key=sort_fn, reverse=True)
    return {
        "top3": top3_settled,
        "proto": proto_settled,
        "toto14": toto_settled,
    }


def render_unified_public_scorecard(
    sport_mode: str,
    real_role: str,
    live_scores: Dict[str, Any],
) -> None:
    """Render single unified public Scorecard (`오늘의 TOP3`, `프로토 LIVE`, `승무패/승5패 14`) — strictly FINISHED games."""
    sp = _sport_paths(sport_mode)
    ledgers = _load_settled_public_ledger(sport_mode, live_scores)
    top3_list = ledgers["top3"]
    proto_list = ledgers["proto"]
    toto_list = ledgers["toto14"]

    st.markdown(
        f"<div class='section-intro'><div>"
        f"<h2>OFFICIAL LEDGER · {html.escape(sp['label_ko'])} 공식 채점 노트</h2>"
        f"<p>경기 시작 시점 확정된 공식픽 기준으로 종료·정산이 완료된 경기만 투명하게 집계합니다. (진행·예정 경기 사전 미노출)</p>"
        f"</div></div>",
        unsafe_allow_html=True,
    )

    if real_role == ROLE_ADMIN:
        c_cap, c_sync = st.columns([3.3, 1])
        c_cap.caption(f"{sp['icon']} {sp['label_ko']} 일반 채점 노트 (오늘의 TOP3 · 프로토 LIVE · {sp['toto_tab_label']} 종료 경기 전용 · 관리자픽은 [⚙️ 회원·운영 관리] 탭에서 비공개 복기)")
        if c_sync.button("🔄 종료 경기 즉시 정산", key=f"pub_sc_sync_{sport_mode}", use_container_width=True):
            with st.spinner(f"{sp['label_ko']} 종료 경기 즉시 정산 중..."):
                cyc = _run_sport_cycles(sport_mode, run_master=False)
                sc_res = cyc.get("score") or {}
            st.success(f"{sp['label_ko']} 정산 동기화 완료 ({sc_res.get('settled', 0)}건 신규 반영)")
            st.rerun()

    def _calc_stats(rows: List[Dict[str, Any]]) -> Tuple[int, int, int, str]:
        graded = [x for x in rows if x.get("hit") in (0, 1)]
        hits = [x for x in graded if x.get("hit") == 1]
        misses = [x for x in graded if x.get("hit") == 0]
        hit_odds = [float(x["decimal_odds"]) for x in hits if float(x.get("decimal_odds") or 0.0) > 1.0]
        avg_str = f"{(sum(hit_odds) / len(hit_odds)):.2f}배" if hit_odds else "-"
        return len(hits), len(graded), len(misses), avg_str

    t3_hit, t3_tot, t3_miss, t3_avg = _calc_stats(top3_list)
    pr_hit, pr_tot, pr_miss, pr_avg = _calc_stats(proto_list)
    to_graded = [x for x in toto_list if x.get("hit") in (0, 1)]
    to_hit = sum(1 for x in to_graded if x.get("hit") == 1)
    to_single_hit = sum(1 for x in to_graded if x.get("hit_single") == 1)
    to_miss = sum(1 for x in to_graded if x.get("hit") == 0)

    st.markdown(
        f"<div class='ledger-summary-grid'>"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>오늘의 TOP3 채점</div>"
        f"<div class='ls-main'>적중 {t3_hit} / {t3_tot}경기</div>"
        f"<div class='ls-meta'><span>미적중 {t3_miss}건</span><span>·</span><span>적중평균 {t3_avg}</span></div>"
        f"</div>"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>프로토 LIVE 채점</div>"
        f"<div class='ls-main'>적중 {pr_hit} / {pr_tot}경기</div>"
        f"<div class='ls-meta'><span>미적중 {pr_miss}건</span><span>·</span><span>적중평균 {pr_avg}</span></div>"
        f"</div>"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>{html.escape(sp['toto_tab_label'])} 채점</div>"
        f"<div class='ls-main'>적중 {to_hit} / {len(to_graded)}경기</div>"
        f"<div class='ls-meta'><span>단통 적중 {to_single_hit}건</span><span>·</span><span>미적중 {to_miss}건</span></div>"
        f"</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    fc1, fc2 = st.columns([1.8, 1.4])
    cat_choice = fc1.radio(
        "채점 부문 선택",
        ["proto", "top3", "toto14"],
        horizontal=True,
        format_func=lambda v: {
            "proto": f"프로토 LIVE 채점 ({pr_tot})",
            "top3": f"오늘의 TOP3 채점 ({t3_tot})",
            "toto14": f"{sp['toto_tab_label']} 채점 ({len(to_graded)})",
        }[v],
        key=f"pub_sc_cat_{sport_mode}",
    )
    res_filter = fc2.radio(
        "정산 결과 필터",
        ["all", "hit", "miss"],
        horizontal=True,
        format_func=lambda v: {"all": "전체 채점완료", "hit": "적중 경기", "miss": "미적중 경기"}[v],
        key=f"pub_sc_res_{sport_mode}",
    )

    target_rows = ledgers[cat_choice]
    filtered_rows = [
        r for r in target_rows
        if res_filter == "all"
        or (res_filter == "hit" and r.get("hit") == 1)
        or (res_filter == "miss" and r.get("hit") == 0)
    ]

    if not filtered_rows:
        st.info(f"현재 종료·정산된 {sp['label_ko']} 채점 완료 내역이 없습니다. (진행 중인 경기는 종료 즉시 자동 반영됩니다)")
        return

    for e in filtered_rows:
        hm = html.escape(str(e.get("home") or ""))
        aw = html.escape(str(e.get("away") or ""))
        lg = html.escape(str(e.get("league") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(e))
        f_sc = html.escape(str(e.get("final_score") or "-"))
        exp_sc = str(e.get("expected_score") or "").strip()
        exp_tag = f"<span class='vip-gold-tag'>유력결 {html.escape(exp_sc)}</span>" if (exp_sc and ":" in exp_sc) else ""
        t3_rk = int(e.get("top3_rank") or 0)
        t3_tag = f"<span class='vip-gold-tag'>🏆 TOP #{t3_rk}</span>" if t3_rk > 0 else ""

        if e.get("hit") == 1:
            res_badge = "<span class='vip-green-tag'>적중</span>"
            border_col = "rgba(16, 185, 129, 0.55)"
        elif e.get("hit") == 0:
            res_badge = "<span class='vip-red-tag'>미적중</span>"
            border_col = "rgba(239, 68, 68, 0.45)"
        else:
            res_badge = "<span class='vip-subtle-tag'>적특·보류</span>"
            border_col = "#1E293B"

        sc_badge = (
            f"<span class='vip-subtle-tag' style='color:#F8FAFC;font-weight:900;'>"
            f"{html.escape(sp['final_period_label'])} {f_sc}</span>"
        )

        if cat_choice == "toto14":
            s_mk = html.escape(str(e.get("single_pick") or "-"))
            t_mk = html.escape(str(e.get("ticket_pick") or s_mk))
            pk_line = f"공식 마킹: 주력 단통 {s_mk}" + (f" · 복수표 {t_mk}" if t_mk != s_mk else "")
        else:
            pk = html.escape(str(e.get("raw_pick") or "-"))
            od = float(e.get("decimal_odds") or 0.0)
            od_txt = f" · {od:.2f}배" if od > 1.0 else ""
            pk_line = f"공식픽: {pk}{od_txt}"

        rsn = html.escape(str(e.get("reason") or "").strip())
        mid_lbl = html.escape(str(e.get("match_id") or ""))
        st.markdown(
            f"<div class='match-card' style='border:1px solid {border_col};padding:16px 20px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<span style='color:#94A3B8;font-size:12.3px;font-weight:800;'>#{mid_lbl} · {lg} · {tm}</span>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{t3_tag}{exp_tag}{sc_badge}{res_badge}</div></div>"
            f"<div style='font-size:18px;font-weight:900;color:#F8FAFC;margin:8px 0 8px 0;'>{hm} vs {aw}</div>"
            f"<div style='color:#FFF3C4;font-size:15px;font-weight:900;margin-bottom:6px;'>📌 {pk_line}</div>"
            f"<div style='color:#CBD5E1;font-size:12.5px;line-height:1.55;'>{rsn}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )


def _load_manager_scorecard_entries(
    manager_data: Dict[str, Any],
    live_scores: Dict[str, Any],
    *,
    sport_mode: str = "soccer",
) -> List[Dict[str, Any]]:
    """Build Admin-only private Manager Investment Pick ledger from DB + locks + 15s live scores."""
    sp = _sport_paths(sport_mode)
    db_path: Path = sp["db_path"]
    entries_by_mid: Dict[str, Dict[str, Any]] = {}
    proto_settled_scores: Dict[str, str] = {}

    if db_path.is_file():
        try:
            with connect_sqlite(db_path, readonly=True) as conn:
                tables = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "predictions" in tables:
                    for rp in conn.execute(
                        "SELECT * FROM predictions WHERE COALESCE(is_toto14, 0) = 0 ORDER BY id DESC LIMIT 300"
                    ).fetchall():
                        rp_d = dict(rp)
                        mid_p = str(rp_d.get("match_id") or "").strip()
                        sc_p = str(rp_d.get("actual_score") or "").strip()
                        if (
                            mid_p
                            and str(rp_d.get("actual_result") or "").upper() == "FINISHED"
                            and sc_p
                            and sc_p != "-:-"
                        ):
                            proto_settled_scores[mid_p] = sc_p

                if "manager_predictions" in tables:
                    for rm in conn.execute(
                        "SELECT * FROM manager_predictions ORDER BY id DESC LIMIT 200"
                    ).fetchall():
                        rm_d = dict(rm)
                        mid_m = str(rm_d.get("match_id") or "").strip()
                        if not mid_m:
                            continue
                        act_sc_m = str(rm_d.get("actual_score") or "").strip()
                        if act_sc_m == "-:-":
                            act_sc_m = ""
                        entries_by_mid[mid_m] = {
                            "match_id": mid_m,
                            "owner_rank": int(rm_d.get("owner_rank") or 0),
                            "league": str(rm_d.get("league") or sp["label_ko"]),
                            "home": str(rm_d.get("home_team") or ""),
                            "away": str(rm_d.get("away_team") or ""),
                            "raw_pick": str(rm_d.get("raw_pick") or ""),
                            "decimal_odds": float(rm_d.get("decimal_odds") or 0.0),
                            "score_grain": str(rm_d.get("score_grain") or ""),
                            "expected_score": str(rm_d.get("expected_score") or ""),
                            "role_ko": str(rm_d.get("role_ko") or ""),
                            "stat_badge": str(rm_d.get("stat_badge") or ""),
                            "reason": str(rm_d.get("ai_note") or ""),
                            "fixture_id": int(rm_d.get("api_fixture_id") or 0),
                            "match_time": str(rm_d.get("match_time") or ""),
                            "kickoff_ts": rm_d.get("kickoff_ts"),
                            "actual_score": act_sc_m,
                            "actual_result": str(rm_d.get("actual_result") or "PENDING").upper(),
                            "is_correct": rm_d.get("is_correct"),
                        }
        except Exception:
            pass

    locks_doc = load_cached_json(sp["locks_path"], {}) or {}
    mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
    combined_live_sources: List[Dict[str, Any]] = list(mgr_locks.values()) + _extract_manager_list(manager_data)
    for mp in combined_live_sources:
        if not isinstance(mp, dict):
            continue
        mid = str(mp.get("match_id") or mp.get("id") or "").strip()
        raw_pk = str(mp.get("raw_pick") or mp.get("pick") or mp.get("label") or "").strip()
        if not mid or not raw_pk:
            continue
        cur = entries_by_mid.get(mid)
        kts_val = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
            mp.get("match_time") or mp.get("kickoff_at")
        )
        if cur is None:
            entries_by_mid[mid] = {
                "match_id": mid,
                "owner_rank": int(mp.get("owner_rank") or mp.get("rank") or 0),
                "league": str(mp.get("league") or mp.get("competition") or sp["label_ko"]),
                "home": str(mp.get("home") or ""),
                "away": str(mp.get("away") or ""),
                "home_logo": mp.get("home_logo"),
                "away_logo": mp.get("away_logo"),
                "raw_pick": raw_pk,
                "decimal_odds": float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                "score_grain": str(mp.get("score_grain") or ""),
                "expected_score": str(mp.get("expected_score") or ""),
                "role_ko": str(mp.get("role_ko") or ""),
                "stat_badge": str(mp.get("stat_badge") or ""),
                "reason": str(mp.get("reason") or mp.get("precision_reason_ko") or mp.get("ai_note") or ""),
                "fixture_id": int(mp.get("fixture_id") or mp.get("api_fixture_id") or 0),
                "match_time": str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                "kickoff_ts": kts_val,
                "actual_score": "",
                "actual_result": "PENDING",
                "is_correct": None,
            }
        else:
            if not cur.get("home_logo") and mp.get("home_logo"):
                cur["home_logo"] = mp.get("home_logo")
            if not cur.get("away_logo") and mp.get("away_logo"):
                cur["away_logo"] = mp.get("away_logo")
            if not cur.get("kickoff_ts") and kts_val is not None:
                cur["kickoff_ts"] = kts_val
            if not cur.get("fixture_id") and (mp.get("fixture_id") or mp.get("api_fixture_id")):
                cur["fixture_id"] = int(mp.get("fixture_id") or mp.get("api_fixture_id") or 0)

    now_ts = time.time()
    win_hrs = sp["active_window_hours"]
    resolved_list: List[Dict[str, Any]] = []
    for mid, item in entries_by_mid.items():
        kts = item.get("kickoff_ts") or parse_kst_timestamp(item.get("match_time"))
        item["kickoff_ts"] = kts
        lv = _resolve_live_info(item, live_scores)
        item["live"] = lv

        sc_final = item.get("actual_score") or proto_settled_scores.get(mid) or ""
        if not sc_final and isinstance(lv, dict) and lv.get("final"):
            sc_final = str(
                lv.get("final_score")
                if sport_mode == "basketball"
                else (lv.get("regulation_score") or lv.get("score") or "")
            ).replace(" ", "").strip()

        m_sc = re.match(r"^(\d+):(\d+)$", sc_final.replace(" ", "")) if sc_final else None
        if m_sc:
            hg, ag = int(m_sc.group(1)), int(m_sc.group(2))
            hit_val = item.get("is_correct")
            if hit_val is None or item.get("actual_result") != "FINISHED":
                hit_val = _grade_pick_any_sport(item.get("raw_pick"), hg, ag, sport_mode=sport_mode)
            item["state"] = "FINISHED"
            item["final_score"] = f"{hg}:{ag}"
            item["hit"] = int(hit_val) if hit_val is not None else None
        else:
            is_live_now = bool(
                (isinstance(lv, dict) and lv.get("is_live") and not lv.get("final"))
                or (kts is not None and 0 <= (now_ts - float(kts)) <= win_hrs * 3600.0)
            )
            item["state"] = "LIVE" if is_live_now else "UPCOMING"
            item["final_score"] = ""
            item["hit"] = None
        resolved_list.append(item)

    def _sort_key(x: Dict[str, Any]) -> Tuple[int, float]:
        st_order = {"FINISHED": 0, "LIVE": 1, "UPCOMING": 2}.get(x.get("state") or "UPCOMING", 2)
        kts_v = float(x.get("kickoff_ts") or 0.0)
        return (st_order, -kts_v if st_order != 2 else kts_v)

    resolved_list.sort(key=_sort_key)
    return resolved_list


def render_admin_private_manager_ledger() -> None:
    """Admin-only private review panel inside `⚙️ 회원·운영 관리` for Soccer & Basketball Manager TOP 10."""
    adm_sp = st.radio(
        "복기 종목 선택",
        ["soccer", "basketball"],
        horizontal=True,
        format_func=lambda v: "⚽ 축구 관리자픽 원장" if v == "soccer" else "🏀 농구 관리자픽 원장",
        key="adm_priv_mgr_sport_radio",
    )
    sp = _sport_paths(adm_sp)
    mgr_data = load_cached_json(sp["manager_path"], {}) or {}
    ls_data = _load_sport_live_scores(adm_sp)
    all_entries = _load_manager_scorecard_entries(mgr_data, ls_data, sport_mode=adm_sp)

    fin_entries = [e for e in all_entries if e.get("state") == "FINISHED"]
    hit_cnt = sum(1 for e in fin_entries if e.get("hit") == 1)
    miss_cnt = sum(1 for e in fin_entries if e.get("hit") == 0)
    live_cnt = sum(1 for e in all_entries if e.get("state") == "LIVE")
    up_cnt = sum(1 for e in all_entries if e.get("state") == "UPCOMING")

    ch1, ch2 = st.columns([3.2, 1])
    ch1.caption(f"대표님 전용 비공개 {sp['label_ko']} 관리자 투자픽 복기 원장입니다. (일반 회원 [채점 노트]에는 노출되지 않습니다)")
    if ch2.button("🔄 즉시 채점 정산", key=f"adm_mgr_sc_sync_{adm_sp}", use_container_width=True):
        with st.spinner(f"{sp['label_ko']} 관리자픽 종료 경기 즉시 정산 중..."):
            cyc = _run_sport_cycles(adm_sp, run_master=False)
            res_s = cyc.get("score") or {}
        st.success(
            f"정산 완료: 프로토 {res_s.get('settled', 0)}건 · 관리자픽 {res_s.get('manager_settled', 0)}건 반영"
        )
        st.rerun()

    st.markdown(
        f"<div class='admin-stat-grid'>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>종료 채점 완료</div>"
        f"<div style='font-size:20px;font-weight:900;color:#F8FAFC;'>{len(fin_entries)}경기</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>적중 완료</div>"
        f"<div style='font-size:20px;font-weight:900;color:#10B981;'>{hit_cnt}경기 적중</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>미적중</div>"
        f"<div style='font-size:20px;font-weight:900;color:#F87171;'>{miss_cnt}경기</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>현재 LIVE · 예정</div>"
        f"<div style='font-size:20px;font-weight:900;color:#E5C158;'>LIVE {live_cnt} · 예정 {up_cnt}</div></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    flt = st.radio(
        "관리자픽 복기 필터",
        ["finished", "active", "all"],
        horizontal=True,
        format_func=lambda v: {
            "finished": f"종료 채점완료 ({len(fin_entries)})",
            "active": f"실시간 LIVE · 예정 ({live_cnt + up_cnt})",
            "all": f"전체 ({len(all_entries)})",
        }[v],
        key=f"adm_mgr_filter_{adm_sp}",
    )

    shown = [
        e for e in all_entries
        if flt == "all"
        or (flt == "finished" and e.get("state") == "FINISHED")
        or (flt == "active" and e.get("state") != "FINISHED")
    ]
    if not shown:
        st.info("해당 조건의 관리자 투자픽 내역이 없습니다.")
        return

    for e in shown:
        hm = html.escape(str(e.get("home") or ""))
        aw = html.escape(str(e.get("away") or ""))
        lg = html.escape(str(e.get("league") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(e))
        pk = html.escape(str(e.get("raw_pick") or "-"))
        od = float(e.get("decimal_odds") or 0.0)
        od_txt = f" · {od:.2f}배" if od > 1.0 else ""
        exp_sc = str(e.get("expected_score") or "").strip()
        exp_tag = f"<span class='vip-gold-tag'>유력결 {html.escape(exp_sc)}</span>" if (exp_sc and ":" in exp_sc) else ""
        rk_num = int(e.get("owner_rank") or 0)
        rk_tag = f"<span class='vip-subtle-tag'>TOP #{rk_num:02d}</span>" if rk_num > 0 else ""

        st_mode = e.get("state")
        if st_mode == "FINISHED":
            f_sc = html.escape(str(e.get("final_score") or "-"))
            sc_badge = f"<span class='vip-subtle-tag' style='color:#F8FAFC;font-weight:900;'>{html.escape(sp['final_period_label'])} {f_sc}</span>"
            if e.get("hit") == 1:
                res_badge = "<span class='vip-green-tag'>적중</span>"
                border_col = "rgba(16, 185, 129, 0.55)"
            elif e.get("hit") == 0:
                res_badge = "<span class='vip-red-tag'>미적중</span>"
                border_col = "rgba(239, 68, 68, 0.45)"
            else:
                res_badge = "<span class='vip-subtle-tag'>적특·보류</span>"
                border_col = "#1E293B"
        elif st_mode == "LIVE":
            lv = e.get("live") if isinstance(e.get("live"), dict) else {}
            if lv and (lv.get("score") or lv.get("regulation_score") or lv.get("final_score")):
                sc_l, lbl_l, _ = _format_live_state_label(lv, sport_mode=adm_sp)
                sc_badge = f"<span class='vip-gold-tag'>{html.escape(lbl_l)} · {html.escape(sc_l)}</span>"
            else:
                sc_badge = "<span class='vip-gold-tag'>🔴 LIVE 진행중</span>"
            res_badge = "<span class='vip-ice-tag'>진행중 · 자동채점 대기</span>"
            border_col = "rgba(212, 175, 55, 0.55)"
        else:
            sc_badge = f"<span class='vip-subtle-tag'>{tm} 예정</span>"
            res_badge = "<span class='vip-subtle-tag'>경기 대기</span>"
            border_col = "#1E293B"

        rsn = html.escape(str(e.get("reason") or "").strip())
        st.markdown(
            f"<div class='match-card' style='border:1px solid {border_col};padding:16px 20px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<span style='color:#94A3B8;font-size:12.3px;font-weight:800;'>{lg} · {tm}</span>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{rk_tag}{exp_tag}</div></div>"
            f"<div style='font-size:18px;font-weight:900;color:#F8FAFC;margin:8px 0 10px 0;'>{hm} vs {aw}</div>"
            f"<div style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px;'>"
            f"{sc_badge}{res_badge}</div>"
            f"<div style='color:#7DD3FC;font-size:15px;font-weight:900;margin-bottom:6px;'>"
            f"🎯 관리자 공식픽: {pk}{od_txt}</div>"
            f"<div style='color:#CBD5E1;font-size:12.5px;line-height:1.55;'>{rsn}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )


def render_toto14_section(
    toto_rows: List[Dict[str, Any]],
    active_role: str,
    has_full_toto: bool,
    toto_limit: Optional[int],
    live_scores: Optional[Dict[str, Any]] = None,
    *,
    sport_mode: str = "soccer",
) -> None:
    sp = _sport_paths(sport_mode)
    is_bk = sport_mode == "basketball"
    mark_choices: Tuple[str, str, str] = ("승", "5", "패") if is_bk else ("승", "무", "패")
    mid_mark_name = "주력 5(5점차 이내)" if is_bk else "주력 무승부"

    ls_map = live_scores if isinstance(live_scores, dict) else {}
    rnds = [str(x.get("round_id") or "") for x in toto_rows if isinstance(x, dict) and x.get("round_id")]
    r_txt = f"제 {rnds[0]}회차 · " if rnds else ""
    is_vip = active_role in {ROLE_PREMIUM, ROLE_ADMIN}

    st.markdown(
        f"<div class='section-intro'><div><h2>TOTO 14 · {html.escape(sp['toto_full_title'])} 정밀 마킹</h2>"
        f"<p>{html.escape(r_txt)}대중 투표율이나 인위적 배분 없이 14경기 모두 실전 데이터와 5단계 {html.escape(sp['logic_ko'])}로 판정한 마킹입니다.</p></div></div>",
        unsafe_allow_html=True,
    )

    if not toto_rows:
        st.info(
            f"현재 발매 중인 {sp['toto_full_title']} 회차가 없습니다. "
            f"(지난 마감 회차는 [채점 노트]에서 확인 가능하며, 신규 회차 발매 즉시 자동 분석됩니다)"
        )
        return

    vis_list = toto_rows[: int(toto_limit)] if (not has_full_toto and toto_limit is not None) else toto_rows

    plan_mode = "1k"
    if is_vip:
        plan_mode = st.radio(
            "💎 VIP 소액 고효율 마킹 플랜 선택",
            ["1k", "4k", "8k"],
            index=1,
            horizontal=True,
            format_func=lambda v: {
                "1k": "🎯 1,000원 단통표 (14단통)",
                "4k": "⚡ 4,000원 실속표 (초박빙 2복수)",
                "8k": "🛡️ 8,000원 방어표 (초박빙 3복수)",
            }[v],
            key=f"dj_toto14_plan_radio_{sport_mode}",
        )

    def _norm_mk(m_val: Any) -> str:
        s = str(m_val or "").strip().replace("⑤", "5")
        return s

    max_swings = 0 if (not is_vip or plan_mode == "1k") else (2 if plan_mode == "4k" else 3)
    swing_games = [x for x in vis_list if 1 <= int(x.get("swing_rank") or 0) <= max_swings]
    comb_cnt = 2 ** len(swing_games)
    mid_cnt = sum(
        1 for x in vis_list
        if _norm_mk(x.get("primary_mark") or x.get("prob_pick") or x.get("pick")) == mark_choices[1]
    )
    plan_title = {
        "1k": "1,000원 순수 논리 14단통 기본표",
        "4k": "4,000원 초박빙 2복수 실속표",
        "8k": "8,000원 초박빙 3복수 방어표",
    }[plan_mode]

    st.markdown(
        f"<div class='vip-toto-summary'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;'>"
        f"<div><span class='vip-gold-tag'>{html.escape(plan_title)}</span>"
        f"<div style='color:#F8FAFC;font-size:17px;font-weight:900;margin-top:6px;'>"
        f"총 {comb_cnt}조합 · 예상 구매금액 {comb_cnt * 1000:,}원</div></div>"
        f"<div style='color:#CBD5E1;font-size:12.5px;'>복수 마킹 {len(swing_games)}경기 · {mid_mark_name} {mid_cnt}경기</div>"
        f"</div></div>",
        unsafe_allow_html=True,
    )

    if active_role == ROLE_ADMIN and swing_games:
        sw_desc = " / ".join(
            f"{x.get('game_no') or x.get('num')}경기 {x.get('home')}vs{x.get('away')}({x.get('candidate_multi_label') or '+'.join(str(m) for m in (x.get('candidate_multi_marks') or []))})"
            for x in swing_games
        )
        st.caption(f"📌 **스윙 복수 배치 경기:** {sw_desc}")

    for idx, it in enumerate(vis_list, start=1):
        gno = int(it.get("game_no") or it.get("num") or idx)
        hm = html.escape(str(it.get("home") or ""))
        aw = html.escape(str(it.get("away") or ""))
        lg = html.escape(str(it.get("league") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(it))
        pmk = _norm_mk(it.get("primary_mark") or it.get("prob_pick") or it.get("pick") or "승")

        srk = int(it.get("swing_rank") or 0)
        use_multi = is_vip and (1 <= srk <= max_swings)
        raw_multi = it.get("candidate_multi_marks") or it.get("multi_marks")
        if not raw_multi and it.get("ev_pick"):
            raw_multi = [x for x in re.split(r"[+/]", str(it["ev_pick"])) if x.strip()]
        marks = [_norm_mk(m) for m in (raw_multi or [pmk])] if use_multi else [pmk]

        chip = (
            "<span class='vip-subtle-tag'>철기둥 단통</span>"
            if it.get("is_pillar")
            else (f"<span class='vip-gold-tag'>스윙 복수 #{srk} ({'+'.join(marks)})</span>" if use_multi else "<span class='vip-ice-tag'>단통 추천</span>")
        )
        lv_t = _resolve_live_info(it, ls_map)
        live_tag_html = ""
        if lv_t and (lv_t.get("is_live") or lv_t.get("final")) and (lv_t.get("score") or lv_t.get("regulation_score") or lv_t.get("final_score")):
            sc_t, st_t, col_t = _format_live_state_label(lv_t, sport_mode=sport_mode)
            live_tag_html = f"<span style='color:{col_t};font-size:12px;font-weight:900;margin-left:8px;'>[{html.escape(st_t)} {html.escape(sc_t)}]</span>"

        def _box_caption(mk_sym: str) -> str:
            if mk_sym == pmk:
                return "주력 마킹 (5점차 이내)" if (is_bk and mk_sym == "5") else "주력 마킹"
            if mk_sym in marks:
                return "복수 방어 (5점차 이내)" if (is_bk and mk_sym == "5") else "복수 방어"
            return "5점차 이내" if (is_bk and mk_sym == "5") else "-"

        boxes_html = "".join(
            f"<div class='vip-wdl-box {'primary' if mk == pmk else ('secondary' if mk in marks else '')}'>"
            f"<div style='font-size:15px;font-weight:900;'>{mk}</div>"
            f"<div style='font-size:11.2px;margin-top:2px;font-weight:700;'>{_box_caption(mk)}</div></div>"
            for mk in mark_choices
        )
        rsn_t = html.escape(str(it.get("reason_ko") or it.get("reason") or it.get("ai_note") or "").strip())
        st.markdown(
            f"<div class='vip-toto-card'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<div><span style='color:#E5C158;font-weight:900;font-size:13px;'>제 {gno:02d}경기</span> "
            f"<span style='color:#94A3B8;font-size:12px;'>{lg} · {tm}</span>{live_tag_html}</div>{chip}</div>"
            f"<div style='display:flex;align-items:center;gap:10px;margin:8px 0;'>"
            f"{_logo_img_html(it.get('home_logo'), 30, sport_mode=sport_mode)}"
            f"<span style='color:#F8FAFC;font-size:16.5px;font-weight:900;'>{hm} vs {aw}</span>"
            f"{_logo_img_html(it.get('away_logo'), 30, sport_mode=sport_mode)}</div>"
            f"<div class='vip-wdl-grid'>{boxes_html}</div>"
            f"<div style='color:#94A3B8;font-size:12.2px;margin-top:8px;line-height:1.5;'>{rsn_t}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    if not has_full_toto and len(toto_rows) > len(vis_list):
        st.markdown(
            f"<div class='vip-lock-card' style='text-align:center;'>"
            f"<div style='color:#E5C158;font-size:11px;font-weight:900;'>PRIVATE TOTO 14</div>"
            f"<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 제 {len(vis_list)+1}~14경기 전체 마킹 및 스윙 복수표는 3차·4차 회원 전용입니다</h4>"
            f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>3차 유료회원·4차 VIP회원 전환 시 14경기 전 경기 마킹이 즉시 공개됩니다.</p></div>",
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# 6. Sidebar Lounge (Login / Signup / Membership Upgrade / 1:1 Secret Inquiry)
# ---------------------------------------------------------------------------
def render_sidebar_lounge() -> None:
    st.sidebar.markdown(
        "<div style='padding:12px 14px;background:linear-gradient(145deg,rgba(212,175,55,0.14),rgba(12,18,32,0.95));"
        "border:1px solid rgba(212,175,55,0.35);border-radius:12px;margin-bottom:12px;'>"
        "<div style='color:#E5C158;font-size:11px;font-weight:900;letter-spacing:1.4px;'>PRIVATE VIP LOUNGE</div>"
        "<div style='color:#F8FAFC;font-size:16px;font-weight:900;margin-top:2px;'>D.J SPORTS 멤버십</div></div>",
        unsafe_allow_html=True,
    )

    if st.session_state.get("next_auth_menu"):
        st.session_state["auth_menu"] = st.session_state.pop("next_auth_menu")

    flash = st.session_state.pop("auth_flash", None)
    if flash:
        st.sidebar.success(str(flash))

    if not st.session_state.get("logged_in"):
        choice = st.sidebar.selectbox("메뉴 선택", ["로그인", "회원가입"], key="auth_menu")
        if choice == "로그인":
            with st.sidebar.form("sidebar-login-form"):
                u_in = st.text_input("아이디", key="sb_login_user")
                p_in = st.text_input("비밀번호", type="password", key="sb_login_pw")
                ok_btn = st.form_submit_button("로그인", use_container_width=True)
            if ok_btn:
                user = authenticate_user(u_in, p_in)
                if user:
                    begin_user_session(user)
                    st.session_state["auth_flash"] = f"환영합니다, {user['display_name']}님!"
                    st.rerun()
                else:
                    st.sidebar.warning("아이디 또는 비밀번호를 확인해주세요.")
        else:
            with st.sidebar.form("sidebar-signup-form"):
                nu = st.text_input("사용할 아이디 (3~24자)", key="sb_su_user")
                nd = st.text_input("표시 닉네임 (선택)", key="sb_su_disp")
                np1 = st.text_input("비밀번호 (8자 이상)", type="password", key="sb_su_pw1")
                np2 = st.text_input("비밀번호 확인", type="password", key="sb_su_pw2")
                c_ad = st.checkbox("만 19세 이상입니다.", key="sb_su_ad")
                c_sv = st.checkbox("서비스 이용 안내에 동의합니다.", key="sb_su_sv")
                c_pr = st.checkbox("개인정보 수집·이용에 동의합니다.", key="sb_su_pr")
                su_btn = st.form_submit_button("무료 회원가입", use_container_width=True)
            if su_btn:
                ok, msg = submit_registration(nu, nd, np1, np2, c_ad, c_sv, c_pr)
                if ok:
                    st.session_state["auth_flash"] = f"{msg} 로그인해주세요."
                    st.session_state["next_auth_menu"] = "로그인"
                    st.rerun()
                else:
                    st.sidebar.error(msg)
        return

    cur_role = normalize_role(st.session_state.get("role", ROLE_FREE))
    uname = str(st.session_state.get("username") or "회원")
    r_label = ROLE_LABELS.get(cur_role, "1차 일반회원")
    exp_str = format_membership_expiry(st.session_state.get("supporter_expires_at"))

    st.sidebar.markdown(
        f"<div style='padding:12px 14px;background:#0B101D;border:1px solid #1E293B;border-radius:12px;margin-bottom:10px;'>"
        f"<div style='color:#F8FAFC;font-weight:900;font-size:15px;'>{html.escape(uname)} 님</div>"
        f"<div style='color:#E5C158;font-size:12.5px;font-weight:800;margin-top:3px;'>등급: {html.escape(r_label)}</div>"
        + (f"<div style='color:#94A3B8;font-size:11.5px;margin-top:3px;'>만료일: {html.escape(exp_str)}</div>" if exp_str else "")
        + "</div>",
        unsafe_allow_html=True,
    )

    if cur_role != ROLE_ADMIN:
        with st.sidebar.expander("💳 유료·VIP 멤버십 전환·연장 신청"):
            req_tier = st.selectbox(
                "신청 등급",
                [ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM],
                format_func=lambda r: ROLE_LABELS.get(r, r),
                key="sb_req_tier",
            )
            req_days = st.selectbox("이용 기간", [30, 14, 7, 90], format_func=lambda d: f"{d}일권", key="sb_req_days")
            dep_nm = st.text_input("입금자명", key="sb_req_dep")
            req_note = st.text_area("메모 (선택)", height=60, key="sb_req_note")
            if st.button("승인 요청 보내기", key="sb_req_btn", type="primary", use_container_width=True):
                ok_r, msg_r = request_supporter(
                    int(st.session_state["user_id"]), dep_nm, req_note,
                    requested_tier=req_tier, requested_days=int(req_days),
                )
                (st.success if ok_r else st.error)(msg_r)

        with st.sidebar.expander("💬 대표 관리자 1:1 비밀 문의"):
            iq_cat = st.selectbox("문의 분류", ["등급·입금문의", "분석·픽문의", "기타건의"], key="sb_iq_cat")
            iq_txt = st.text_area("문의 내용", height=80, key="sb_iq_txt")
            if st.button("비밀 문의 등록", key="sb_iq_btn", use_container_width=True):
                ok_i, msg_i = create_member_inquiry(int(st.session_state["user_id"]), uname, iq_cat, iq_txt)
                (st.success if ok_i else st.error)(msg_i)
            my_inqs = list_member_inquiries(uname)
            for mi in my_inqs[:5]:
                st.caption(f"[{mi.get('created_at')}] {mi.get('content')}")
                if mi.get("admin_reply"):
                    st.info(f"↳ 관리자 답변: {mi['admin_reply']}")

    with st.sidebar.expander("🔑 비밀번호 변경"):
        with st.form("sb_pw_form", clear_on_submit=True):
            cpw = st.text_input("현재 비밀번호", type="password")
            npw = st.text_input("새 비밀번호 (8자 이상)", type="password")
            npw2 = st.text_input("새 비밀번호 확인", type="password")
            pw_ok = st.form_submit_button("변경 저장", use_container_width=True)
        if pw_ok:
            if npw != npw2:
                st.error("새 비밀번호 확인이 일치하지 않습니다.")
            else:
                ok_p, msg_p = change_own_password(int(st.session_state["user_id"]), cpw, npw)
                (st.success if ok_p else st.error)(msg_p)

    if cur_role != ROLE_ADMIN and ADMIN_BOOTSTRAP_USERNAME and hmac.compare_digest(uname.casefold(), ADMIN_BOOTSTRAP_USERNAME.casefold()):
        with st.sidebar.expander("🔐 운영자 권한 인증", expanded=True):
            with st.form("sb_adm_boot"):
                adm_tok = st.text_input("관리자 인증키", type="password")
                b_sub = st.form_submit_button("관리자 권한 활성화", use_container_width=True)
            if b_sub:
                ok_b, msg_b = bootstrap_admin(
                    int(st.session_state["user_id"]), uname, adm_tok,
                    ADMIN_BOOTSTRAP_USERNAME, ADMIN_BOOTSTRAP_TOKEN,
                )
                if ok_b:
                    st.session_state["role"] = ROLE_ADMIN
                    st.rerun()
                else:
                    st.error(msg_b)

    if cur_role == ROLE_ADMIN:
        pend_r = sum(1 for r in list_support_requests() if r.get("status") == "pending")
        pend_i = sum(1 for x in list_member_inquiries() if x.get("status") == "pending")
        st.sidebar.info(f"⚙️ 승인 대기 {pend_r}건 · 미답변 문의 {pend_i}건\n(상단 [⚙️ 회원·운영 관리] 탭에서 처리)")

    if st.sidebar.button("로그아웃 →", key="sb_logout_btn", use_container_width=True):
        tok = st.session_state.get("auth_token") or read_auth_query_token()
        revoke_login_session(str(tok or ""))
        clear_auth_query_token()
        for k in ("logged_in", "user_id", "username", "display_name", "auth_token", "supporter_expires_at"):
            st.session_state[k] = False if k == "logged_in" else (None if k in ("user_id", "supporter_expires_at") else "")
        st.session_state["role"] = ROLE_GUEST
        st.rerun()


# ---------------------------------------------------------------------------
# 7. Admin Management Center Tab (`⚙️ 회원·운영 관리`)
# ---------------------------------------------------------------------------
def render_admin_management_tab() -> None:
    st.markdown(
        "<div class='section-intro'><div><h2>⚙️ PRIVATE CLUB · 회원 · 정원 · 공지 · 관리자픽 복기 통합 관리센터</h2>"
        "<p>관리자 투자픽 비공개 채점 복기, 클럽 정원 잠금, 등급별 화면 미리보기, 입금 승인, 1:1 문의 답변 및 공지를 관리합니다.</p></div></div>",
        unsafe_allow_html=True,
    )

    with st.expander("🎯 관리자 투자픽 비공개 복기 원장 (축구 · 농구 실시간/종료 자동채점)", expanded=False):
        render_admin_private_manager_ledger()

    actor_id = int(st.session_state.get("user_id") or 0)
    all_users = list_users()
    pend_reqs = [r for r in list_support_requests() if r.get("status") == "pending"]
    all_inqs = list_member_inquiries()
    pend_inqs = [x for x in all_inqs if x.get("status") == "pending"]
    qi = get_club_quota_status()
    unotes = get_all_admin_user_notes()
    paid_cnt = sum(1 for u in all_users if u.get("role") in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM})

    st.markdown(
        f"<div class='admin-stat-grid'>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>전체 회원 / 정원</div>"
        f"<div style='font-size:20px;font-weight:900;color:#F8FAFC;'>{qi['current']} / {qi['max_members']}명</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>유료·VIP 이용자</div>"
        f"<div style='font-size:20px;font-weight:900;color:#E5C158;'>{paid_cnt}명</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>입금 승인 대기</div>"
        f"<div style='font-size:20px;font-weight:900;color:#38BDF8;'>{len(pend_reqs)}건</div></div>"
        f"<div class='admin-stat-box'><div style='color:#8B9BB4;font-size:12px;'>1:1 미답변 문의</div>"
        f"<div style='font-size:20px;font-weight:900;color:#F87171;'>{len(pend_inqs)}건</div></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    qc1, qc2 = st.columns([1.3, 1.7])
    with qc1:
        k1, k2, k3 = st.columns([1, 1.3, 1])
        n_mx = k1.number_input("목표 정원", 10, 5000, int(qi["max_members"]), 10, key="adm_mx")
        lk_m = k2.selectbox(
            "가입 상태", [False, True],
            index=1 if qi["signup_locked"] else 0,
            format_func=lambda v: "🔒 비공개 잠금" if v else "🟢 가입 열림",
            key="adm_lk",
        )
        if k3.button("정원 저장", key="adm_sq", type="primary", use_container_width=True):
            set_club_quota_settings(int(n_mx), bool(lk_m))
            st.rerun()
    with qc2:
        pvo = ["admin", "premium", "tier3", "paid", "free", "guest"]
        cpv = st.session_state.get("admin_preview_tier") if st.session_state.get("admin_preview_tier") in pvo else "admin"
        spv = st.radio(
            "🖥️ 등급별 화면 실시간 미리보기",
            pvo,
            index=pvo.index(cpv),
            horizontal=True,
            format_func=lambda v: {
                "admin": "관리자", "premium": "4차VIP", "tier3": "3차유료",
                "paid": "2차유료", "free": "1차일반", "guest": "비회원",
            }[v],
            key="adm_prev_radio",
        )
        if spv != cpv:
            st.session_state["admin_preview_tier"] = spv
            st.rerun()

    st.markdown("<hr style='border-color:#1A2438;margin:14px 0;'>", unsafe_allow_html=True)
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown(f"**💳 입금 · 전환 승인 대기 ({len(pend_reqs)}건)**")
        for req in pend_reqs:
            rid = int(req["id"])
            rt = normalize_role(req.get("requested_tier") or ROLE_PAID)
            if rt not in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM}:
                rt = ROLE_PAID
            rdays = int(req.get("requested_days") or 30)
            st.markdown(
                f"<div class='vip-ledger-row' style='padding:10px 14px;'>"
                f"<b>#{rid} {html.escape(str(req.get('username')))}</b> · 입금자: <b>{html.escape(str(req.get('depositor_name')))}</b> "
                f"({rdays}일) <span style='color:#94A3B8;font-size:12px;'>{html.escape(str(req.get('note') or ''))}</span></div>",
                unsafe_allow_html=True,
            )
            r1, r2, r3 = st.columns([2, 1, 1])
            gt = r1.selectbox(
                "승인 등급", [ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM],
                index=[ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM].index(rt),
                format_func=lambda x: ROLE_LABELS.get(x, x),
                key=f"rqg_{rid}",
            )
            if r2.button(f"승인({rdays}일)", key=f"rqo_{rid}", type="primary", use_container_width=True):
                review_support_request(actor_id, rid, "approved", grant_role=gt, days=rdays)
                st.rerun()
            if r3.button("반려", key=f"rqn_{rid}", use_container_width=True):
                review_support_request(actor_id, rid, "rejected")
                st.rerun()
        if not pend_reqs:
            st.caption("대기 중인 입금 요청이 없습니다.")

    with col_r:
        st.markdown(f"**💬 회원 1:1 비밀 문의함 (미답변 {len(pend_inqs)}건)**")
        for iq in all_inqs[:8]:
            iid = int(iq["id"])
            isp = iq.get("status") == "pending"
            st.markdown(
                f"<div class='vip-ledger-row' style='padding:10px 14px;'>"
                f"<span style='color:{'#38BDF8' if isp else '#10B981'};font-weight:800;'>[{'미답변' if isp else '답변완료'}]</span> "
                f"<b>{html.escape(str(iq.get('username')))}</b> ({html.escape(str(iq.get('category')))}): "
                f"{html.escape(str(iq.get('content')))}</div>",
                unsafe_allow_html=True,
            )
            p1, p2 = st.columns([3, 1])
            rv = p1.text_input("답변", value=str(iq.get("admin_reply") or ""), key=f"iqr_{iid}", label_visibility="collapsed", placeholder="답변 입력...")
            if p2.button("저장", key=f"iqb_{iid}", type="primary" if isp else "secondary", use_container_width=True):
                reply_member_inquiry(iid, rv)
                st.rerun()
        if not all_inqs:
            st.caption("접수된 1:1 문의가 없습니다.")

    st.markdown("<hr style='border-color:#1A2438;margin:14px 0;'>", unsafe_allow_html=True)
    q_kw = st.text_input("🔍 회원 아이디 / 닉네임 / 전담메모 검색", key="mgmt_q").strip().lower()
    now_u = datetime.now(timezone.utc)
    trs: List[str] = []
    for u in all_users:
        unm = str(u.get("username") or "")
        dnm = str(u.get("display_name") or "")
        ur = normalize_role(u.get("role"))
        um = unotes.get(unm, "")
        if q_kw and (q_kw not in unm.lower() and q_kw not in dnm.lower() and q_kw not in um.lower()):
            continue
        ex_r = str(u.get("supporter_expires_at") or "").strip()
        dp = "-"
        if ex_r and ur in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM}:
            try:
                rem_d = max(0, (datetime.fromisoformat(ex_r.replace("Z", "+00:00")) - now_u).days + 1)
                dp = f"D-{rem_d}일"
            except Exception:
                dp = "이용중"
        st_lbl = "정상" if u.get("status") == "active" else "정지"
        trs.append(
            f"<tr><td><b>{html.escape(unm)}</b> <span style='color:#8B9BB4;'>({html.escape(dnm)})</span></td>"
            f"<td>{html.escape(ROLE_LABELS.get(ur, ur))}</td><td>{dp}</td><td>{st_lbl}</td>"
            f"<td>{html.escape(um)}</td></tr>"
        )
    if trs:
        st.markdown(
            "<div class='admin-tbl-wrap'><table class='admin-tbl'><thead>"
            "<tr><th>계정(닉네임)</th><th>등급</th><th>잔여기간</th><th>상태</th><th>전담메모</th></tr>"
            "</thead><tbody>" + "".join(trs[:80]) + "</tbody></table></div>",
            unsafe_allow_html=True,
        )

    if all_users:
        a1, a2, a3 = st.columns(3)
        su = a1.selectbox("대상 회원", [u["username"] for u in all_users], key="m_su")
        uo = next(u for u in all_users if u["username"] == su)
        cr = normalize_role(uo["role"])
        role_opts = [ROLE_FREE, ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM, ROLE_ADMIN]
        nr = a1.selectbox(
            "변경 등급", role_opts,
            index=role_opts.index(cr) if cr in role_opts else 0,
            format_func=lambda r: ROLE_LABELS.get(r, r),
            key="m_nr",
        )
        gd = a2.selectbox("부여 일수", [30, 7, 14, 60, 90], format_func=lambda d: f"{d}일 부여", key="m_gd")
        if a2.button("등급 적용", key="m_ab", type="primary", use_container_width=True):
            ok_s, msg_s = set_user_role(actor_id, su, nr, days=int(gd))
            (st.success if ok_s else st.error)(msg_s)
            st.rerun()

        mm = a3.text_input("📝 고객 전담 메모", value=unotes.get(su, ""), key=f"m_nt_{su}")
        if a3.button("메모 저장", key="m_nb", use_container_width=True):
            set_admin_user_note(su, mm)
            st.rerun()

        with st.expander("🔐 회원 계정 정지/복구 및 임시 비밀번호 초기화"):
            b1, b2 = st.columns(2)
            next_st = "suspended" if uo.get("status") == "active" else "active"
            btn_st_lbl = "계정 일시정지" if next_st == "suspended" else "계정 정상복구"
            if b1.button(btn_st_lbl, key="adm_toggle_status", use_container_width=True):
                ok_t, msg_t = set_user_status(actor_id, su, next_st)
                (st.success if ok_t else st.error)(msg_t)
                st.rerun()
            if b2.button("임시 비밀번호 발급·초기화", key="adm_reset_pw", use_container_width=True):
                ok_pw, msg_pw, issued = admin_reset_user_password(actor_id, su)
                if ok_pw:
                    st.success(f"{msg_pw} → 임시 비밀번호: `{issued}`")
                else:
                    st.error(msg_pw)

    with st.expander("📢 상단 공지 배너 · 팝업 등록 및 관리"):
        with st.form("adm_notice_form", clear_on_submit=True):
            nt_title = st.text_input("공지 제목")
            nt_body = st.text_area("공지 내용", height=80)
            nc1, nc2, nc3 = st.columns(3)
            nt_mode = nc1.selectbox("표시 방식", ["banner", "popup"], format_func=lambda m: "상단 배너" if m == "banner" else "접속 팝업")
            nt_aud = nc2.selectbox("공개 대상", ["all", "guest", "free", "paid", "tier3", "premium"])
            nt_end = nc3.text_input("종료일 (YYYY-MM-DD, 비우면 상시)")
            nt_link = st.text_input("연결 링크 (선택, https://...)")
            if st.form_submit_button("공지 등록", use_container_width=True):
                ok_n, msg_n = create_notice(
                    actor_id, nt_title, nt_body,
                    notice_mode=nt_mode, notice_audience=nt_aud,
                    notice_end_at=nt_end or None, notice_link=nt_link,
                )
                (st.success if ok_n else st.error)(msg_n)
                if ok_n:
                    st.rerun()

        for n_row in list_notices(include_hidden=True, limit=10):
            nid = int(n_row["id"])
            vis = n_row.get("status") == "visible"
            nc_a, nc_b = st.columns([4, 1])
            nc_a.caption(f"[{'노출중' if vis else '숨김'} · {n_row.get('notice_mode')}] {n_row.get('title')}")
            if nc_b.button("숨기기" if vis else "노출", key=f"nt_vis_{nid}", use_container_width=True):
                set_notice_visibility(actor_id, nid, not vis)
                st.rerun()


# ---------------------------------------------------------------------------
# 8. Main App Execution Flow
# ---------------------------------------------------------------------------
def main() -> None:
    ensure_clean_version_slate()
    init_member_db()
    inject_vip_lounge_css()
    restore_or_refresh_session()
    mount_silent_live_watcher()
    render_sidebar_lounge()

    real_role = normalize_role(st.session_state.get("role", ROLE_GUEST))
    active_role = real_role
    if real_role == ROLE_ADMIN and st.session_state.get("admin_preview_tier") in {
        "admin", "premium", "tier3", "paid", "free", "guest"
    }:
        active_role = normalize_role(st.session_state["admin_preview_tier"])

    sport_mode = "basketball" if st.session_state.get("dj_sport_mode") == "basketball" else "soccer"
    sp = _sport_paths(sport_mode)

    access = get_access_profile(active_role)
    dashboard_data = load_cached_json(sp["dashboard_path"], {}) or {}
    manager_data = load_cached_json(sp["manager_path"], {}) or {}
    live_scores = _load_sport_live_scores(sport_mode)

    now_epoch = time.time()
    proto_cards: List[Dict[str, Any]] = [
        c for c in (dashboard_data.get("proto") or [])
        if isinstance(c, dict) and not _is_card_finished(c, live_scores, now_epoch, sport_mode=sport_mode)
    ]
    top3_cards: List[Dict[str, Any]] = [
        c for c in (dashboard_data.get("top3") or [])
        if isinstance(c, dict) and not _is_card_finished(c, live_scores, now_epoch, sport_mode=sport_mode)
    ]
    raw_toto_rows = (
        (dashboard_data.get("w5l14") or dashboard_data.get("toto14") or [])
        if sport_mode == "basketball"
        else (dashboard_data.get("toto14") or [])
    )
    toto14_rows: List[Dict[str, Any]] = [c for c in raw_toto_rows if isinstance(c, dict)]
    active_mgr_cards = _collect_active_manager_slate(manager_data, live_scores, now_epoch, sport_mode=sport_mode)

    live_seen_keys: set[str] = set()
    for c_it in proto_cards + toto14_rows + active_mgr_cards:
        lv_it = _resolve_live_info(c_it, live_scores)
        if lv_it and lv_it.get("is_live") and not lv_it.get("final"):
            uk = str(lv_it.get("fixture_id") or lv_it.get("game_id") or c_it.get("id") or c_it.get("match_id") or "")
            if uk:
                live_seen_keys.add(uk)
    live_cnt = len(live_seen_keys)

    logo_uri = image_data_uri(BRAND_LOGO_PATH)
    mark_html = (
        f"<img class='brand-mark' src='{logo_uri}' alt='DJ'>"
        if logo_uri else "<div class='brand-mark'>DJ</div>"
    )
    hero_kicker = (
        "PURE BASKETBALL CAUSAL INTELLIGENCE"
        if sport_mode == "basketball"
        else "PURE FOOTBALL CAUSAL INTELLIGENCE"
    )
    hero_copy = (
        "베트맨 농구 기준점 설계 해독 · 페이스·공수효율·백투백 일정 · 해외 배당 흐름 5단계 인과검증 플랫폼"
        if sport_mode == "basketball"
        else "베트맨 기준점 설계 해독 · 실전 유효슈팅·전술 상성 데이터 · 해외 배당 흐름 5단계 인과검증 플랫폼"
    )
    settle_trust_tag = "최종(연장포함) 투명 자동채점" if sport_mode == "basketball" else "정규 90분 투명 자동채점"

    st.markdown(
        f"<div id='dj-page-top'></div>"
        f"<div class='back-to-top-wrap'><a class='back-to-top' href='#dj-page-top' target='_self'>↑ 맨 위로</a></div>"
        f"<section class='brand-shell' translate='no'>"
        f"<div class='brand-row'>{mark_html}<div>"
        f"<div class='brand-kicker'>{hero_kicker}</div>"
        f"<div class='brand-title'>D.J SPORTS <span>ANALYTICS</span></div>"
        f"<div class='brand-copy'>{hero_copy}</div>"
        f"<div class='brand-trust'>"
        f"<span>초기 공식픽 영구고정</span><span>15초 실시간 LIVE 스코어</span><span>{settle_trust_tag}</span>"
        f"</div></div></div></section>",
        unsafe_allow_html=True,
    )

    sp_c1, sp_c2 = st.columns(2)
    if sp_c1.button(
        "⚽ 축구 분석 라운지 (프로토 · 승무패 14)",
        key="top_switch_soccer",
        type="primary" if sport_mode == "soccer" else "secondary",
        use_container_width=True,
    ):
        if sport_mode != "soccer":
            st.session_state["dj_sport_mode"] = "soccer"
            st.rerun()
    if sp_c2.button(
        "🏀 농구 분석 라운지 (프로토 · 승5패 14)",
        key="top_switch_basketball",
        type="primary" if sport_mode == "basketball" else "secondary",
        use_container_width=True,
    ):
        if sport_mode != "basketball":
            st.session_state["dj_sport_mode"] = "basketball"
            st.rerun()

    st.markdown(
        f"<div class='status-grid'>"
        f"<div class='status-cell'><small>{html.escape(sp['label_ko'])} 예정·진행 분석</small><strong>{len(proto_cards)}경기</strong></div>"
        f"<div class='status-cell'><small>현재 {html.escape(sp['label_ko'])} LIVE</small><strong class='accent'>{live_cnt}경기</strong></div>"
        f"<div class='status-cell'><small>이용 상태</small><strong>{html.escape(access['status_label'])}</strong></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    if real_role == ROLE_ADMIN and active_role != ROLE_ADMIN:
        st.info(f"🖥️ 현재 **[{ROLE_LABELS.get(active_role, active_role)}]** 화면 미리보기 모드입니다. ([⚙️ 회원·운영 관리] 탭에서 복귀 가능)")

    if not st.session_state.get("logged_in"):
        st.markdown(
            "<div class='join-strip'>"
            "<strong>오늘의 TOP3 공식픽을 무료로 확인해보세요</strong>"
            "<span>1차 일반회원 무료 가입 후 축구·농구 프로토 LIVE·승무패/승5패 14 기본 열람 및 유료·VIP 전환 신청이 가능합니다.</span>"
            "</div>",
            unsafe_allow_html=True,
        )
        if hasattr(st, "popover"):
            c_su, c_li = st.columns(2)
            with c_su.popover("무료 회원가입", use_container_width=True):
                with st.form("top_su_form"):
                    tu = st.text_input("아이디 (3~24자)")
                    td = st.text_input("닉네임 (선택)")
                    tp1 = st.text_input("비밀번호 (8자 이상)", type="password")
                    tp2 = st.text_input("비밀번호 확인", type="password")
                    ta = st.checkbox("만 19세 이상입니다.")
                    ts = st.checkbox("서비스 이용 안내 동의")
                    tpr = st.checkbox("개인정보 수집·이용 동의")
                    if st.form_submit_button("가입하기", use_container_width=True):
                        ok, msg = submit_registration(tu, td, tp1, tp2, ta, ts, tpr)
                        (st.success if ok else st.error)(msg)
            with c_li.popover("로그인", use_container_width=True):
                with st.form("top_li_form"):
                    lu = st.text_input("아이디")
                    lp = st.text_input("비밀번호", type="password")
                    if st.form_submit_button("로그인", use_container_width=True):
                        u_obj = authenticate_user(lu, lp)
                        if u_obj:
                            begin_user_session(u_obj)
                            st.rerun()
                        else:
                            st.error("아이디 또는 비밀번호를 확인해주세요.")

    try:
        banners = list_active_notices(active_role, notice_mode="banner", limit=1)
    except Exception:
        banners = []
    if banners:
        bn = banners[0]
        st.markdown(
            f"<div class='notice-strip'><strong>📢 {html.escape(str(bn.get('title')))}</strong><br>"
            f"{html.escape(str(bn.get('body') or '')[:220])}</div>",
            unsafe_allow_html=True,
        )
        if bn.get("notice_link"):
            st.link_button("공지 자세히 보기", str(bn["notice_link"]))

    if real_role == ROLE_ADMIN:
        smeta = dashboard_data.get("source_meta") or {}
        api_u = smeta.get("api_usage") or dashboard_data.get("api_usage") or {}
        api_rem = (
            api_u.get("remaining")
            if api_u.get("remaining") is not None
            else (api_u.get("provider_remaining") if api_u.get("provider_remaining") is not None else "-")
        )
        raw_gen = smeta.get("generated_at") or dashboard_data.get("generated_at") or api_u.get("updated_at")
        gen_kst = _format_kst_datetime_str(raw_gen, fallback_path=sp["dashboard_path"])
        eng_ver = smeta.get("engine_version") or sp["engine_version"]
        st.caption(
            f"시스템 연동 정상 ({sp['icon']} {sp['label_ko']}) · 엔진 `{eng_ver}` · "
            f"15초 실시간 LIVE 가동 · 프로토 {len(proto_cards)}경기 · 관리자픽 {len(active_mgr_cards)}경기 · "
            f"{sp['toto_tab_label']} {len(toto14_rows)}경기 · API 잔여 {api_rem}회 · 최근 갱신 {gen_kst}"
        )

    toto_tab_name = sp["toto_tab_label"]
    tab_labels: List[str] = []
    if access.get("show_manager"):
        tab_labels.append("관리자픽")
    tab_labels.append("오늘의 TOP3")
    if access.get("show_proto"):
        tab_labels.append("프로토 LIVE")
    if access.get("show_toto14"):
        tab_labels.append(toto_tab_name)
    tab_labels.extend(["채점 노트", "인증 게시판"])
    if real_role == ROLE_ADMIN:
        tab_labels.append("⚙️ 회원·운영 관리")

    tab_map = dict(zip(tab_labels, st.tabs(tab_labels)))

    # 1) 관리자픽 Tab
    if "관리자픽" in tab_map:
        with tab_map["관리자픽"]:
            st.markdown(
                f"<div class='section-intro'><div><h2>관리자픽 · 5단계 순수 {html.escape(sp['logic_ko'])} 단독 승부처</h2>"
                f"<p>언더/오버 완전 제외 · 최초 확정 타점 영구 고정 · 진행 중(LIVE) 실시간 스코어 추적 및 정예 고배당 승부처만 선별합니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            render_manager_section(manager_data, active_role, live_scores, sport_mode=sport_mode)

    # 2) 오늘의 TOP3 Tab
    with tab_map["오늘의 TOP3"]:
        st.markdown(
            f"<div class='section-intro'><div><h2>오늘의 TOP3 · DJ 5단계 순수 {html.escape(sp['logic_ko'])} 공식픽</h2>"
            f"<p>{html.escape(sp['label_ko'])} 전 마켓 예정 경기 중 수집 데이터 완결도와 5단계 전술·기록·시장 근거가 가장 완벽히 일치하는 최상위 3선입니다.</p></div></div>",
            unsafe_allow_html=True,
        )
        if not top3_cards:
            st.info(f"현재 {sp['label_ko']} 예정 경기 데이터 수집 또는 마켓 오픈 대기 중입니다.")
        else:
            for rk, tc in enumerate(top3_cards[:3], start=1):
                render_proto_match_card(tc, live_scores, highlight_top_rank=rk, sport_mode=sport_mode)

    # 3) 프로토 LIVE Tab
    if "프로토 LIVE" in tab_map:
        with tab_map["프로토 LIVE"]:
            mkt_desc = (
                "베트맨에 개설된 농구 일반 승·패(2택) · 승⑤패 · 점수 핸디캡 · 언더/오버 기준점을 누락 없이 표시하며, 최초 확정 공식픽은 종료 채점까지 영구 고정됩니다."
                if sport_mode == "basketball"
                else "베트맨에 개설된 모든 핸디캡(±1 · ±2 · ±3.5)과 언더/오버 기준점을 누락 없이 표시하며, 최초 확정 공식픽은 종료 채점까지 영구 고정됩니다."
            )
            st.markdown(
                f"<div class='section-intro'><div><h2>프로토 LIVE · {html.escape(sp['label_ko'])} 전 마켓 무억제 정밀 분석</h2>"
                f"<p>{mkt_desc}</p></div></div>",
                unsafe_allow_html=True,
            )
            f_col1, f_col2 = st.columns([2, 1.4])
            ph_txt = "예: 보스셀틱, 부산KCC, NBA, KBL..." if sport_mode == "basketball" else "예: 바르셀로, 나폴리, UCL..."
            kw = f_col1.text_input("🔍 팀명 또는 리그 검색", key=f"proto_kw_search_{sport_mode}", placeholder=ph_txt).strip().lower()
            st_flt = f_col2.radio(
                "경기 상태", ["all", "upcoming", "inplay"],
                horizontal=True,
                format_func=lambda v: {"all": "전체(예정·진행)", "upcoming": "예정 경기", "inplay": "실시간 진행중"}[v],
                key=f"proto_state_flt_{sport_mode}",
            )
            filtered_proto: List[Dict[str, Any]] = []
            for c in proto_cards:
                if kw and kw not in f"{c.get('home','')} {c.get('away','')} {c.get('league','')}".lower():
                    continue
                kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
                lv_c = _resolve_live_info(c, live_scores)
                is_inplay_now = bool((lv_c and lv_c.get("is_live") and not lv_c.get("final")) or (kts is not None and float(kts) <= now_epoch))
                if st_flt == "upcoming" and is_inplay_now:
                    continue
                if st_flt == "inplay" and not is_inplay_now:
                    continue
                filtered_proto.append(c)

            m_limit = access.get("match_limit")
            shown_proto = filtered_proto[: int(m_limit)] if (not access.get("full_analysis") and m_limit is not None) else filtered_proto

            if not shown_proto:
                st.info(f"해당 조건의 예정·진행 {sp['label_ko']} 프로토 경기가 없습니다. (종료된 경기는 [채점 노트] 탭에서 확인 가능합니다)")
            for c in shown_proto:
                render_proto_match_card(c, live_scores, sport_mode=sport_mode)

            if not access.get("full_analysis") and len(filtered_proto) > len(shown_proto):
                rem_cnt = len(filtered_proto) - len(shown_proto)
                st.markdown(
                    f"<div class='vip-lock-card' style='text-align:center;'>"
                    f"<div style='color:#E5C158;font-size:11px;font-weight:900;'>FULL PROTO ACCESS</div>"
                    f"<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 나머지 {rem_cnt}경기 전체 프로토 분석은 2차 유료회원 이상 열람 가능합니다</h4>"
                    f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 2차 유료회원 이상 전환을 신청하시면 즉시 전 경기가 공개됩니다.</p></div>",
                    unsafe_allow_html=True,
                )

    # 4) 승무패 14 / 승5패 14 Tab
    if toto_tab_name in tab_map:
        with tab_map[toto_tab_name]:
            render_toto14_section(
                toto14_rows,
                active_role=active_role,
                has_full_toto=bool(access.get("toto14_full")),
                toto_limit=access.get("toto14_limit"),
                live_scores=live_scores,
                sport_mode=sport_mode,
            )

    # 5) 채점 노트 Tab (Single Unified Finished-Only Ledger: TOP3 + Proto LIVE + Toto14/W5L14)
    with tab_map["채점 노트"]:
        render_unified_public_scorecard(
            sport_mode=sport_mode,
            real_role=real_role,
            live_scores=live_scores,
        )

    # 6) 인증 게시판 Tab
    with tab_map["인증 게시판"]:
        st.markdown(
            "<div class='section-intro'><div><h2>회원 적중 인증 게시판</h2>"
            "<p>모든 방문자가 열람 가능하며, 2차·3차 유료회원, 4차 VIP회원 및 관리자가 후기와 적중 사진을 남길 수 있습니다.</p></div></div>",
            unsafe_allow_html=True,
        )
        logged_uid = st.session_state.get("user_id") if st.session_state.get("logged_in") else None
        if can_write_board(active_role) and logged_uid:
            with st.expander("✍️ 새 인증글 / 후기 작성"):
                with st.form("proof_board_form", clear_on_submit=True):
                    p_cat = st.selectbox("분류", ["proof", "free"], format_func=lambda v: "적중 인증" if v == "proof" else "자유 후기")
                    p_ttl = st.text_input("제목 (2~80자)", max_chars=80)
                    p_bdy = st.text_area("내용", max_chars=5000, height=130)
                    p_img = st.file_uploader("인증 사진 (선택, JPG/PNG/WEBP 2MB 이하)", type=["jpg", "jpeg", "png", "webp"])
                    p_chk = st.checkbox("경기 종료 후 개인정보·계좌번호를 가리고 작성했습니다.")
                    if st.form_submit_button("게시글 등록", use_container_width=True):
                        if p_cat == "proof" and not p_chk:
                            st.error("적중 인증 작성 확인에 체크해주세요.")
                        else:
                            img_b = p_img.getvalue() if p_img else None
                            img_m = p_img.type if p_img else None
                            ok_p, msg_p = create_post(int(logged_uid), p_ttl, p_bdy, p_cat, image_bytes=img_b, image_mime=img_m)
                            (st.success if ok_p else st.error)(msg_p)
                            if ok_p:
                                st.rerun()

        is_board_adm = real_role == ROLE_ADMIN
        posts = list_posts(limit=80, include_hidden=is_board_adm)
        if not posts:
            st.info("아직 등록된 게시글이 없습니다.")
        for post in posts:
            pid = int(post["id"])
            with st.container(border=True):
                hc1, hc2 = st.columns([4, 1])
                cat_lbl = "🏆 적중 인증" if post.get("category") == "proof" else "💬 자유 후기"
                hid_lbl = " · 🚫 숨김상태" if post.get("status") == "hidden" else ""
                hc1.markdown(f"**{html.escape(str(post.get('title')))}**")
                hc2.caption(f"{cat_lbl}{hid_lbl}")
                st.caption(f"{post.get('display_name')} · {str(post.get('created_at') or '')[:16].replace('T', ' ')}")
                st.write(str(post.get("body") or ""))
                if post.get("has_image"):
                    if st.checkbox("📷 첨부 인증사진 보기", key=f"view_img_{pid}"):
                        img_pair = get_post_image(pid, include_hidden=is_board_adm)
                        if img_pair:
                            st.image(img_pair[1], use_container_width=True)

                can_manage = is_board_adm or (logged_uid and int(post.get("author_id") or -1) == int(logged_uid))
                if can_manage and logged_uid:
                    mc1, mc2 = st.columns(2)
                    if is_board_adm:
                        cur_vis = post.get("status") == "visible"
                        if mc1.button("숨기기" if cur_vis else "다시 공개", key=f"hide_p_{pid}", use_container_width=True):
                            set_post_visibility(int(logged_uid), pid, not cur_vis)
                            st.rerun()
                    if mc2.button("삭제", key=f"del_p_{pid}", use_container_width=True):
                        delete_post(int(logged_uid), pid)
                        st.rerun()

    # 7) ⚙️ 회원·운영 관리 Tab (Admin Only)
    if "⚙️ 회원·운영 관리" in tab_map and real_role == ROLE_ADMIN:
        with tab_map["⚙️ 회원·운영 관리"]:
            render_admin_management_tab()


if __name__ == "__main__":
    main()

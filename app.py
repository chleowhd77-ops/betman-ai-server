# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — High-Speed Executive Multi-Sport (Soccer & Basketball) Web App.

Clean modular v22 Web Application:
- Instant On-Demand Tab & Sub-Tab Rendering: renders ONLY the currently active main tab and
  active sport sub-tab (`축구` / `농구`), eliminating hidden-tab widget overhead on 70~100+ game slates.
- Zero Network-Blocking Crest Pods: instant local placeholder/default-logo detection with cached
  vector SVG monograms (`0ms` server latency, zero 404 broken icons, crisp contrast for dark emblems).
- Zero-Overhead Native HTML5 `<details>` Tactical Drawers & Batched Card Rendering.
- Unified `채점 노트` with Admin-Exclusive `관리자픽` Visibility:
  * Regular / VIP members see ONLY settled (`FINISHED`) `오늘의 TOP3`, `프로토 LIVE`, `승무패/승5패 14`.
  * Admin (`등급: 관리자`) sees `관리자픽` directly alongside the 3 public categories inside `채점 노트`.
- Zero percentage (`%`) badges across all screens and ledgers; KST (`한국 표준시`) status timestamps.
"""
from __future__ import annotations

import base64
import hmac
import html
import inspect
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
    normalize_alias_key,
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
    page_icon="◆",
    layout="wide",
    initial_sidebar_state="collapsed",
)

AUTH_QUERY_KEY: str = "dj_auth"
BRAND_LOGO_PATH: Path = WORK_DIR / "brand_logo.png"
HTML_BATCH_CHUNK_SIZE: int = 16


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
    ("basketball_dashboard.json", "basketball_dashboard_data.json"),
)
BASKETBALL_MANAGER_JSON_PATH: Path = _resolve_module_path(
    ("BASKETBALL_MANAGER_JSON_PATH", "BK_MANAGER_JSON_PATH"),
    ("MANAGER",),
    ".json",
    ("basketball_manager_picks.json", "basketball_manager_investment_picks.json"),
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
    ("basketball_locks.json", "basketball_locked_initial_picks.json", "basketball_locked_picks.json"),
)
BASKETBALL_PREDICTIONS_DB: Path = _resolve_module_path(
    (
        "BASKETBALL_PREDICTIONS_DB_PATH",
        "BASKETBALL_PREDICTIONS_DB",
        "BASKETBALL_AI_PREDICTIONS_DB",
        "BASKETBALL_DB_PATH",
        "BK_PREDICTIONS_DB",
    ),
    ("DB",),
    ".db",
    ("basketball_predictions.db", "dj_v22_basketball_predictions.db"),
)
BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS: float = float(
    getattr(_col, "BASKETBALL_ACTIVE_PLAY_WINDOW_HOURS", 3.5) or 3.5
)

_SCORE_GRAIN_LABELS: Dict[str, str] = {
    "BLOWOUT_ROUT": "다득점 대승 결",
    "CLEAN_2GOAL_WIN": "2골 차 완승 결",
    "FIREPOWER_2GOAL_WIN": "화력 압도 완승 결",
    "CONTESTED_1GOAL_WIN": "상대 저항 1골 차 결",
    "HIGH_SCORING_1GOAL_WIN": "난타전 1골 차 결",
    "SNIPER_1GOAL_MARGIN": "1골 차 스나이퍼 결",
    "FAV_BUBBLE_DIRECT_UPSET": "정배 균열 역배 결",
    "FAV_BUBBLE_PLUS_SHIELD": "정배 거품·플핸 저항 결",
    "TIGHT_DEADLOCK_DRAW": "저득점 잠그기·무승부 결",
    "BALANCED_CONTEST": "공수 백중 접전 결",
    "BLOWOUT_SPREAD_COVER": "두 자릿수 완승 마핸 결",
    "DOUBLE_DIGIT_BLOWOUT": "두 자릿수 완승 마핸 결",
    "SOLID_MARGIN_COVER": "2~3포제션 주도 완승 결",
    "SOLID_SPREAD_COVER": "2~3포제션 주도 완승 결",
    "COMFORTABLE_WIN": "주도권 우위 안정 승부 결",
    "CLUTCH_ONE_POSSESSION": "4Q 원포제션 접전 결",
    "TIGHT_CLUTCH_WIN": "4Q 클러치 접전 결",
    "TIGHT_FIVE_MARGIN": "5점 차 이내 초접전 결",
    "PACE_SHOOTOUT_OVER": "하이페이스 다득점 결",
    "HIGH_PACE_SHOOTOUT": "하이페이스 난타전 결",
    "GRIND_DEFENSE_UNDER": "하프코트 저득점 수비 결",
    "LOW_PACE_DEFENSE": "저페이스 수비 제어 결",
    "B2B_FATIGUE_UPSET": "백투백 체력저하 역배 결",
    "FAV_FATIGUE_UPSET": "정배 체력균열 역배 결",
    "PLUS_SPREAD_SHIELD": "원포제션 플핸 저항 결",
    "DOG_SPREAD_RESIST": "언더독 플핸 버티기 결",
}

_LEADING_EMOJI_STRIP_RE = re.compile(r"^[\s🔮🏀⚽🏆📌🎯⚡🛡️🔒⏳📊🧭🔴🟢]+")


def _clean_badge_text(raw_txt: Any) -> str:
    s = str(raw_txt or "").strip()
    if not s:
        return ""
    return _LEADING_EMOJI_STRIP_RE.sub("", s).strip()


def _humanize_score_grain(raw_grain: Any) -> str:
    g = str(raw_grain or "").strip()
    if not g:
        return ""
    if g in _SCORE_GRAIN_LABELS:
        return _SCORE_GRAIN_LABELS[g]
    if re.search(r"[가-힣]", g):
        return g
    return ""


def _render_html_batches(blocks: Sequence[str], chunk_size: int = HTML_BATCH_CHUNK_SIZE) -> None:
    """Emit pre-built HTML cards in compact batches to minimize Streamlit React node overhead."""
    if not blocks:
        return
    step = max(1, int(chunk_size))
    for i in range(0, len(blocks), step):
        st.markdown("".join(blocks[i : i + step]), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 1. Fast Mtime-Cached Feed/DB Readers, Instant Monogram Cache & 15s Watcher
# ---------------------------------------------------------------------------
_FEED_MEM_CACHE: Dict[str, Tuple[int, int, Any]] = {}
_SQLITE_LEDGER_CACHE: Dict[str, Tuple[Tuple[int, ...], Any]] = {}
_MONOGRAM_URI_CACHE: Dict[Tuple[str, str], str] = {}
_BRAND_LOGO_CACHE: Dict[str, Tuple[int, str]] = {}
_TOP3_SEEN_SNAPSHOTS: Dict[str, Dict[str, Dict[str, Any]]] = {"soccer": {}, "basketball": {}}


def _file_mtime_sig(path: Path) -> Tuple[int, int]:
    try:
        s = path.stat()
        return (s.st_mtime_ns, s.st_size)
    except OSError:
        return (0, 0)


def _team_monogram_svg_uri(team_name: str, sport_mode: str = "soccer") -> str:
    cache_key = (str(team_name or "").strip(), sport_mode)
    cached = _MONOGRAM_URI_CACHE.get(cache_key)
    if cached is not None:
        return cached

    clean_nm = re.sub(r"[^0-9A-Za-z가-힣]", "", cache_key[0])
    kor_chars = "".join(re.findall(r"[가-힣]", clean_nm))
    if len(kor_chars) >= 2:
        initials = kor_chars[:2]
    elif clean_nm:
        initials = clean_nm[:3].upper() if clean_nm.isascii() else clean_nm[:2]
    else:
        initials = "BK" if sport_mode == "basketball" else "FC"
    accent = "#E2C275" if sport_mode == "soccer" else "#7DD3FC"
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
        "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
        "<stop offset='0%' stop-color='#162033'/><stop offset='100%' stop-color='#0B111E'/>"
        "</linearGradient></defs>"
        f"<rect x='3' y='3' width='58' height='58' rx='15' fill='url(#g)' stroke='{accent}' stroke-width='2.2' stroke-opacity='0.65'/>"
        f"<text x='32' y='38' text-anchor='middle' fill='#F8FAFC' font-family='Noto Sans KR,sans-serif' "
        f"font-weight='800' font-size='19' letter-spacing='-0.5'>{html.escape(initials)}</text>"
        "</svg>"
    )
    uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    _MONOGRAM_URI_CACHE[cache_key] = uri
    return uri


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
    sig = _file_mtime_sig(path)
    if sig == (0, 0):
        return default
    cached = _FEED_MEM_CACHE.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return cached[2]
    val = read_json_safe(path, default)
    if val is not None:
        _FEED_MEM_CACHE[key] = (sig[0], sig[1], val)
        return val
    return default


def _clear_all_mem_caches() -> None:
    _FEED_MEM_CACHE.clear()
    _SQLITE_LEDGER_CACHE.clear()


def _current_watch_signature() -> Tuple[Tuple[str, int, int], ...]:
    sig_list: List[Tuple[str, int, int]] = []
    for p in _watched_paths():
        m_ns, sz = _file_mtime_sig(p)
        sig_list.append((p.name, m_ns, sz))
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
            "logic_ko": "농구논리",
            "toto_tab_label": "승5패 14",
            "toto_full_title": "농구토토 승5패 14경기",
            "final_period_label": "최종(연장포함)",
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
        "logic_ko": "축구논리",
        "toto_tab_label": "승무패 14",
        "toto_full_title": "축구토토 승무패 14경기",
        "final_period_label": "정규 90분",
        "dashboard_path": DASHBOARD_JSON_PATH,
        "manager_path": MANAGER_JSON_PATH,
        "live_path": LIVE_SCORES_PATH,
        "locks_path": LOCKED_PICKS_PATH,
        "db_path": AI_PREDICTIONS_DB,
        "active_window_hours": ACTIVE_PLAY_WINDOW_HOURS,
        "engine_version": ENGINE_VERSION,
    }


def _load_sport_live_scores(sport_mode: str) -> Dict[str, Any]:
    """Load strictly isolated per-sport live score map so Soccer & Basketball 3-digit game numbers never collide."""
    target_path = BASKETBALL_LIVE_SCORES_PATH if sport_mode == "basketball" else LIVE_SCORES_PATH
    live_doc = load_cached_json(target_path, {}) or {}
    return live_doc if isinstance(live_doc, dict) else {}


def _run_sport_cycles(sport_mode: str, *, run_master: bool = False) -> Dict[str, Any]:
    res_out: Dict[str, Any] = {}
    if sport_mode == "basketball":
        fn_master = getattr(_col, "run_basketball_master_cycle", None)
        fn_live = (
            getattr(_col, "run_basketball_live_score_tick", None)
            or getattr(_col, "run_basketball_live_cycle", None)
        )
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
    _clear_all_mem_caches()
    return res_out


def _grade_pick_any_sport(
    raw_pick: Any,
    hg: int,
    ag: int,
    sport_mode: str = "soccer",
    *,
    is_w5l14: bool = False,
) -> Optional[int]:
    """Grade Soccer (90m regulation) & Basketball (OT-inclusive Proto + `승5패 14` 5pt margin) preserving `None` on push/void."""
    p = str(raw_pick or "").strip()
    if not p or p.upper() in ("PASS", "PENDING", "NONE", "-", "VOID", "CANCELLED"):
        return None
    if sport_mode == "basketball":
        fn_bk = getattr(_col, "grade_basketball_pick_label", None)
        if callable(fn_bk):
            try:
                res_b = fn_bk(p, hg, ag, is_w5l14=is_w5l14)
                return int(res_b) if res_b is not None else None
            except TypeError:
                if not is_w5l14:
                    res_b = fn_bk(p, hg, ag)
                    return int(res_b) if res_b is not None else None
            except Exception:
                pass
        norm_p = p.replace("⑤", "5").replace("단통", "").replace("복수", "").replace("일반", "").replace(" ", "")
        if is_w5l14 or "5" in norm_p or ("+" in norm_p and "핸" not in norm_p):
            diff = hg - ag
            actual_mk = "5" if abs(diff) <= 5 else ("승" if diff >= 6 else "패")
            parts = [mk for mk in ("승", "5", "패") if mk in norm_p]
            if parts:
                return 1 if actual_mk in parts else 0

    try:
        res_s = grade_pick_label(p, hg, ag)
        return int(res_s) if res_s is not None else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 2. Environment Secrets, On-Demand Nav Helper & Executive Dark-Slate CSS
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
    key = str(path)
    sig = _file_mtime_sig(path)
    if sig == (0, 0):
        return ""
    cached = _BRAND_LOGO_CACHE.get(key)
    if cached is not None and cached[0] == sig[0]:
        return cached[1]
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
    uri = f"data:{mime};base64,{encoded}"
    _BRAND_LOGO_CACHE[key] = (sig[0], uri)
    return uri


def inject_vip_lounge_css() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@500;600;700;800&family=Noto+Sans+KR:wght@400;500;700;800;900&display=swap');
        :root {
            --dj-bg: #070B14;
            --dj-surface: #0C1220;
            --dj-surface-2: #121A2D;
            --dj-border: rgba(148, 163, 184, 0.15);
            --dj-gold: #D4AF37;
            --dj-gold-soft: #EFE2B2;
            --dj-ice: #7DD3FC;
            --dj-green: #34D399;
            --dj-red: #F87171;
        }
        html, body, .stApp, [data-testid="stAppViewContainer"], .main {
            background: radial-gradient(1200px 520px at 50% -120px, #131D33 0%, #070B14 62%) !important;
            color: #F1F5F9 !important;
            font-family: 'Inter', 'Noto Sans KR', sans-serif !important;
            font-variant-numeric: tabular-nums;
        }
        [data-testid="stSidebar"] {
            background: #080D18 !important;
            border-right: 1px solid rgba(148, 163, 184, 0.14) !important;
        }
        .block-container {
            max-width: 1060px !important;
            padding-top: 1.6rem !important;
            padding-bottom: 3.2rem !important;
            margin: 0 auto !important;
        }
        /* Refined Buttons */
        .stButton > button, button[kind="secondary"], [data-testid="baseButton-secondary"], [data-testid="stPopoverButton"] {
            background: #101829 !important;
            color: #E2E8F0 !important;
            border: 1px solid rgba(148, 163, 184, 0.22) !important;
            border-radius: 9px !important;
            font-weight: 700 !important;
            font-size: 13.5px !important;
            transition: border-color 0.14s ease, background 0.14s ease !important;
        }
        .stButton > button:hover, [data-testid="stPopoverButton"]:hover {
            border-color: rgba(212, 175, 55, 0.65) !important;
            background: #152036 !important;
            color: #F8FAFC !important;
        }
        button[kind="primary"], [data-testid="baseButton-primary"] {
            background: linear-gradient(135deg, #CFA832 0%, #9F791C 100%) !important;
            color: #070B14 !important;
            border: 1px solid rgba(243, 229, 171, 0.65) !important;
            font-weight: 800 !important;
        }
        button[kind="primary"] *, [data-testid="baseButton-primary"] * {
            color: #070B14 !important;
            font-weight: 800 !important;
        }
        /* Top Primary Navigation Tabs & Nested Sport Sub-Tabs (0ms Client-Side Switch, Zero Dots) */
        [data-baseweb="tab-list"] {
            background: #0B111E !important;
            border: 1px solid rgba(148, 163, 184, 0.18) !important;
            border-radius: 12px !important;
            padding: 5px !important;
            gap: 5px !important;
        }
        [data-baseweb="tab"] {
            background: transparent !important;
            color: #94A3B8 !important;
            border-radius: 8px !important;
            padding: 8px 16px !important;
            font-weight: 700 !important;
            font-size: 14px !important;
            letter-spacing: -0.2px;
            border: 1px solid transparent !important;
        }
        [data-baseweb="tab"]:hover {
            color: #E2E8F0 !important;
            background: rgba(148, 163, 184, 0.06) !important;
        }
        [data-baseweb="tab"][aria-selected="true"] {
            background: linear-gradient(135deg, rgba(212, 175, 55, 0.18), #162136 85%) !important;
            color: #FAF0CA !important;
            border: 1px solid rgba(212, 175, 55, 0.52) !important;
            box-shadow: 0 2px 10px rgba(0, 0, 0, 0.28);
        }
        [data-baseweb="tab-panel"] [data-baseweb="tab-list"] {
            background: #080D18 !important;
            border: 1px solid rgba(148, 163, 184, 0.15) !important;
            border-radius: 10px !important;
            padding: 4px !important;
            width: fit-content !important;
            margin-bottom: 8px !important;
        }
        [data-baseweb="tab-panel"] [data-baseweb="tab"] {
            padding: 6px 18px !important;
            font-size: 13.2px !important;
            border-radius: 7px !important;
        }
        [data-baseweb="tab-highlight"], [data-baseweb="tab-border"] { display: none !important; }
        /* Universal Frameless Segmented Filter Pills (Hides Radio Circles Across All DOM Variants) */
        div[role="radiogroup"] {
            background: #0A101D !important;
            border: 1px solid rgba(148, 163, 184, 0.16) !important;
            border-radius: 10px !important;
            padding: 4px !important;
            gap: 4px !important;
            display: inline-flex !important;
            flex-wrap: wrap !important;
        }
        div[role="radiogroup"] label {
            background: transparent !important;
            border-radius: 7px !important;
            padding: 5.5px 13px !important;
            margin: 0 !important;
            border: 1px solid transparent !important;
            cursor: pointer !important;
            transition: background 0.12s ease, border-color 0.12s ease !important;
        }
        div[role="radiogroup"] label:hover {
            background: rgba(148, 163, 184, 0.08) !important;
        }
        div[role="radiogroup"] label > div:first-of-type:not([data-testid="stMarkdownContainer"]):not(:has(p)),
        div[role="radiogroup"] label input[type="radio"] {
            display: none !important;
            width: 0 !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        div[role="radiogroup"] label p {
            font-size: 12.8px !important;
            font-weight: 700 !important;
            color: #94A3B8 !important;
            margin: 0 !important;
            white-space: nowrap !important;
        }
        div[role="radiogroup"] label:has(input:checked),
        div[role="radiogroup"] label:has(input[aria-checked="true"]) {
            background: linear-gradient(135deg, rgba(212, 175, 55, 0.18), rgba(22, 33, 54, 0.96)) !important;
            border: 1px solid rgba(212, 175, 55, 0.52) !important;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.25) !important;
        }
        div[role="radiogroup"] label:has(input:checked) p,
        div[role="radiogroup"] label:has(input[aria-checked="true"]) p {
            color: #FAF0CA !important;
            font-weight: 800 !important;
        }
        /* Executive Hero Header */
        .brand-shell {
            background: linear-gradient(135deg, #0E1627 0%, #090E1A 100%);
            border: 1px solid rgba(212, 175, 55, 0.26);
            border-radius: 16px;
            padding: 20px 24px;
            margin-bottom: 12px;
            box-shadow: 0 12px 32px rgba(0, 0, 0, 0.38);
        }
        .brand-row { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
        .brand-mark {
            width: 54px; height: 54px; border-radius: 13px;
            background: linear-gradient(145deg, #D4AF37, #8F6B17);
            color: #070B14; font-weight: 900; font-size: 20px;
            display: flex; align-items: center; justify-content: center;
            object-fit: contain; flex-shrink: 0;
            box-shadow: 0 4px 14px rgba(212, 175, 55, 0.22);
        }
        .brand-kicker { color: #D4AF37; font-size: 10.5px; font-weight: 800; letter-spacing: 2.2px; }
        .brand-title { color: #F8FAFC; font-size: 26px; font-weight: 900; letter-spacing: -0.6px; margin-top: 2px; }
        .brand-title span {
            background: linear-gradient(135deg, #F5E7B8 0%, #D4AF37 65%, #A67F1E 100%);
            -webkit-background-clip: text; -webkit-text-fill-color: transparent;
        }
        .brand-copy { color: #94A3B8; font-size: 12.8px; margin-top: 4px; line-height: 1.5; }
        .brand-trust { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
        .brand-trust span {
            background: rgba(148, 163, 184, 0.08); color: #CBD5E1;
            border: 1px solid rgba(148, 163, 184, 0.18);
            border-radius: 6px; padding: 2px 9px; font-size: 11px; font-weight: 600;
        }
        /* KPI & Scorecard Summary Grid (3-col for public, 4-col for Admin with Manager Picks!) */
        .status-grid, .ledger-summary-grid {
            display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 14px;
        }
        .ledger-summary-grid.cols-4 {
            grid-template-columns: repeat(4, 1fr);
        }
        .status-cell, .ledger-summary-box {
            background: #0B111E;
            border: 1px solid rgba(148, 163, 184, 0.14);
            border-radius: 12px;
            padding: 13px 16px;
        }
        .ledger-summary-box.admin-mgr {
            background: linear-gradient(145deg, rgba(212, 175, 55, 0.11) 0%, #0B111E 75%);
            border: 1px solid rgba(212, 175, 55, 0.42);
        }
        .status-cell { display: flex; flex-direction: column; justify-content: center; }
        .status-cell small { color: #64748B; font-size: 11.2px; font-weight: 700; letter-spacing: 0.2px; }
        .status-cell strong { color: #F8FAFC; font-size: 17px; font-weight: 800; margin-top: 3px; }
        .status-cell strong.accent { color: #EFE2B2; }
        .status-cell .sub-split { color: #94A3B8; font-size: 11.5px; font-weight: 600; margin-left: 6px; }
        .ledger-summary-box .ls-kicker { color: #94A3B8; font-size: 11.8px; font-weight: 700; }
        .ledger-summary-box.admin-mgr .ls-kicker { color: #EFE2B2; }
        .ledger-summary-box .ls-main { color: #F8FAFC; font-size: 19.5px; font-weight: 800; margin: 5px 0 6px 0; white-space: nowrap; }
        .ledger-summary-box .ls-meta { display: flex; flex-wrap: wrap; gap: 6px; color: #64748B; font-size: 11.5px; font-weight: 600; }
        .ledger-summary-box .ls-meta span { white-space: nowrap; display: inline-block; }
        .join-strip, .notice-strip {
            background: #0D1525;
            border: 1px solid rgba(212, 175, 55, 0.28); border-radius: 12px;
            padding: 13px 18px; margin-bottom: 12px; font-size: 12.8px; color: #CBD5E1;
        }
        .join-strip strong { display: block; color: #EFE2B2; font-size: 14px; margin-bottom: 3px; }
        .section-intro {
            background: rgba(15, 23, 42, 0.55);
            border-left: 3px solid #D4AF37;
            border-top: 1px solid rgba(148, 163, 184, 0.10);
            border-right: 1px solid rgba(148, 163, 184, 0.10);
            border-bottom: 1px solid rgba(148, 163, 184, 0.10);
            border-radius: 10px;
            padding: 13px 18px; margin: 8px 0 14px 0;
        }
        .section-intro h2 { color: #F8FAFC !important; font-size: 18px !important; font-weight: 800 !important; margin: 0 !important; letter-spacing: -0.3px; }
        .section-intro p { color: #94A3B8 !important; font-size: 12.5px !important; margin: 4px 0 0 0 !important; }
        /* Executive Match, Manager & Toto14 Cards */
        .match-card, .vip-sniper-card, .vip-toto-card, .vip-lock-card, .vip-ledger-row {
            background: linear-gradient(180deg, #0D1424 0%, #0A0F1C 100%);
            border: 1px solid rgba(148, 163, 184, 0.15);
            border-radius: 14px;
            padding: 18px 22px; margin-bottom: 13px;
            box-shadow: 0 6px 20px rgba(0, 0, 0, 0.28);
        }
        .top3-glow {
            border: 1px solid rgba(212, 175, 55, 0.52) !important;
            box-shadow: 0 8px 26px rgba(0, 0, 0, 0.36) !important;
        }
        /* Minimal Editorial Pills */
        .vip-gold-tag {
            background: rgba(212, 175, 55, 0.13); color: #EFE2B2;
            border: 1px solid rgba(212, 175, 55, 0.36);
            padding: 2.5px 9px; border-radius: 6px; font-size: 11.2px; font-weight: 700;
            white-space: nowrap;
        }
        .vip-ice-tag {
            background: rgba(56, 189, 248, 0.10); color: #BAE6FD;
            border: 1px solid rgba(56, 189, 248, 0.28);
            padding: 2.5px 9px; border-radius: 6px; font-size: 11.2px; font-weight: 700;
            white-space: nowrap;
        }
        .vip-green-tag {
            background: rgba(16, 185, 129, 0.13); color: #6EE7B7;
            border: 1px solid rgba(16, 185, 129, 0.38);
            padding: 2.5px 9px; border-radius: 6px; font-size: 11.2px; font-weight: 800;
            white-space: nowrap;
        }
        .vip-red-tag {
            background: rgba(239, 68, 68, 0.13); color: #FCA5A5;
            border: 1px solid rgba(239, 68, 68, 0.38);
            padding: 2.5px 9px; border-radius: 6px; font-size: 11.2px; font-weight: 800;
            white-space: nowrap;
        }
        .vip-subtle-tag {
            background: rgba(148, 163, 184, 0.08); color: #94A3B8;
            border: 1px solid rgba(148, 163, 184, 0.16);
            padding: 2.5px 9px; border-radius: 6px; font-size: 11.2px; font-weight: 600;
            white-space: nowrap;
        }
        /* Broadcast-Grade Crest Pods */
        .vs-row { display: flex; justify-content: space-between; align-items: center; gap: 14px; margin: 14px 0 15px 0; }
        .team-box { flex: 1; display: flex; align-items: center; gap: 13px; min-width: 0; }
        .team-box.home { justify-content: flex-end; text-align: right; }
        .team-box.away { justify-content: flex-start; text-align: left; }
        .crest-pod {
            width: 46px; height: 46px; border-radius: 12px;
            background: linear-gradient(145deg, rgba(241,245,249,0.93) 0%, rgba(203,213,225,0.85) 100%);
            border: 1px solid rgba(255, 255, 255, 0.22);
            display: flex; align-items: center; justify-content: center;
            padding: 5px; flex-shrink: 0;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.32);
        }
        .crest-pod.monogram { background: transparent; border: none; padding: 0; }
        .crest-pod.sm { width: 34px; height: 34px; border-radius: 9px; padding: 3.5px; }
        .crest-pod.sm.monogram { padding: 0; }
        .team-logo {
            width: 100%; height: 100%; object-fit: contain;
            filter: drop-shadow(0 1px 1.5px rgba(15, 23, 42, 0.22));
        }
        .team-name-text { color: #F8FAFC; font-size: 17.5px; font-weight: 800; letter-spacing: -0.3px; overflow-wrap: anywhere; }
        .team-sub-meta { color: #64748B; font-size: 11.3px; font-weight: 600; margin-top: 2px; }
        .center-time-box { width: 138px; text-align: center; flex-shrink: 0; }
        .live-score-txt { color: #F8FAFC; font-size: 23px; font-weight: 900; letter-spacing: 0.5px; }
        /* Clean Tabular Odds Matrix */
        .market-table {
            width: 100%; border-collapse: collapse; margin: 10px 0 12px 0;
            background: #070B14; border: 1px solid rgba(148, 163, 184, 0.13); border-radius: 10px; overflow: hidden;
            font-size: 12.4px;
        }
        .market-table th, .market-table td {
            padding: 7.5px 11px; border-bottom: 1px solid rgba(148, 163, 184, 0.08); text-align: center; color: #94A3B8;
        }
        .market-table tr:last-child td { border-bottom: none; }
        .market-table td b { color: #F1F5F9; font-weight: 800; margin-left: 3px; }
        .market-table td.mk-lbl { text-align: left; color: #CBD5E1; font-weight: 700; width: 28%; background: rgba(15, 23, 42, 0.45); }
        .domain-chip-row { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 10px 0; }
        .domain-chip {
            background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(148, 163, 184, 0.14);
            color: #CBD5E1; border-radius: 6px; padding: 3px 9px; font-size: 11.2px; font-weight: 600;
        }
        /* Official Pick Callout */
        .pick-callout {
            background: linear-gradient(90deg, rgba(212, 175, 55, 0.09) 0%, rgba(12, 18, 32, 0.85) 100%);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-left: 3px solid #D4AF37;
            border-radius: 10px;
            padding: 13px 16px;
            margin-top: 8px;
        }
        /* Zero-Overhead Native HTML5 Tactical Drawer (Replaces slow st.expander widgets) */
        details.dj-tactical-drawer {
            margin-top: 10px;
            background: #080D18;
            border: 1px solid rgba(148, 163, 184, 0.14);
            border-radius: 9px;
            overflow: hidden;
        }
        details.dj-tactical-drawer > summary {
            list-style: none;
            cursor: pointer;
            padding: 8.5px 14px;
            font-size: 12.2px;
            font-weight: 700;
            color: #94A3B8;
            display: flex;
            align-items: center;
            justify-content: space-between;
            user-select: none;
        }
        details.dj-tactical-drawer > summary::-webkit-details-marker { display: none; }
        details.dj-tactical-drawer > summary:hover { color: #EFE2B2; background: rgba(148, 163, 184, 0.05); }
        details.dj-tactical-drawer > summary::after { content: '▾'; font-size: 12px; color: #64748B; }
        details.dj-tactical-drawer[open] > summary {
            color: #EFE2B2;
            border-bottom: 1px solid rgba(148, 163, 184, 0.12);
        }
        details.dj-tactical-drawer[open] > summary::after { content: '▴'; color: #D4AF37; }
        .dj-drawer-body { padding: 12px 14px; }
        .dj-metric-grid {
            display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 8px;
        }
        .dj-metric-cell {
            background: #0C1322; border: 1px solid rgba(148, 163, 184, 0.12);
            border-radius: 8px; padding: 9px 12px;
        }
        .dj-metric-cell small { display: block; color: #64748B; font-size: 11px; font-weight: 700; }
        .dj-metric-cell strong { display: block; color: #F8FAFC; font-size: 15px; font-weight: 800; margin-top: 2px; }
        .dj-metric-cell span { display: block; color: #94A3B8; font-size: 10.8px; margin-top: 2px; }
        .dj-drawer-note { color: #94A3B8; font-size: 11.8px; line-height: 1.5; margin-top: 5px; }
        .dj-drawer-note b { color: #CBD5E1; }
        /* Toto14 / W5L14 */
        .vip-toto-summary {
            background: linear-gradient(135deg, rgba(212,175,55,0.10), rgba(11,17,30,0.96) 65%);
            border: 1px solid rgba(212,175,55,0.32); border-radius: 12px;
            padding: 15px 20px; margin-bottom: 14px;
        }
        .vip-wdl-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-top: 9px; }
        .vip-wdl-box {
            background: #070B14; border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 9px;
            padding: 8.5px 8px; text-align: center; color: #64748B;
        }
        .vip-wdl-box.primary {
            background: rgba(212, 175, 55, 0.16);
            border: 1.5px solid rgba(212, 175, 55, 0.75); color: #FAF0CA;
        }
        .vip-wdl-box.secondary {
            background: rgba(56, 189, 248, 0.12);
            border: 1.5px solid rgba(56, 189, 248, 0.65); color: #E0F2FE;
        }
        /* Admin Table & Back-to-top */
        .admin-stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 14px; }
        .admin-stat-box { background: #0B111E; border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 11px; padding: 12px 14px; }
        .admin-tbl-wrap { overflow-x: auto; border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 10px; margin-bottom: 14px; }
        .admin-tbl { width: 100%; border-collapse: collapse; font-size: 12.6px; }
        .admin-tbl th { background: #0F172A; color: #94A3B8; padding: 9px 12px; text-align: left; }
        .admin-tbl td { padding: 8px 12px; border-top: 1px solid rgba(148, 163, 184, 0.10); color: #E2E8F0; }
        .back-to-top-wrap { position: fixed; right: 18px; bottom: 20px; z-index: 999; }
        .back-to-top {
            background: #0E1627 !important; color: #EFE2B2 !important;
            border: 1px solid rgba(212, 175, 55, 0.42) !important;
            padding: 7px 13px; border-radius: 999px; font-size: 11.8px; font-weight: 800;
            text-decoration: none !important; box-shadow: 0 6px 18px rgba(0,0,0,0.45);
        }
        @media (max-width: 820px) {
            .ledger-summary-grid.cols-4 { grid-template-columns: repeat(2, 1fr); }
        }
        @media (max-width: 680px) {
            .status-grid, .ledger-summary-grid, .ledger-summary-grid.cols-4, .dj-metric-grid { grid-template-columns: 1fr; }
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
# 4. Zero-Latency Crest Pod, Live Guard & HTML Card Builders
# ---------------------------------------------------------------------------
_DEFAULT_LOGO_CLEAN: str = str(DEFAULT_LOGO or "").strip()


def _logo_img_html(
    url: Any,
    size: int = 46,
    *,
    team_name: str = "",
    sport_mode: str = "soccer",
) -> str:
    """Zero-network-blocking crest renderer: instant SVG monogram fallback for empty/default URLs."""
    u = str(url or "").strip()
    u_low = u.lower()
    is_placeholder = (
        not u
        or (_DEFAULT_LOGO_CLEAN and u == _DEFAULT_LOGO_CLEAN)
        or any(tok in u_low for tok in ("/none.", "/null.", "default_logo", "placeholder", "flaticon.com"))
    )
    size_cls = " sm" if size <= 36 else ""

    if not is_placeholder and (u.startswith("http://") or u.startswith("https://") or u.startswith("data:image/")):
        return (
            f"<div class='crest-pod{size_cls}'>"
            f"<img class='team-logo' src='{html.escape(u)}' alt='' loading='lazy' decoding='async'/>"
            f"</div>"
        )

    mono_uri = _team_monogram_svg_uri(team_name, sport_mode=sport_mode)
    return (
        f"<div class='crest-pod{size_cls} monogram'>"
        f"<img class='team-logo' src='{html.escape(mono_uri)}' alt=''/>"
        f"</div>"
    )


def _format_kickoff_short(card: Dict[str, Any]) -> str:
    raw_t = card.get("match_time") or card.get("time") or card.get("kickoff_at") or ""
    dt = parse_kst_kickoff(raw_t)
    if dt is not None:
        wd = ("월", "화", "수", "목", "금", "토", "일")[dt.weekday()]
        return f"{dt.month:02d}.{dt.day:02d}({wd}) {dt.strftime('%H:%M')}"
    return str(raw_t)[:16]


_LEDGER_KEY_PREFIXES: Tuple[str, ...] = ("G101_", "BK101_", "G011_", "TOTO14_", "T14_", "BK_W5L_", "W5L_")
_VOID_LIVE_STATUSES: set[str] = {"CANC", "ABD", "PST", "POST", "SUSP", "WO", "AWD", "VOID", "CANCELLED"}


def _is_prefixed_ledger_id(val: Any) -> bool:
    s = str(val or "").strip()
    return bool(s and s.startswith(_LEDGER_KEY_PREFIXES))


def _display_game_no(mid: Any, ledger_id: Any = "") -> str:
    m_s = str(mid or "").strip()
    if m_s and not _is_prefixed_ledger_id(m_s):
        return m_s
    src_s = m_s or str(ledger_id or "").strip()
    m_tail = re.search(r"_(\d{2,4})$", src_s)
    if m_tail:
        return m_tail.group(1)
    return src_s


def _positive_int_or_zero(val: Any) -> int:
    if val is None or val == "":
        return 0
    s = str(val).strip()
    if s.isdigit():
        iv = int(s)
        return iv if iv > 0 else 0
    return 0


def _resolve_live_info(
    card: Dict[str, Any],
    live_scores: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve live score entry safely (`ledger_id` -> `fixture_id` -> guarded bare 3-digit `mid`) to prevent cross-round collisions."""
    lkey = str(card.get("ledger_id") or "").strip()
    mid = str(card.get("id") or card.get("match_id") or "").strip()
    fid_int = _positive_int_or_zero(
        card.get("api_fixture_id") or card.get("fixture_id") or card.get("api_game_id")
    )
    kts = card.get("kickoff_ts") or card.get("kickoff_timestamp") or parse_kst_timestamp(
        card.get("match_time") or card.get("time") or card.get("kickoff_at")
    )
    ref_now = now_ts if now_ts is not None else time.time()

    if lkey and isinstance(live_scores.get(lkey), dict):
        return live_scores[lkey]
    if mid and _is_prefixed_ledger_id(mid):
        if isinstance(live_scores.get(mid), dict):
            return live_scores[mid]
        if mid.startswith("TOTO14_") and isinstance(live_scores.get(mid[7:]), dict):
            return live_scores[mid[7:]]
        if mid.startswith("BK_W5L_") and isinstance(live_scores.get(mid[7:]), dict):
            return live_scores[mid[7:]]

    if fid_int > 0:
        fs = str(fid_int)
        if isinstance(live_scores.get(fs), dict):
            return live_scores[fs]
        if isinstance(live_scores.get(f"bk_{fs}"), dict):
            return live_scores[f"bk_{fs}"]

    def _is_compatible_fallback(lv_cand: Dict[str, Any]) -> bool:
        lv_fid = _positive_int_or_zero(lv_cand.get("fixture_id") or lv_cand.get("game_id"))
        if fid_int > 0 and lv_fid > 0 and fid_int != lv_fid:
            return False
        if kts is not None and float(kts) > ref_now + 600.0 and (
            lv_cand.get("final") or lv_cand.get("is_live") or lv_cand.get("cancelled")
        ):
            if fid_int <= 0 or lv_fid != fid_int:
                return False
        return True

    if mid and not _is_prefixed_ledger_id(mid) and isinstance(live_scores.get(mid), dict):
        cand_lv = live_scores[mid]
        if _is_compatible_fallback(cand_lv):
            return cand_lv

    emb = card.get("live")
    if isinstance(emb, dict) and _is_compatible_fallback(emb):
        return emb
    return None


def _is_card_finished(
    card: Dict[str, Any],
    live_scores: Dict[str, Any],
    now_ts: float,
    *,
    sport_mode: str = "soccer",
) -> bool:
    if card.get("sale_blocked") or str(card.get("pick_gate_state") or card.get("status") or "").upper() == "SALE_BLOCKED":
        return True
    lv = _resolve_live_info(card, live_scores, now_ts=now_ts)
    if isinstance(lv, dict):
        st_u = str(lv.get("status") or "").strip().upper()
        if lv.get("final") is True or lv.get("cancelled") is True or st_u in _VOID_LIVE_STATUSES:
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
                f"<span class='domain-chip'><span style='color:#E2C275;'>{html.escape(d_lbl)}</span> "
                f"{html.escape(d_det)}</span>"
            )
    return f"<div class='domain-chip-row'>{''.join(chips)}</div>" if chips else ""


def _build_all_markets_table_html(card: Dict[str, Any], *, sport_mode: str = "soccer") -> str:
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
                f"<td><span style='color:#475569;'>2택 · 연장포함</span></td>"
                f"<td>패 <b>{_fmt_o(oa)}</b></td></tr>"
            )
        if isinstance(w5l_mkt, dict) and any(_fmt_o(w5l_mkt.get(k)) != "-" for k in ("home", "five", "away")):
            rows.append(
                f"<tr><td class='mk-lbl'>프로토 승5패</td>"
                f"<td>승 <b>{_fmt_o(w5l_mkt.get('home'))}</b></td>"
                f"<td>5 <b>{_fmt_o(w5l_mkt.get('five'))}</b></td>"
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
        d_cell = "<span style='color:#475569;'>2택</span>" if is_2w else f"무 <b>{_fmt_o(hm.get('draw'))}</b>"
        rows.append(
            f"<tr><td class='mk-lbl'>핸디캡 {l_str}</td>"
            f"<td>핸승 <b>{_fmt_o(hm.get('home'))}</b></td><td>{d_cell}</td><td>핸패 <b>{_fmt_o(hm.get('away'))}</b></td></tr>"
        )

    for tm in t_markets:
        if not isinstance(tm, dict) or tm.get("line") is None:
            continue
        ln = float(tm["line"])
        l_str = f"{int(round(ln))}" if abs(ln - round(ln)) < 1e-9 else f"{ln:.1f}"
        rows.append(
            f"<tr><td class='mk-lbl'>언더/오버 {l_str}</td>"
            f"<td>언더 <b>{_fmt_o(tm.get('under'))}</b></td><td><span style='color:#475569;'>기준 {l_str}</span></td><td>오버 <b>{_fmt_o(tm.get('over'))}</b></td></tr>"
        )

    if not rows:
        return ""
    return "<table class='market-table'><tbody>" + "".join(rows) + "</tbody></table>"


def _format_live_state_label(lv: Dict[str, Any], *, sport_mode: str = "soccer") -> Tuple[str, str, str]:
    st_sh = str(lv.get("status") or "").strip().upper()
    if lv.get("cancelled") or st_sh in _VOID_LIVE_STATUSES:
        return (st_sh or "CANC"), "일정 취소·연기", "#94A3B8"

    raw_sc = str(
        lv.get("regulation_score")
        if (lv.get("final") and lv.get("regulation_score") and sport_mode != "basketball")
        else (lv.get("final_score") or lv.get("score") or "0 : 0")
    ).strip()
    if ":" in raw_sc and " : " not in raw_sc:
        raw_sc = raw_sc.replace(":", " : ")
    if lv.get("final"):
        fin_lbl = "연장 종료" if (sport_mode == "basketball" and (st_sh == "AOT" or lv.get("overtime"))) else "경기 종료"
        return raw_sc, fin_lbl, "#94A3B8"

    timer_txt = str(lv.get("timer") or lv.get("clock") or "").strip()
    el = lv.get("elapsed")

    if sport_mode == "basketball" or st_sh in ("Q1", "Q2", "Q3", "Q4", "1Q", "2Q", "3Q", "4Q", "OT", "AOT"):
        q_map = {
            "Q1": "1쿼터", "1Q": "1쿼터",
            "Q2": "2쿼터", "2Q": "2쿼터",
            "HT": "하프타임",
            "Q3": "3쿼터", "3Q": "3쿼터",
            "Q4": "4쿼터", "4Q": "4쿼터",
            "OT": "연장(OT)",
            "BT": "쿼터 휴식",
        }
        if st_sh in q_map:
            clk = timer_txt or (str(el).strip() if el not in (None, "") else "")
            if clk and st_sh not in ("HT", "BT"):
                t_suf = f" {clk}" if (":" in clk or not clk.isdigit()) else f" {clk}분"
            else:
                t_suf = ""
            return raw_sc, f"LIVE · {q_map[st_sh]}{t_suf}", "#F87171"
        ev_raw = str(lv.get("event") or "").strip()
        if ev_raw:
            return raw_sc, f"LIVE · {ev_raw}", "#F87171"
        return raw_sc, "LIVE · 진행중", "#F87171"

    if st_sh == "HT":
        return raw_sc, "LIVE · 하프타임", "#F87171"
    if st_sh == "1H":
        return raw_sc, f"LIVE · 전반 {el or 1}분", "#F87171"
    if st_sh == "2H":
        return raw_sc, f"LIVE · 후반 {el or 46}분", "#F87171"
    if st_sh in ("ET", "BT", "P"):
        return raw_sc, f"LIVE · 연장({st_sh})", "#F87171"
    if el:
        return raw_sc, f"LIVE · {el}분", "#F87171"
    return raw_sc, "LIVE · 진행중", "#F87171"


def _build_tactical_drawer_html(card: Dict[str, Any], hm: str, aw: str, exp_sc: str, sport_mode: str) -> str:
    """Build zero-latency native HTML5 `<details>` tactical drawer synced with `collector.py` soccer & basketball keys."""
    tsum = card.get("tactical_summary") or {}
    board_intent = str(card.get("board_intent_ko") or "").strip()

    if sport_mode == "basketball":
        h_pf = (
            tsum.get("home_pf5")
            if tsum.get("home_pf5") is not None
            else (tsum.get("home_ppg") if tsum.get("home_ppg") is not None else (tsum.get("home_pts") or card.get("home_ppg")))
        )
        a_pf = (
            tsum.get("away_pf5")
            if tsum.get("away_pf5") is not None
            else (tsum.get("away_ppg") if tsum.get("away_ppg") is not None else (tsum.get("away_pts") or card.get("away_ppg")))
        )
        h_pa = (
            tsum.get("home_pa5")
            if tsum.get("home_pa5") is not None
            else (tsum.get("home_opp_ppg") if tsum.get("home_opp_ppg") is not None else (tsum.get("home_pts_against") or card.get("home_opp_ppg")))
        )
        a_pa = (
            tsum.get("away_pa5")
            if tsum.get("away_pa5") is not None
            else (tsum.get("away_opp_ppg") if tsum.get("away_opp_ppg") is not None else (tsum.get("away_pts_against") or card.get("away_opp_ppg")))
        )
        h_pace = tsum.get("home_pace")
        a_pace = tsum.get("away_pace")
        pace_v = tsum.get("expected_pace") or tsum.get("pace") or card.get("expected_pace")
        exp_tot = tsum.get("expected_total") or card.get("expected_total")
        exp_fh = str(card.get("expected_fh_score") or "").strip()

        if not any(
            x is not None and x != ""
            for x in (h_pf, a_pf, h_pa, a_pa, h_pace, a_pace, pace_v, exp_tot, exp_fh, board_intent)
        ):
            return ""

        hp_s = f"{float(h_pf):.1f}" if h_pf is not None else "-"
        ap_s = f"{float(a_pf):.1f}" if a_pf is not None else "-"
        ho_s = f"{float(h_pa):.1f}" if h_pa is not None else "-"
        ao_s = f"{float(a_pa):.1f}" if a_pa is not None else "-"

        fh_sub = ""
        if tsum.get("home_fh_pf") is not None or tsum.get("away_fh_pf") is not None:
            h_fh_s = f"{float(tsum['home_fh_pf']):.1f}" if tsum.get("home_fh_pf") is not None else "-"
            a_fh_s = f"{float(tsum['away_fh_pf']):.1f}" if tsum.get("away_fh_pf") is not None else "-"
            fh_sub = f"<span>전반 평균득점 {h_fh_s} : {a_fh_s}</span>"

        q4_sub = ""
        if tsum.get("home_q4_net") is not None or tsum.get("away_q4_net") is not None:
            hq4 = f"{float(tsum['home_q4_net']):+.1f}" if tsum.get("home_q4_net") is not None else "-"
            aq4 = f"{float(tsum['away_q4_net']):+.1f}" if tsum.get("away_q4_net") is not None else "-"
            q4_sub = f"<span>4Q 클러치 마진 {hq4} : {aq4}</span>"

        fg3_sub = ""
        if tsum.get("home_fg3") is not None or tsum.get("away_fg3") is not None:
            h3 = f"{float(tsum['home_fg3']):.1f}" if tsum.get("home_fg3") is not None else "-"
            a3 = f"{float(tsum['away_fg3']):.1f}" if tsum.get("away_fg3") is not None else "-"
            fg3_sub = f"<span>3점슛 성공 {h3}개 : {a3}개</span>"
        elif exp_fh and ":" in exp_fh:
            fg3_sub = f"<span>전반 유력결 {html.escape(exp_fh)}</span>"

        if h_pace is not None or a_pace is not None:
            hpc = f"{float(h_pace):.1f}" if h_pace is not None else "-"
            apc = f"{float(a_pace):.1f}" if a_pace is not None else "-"
            c3_lbl, c3_val = "경기 템포 · 포제션", f"{hpc} : {apc}"
        elif exp_tot is not None:
            c3_lbl, c3_val = "예상 총점 합계", f"{float(exp_tot):.1f}점"
        elif pace_v is not None:
            c3_lbl, c3_val = "예상 경기 페이스", html.escape(str(pace_v))
        elif exp_fh and ":" in exp_fh:
            c3_lbl, c3_val = "전반전 예상 스코어", html.escape(exp_fh)
        else:
            c3_lbl, c3_val = "예상 스코어 결", html.escape(exp_sc or "-")

        notes: List[str] = []
        if board_intent:
            notes.append(f"<div class='dj-drawer-note'><b>기준점 해독:</b> {html.escape(board_intent)}</div>")
        bk_ctx: List[str] = []
        if tsum.get("home_rest_days") is not None or tsum.get("away_rest_days") is not None:
            hb2b = " (B2B)" if tsum.get("home_b2b") else ""
            ab2b = " (B2B)" if tsum.get("away_b2b") else ""
            bk_ctx.append(
                f"휴식일 {tsum.get('home_rest_days') if tsum.get('home_rest_days') is not None else '-'}일{hb2b} vs "
                f"{tsum.get('away_rest_days') if tsum.get('away_rest_days') is not None else '-'}일{ab2b}"
            )
        if tsum.get("home_reb") is not None or tsum.get("away_reb") is not None:
            h_rb = f"{float(tsum['home_reb']):.1f}" if tsum.get("home_reb") is not None else "-"
            a_rb = f"{float(tsum['away_reb']):.1f}" if tsum.get("away_reb") is not None else "-"
            bk_ctx.append(f"리바운드 {h_rb} vs {a_rb}")
        if bk_ctx:
            notes.append(f"<div class='dj-drawer-note'><b>일정 · 리바운드:</b> {html.escape(' · '.join(bk_ctx))}</div>")

        aces: List[str] = []
        if tsum.get("home_ace"):
            appg = f" ({float(tsum['home_ace_ppg']):.1f}점)" if tsum.get("home_ace_ppg") is not None else ""
            aces.append(f"{hm} {tsum['home_ace']}{appg}")
        if tsum.get("away_ace"):
            appg = f" ({float(tsum['away_ace_ppg']):.1f}점)" if tsum.get("away_ace_ppg") is not None else ""
            aces.append(f"{aw} {tsum['away_ace']}{appg}")
        if aces:
            notes.append(f"<div class='dj-drawer-note'><b>주포 매치업:</b> {html.escape(' vs '.join(aces))}</div>")

        return (
            f"<details class='dj-tactical-drawer'>"
            f"<summary>{html.escape(hm)} vs {html.escape(aw)} · 세부 공수 지표 및 쿼터 템포 분석</summary>"
            f"<div class='dj-drawer-body'>"
            f"<div class='dj-metric-grid'>"
            f"<div class='dj-metric-cell'><small>최근 평균 득점 (홈 : 원정)</small><strong>{hp_s} : {ap_s}</strong>{fh_sub}</div>"
            f"<div class='dj-metric-cell'><small>최근 평균 실점 (홈 : 원정)</small><strong>{ho_s} : {ao_s}</strong>{q4_sub}</div>"
            f"<div class='dj-metric-cell'><small>{c3_lbl}</small><strong>{c3_val}</strong>{fg3_sub}</div>"
            f"</div>{''.join(notes)}</div></details>"
        )

    if not any(tsum.get(k) is not None and tsum.get(k) != "" for k in ("home_sot", "away_sot", "home_formation", "away_formation")):
        return ""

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
    h_fm = html.escape(str(tsum.get("home_formation") or "-"))
    a_fm = html.escape(str(tsum.get("away_formation") or "-"))
    style_sub = " / ".join(str(s) for s in (tsum.get("home_style"), tsum.get("away_style")) if s)

    notes_sc: List[str] = []
    if board_intent:
        notes_sc.append(f"<div class='dj-drawer-note'><b>기준점 해독:</b> {html.escape(board_intent)}</div>")
    shifts = [str(s) for s in (tsum.get("home_shift"), tsum.get("away_shift")) if s]
    if shifts:
        notes_sc.append(f"<div class='dj-drawer-note'><b>전술 변화 감지:</b> {html.escape(' / '.join(shifts))}</div>")
    extra_ctx: List[str] = []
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
        notes_sc.append(f"<div class='dj-drawer-note'><b>선방 · 일정 · 로테이션:</b> {html.escape(' · '.join(extra_ctx))}</div>")

    lam_h = html.escape(str(card.get("lambda_home") or "-"))
    mu_a = html.escape(str(card.get("mu_away") or "-"))
    return (
        f"<details class='dj-tactical-drawer'>"
        f"<summary>{html.escape(hm)} vs {html.escape(aw)} · 슈팅 품질 · 포메이션 · 기준점 정밀 지표</summary>"
        f"<div class='dj-drawer-body'>"
        f"<div class='dj-metric-grid'>"
        f"<div class='dj-metric-cell'><small>경기당 유효슈팅 (홈 : 원정)</small><strong>{hsot} : {asot}</strong>"
        f"<span>박스내 {hbox}:{abox} · 허용 {hsot_ag}:{asot_ag}</span></div>"
        f"<div class='dj-metric-cell'><small>실전 기대득점 xG</small><strong>{hxg} : {axg}</strong>"
        f"<span>종합 기대득실 {lam_h}:{mu_a} · 선방 {hsav}:{asav}</span></div>"
        f"<div class='dj-metric-cell'><small>주력 · 당일 포메이션</small><strong>{h_fm} vs {a_fm}</strong>"
        f"<span>{html.escape(style_sub)}</span></div>"
        f"</div>{''.join(notes_sc)}</div></details>"
    )


def build_proto_match_card_html(
    card: Dict[str, Any],
    live_scores: Dict[str, Any],
    *,
    highlight_top_rank: Optional[int] = None,
    sport_mode: str = "soccer",
    now_ts: Optional[float] = None,
) -> str:
    sp = _sport_paths(sport_mode)
    um = card.get("ui_display_meta") or {}
    hm = str(card.get("home") or "")
    aw = str(card.get("away") or "")
    lg = str(card.get("league") or sp["label_ko"])
    mid = _display_game_no(card.get("id") or card.get("match_id"), card.get("ledger_id"))
    ko_txt = _format_kickoff_short(card)
    ref_ts = now_ts if now_ts is not None else time.time()
    kts = card.get("kickoff_ts") or parse_kst_timestamp(card.get("match_time") or card.get("time"))
    has_started = bool(kts is not None and float(kts) <= ref_ts)

    lv = _resolve_live_info(card, live_scores, now_ts=ref_ts)
    if lv and (lv.get("is_live") or lv.get("final") or has_started) and (lv.get("score") or lv.get("regulation_score") or lv.get("final_score")):
        sc_disp, st_lbl, st_color = _format_live_state_label(lv, sport_mode=sport_mode)
        center_html = (
            f"<div class='live-score-txt'>{html.escape(sc_disp)}</div>"
            f"<span style='color:{st_color};font-size:11px;font-weight:800;'>● {html.escape(st_lbl)}</span>"
        )
        q_sum = str(lv.get("quarter_summary_ko") or lv.get("quarters") or "").strip()
        if sport_mode == "basketball" and q_sum:
            center_html += (
                f"<div style='color:#64748B;font-size:10.5px;font-weight:600;margin-top:2px;'>"
                f"{html.escape(q_sum)}</div>"
            )
    else:
        dl_badge = (
            "<span style='color:#F87171;font-size:11px;font-weight:800;'>● LIVE</span>"
            if has_started
            else "<span style='color:#34D399;font-size:11px;font-weight:700;'>발매중</span>"
        )
        center_html = f"<div style='color:#CBD5E1;font-size:12.8px;font-weight:700;margin-bottom:3px;'>{html.escape(ko_txt)}</div>{dl_badge}"

    h_meta_parts = [x for x in (um.get("h_rank_html"), card.get("home_form") or um.get("home_form")) if x]
    a_meta_parts = [x for x in (um.get("a_rank_html"), card.get("away_form") or um.get("away_form")) if x]

    exp_sc = str(card.get("expected_score") or "").strip()
    exp_label = f"유력결 {exp_sc}" if (exp_sc and exp_sc != "-" and ":" in exp_sc) else ""

    gate_state_u = str(card.get("pick_gate_state") or card.get("status") or "").strip().upper()
    status_u = str(card.get("status") or "").strip().upper()
    pick_txt = card.get("prob_pick") or card.get("pick")
    is_preview_1x2 = bool(
        pick_txt
        and not card.get("locked_initial_pick")
        and (status_u == "PREVIEW_1X2" or gate_state_u == "T3H_1X2_ONLY")
    )

    top_cls = "match-card top3-glow" if highlight_top_rank else "match-card"
    header_pills: List[str] = []
    seen_pill_texts: set[str] = set()

    if highlight_top_rank:
        header_pills.append(f"<span class='vip-gold-tag'>TOP #{highlight_top_rank}</span>")
    if card.get("locked_initial_pick"):
        header_pills.append("<span class='vip-subtle-tag'>초기픽 고정</span>")
        seen_pill_texts.add("초기픽 고정")
    elif is_preview_1x2:
        header_pills.append("<span class='vip-ice-tag'>기준점 오픈 전 사전분석</span>")
        seen_pill_texts.add("기준점 오픈 전 사전분석")

    st_b_clean = _clean_badge_text(card.get("stat_badge"))
    if st_b_clean and st_b_clean != exp_label and st_b_clean not in seen_pill_texts:
        seen_pill_texts.add(st_b_clean)
        header_pills.append(f"<span class='vip-ice-tag'>{html.escape(st_b_clean)}</span>")

    lu_clean = _clean_badge_text(card.get("lineup_verification_badge"))
    if lu_clean and lu_clean != exp_label and lu_clean not in seen_pill_texts:
        seen_pill_texts.add(lu_clean)
        header_pills.append(f"<span class='vip-subtle-tag'>{html.escape(lu_clean)}</span>")

    alert_html = ""
    if card.get("sudden_lineup_alert"):
        al_clean = str(card["sudden_lineup_alert"]).strip()
        alert_html = (
            f"<div style='background:rgba(239,68,68,0.11);border:1px solid rgba(239,68,68,0.35);"
            f"color:#FCA5A5;border-radius:8px;padding:8px 12px;font-size:12.3px;font-weight:700;margin-bottom:10px;'>"
            f"{html.escape(al_clean)}</div>"
        )

    mkt_tbl = _build_all_markets_table_html(card, sport_mode=sport_mode)
    dom_row_html = _render_domain_chips_html(card.get("domain_badges"), limit=5)

    odd_v = float(card.get("prob_odd") or card.get("odd") or 0.0)
    rsn_txt = str(card.get("reason") or card.get("pick_gate_reason") or "").strip()
    grain_lbl = _humanize_score_grain(card.get("score_grain"))

    if pick_txt and is_preview_1x2:
        odd_tag = f" · {odd_v:.2f}배" if odd_v > 1.0 else ""
        right_parts = [p for p in (grain_lbl, exp_label) if p]
        right_tag = html.escape(" · ".join(right_parts)) if right_parts else "기준점 오픈 후 확정"
        pick_box_html = (
            f"<div class='pick-callout' style='border-left:3px solid #38BDF8;background:linear-gradient(90deg, rgba(56,189,248,0.09) 0%, rgba(12,18,32,0.85) 100%);'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div><span style='color:#7DD3FC;font-size:11.3px;font-weight:800;letter-spacing:0.3px;'>핸디 · 언오버 오픈 전 일반 승무패 사전 분석</span>"
            f"<div style='color:#F8FAFC;font-size:18px;font-weight:800;margin-top:2px;'>{html.escape(str(pick_txt))}<span style='color:#BAE6FD;'>{odd_tag}</span></div></div>"
            f"<span class='vip-ice-tag'>{right_tag}</span></div>"
            f"<div style='color:#CBD5E1;font-size:12.5px;margin-top:8px;line-height:1.6;'>{html.escape(rsn_txt)}</div>"
            f"</div>"
        )
    elif pick_txt:
        odd_tag = f" · {odd_v:.2f}배" if odd_v > 1.0 else ""
        right_parts = [p for p in (grain_lbl, exp_label) if p]
        right_tag = html.escape(" · ".join(right_parts)) if right_parts else "정석 타점"
        pick_box_html = (
            f"<div class='pick-callout'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div><span style='color:#D4AF37;font-size:11.3px;font-weight:800;letter-spacing:0.3px;'>DJ 5단계 {html.escape(sp['logic_ko'])} 공식픽</span>"
            f"<div style='color:#F8FAFC;font-size:18px;font-weight:800;margin-top:2px;'>{html.escape(str(pick_txt))}<span style='color:#EFE2B2;'>{odd_tag}</span></div></div>"
            f"<span class='vip-gold-tag'>{right_tag}</span></div>"
            f"<div style='color:#CBD5E1;font-size:12.5px;margin-top:8px;line-height:1.6;'>{html.escape(rsn_txt)}</div>"
            f"</div>"
        )
    else:
        if card.get("sale_blocked") or gate_state_u == "SALE_BLOCKED":
            gate_ko = "베트맨 발매차단 · 제외"
        elif gate_state_u == "DATA_PENDING":
            gate_ko = "실전 스탯 확인 대기"
        else:
            gate_ko = "기준점 오픈 대기"
        pick_box_html = (
            f"<div style='background:#090E1A;border:1px dashed rgba(148,163,184,0.25);border-radius:10px;padding:12px 16px;margin-top:8px;'>"
            f"<b style='color:#94A3B8;font-size:13px;'>공식픽 산출 보류 ({html.escape(gate_ko)})</b>"
            f"<div style='color:#64748B;font-size:12.2px;margin-top:3px;'>{html.escape(rsn_txt)}</div></div>"
        )

    drawer_html = _build_tactical_drawer_html(card, hm, aw, exp_sc, sport_mode)

    return (
        f"<div class='{top_cls}'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
        f"<span style='color:#64748B;font-size:12px;font-weight:700;'>#{html.escape(mid)} · <span style='color:#94A3B8;'>{html.escape(lg)}</span></span>"
        f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{''.join(header_pills)}</div></div>"
        f"<div class='vs-row'>"
        f"<div class='team-box home'><div><div class='team-name-text'>{html.escape(hm)}</div>"
        f"<div class='team-sub-meta'>{html.escape(' · '.join(h_meta_parts))}</div></div>"
        f"{_logo_img_html(card.get('home_logo') or um.get('home_logo'), team_name=hm, sport_mode=sport_mode)}</div>"
        f"<div class='center-time-box'>{center_html}</div>"
        f"<div class='team-box away'>{_logo_img_html(card.get('away_logo') or um.get('away_logo'), team_name=aw, sport_mode=sport_mode)}"
        f"<div><div class='team-name-text'>{html.escape(aw)}</div>"
        f"<div class='team-sub-meta'>{html.escape(' · '.join(a_meta_parts))}</div></div></div>"
        f"</div>"
        f"{alert_html}"
        f"{mkt_tbl}"
        f"{dom_row_html}"
        f"{pick_box_html}"
        f"{drawer_html}"
        f"</div>"
    )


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
    """Collect active upcoming & LIVE Manager TOP 10 keyed by `ledger_id` without resurrecting withdrawn/archived locks."""
    sp = _sport_paths(sport_mode)
    expected_eng = sp["engine_version"]
    merged_by_key: Dict[str, Dict[str, Any]] = {}

    has_authoritative_slate = bool(
        isinstance(manager_data, dict)
        and isinstance(manager_data.get("owner_private_slate"), list)
        and (not manager_data.get("engine_version") or manager_data.get("engine_version") == expected_eng)
    )

    for p in _extract_manager_list(manager_data if isinstance(manager_data, dict) else {}):
        if not isinstance(p, dict) or _is_card_finished(p, live_scores, now_ts, sport_mode=sport_mode):
            continue
        if p.get("engine_version") and p.get("engine_version") != expected_eng:
            continue
        lkey = str(p.get("ledger_id") or "").strip()
        mid = str(p.get("match_id") or p.get("id") or "").strip()
        pk_val = p.get("raw_pick") or p.get("pick") or p.get("label")
        ukey = lkey or mid
        if ukey and pk_val:
            item = dict(p)
            item.setdefault("raw_pick", pk_val)
            merged_by_key[ukey] = item

    if not has_authoritative_slate and not merged_by_key:
        locks_doc = load_cached_json(sp["locks_path"], {}) or {}
        mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
        for k_lk, v_lk in mgr_locks.items():
            if not isinstance(v_lk, dict):
                continue
            pk_val = v_lk.get("raw_pick") or v_lk.get("pick") or v_lk.get("label")
            if not pk_val:
                continue
            if v_lk.get("engine_version") and v_lk.get("engine_version") != expected_eng:
                continue
            lkey = str(v_lk.get("ledger_id") or (k_lk if _is_prefixed_ledger_id(k_lk) else "") or "").strip()
            mid = str(v_lk.get("match_id") or k_lk or "").strip()
            ukey = lkey or mid
            if not ukey or ukey in merged_by_key or _is_card_finished(v_lk, live_scores, now_ts, sport_mode=sport_mode):
                continue
            item = dict(v_lk)
            item.setdefault("raw_pick", pk_val)
            merged_by_key[ukey] = item

    out_list = list(merged_by_key.values())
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
    proto_cards: Optional[Sequence[Dict[str, Any]]] = None,
    sport_mode: str = "soccer",
) -> None:
    sp = _sport_paths(sport_mode)
    role = normalize_role(viewer_role)
    ls_map = live_scores if isinstance(live_scores, dict) else {}
    now_ts = time.time()
    slate = _collect_active_manager_slate(manager_data, ls_map, now_ts, sport_mode=sport_mode)

    proto_by_lkey: Dict[str, Dict[str, Any]] = {}
    proto_by_fid: Dict[int, Dict[str, Any]] = {}
    proto_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}
    proto_by_id: Dict[str, Dict[str, Any]] = {}
    for pc in (proto_cards or []):
        if not isinstance(pc, dict):
            continue
        p_lkey = str(pc.get("ledger_id") or "").strip()
        if p_lkey:
            proto_by_lkey[p_lkey] = pc
        p_fid = _positive_int_or_zero(pc.get("api_fixture_id") or pc.get("fixture_id"))
        if p_fid > 0:
            proto_by_fid[p_fid] = pc
        p_hm = normalize_alias_key(pc.get("home"))
        p_aw = normalize_alias_key(pc.get("away"))
        if p_hm and p_aw:
            proto_by_pair[(p_hm, p_aw)] = pc
        pid = str(pc.get("id") or pc.get("match_id") or "").strip()
        if pid:
            proto_by_id[pid] = pc

    if role == ROLE_ADMIN:
        c_head, c_btn = st.columns([3.2, 1])
        c_head.caption(
            f"{sp['label_ko']} 5단계 순수 {sp['logic_ko']} 단독 승부처 · 초기 공식픽 영구 고정 · 종료 시 관리자 [채점 노트]로 즉시 자동 정산"
        )
        if c_btn.button("실시간 수집 · 재분석", key=f"adm_run_master_now_{sport_mode}", type="primary", use_container_width=True):
            with st.spinner(f"{sp['label_ko']} 마켓 · 실전 스탯 재점검 및 동기화 중..."):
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
    html_blocks: List[str] = []

    for idx, p in enumerate(visible, start=1):
        lkey_m = str(p.get("ledger_id") or "").strip()
        raw_mid = str(p.get("match_id") or p.get("id") or "").strip()
        mid = _display_game_no(raw_mid, lkey_m)
        hm_raw = str(p.get("home") or "")
        aw_raw = str(p.get("away") or "")
        fid_m = _positive_int_or_zero(p.get("fixture_id") or p.get("api_fixture_id"))
        hm_nk, aw_nk = normalize_alias_key(hm_raw), normalize_alias_key(aw_raw)

        pc_ref: Dict[str, Any] = {}
        if lkey_m and lkey_m in proto_by_lkey:
            pc_ref = proto_by_lkey[lkey_m]
        elif fid_m > 0 and fid_m in proto_by_fid:
            pc_ref = proto_by_fid[fid_m]
        elif (hm_nk, aw_nk) in proto_by_pair:
            pc_ref = proto_by_pair[(hm_nk, aw_nk)]
        elif raw_mid in proto_by_id:
            cand_pc = proto_by_id[raw_mid]
            if (
                normalize_alias_key(cand_pc.get("home")) == hm_nk
                and normalize_alias_key(cand_pc.get("away")) == aw_nk
            ):
                pc_ref = cand_pc

        enriched: Dict[str, Any] = {**pc_ref, **{k: v for k, v in p.items() if v not in (None, "", [], {})}}
        um = enriched.get("ui_display_meta") or pc_ref.get("ui_display_meta") or {}

        hm = html.escape(hm_raw)
        aw = html.escape(aw_raw)
        lg = html.escape(str(enriched.get("league") or enriched.get("competition") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(enriched))
        pk = html.escape(str(p.get("raw_pick") or p.get("pick") or p.get("label") or "-"))
        od = float(p.get("odd") or p.get("decimal_odds") or 0.0)
        role_ko = html.escape(str(p.get("role_ko") or f"핵심 승부처 #{idx:02d}").strip())
        exp_sc = str(p.get("expected_score") or enriched.get("expected_score") or "").strip()
        exp_lbl_raw = f"유력결 {exp_sc}" if (exp_sc and ":" in exp_sc) else ""
        rsn = html.escape(str(p.get("reason") or p.get("precision_reason_ko") or p.get("ai_note") or "").strip())
        grain_lbl = _humanize_score_grain(p.get("score_grain") or enriched.get("score_grain"))

        h_meta_parts = [
            str(x).strip()
            for x in (
                enriched.get("h_rank_html") or um.get("h_rank_html"),
                enriched.get("home_form") or um.get("home_form") or pc_ref.get("home_form"),
            )
            if x
        ]
        a_meta_parts = [
            str(x).strip()
            for x in (
                enriched.get("a_rank_html") or um.get("a_rank_html"),
                enriched.get("away_form") or um.get("away_form") or pc_ref.get("away_form"),
            )
            if x
        ]

        mgr_pills: List[str] = ["<span class='vip-subtle-tag'>초기픽 고정</span>"]
        seen_mp: set[str] = {"초기픽 고정"}
        st_b_clean = _clean_badge_text(p.get("stat_badge") or pc_ref.get("stat_badge"))
        if st_b_clean and st_b_clean != exp_lbl_raw and st_b_clean not in seen_mp:
            seen_mp.add(st_b_clean)
            mgr_pills.append(f"<span class='vip-ice-tag'>{html.escape(st_b_clean)}</span>")
        lu_clean = _clean_badge_text(enriched.get("lineup_verification_badge") or pc_ref.get("lineup_verification_badge"))
        if lu_clean and lu_clean != exp_lbl_raw and lu_clean not in seen_mp:
            seen_mp.add(lu_clean)
            mgr_pills.append(f"<span class='vip-subtle-tag'>{html.escape(lu_clean)}</span>")

        kts_m = enriched.get("kickoff_timestamp") or enriched.get("kickoff_ts") or parse_kst_timestamp(
            enriched.get("match_time") or enriched.get("time") or enriched.get("kickoff_at")
        )
        has_started_m = bool(kts_m is not None and float(kts_m) <= now_ts)

        lv_m = _resolve_live_info(enriched, ls_map, now_ts=now_ts)
        if lv_m and (lv_m.get("is_live") or has_started_m) and not lv_m.get("final") and (lv_m.get("score") or lv_m.get("regulation_score") or lv_m.get("final_score")):
            sc_m, st_m, col_m = _format_live_state_label(lv_m, sport_mode=sport_mode)
            center_m_html = (
                f"<div class='live-score-txt'>{html.escape(sc_m)}</div>"
                f"<span style='color:{col_m};font-size:11px;font-weight:800;'>● {html.escape(st_m)}</span>"
            )
            q_sum_m = str(lv_m.get("quarter_summary_ko") or lv_m.get("quarters") or "").strip()
            if sport_mode == "basketball" and q_sum_m:
                center_m_html += (
                    f"<div style='color:#64748B;font-size:10.5px;font-weight:600;margin-top:2px;'>"
                    f"{html.escape(q_sum_m)}</div>"
                )
        elif has_started_m:
            center_m_html = (
                f"<div style='color:#CBD5E1;font-size:12.8px;font-weight:700;margin-bottom:3px;'>{tm}</div>"
                f"<span style='color:#F87171;font-size:11px;font-weight:800;'>● LIVE</span>"
            )
        else:
            center_m_html = (
                f"<div style='color:#CBD5E1;font-size:12.8px;font-weight:700;margin-bottom:3px;'>{tm}</div>"
                f"<span style='color:#E2C275;font-size:11px;font-weight:700;'>단독 승부처</span>"
            )

        alert_m_html = ""
        if enriched.get("sudden_lineup_alert"):
            al_clean = str(enriched["sudden_lineup_alert"]).strip()
            alert_m_html = (
                f"<div style='background:rgba(239,68,68,0.11);border:1px solid rgba(239,68,68,0.35);"
                f"color:#FCA5A5;border-radius:8px;padding:8px 12px;font-size:12.3px;font-weight:700;margin-bottom:10px;'>"
                f"{html.escape(al_clean)}</div>"
            )

        mkt_tbl_html = _build_all_markets_table_html(enriched, sport_mode=sport_mode)
        dom_row_html = _render_domain_chips_html(enriched.get("domain_badges") or pc_ref.get("domain_badges"), limit=5)
        drawer_m_html = _build_tactical_drawer_html(enriched, hm_raw, aw_raw, exp_sc, sport_mode)

        right_parts = [pt for pt in (grain_lbl, exp_lbl_raw) if pt]
        right_chip = (
            f"<span class='vip-gold-tag'>{html.escape(' · '.join(right_parts))}</span>"
            if right_parts else "<span class='vip-gold-tag'>단독 최적 타점</span>"
        )
        od_str = f" · {od:.2f}배" if od > 1.0 else ""
        mid_prefix = f"#{html.escape(mid)} · " if mid else ""
        h_logo_url = enriched.get("home_logo") or pc_ref.get("home_logo") or um.get("home_logo")
        a_logo_url = enriched.get("away_logo") or pc_ref.get("away_logo") or um.get("away_logo")

        html_blocks.append(
            f"<div class='vip-sniper-card' style='border-top:2px solid rgba(212,175,55,0.65);'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;'>"
            f"<span class='vip-gold-tag'>PICK #{idx:02d} · {role_ko}</span>"
            f"<span style='color:#94A3B8;font-size:12px;font-weight:700;'>{mid_prefix}{lg}</span></div>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{''.join(mgr_pills)}</div></div>"
            f"<div class='vs-row'>"
            f"<div class='team-box home'><div><div class='team-name-text'>{hm}</div>"
            f"<div class='team-sub-meta'>{html.escape(' · '.join(h_meta_parts))}</div></div>"
            f"{_logo_img_html(h_logo_url, 46, team_name=hm_raw, sport_mode=sport_mode)}</div>"
            f"<div class='center-time-box'>{center_m_html}</div>"
            f"<div class='team-box away'>{_logo_img_html(a_logo_url, 46, team_name=aw_raw, sport_mode=sport_mode)}"
            f"<div><div class='team-name-text'>{aw}</div>"
            f"<div class='team-sub-meta'>{html.escape(' · '.join(a_meta_parts))}</div></div></div>"
            f"</div>"
            f"{alert_m_html}"
            f"{mkt_tbl_html}"
            f"{dom_row_html}"
            f"<div class='pick-callout'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div><span style='color:#D4AF37;font-size:11.3px;font-weight:800;'>관리자 단독 최적 타점</span>"
            f"<div style='color:#F8FAFC;font-size:18.5px;font-weight:800;margin-top:2px;'>{pk}<span style='color:#EFE2B2;'>{od_str}</span></div></div>"
            f"{right_chip}</div>"
            f"<div style='color:#CBD5E1;font-size:12.5px;margin-top:8px;line-height:1.6;'>{rsn}</div>"
            f"</div>"
            f"{drawer_m_html}"
            f"</div>"
        )

    _render_html_batches(html_blocks)

    if role == ROLE_TIER3 and len(slate) >= 2:
        st.markdown(
            "<div class='vip-lock-card' style='text-align:center;'>"
            "<div style='color:#D4AF37;font-size:11px;font-weight:800;letter-spacing:1px;'>VIP EXCLUSIVE</div>"
            "<h4 style='color:#F8FAFC;margin:6px 0;font-size:16px;'>관리자 2순위 이후 단독 승부처는 4차 VIP회원 전용입니다</h4>"
            "<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 4차 VIP회원 업그레이드를 신청하실 수 있습니다.</p></div>",
            unsafe_allow_html=True,
        )

# ---------------------------------------------------------------------------
# 5. Mtime-Cached Scorecard Ledgers (Public 3-Way + Admin-Exclusive 4-Way with Manager Picks)
# ---------------------------------------------------------------------------
def _pair_day_sig_for_app(home: Any, away: Any, raw_time: Any, ts_hint: Any = None) -> str:
    hm_k = normalize_alias_key(home)
    aw_k = normalize_alias_key(away)
    if not hm_k or not aw_k:
        return ""
    kts: Optional[float] = None
    if ts_hint not in (None, "", 0, 0.0):
        try:
            fv = float(ts_hint)
            if fv > 1_000_000_000:
                kts = fv
        except (TypeError, ValueError):
            kts = None
    if kts is None:
        kts = parse_kst_timestamp(raw_time)
    if kts is not None:
        day_s = datetime.fromtimestamp(float(kts), tz=KST).strftime("%Y-%m-%d")
    else:
        raw_s = str(raw_time or "").strip()
        m_ymd = re.search(r"(\d{2,4})[.\-/](\d{1,2})[.\-/](\d{1,2})", raw_s)
        if m_ymd:
            yr = int(m_ymd.group(1))
            yr_full = yr + 2000 if yr < 100 else yr
            day_s = f"{yr_full:04d}-{int(m_ymd.group(2)):02d}-{int(m_ymd.group(3)):02d}"
        else:
            day_s = raw_s[:10]
    return f"{hm_k}__{aw_k}__{day_s}"


def _is_valid_sport_engine_row(obj: Dict[str, Any], expected_ver: str) -> bool:
    ver = str(obj.get("engine_version") or obj.get("analysis_version") or "").strip()
    return (not ver) or (ver == expected_ver)


def _clean_toto_mark_str(raw_mk: Any) -> str:
    s = str(raw_mk or "").strip().replace("⑤", "5")
    for pfx in ("단통 ", "복수 ", "일반 ", "단통", "복수", "일반"):
        if s.startswith(pfx):
            s = s[len(pfx):].strip()
    return s


def _extract_toto_round_and_no(mid: Any, round_hint: Any = None, game_hint: Any = None) -> Tuple[str, int]:
    r_str = str(round_hint or "").strip()
    g_no = _positive_int_or_zero(game_hint)
    s = str(mid or "").strip()
    for pfx in ("TOTO14_", "BK_W5L_"):
        if s.startswith(pfx):
            s = s[len(pfx):]
    m_g = re.match(r"^(?:G011|T14|W5L|BK101)_([A-Za-z0-9]+)_(\d{1,2})$", s)
    if m_g:
        if not r_str:
            r_str = m_g.group(1)
        if g_no <= 0:
            g_no = int(m_g.group(2))
    elif g_no <= 0:
        m_tail = re.search(r"_(\d{1,2})$", s)
        if m_tail:
            g_no = int(m_tail.group(1))
    return r_str, g_no


def _format_toto_slip_label(round_s: str, game_no: int, fallback_mid: str) -> str:
    if round_s and game_no > 0:
        return f"{round_s}회차 · {game_no:02d}경기"
    if game_no > 0:
        return f"제 {game_no:02d}경기"
    if round_s:
        return f"{round_s}회차"
    return _display_game_no(fallback_mid, fallback_mid)


def _remember_top3_snapshots(
    sport_mode: str,
    dash_doc: Dict[str, Any],
    locks_doc: Dict[str, Any],
    expected_ver: str,
) -> Dict[str, Dict[str, Any]]:
    """Capture active & archived TOP 3 metadata so settled TOP 3 games remain visible after `top3_locks.pop()`."""
    snap_bucket = _TOP3_SEEN_SNAPSHOTS.setdefault(sport_mode, {})
    top3_locks = locks_doc.get("top3_locks") if isinstance(locks_doc.get("top3_locks"), dict) else {}
    top3_arch = locks_doc.get("top3_archive") if isinstance(locks_doc.get("top3_archive"), dict) else {}

    sources: List[Tuple[str, Dict[str, Any]]] = []
    for k_a, v_a in top3_arch.items():
        if isinstance(v_a, dict):
            sources.append((str(k_a or ""), v_a))
    for k_l, v_l in top3_locks.items():
        if isinstance(v_l, dict):
            sources.append((str(k_l or ""), v_l))
    for idx_d, c_d in enumerate((dash_doc.get("top3") or []), start=1):
        if isinstance(c_d, dict):
            c_copy = dict(c_d)
            c_copy.setdefault("top3_rank", idx_d)
            sources.append((str(c_d.get("ledger_id") or ""), c_copy))

    for k_hint, item in sources:
        if not _is_valid_sport_engine_row(item, expected_ver):
            continue
        lkey = str(item.get("ledger_id") or (k_hint if _is_prefixed_ledger_id(k_hint) else "") or "").strip()
        psig = _pair_day_sig_for_app(
            item.get("home"),
            item.get("away"),
            item.get("match_time") or item.get("time"),
            item.get("kickoff_ts") or item.get("kickoff_timestamp"),
        )
        info = {
            "top3_rank": int(item.get("top3_rank") or item.get("top_rank") or 1),
            "expected_score": str(item.get("expected_score") or "").strip(),
            "decimal_odds": float(item.get("decimal_odds") or item.get("prob_odd") or item.get("odd") or 0.0),
            "reason": str(item.get("reason") or "").strip(),
        }
        if lkey:
            snap_bucket[f"LKEY:{lkey}"] = info
        if psig:
            snap_bucket[f"PAIR:{psig}"] = info
    return snap_bucket


def _load_settled_public_ledger(
    sport_mode: str,
    live_scores: Dict[str, Any],
) -> Dict[str, List[Dict[str, Any]]]:
    sp = _sport_paths(sport_mode)
    db_path: Path = sp["db_path"]
    wal_path = Path(f"{db_path}-wal")
    locks_path: Path = sp["locks_path"]
    dash_path: Path = sp["dashboard_path"]
    live_path: Path = sp["live_path"]
    expected_ver: str = sp["engine_version"]

    dash_doc = load_cached_json(dash_path, {}) or {}
    locks_doc = load_cached_json(locks_path, {}) or {}
    top3_snaps = _remember_top3_snapshots(
        sport_mode,
        dash_doc if isinstance(dash_doc, dict) else {},
        locks_doc if isinstance(locks_doc, dict) else {},
        expected_ver,
    )

    cache_key = f"pub_ledger_{sport_mode}"
    sig = (
        _file_mtime_sig(db_path)[0],
        _file_mtime_sig(wal_path)[0],
        _file_mtime_sig(locks_path)[0],
        _file_mtime_sig(dash_path)[0],
        _file_mtime_sig(live_path)[0],
        len(top3_snaps),
    )
    cached = _SQLITE_LEDGER_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    proto_locks = locks_doc.get("proto_locks") if isinstance(locks_doc.get("proto_locks"), dict) else {}
    toto_locks = (
        locks_doc.get("w5l14_locks")
        if (sport_mode == "basketball" and isinstance(locks_doc.get("w5l14_locks"), dict))
        else (locks_doc.get("toto14_locks") if isinstance(locks_doc.get("toto14_locks"), dict) else {})
    )

    proto_lock_by_pair: Dict[str, Dict[str, Any]] = {}
    for v_pl in proto_locks.values():
        if isinstance(v_pl, dict) and _is_valid_sport_engine_row(v_pl, expected_ver):
            ps_pl = _pair_day_sig_for_app(
                v_pl.get("home"), v_pl.get("away"), v_pl.get("match_time"), v_pl.get("kickoff_ts")
            )
            if ps_pl:
                proto_lock_by_pair.setdefault(ps_pl, v_pl)

    toto_lock_by_pair: Dict[str, Dict[str, Any]] = {}
    for v_tl in toto_locks.values():
        if isinstance(v_tl, dict) and _is_valid_sport_engine_row(v_tl, expected_ver):
            ps_tl = _pair_day_sig_for_app(
                v_tl.get("home"), v_tl.get("away"), v_tl.get("match_time") or v_tl.get("time")
            )
            if ps_tl:
                toto_lock_by_pair.setdefault(ps_tl, v_tl)

    proto_settled: List[Dict[str, Any]] = []
    top3_settled: List[Dict[str, Any]] = []
    toto_settled: List[Dict[str, Any]] = []
    seen_proto_tokens: set[str] = set()
    seen_toto_tokens: set[str] = set()

    raw_rows: List[Dict[str, Any]] = []
    if db_path.is_file():
        try:
            with connect_sqlite(db_path, readonly=True) as conn:
                tables = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "predictions" in tables:
                    for row in conn.execute("SELECT * FROM predictions ORDER BY id DESC LIMIT 600").fetchall():
                        raw_rows.append(dict(row))
        except Exception:
            pass

    now_ep = time.time()
    for r in raw_rows:
        if not _is_valid_sport_engine_row(r, expected_ver):
            continue
        mid = str(r.get("match_id") or "").strip()
        if not mid:
            continue
        is_toto = bool(int(r.get("is_toto14") or 0) == 1)
        hm_nm = str(r.get("home_team") or "").strip()
        aw_nm = str(r.get("away_team") or "").strip()
        mtime = str(r.get("match_time") or "").strip()
        kts = r.get("kickoff_ts") or parse_kst_timestamp(mtime) or 0.0
        psig = _pair_day_sig_for_app(hm_nm, aw_nm, mtime, kts)

        act_res = str(r.get("actual_result") or "").strip().upper()
        act_sc = str(r.get("actual_score") or "").replace(" ", "").strip()
        if act_sc == "-:-":
            act_sc = ""

        lv = _resolve_live_info(
            {
                "id": mid,
                "ledger_id": mid if _is_prefixed_ledger_id(mid) else "",
                "api_fixture_id": r.get("api_fixture_id"),
                "match_time": mtime,
                "kickoff_ts": kts if kts else None,
            },
            live_scores,
            now_ts=now_ep,
        )

        is_void_cancelled = bool(
            act_res in ("CANCELLED", "VOID")
            or act_sc.upper() in _VOID_LIVE_STATUSES
            or (
                isinstance(lv, dict)
                and (lv.get("cancelled") or str(lv.get("status") or "").strip().upper() in _VOID_LIVE_STATUSES)
            )
        )

        if not is_void_cancelled and (act_res != "FINISHED" or not act_sc) and isinstance(lv, dict) and lv.get("final") is True:
            cand_sc = str(
                lv.get("final_score")
                if sport_mode == "basketball"
                else (lv.get("regulation_score") or lv.get("score") or "")
            ).replace(" ", "").strip()
            if re.match(r"^\d+:\d+$", cand_sc):
                act_sc = cand_sc
                act_res = "FINISHED"

        m_sc = re.match(r"^(\d+):(\d+)$", act_sc) if (not is_void_cancelled and act_res == "FINISHED" and act_sc) else None
        if not m_sc and not is_void_cancelled:
            continue

        dedup_toks = [f"MID:{mid}"]
        if psig:
            dedup_toks.append(f"PAIR:{psig}")
        target_seen = seen_toto_tokens if is_toto else seen_proto_tokens
        if any(t in target_seen for t in dedup_toks):
            continue
        target_seen.update(dedup_toks)

        hg = int(m_sc.group(1)) if m_sc else 0
        ag = int(m_sc.group(2)) if m_sc else 0

        if is_toto:
            stripped_t = mid[7:] if mid.startswith(("TOTO14_", "BK_W5L_")) else mid
            tlk = (
                toto_locks.get(mid)
                if isinstance(toto_locks.get(mid), dict)
                else (
                    toto_locks.get(stripped_t)
                    if isinstance(toto_locks.get(stripped_t), dict)
                    else (toto_lock_by_pair.get(psig) or {})
                )
            )
            single_mk = _clean_toto_mark_str(tlk.get("primary_mark") or r.get("prob_pick"))
            ticket_mk = _clean_toto_mark_str(
                r.get("ev_pick") or tlk.get("multi_pick_label") or tlk.get("ticket_pick") or single_mk
            )
            if is_void_cancelled:
                hit_single = None
                hit_ticket = None
                f_score_str = "취소·연기"
            else:
                is_bk_w5l = bool(sport_mode == "basketball")
                hit_single = r.get("is_correct_prob")
                if hit_single is None:
                    hit_single = _grade_pick_any_sport(single_mk, hg, ag, sport_mode=sport_mode, is_w5l14=is_bk_w5l)
                hit_ticket = r.get("is_correct_ev")
                if hit_ticket is None:
                    hit_ticket = _grade_pick_any_sport(ticket_mk, hg, ag, sport_mode=sport_mode, is_w5l14=is_bk_w5l)
                f_score_str = f"{hg}:{ag}"

            r_id_t, g_no_t = _extract_toto_round_and_no(mid, tlk.get("round_id"), tlk.get("game_no"))
            exp_sc = str(tlk.get("expected_score") or r.get("expected_score") or "").strip()
            toto_settled.append({
                "id": int(r.get("id") or 0),
                "match_id": _format_toto_slip_label(r_id_t, g_no_t, mid),
                "ledger_id": mid,
                "is_toto_row": True,
                "_toto_round": int(r_id_t) if r_id_t.isdigit() else 0,
                "_toto_game_no": g_no_t,
                "league": str(r.get("league") or sp["label_ko"]),
                "home": hm_nm,
                "away": aw_nm,
                "match_time": mtime,
                "kickoff_ts": float(kts or 0.0),
                "single_pick": single_mk or "-",
                "ticket_pick": ticket_mk or single_mk or "-",
                "expected_score": exp_sc,
                "final_score": f_score_str,
                "void_cancelled": is_void_cancelled,
                "hit_single": int(hit_single) if hit_single is not None else None,
                "hit": (
                    int(hit_ticket)
                    if hit_ticket is not None
                    else (int(hit_single) if hit_single is not None else None)
                ),
                "reason": str(r.get("ai_note") or tlk.get("reason_ko") or "").strip(),
            })
        else:
            plk = (
                proto_locks.get(mid)
                if isinstance(proto_locks.get(mid), dict)
                else (proto_lock_by_pair.get(psig) or {})
            )
            t3_info = top3_snaps.get(f"LKEY:{mid}") or (top3_snaps.get(f"PAIR:{psig}") if psig else None)
            pk = str(r.get("prob_pick") or plk.get("raw_pick") or "").strip()
            if not pk:
                continue
            odd_v = float(
                plk.get("decimal_odds")
                or plk.get("odd")
                or ((t3_info or {}).get("decimal_odds") if t3_info else 0.0)
                or 0.0
            )
            if odd_v <= 1.0:
                if pk in ("일반 승", "단통 승", "승") and r.get("odd_h"):
                    odd_v = float(r.get("odd_h") or 0.0)
                elif pk in ("일반 무", "단통 무", "무", "일반 무승부", "무승부") and r.get("odd_d"):
                    odd_v = float(r.get("odd_d") or 0.0)
                elif pk in ("일반 패", "단통 패", "패") and r.get("odd_a"):
                    odd_v = float(r.get("odd_a") or 0.0)

            if is_void_cancelled:
                hit_p = None
                f_score_str = "취소·연기"
            else:
                hit_p = r.get("is_correct_prob")
                if hit_p is None:
                    hit_p = _grade_pick_any_sport(pk, hg, ag, sport_mode=sport_mode)
                f_score_str = f"{hg}:{ag}"

            exp_sc = str(
                plk.get("expected_score")
                or ((t3_info or {}).get("expected_score") if t3_info else "")
                or ""
            ).strip()
            top3_rk = int((t3_info or {}).get("top3_rank") or 0) if t3_info is not None else 0
            entry = {
                "id": int(r.get("id") or 0),
                "match_id": _display_game_no(plk.get("match_id") or mid, mid),
                "ledger_id": mid,
                "league": str(r.get("league") or sp["label_ko"]),
                "home": hm_nm,
                "away": aw_nm,
                "match_time": mtime,
                "kickoff_ts": float(kts or 0.0),
                "raw_pick": pk,
                "decimal_odds": odd_v,
                "expected_score": exp_sc,
                "final_score": f_score_str,
                "void_cancelled": is_void_cancelled,
                "hit": int(hit_p) if hit_p is not None else None,
                "top3_rank": top3_rk,
                "reason": str(r.get("ai_note") or plk.get("reason_ko") or plk.get("reason") or "").strip(),
            }
            proto_settled.append(entry)
            if t3_info is not None:
                top3_settled.append(entry)

    sort_fn = lambda x: (float(x.get("kickoff_ts") or 0.0), int(x.get("id") or 0))
    proto_settled.sort(key=sort_fn, reverse=True)
    top3_settled.sort(key=sort_fn, reverse=True)
    toto_settled.sort(
        key=lambda x: (
            -int(x.get("_toto_round") or 0),
            int(x.get("_toto_game_no") or 99) if int(x.get("_toto_game_no") or 0) > 0 else 99,
            -float(x.get("kickoff_ts") or 0.0),
        )
    )
    result = {
        "top3": top3_settled,
        "proto": proto_settled,
        "toto14": toto_settled,
    }
    _SQLITE_LEDGER_CACHE[cache_key] = (sig, result)
    return result


def _load_manager_scorecard_entries(
    manager_data: Dict[str, Any],
    live_scores: Dict[str, Any],
    *,
    sport_mode: str = "soccer",
) -> List[Dict[str, Any]]:
    sp = _sport_paths(sport_mode)
    db_path: Path = sp["db_path"]
    wal_path = Path(f"{db_path}-wal")
    locks_path: Path = sp["locks_path"]
    mgr_path: Path = sp["manager_path"]
    live_path: Path = sp["live_path"]
    expected_ver: str = sp["engine_version"]

    cache_key = f"mgr_ledger_{sport_mode}"
    sig = (
        _file_mtime_sig(db_path)[0],
        _file_mtime_sig(wal_path)[0],
        _file_mtime_sig(locks_path)[0],
        _file_mtime_sig(mgr_path)[0],
        _file_mtime_sig(live_path)[0],
    )
    cached = _SQLITE_LEDGER_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    entries_by_key: Dict[str, Dict[str, Any]] = {}
    key_by_pair: Dict[str, str] = {}
    key_by_fid: Dict[int, str] = {}
    proto_settled_scores: Dict[str, str] = {}
    proto_void_keys: set[str] = set()

    if db_path.is_file():
        try:
            with connect_sqlite(db_path, readonly=True) as conn:
                tables = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "predictions" in tables:
                    for rp in conn.execute(
                        "SELECT * FROM predictions WHERE COALESCE(is_toto14, 0) = 0 ORDER BY id DESC LIMIT 400"
                    ).fetchall():
                        rp_d = dict(rp)
                        if not _is_valid_sport_engine_row(rp_d, expected_ver):
                            continue
                        mid_p = str(rp_d.get("match_id") or "").strip()
                        res_p = str(rp_d.get("actual_result") or "").strip().upper()
                        sc_p = str(rp_d.get("actual_score") or "").replace(" ", "").strip()
                        ps_p = _pair_day_sig_for_app(rp_d.get("home_team"), rp_d.get("away_team"), rp_d.get("match_time"))
                        if res_p in ("CANCELLED", "VOID") or sc_p.upper() in _VOID_LIVE_STATUSES:
                            if mid_p:
                                proto_void_keys.add(mid_p)
                            if ps_p:
                                proto_void_keys.add(f"PAIR:{ps_p}")
                        elif res_p == "FINISHED" and sc_p and sc_p != "-:-":
                            if mid_p:
                                proto_settled_scores[mid_p] = sc_p
                            if ps_p:
                                proto_settled_scores[f"PAIR:{ps_p}"] = sc_p

                if "manager_predictions" in tables:
                    for rm in conn.execute(
                        "SELECT * FROM manager_predictions ORDER BY id DESC LIMIT 300"
                    ).fetchall():
                        rm_d = dict(rm)
                        if not _is_valid_sport_engine_row(rm_d, expected_ver):
                            continue
                        lkey_m = str(rm_d.get("match_id") or "").strip()
                        if not lkey_m:
                            continue
                        act_sc_m = str(rm_d.get("actual_score") or "").replace(" ", "").strip()
                        if act_sc_m == "-:-":
                            act_sc_m = ""
                        fid_m = _positive_int_or_zero(rm_d.get("api_fixture_id"))
                        kts_m = rm_d.get("kickoff_ts") or parse_kst_timestamp(rm_d.get("match_time"))
                        ps_m = _pair_day_sig_for_app(
                            rm_d.get("home_team"), rm_d.get("away_team"), rm_d.get("match_time"), kts_m
                        )
                        entries_by_key[lkey_m] = {
                            "match_id": _display_game_no(lkey_m, lkey_m),
                            "ledger_id": lkey_m,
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
                            "fixture_id": fid_m,
                            "match_time": str(rm_d.get("match_time") or ""),
                            "kickoff_ts": kts_m,
                            "actual_score": act_sc_m,
                            "actual_result": str(rm_d.get("actual_result") or "PENDING").strip().upper(),
                            "is_correct": rm_d.get("is_correct"),
                        }
                        if ps_m:
                            key_by_pair[ps_m] = lkey_m
                        if fid_m > 0:
                            key_by_fid[fid_m] = lkey_m
        except Exception:
            pass

    now_ts = time.time()
    active_list = [
        x for x in _extract_manager_list(manager_data if isinstance(manager_data, dict) else {})
        if isinstance(x, dict) and _is_valid_sport_engine_row(x, expected_ver)
    ]
    active_pair_tokens: set[str] = set()
    active_lkeys: set[str] = set()
    for ax in active_list:
        alk = str(ax.get("ledger_id") or "").strip()
        if alk:
            active_lkeys.add(alk)
        aps = _pair_day_sig_for_app(
            ax.get("home"),
            ax.get("away"),
            ax.get("match_time") or ax.get("kickoff_at"),
            ax.get("kickoff_timestamp") or ax.get("kickoff_ts"),
        )
        if aps:
            active_pair_tokens.add(aps)

    locks_doc = load_cached_json(locks_path, {}) or {}
    mgr_locks = locks_doc.get("manager_locks") if isinstance(locks_doc.get("manager_locks"), dict) else {}
    combined_sources: List[Tuple[bool, str, Dict[str, Any]]] = [
        (True, str(x.get("ledger_id") or ""), x) for x in active_list
    ] + [
        (False, str(k_lk or ""), v_lk)
        for k_lk, v_lk in mgr_locks.items()
        if isinstance(v_lk, dict) and _is_valid_sport_engine_row(v_lk, expected_ver)
    ]

    for from_active, k_hint, mp in combined_sources:
        raw_pk = str(mp.get("raw_pick") or mp.get("pick") or mp.get("label") or "").strip()
        hm_s = str(mp.get("home") or "").strip()
        aw_s = str(mp.get("away") or "").strip()
        if not raw_pk or not hm_s or not aw_s:
            continue

        lkey_cand = str(mp.get("ledger_id") or (k_hint if _is_prefixed_ledger_id(k_hint) else "") or "").strip()
        raw_mid = str(mp.get("match_id") or mp.get("id") or k_hint or "").strip()
        fid_c = _positive_int_or_zero(mp.get("fixture_id") or mp.get("api_fixture_id"))
        kts_val = mp.get("kickoff_timestamp") or mp.get("kickoff_ts") or parse_kst_timestamp(
            mp.get("match_time") or mp.get("kickoff_at")
        )
        ps_c = _pair_day_sig_for_app(hm_s, aw_s, mp.get("match_time") or mp.get("kickoff_at"), kts_val)

        canon_key = ""
        if lkey_cand and lkey_cand in entries_by_key:
            canon_key = lkey_cand
        elif fid_c > 0 and fid_c in key_by_fid:
            canon_key = key_by_fid[fid_c]
        elif ps_c and ps_c in key_by_pair:
            canon_key = key_by_pair[ps_c]
        else:
            canon_key = lkey_cand or (f"PAIR:{ps_c}" if ps_c else raw_mid)
        if not canon_key:
            continue

        cur = entries_by_key.get(canon_key)
        if cur is None:
            is_settled_already = bool(
                canon_key in proto_settled_scores
                or (ps_c and f"PAIR:{ps_c}" in proto_settled_scores)
                or canon_key in proto_void_keys
                or (ps_c and f"PAIR:{ps_c}" in proto_void_keys)
            )
            has_started_c = bool(kts_val is not None and float(kts_val) <= now_ts)
            if (
                not from_active
                and canon_key not in active_lkeys
                and (not ps_c or ps_c not in active_pair_tokens)
                and not has_started_c
                and not is_settled_already
            ):
                continue

            entries_by_key[canon_key] = {
                "match_id": _display_game_no(raw_mid, canon_key),
                "ledger_id": lkey_cand or canon_key,
                "owner_rank": int(mp.get("owner_rank") or mp.get("rank") or 0),
                "league": str(mp.get("league") or mp.get("competition") or sp["label_ko"]),
                "home": hm_s,
                "away": aw_s,
                "home_logo": mp.get("home_logo"),
                "away_logo": mp.get("away_logo"),
                "raw_pick": raw_pk,
                "decimal_odds": float(mp.get("decimal_odds") or mp.get("odd") or 0.0),
                "score_grain": str(mp.get("score_grain") or ""),
                "expected_score": str(mp.get("expected_score") or ""),
                "role_ko": str(mp.get("role_ko") or ""),
                "stat_badge": str(mp.get("stat_badge") or ""),
                "reason": str(mp.get("reason") or mp.get("precision_reason_ko") or mp.get("ai_note") or ""),
                "fixture_id": fid_c,
                "match_time": str(mp.get("match_time") or mp.get("kickoff_at") or ""),
                "kickoff_ts": kts_val,
                "actual_score": "",
                "actual_result": "PENDING",
                "is_correct": None,
            }
            if ps_c:
                key_by_pair.setdefault(ps_c, canon_key)
            if fid_c > 0:
                key_by_fid.setdefault(fid_c, canon_key)
        else:
            disp_no = _display_game_no(raw_mid, canon_key)
            if disp_no and _is_prefixed_ledger_id(cur.get("match_id")):
                cur["match_id"] = disp_no
            if lkey_cand and not _is_prefixed_ledger_id(cur.get("ledger_id")):
                cur["ledger_id"] = lkey_cand
            if not cur.get("home_logo") and mp.get("home_logo"):
                cur["home_logo"] = mp.get("home_logo")
            if not cur.get("away_logo") and mp.get("away_logo"):
                cur["away_logo"] = mp.get("away_logo")
            if not cur.get("kickoff_ts") and kts_val is not None:
                cur["kickoff_ts"] = kts_val
            if not cur.get("fixture_id") and fid_c > 0:
                cur["fixture_id"] = fid_c
            if from_active and cur.get("actual_result") == "PENDING" and (kts_val is None or float(kts_val) > now_ts):
                cur["owner_rank"] = int(mp.get("owner_rank") or mp.get("rank") or cur.get("owner_rank") or 0)
                cur["raw_pick"] = raw_pk
                cur["decimal_odds"] = float(mp.get("decimal_odds") or mp.get("odd") or cur.get("decimal_odds") or 0.0)

    win_hrs = sp["active_window_hours"]
    resolved_list: List[Dict[str, Any]] = []
    for ckey, item in entries_by_key.items():
        kts = item.get("kickoff_ts") or parse_kst_timestamp(item.get("match_time"))
        item["kickoff_ts"] = kts
        ps_i = _pair_day_sig_for_app(item.get("home"), item.get("away"), item.get("match_time"), kts)
        lv = _resolve_live_info(item, live_scores, now_ts=now_ts)
        item["live"] = lv

        act_res_u = str(item.get("actual_result") or "").strip().upper()
        act_sc_raw = str(item.get("actual_score") or "").replace(" ", "").strip()
        lkey_i = str(item.get("ledger_id") or ckey).strip()

        is_void_c = bool(
            act_res_u in ("CANCELLED", "VOID")
            or act_sc_raw.upper() in _VOID_LIVE_STATUSES
            or lkey_i in proto_void_keys
            or (ps_i and f"PAIR:{ps_i}" in proto_void_keys)
            or (
                isinstance(lv, dict)
                and (lv.get("cancelled") or str(lv.get("status") or "").strip().upper() in _VOID_LIVE_STATUSES)
            )
        )

        if is_void_c:
            item["state"] = "FINISHED"
            item["void_cancelled"] = True
            item["final_score"] = "취소·연기"
            item["hit"] = None
            resolved_list.append(item)
            continue

        sc_final = (
            act_sc_raw
            or proto_settled_scores.get(lkey_i)
            or (proto_settled_scores.get(f"PAIR:{ps_i}") if ps_i else "")
            or ""
        )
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
            if hit_val is None or act_res_u != "FINISHED":
                hit_val = _grade_pick_any_sport(item.get("raw_pick"), hg, ag, sport_mode=sport_mode)
            item["state"] = "FINISHED"
            item["void_cancelled"] = False
            item["final_score"] = f"{hg}:{ag}"
            item["hit"] = int(hit_val) if hit_val is not None else None
        else:
            is_live_now = bool(
                (isinstance(lv, dict) and lv.get("is_live") and not lv.get("final"))
                or (kts is not None and 0 <= (now_ts - float(kts)) <= win_hrs * 3600.0)
            )
            is_past_awaiting = bool(kts is not None and (now_ts - float(kts)) > win_hrs * 3600.0)
            item["state"] = "LIVE" if is_live_now else ("AWAITING_SETTLE" if is_past_awaiting else "UPCOMING")
            item["void_cancelled"] = False
            item["final_score"] = ""
            item["hit"] = None
        resolved_list.append(item)

    def _sort_key(x: Dict[str, Any]) -> Tuple[int, float]:
        st_order = {"FINISHED": 0, "AWAITING_SETTLE": 1, "LIVE": 2, "UPCOMING": 3}.get(
            x.get("state") or "UPCOMING", 3
        )
        kts_v = float(x.get("kickoff_ts") or 0.0)
        return (st_order, -kts_v if st_order <= 2 else kts_v)

    resolved_list.sort(key=_sort_key)
    _SQLITE_LEDGER_CACHE[cache_key] = (sig, resolved_list)
    return resolved_list


def render_unified_public_scorecard(
    sport_mode: str,
    real_role: str,
    active_role: str,
    live_scores: Dict[str, Any],
    manager_data: Optional[Dict[str, Any]] = None,
) -> None:
    """Render `채점 노트`: 3 public settled categories for members, PLUS `관리자픽` directly visible for Admin."""
    sp = _sport_paths(sport_mode)
    show_admin_mgr = bool(real_role == ROLE_ADMIN and active_role == ROLE_ADMIN)

    ledgers = _load_settled_public_ledger(sport_mode, live_scores)
    top3_list = ledgers["top3"]
    proto_list = ledgers["proto"]
    toto_list = ledgers["toto14"]

    mgr_all: List[Dict[str, Any]] = []
    mgr_settled: List[Dict[str, Any]] = []
    mgr_active: List[Dict[str, Any]] = []
    if show_admin_mgr:
        mgr_doc = manager_data if isinstance(manager_data, dict) else (load_cached_json(sp["manager_path"], {}) or {})
        mgr_all = _load_manager_scorecard_entries(mgr_doc, live_scores, sport_mode=sport_mode)
        mgr_settled = [e for e in mgr_all if e.get("state") == "FINISHED"]
        mgr_active = [e for e in mgr_all if e.get("state") != "FINISHED"]

    if real_role == ROLE_ADMIN:
        c_cap, c_sync = st.columns([3.4, 1])
        if show_admin_mgr:
            c_cap.caption(
                f"{sp['label_ko']} 공식 채점 노트 (관리자 전용: 관리자픽 포함 4개 부문 전체 표시 · 일반 회원 화면에서는 관리자픽 자동 비공개)"
            )
        else:
            c_cap.caption(
                f"{sp['label_ko']} 공식 채점 노트 (회원 미리보기 모드: 관리자픽 비공개 차단 적용 중)"
            )
        if c_sync.button("종료 경기 즉시 정산", key=f"pub_sc_sync_{sport_mode}", use_container_width=True):
            with st.spinner(f"{sp['label_ko']} 종료 경기 정산 중..."):
                cyc = _run_sport_cycles(sport_mode, run_master=False)
                sc_res = cyc.get("score") or {}
            st.success(
                f"{sp['label_ko']} 정산 완료 (프로토 {sc_res.get('settled', 0)}건 · 관리자픽 {sc_res.get('manager_settled', 0)}건)"
            )
            st.rerun()

    def _calc_stats(rows: List[Dict[str, Any]]) -> Tuple[int, int, int, int, str]:
        graded = [x for x in rows if x.get("hit") in (0, 1)]
        hits = [x for x in graded if x.get("hit") == 1]
        misses = [x for x in graded if x.get("hit") == 0]
        pushes = sum(1 for x in rows if x.get("hit") is None)
        hit_odds = [float(x["decimal_odds"]) for x in hits if float(x.get("decimal_odds") or 0.0) > 1.0]
        avg_str = f"{(sum(hit_odds) / len(hit_odds)):.2f}배" if hit_odds else "-"
        return len(hits), len(graded), len(misses), pushes, avg_str

    t3_hit, t3_tot, t3_miss, t3_push, t3_avg = _calc_stats(top3_list)
    pr_hit, pr_tot, pr_miss, pr_push, pr_avg = _calc_stats(proto_list)
    to_graded = [x for x in toto_list if x.get("hit") in (0, 1)]
    to_hit = sum(1 for x in to_graded if x.get("hit") == 1)
    to_single_hit = sum(1 for x in to_graded if x.get("hit_single") == 1)
    to_miss = sum(1 for x in to_graded if x.get("hit") == 0)
    to_push = sum(1 for x in toto_list if x.get("hit") is None)

    mg_hit, mg_tot, mg_miss, mg_push, mg_avg = _calc_stats(mgr_settled) if show_admin_mgr else (0, 0, 0, 0, "-")

    def _push_span(cnt: int) -> str:
        return f"<span>·</span><span>적특 {cnt}건</span>" if cnt > 0 else ""

    mgr_summary_html = ""
    grid_cls = "ledger-summary-grid"
    if show_admin_mgr:
        grid_cls = "ledger-summary-grid cols-4"
        mgr_summary_html = (
            f"<div class='ledger-summary-box admin-mgr'>"
            f"<div class='ls-kicker'>관리자픽 (관리자 전용)</div>"
            f"<div class='ls-main'>적중 {mg_hit} / {mg_tot}경기</div>"
            f"<div class='ls-meta'><span>미적중 {mg_miss}건</span>{_push_span(mg_push)}<span>·</span><span>적중평균 {mg_avg}</span></div>"
            f"</div>"
        )

    st.markdown(
        f"<div class='{grid_cls}'>"
        f"{mgr_summary_html}"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>오늘의 TOP3</div>"
        f"<div class='ls-main'>적중 {t3_hit} / {t3_tot}경기</div>"
        f"<div class='ls-meta'><span>미적중 {t3_miss}건</span>{_push_span(t3_push)}<span>·</span><span>적중평균 {t3_avg}</span></div>"
        f"</div>"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>프로토 LIVE</div>"
        f"<div class='ls-main'>적중 {pr_hit} / {pr_tot}경기</div>"
        f"<div class='ls-meta'><span>미적중 {pr_miss}건</span>{_push_span(pr_push)}<span>·</span><span>적중평균 {pr_avg}</span></div>"
        f"</div>"
        f"<div class='ledger-summary-box'>"
        f"<div class='ls-kicker'>{html.escape(sp['toto_tab_label'])}</div>"
        f"<div class='ls-main'>적중 {to_hit} / {len(to_graded)}경기</div>"
        f"<div class='ls-meta'><span>단통 적중 {to_single_hit}건</span><span>·</span><span>미적중 {to_miss}건</span>{_push_span(to_push)}</div>"
        f"</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    cat_options = ["manager", "proto", "top3", "toto14"] if show_admin_mgr else ["proto", "top3", "toto14"]
    cat_key = f"pub_sc_cat_{sport_mode}"
    if st.session_state.get(cat_key) not in cat_options:
        st.session_state[cat_key] = cat_options[0]

    cat_labels = {
        "manager": f"관리자픽 ({len(mgr_settled)})",
        "proto": f"프로토 LIVE ({len(proto_list)})",
        "top3": f"오늘의 TOP3 ({len(top3_list)})",
        "toto14": f"{sp['toto_tab_label']} ({len(toto_list)})",
    }

    fc1, fc2 = st.columns([2.25, 1.35])
    cat_choice = fc1.radio(
        "채점 부문",
        cat_options,
        horizontal=True,
        label_visibility="collapsed",
        format_func=lambda v: cat_labels[v],
        key=cat_key,
    )

    res_opts = ["all", "hit", "miss", "active"] if (show_admin_mgr and cat_choice == "manager" and mgr_active) else ["all", "hit", "miss"]
    res_key = f"pub_sc_res_{sport_mode}"
    if st.session_state.get(res_key) not in res_opts:
        st.session_state[res_key] = "all"

    res_filter = fc2.radio(
        "정산 필터",
        res_opts,
        horizontal=True,
        label_visibility="collapsed",
        format_func=lambda v: {
            "all": "전체 완료",
            "hit": "적중",
            "miss": "미적중",
            "active": f"LIVE·예정 ({len(mgr_active)})",
        }[v],
        key=res_key,
    )

    if show_admin_mgr and cat_choice == "manager":
        if res_filter == "active":
            filtered_rows = mgr_active
        else:
            filtered_rows = [
                r for r in mgr_settled
                if res_filter == "all"
                or (res_filter == "hit" and r.get("hit") == 1)
                or (res_filter == "miss" and r.get("hit") == 0)
            ]
    else:
        target_rows = ledgers.get(cat_choice, [])
        filtered_rows = [
            r for r in target_rows
            if res_filter == "all"
            or (res_filter == "hit" and r.get("hit") == 1)
            or (res_filter == "miss" and r.get("hit") == 0)
        ]

    if not filtered_rows:
        st.info(f"현재 해당 조건의 {sp['label_ko']} 채점 내역이 없습니다. (진행 중인 경기는 종료 즉시 자동 반영됩니다)")
        return

    card_blocks: List[str] = []
    for e in filtered_rows:
        hm = html.escape(str(e.get("home") or ""))
        aw = html.escape(str(e.get("away") or ""))
        lg = html.escape(str(e.get("league") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(e))
        exp_sc = str(e.get("expected_score") or "").strip()
        exp_tag = f"<span class='vip-gold-tag'>유력결 {html.escape(exp_sc)}</span>" if (exp_sc and ":" in exp_sc) else ""

        if cat_choice == "manager":
            rk_num = int(e.get("owner_rank") or 0)
            rank_tag = f"<span class='vip-gold-tag'>PICK #{rk_num:02d}</span>" if rk_num > 0 else "<span class='vip-gold-tag'>관리자픽</span>"
        else:
            t3_rk = int(e.get("top3_rank") or 0)
            rank_tag = f"<span class='vip-gold-tag'>TOP #{t3_rk}</span>" if t3_rk > 0 else ""

        st_mode = e.get("state") or "FINISHED"
        if st_mode != "FINISHED":
            lv = e.get("live") if isinstance(e.get("live"), dict) else {}
            if st_mode == "LIVE":
                if lv and (lv.get("score") or lv.get("regulation_score") or lv.get("final_score")):
                    sc_l, lbl_l, _ = _format_live_state_label(lv, sport_mode=sport_mode)
                    sc_badge = f"<span class='vip-gold-tag'>{html.escape(lbl_l)} · {html.escape(sc_l)}</span>"
                else:
                    sc_badge = "<span class='vip-gold-tag'>LIVE 진행중</span>"
                res_badge = "<span class='vip-ice-tag'>자동채점 대기</span>"
                border_col = "rgba(212, 175, 55, 0.42)"
            elif st_mode == "AWAITING_SETTLE":
                sc_badge = "<span class='vip-subtle-tag'>종료 스코어 확인중</span>"
                res_badge = "<span class='vip-ice-tag'>정산 대기</span>"
                border_col = "rgba(56, 189, 248, 0.28)"
            else:
                sc_badge = f"<span class='vip-subtle-tag'>{tm} 예정</span>"
                res_badge = "<span class='vip-subtle-tag'>경기 대기</span>"
                border_col = "rgba(148, 163, 184, 0.16)"
        elif e.get("void_cancelled"):
            sc_badge = "<span class='vip-subtle-tag'>일정 취소·연기</span>"
            res_badge = "<span class='vip-subtle-tag'>취소·적특</span>"
            border_col = "rgba(148, 163, 184, 0.22)"
        else:
            f_sc = html.escape(str(e.get("final_score") or "-"))
            sc_badge = (
                f"<span class='vip-subtle-tag' style='color:#F8FAFC;font-weight:800;'>"
                f"{html.escape(sp['final_period_label'])} {f_sc}</span>"
            )
            if e.get("hit") == 1:
                res_badge = "<span class='vip-green-tag'>적중</span>"
                border_col = "rgba(16, 185, 129, 0.42)"
            elif e.get("hit") == 0:
                res_badge = "<span class='vip-red-tag'>미적중</span>"
                border_col = "rgba(239, 68, 68, 0.35)"
            else:
                res_badge = "<span class='vip-ice-tag'>적특·환급</span>"
                border_col = "rgba(56, 189, 248, 0.32)"

        if cat_choice == "toto14":
            s_mk = html.escape(_clean_toto_mark_str(e.get("single_pick")) or "-")
            t_mk = html.escape(_clean_toto_mark_str(e.get("ticket_pick")) or s_mk)
            pk_line = f"공식 마킹: 단통 {s_mk}" + (f" · 복수표 {t_mk}" if t_mk != s_mk else "")
            pk_color = "#EFE2B2"
        elif cat_choice == "manager":
            pk = html.escape(str(e.get("raw_pick") or "-"))
            od = float(e.get("decimal_odds") or 0.0)
            od_txt = f" · {od:.2f}배" if od > 1.0 else ""
            pk_line = f"관리자 공식픽: {pk}{od_txt}"
            pk_color = "#BAE6FD"
        else:
            pk = html.escape(str(e.get("raw_pick") or "-"))
            od = float(e.get("decimal_odds") or 0.0)
            od_txt = f" · {od:.2f}배" if od > 1.0 else ""
            pk_line = f"공식픽: {pk}{od_txt}"
            pk_color = "#EFE2B2"

        rsn = html.escape(str(e.get("reason") or "").strip())
        raw_mid_lbl = str(e.get("match_id") or "").strip()
        if cat_choice == "toto14" or e.get("is_toto_row"):
            head_id_txt = html.escape(raw_mid_lbl)
        else:
            clean_no = _display_game_no(raw_mid_lbl, e.get("ledger_id"))
            head_id_txt = f"#{html.escape(clean_no)}" if clean_no else ""
        id_sep = f"{head_id_txt} · " if head_id_txt else ""

        card_blocks.append(
            f"<div class='match-card' style='border:1px solid {border_col};padding:15px 20px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<span style='color:#64748B;font-size:12px;font-weight:700;'>{id_sep}<span style='color:#94A3B8;'>{lg}</span> · {tm}</span>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{rank_tag}{exp_tag}{sc_badge}{res_badge}</div></div>"
            f"<div style='font-size:17px;font-weight:800;color:#F8FAFC;margin:7px 0 6px 0;'>{hm} vs {aw}</div>"
            f"<div style='color:{pk_color};font-size:14.5px;font-weight:800;margin-bottom:5px;'>{pk_line}</div>"
            f"<div style='color:#94A3B8;font-size:12.3px;line-height:1.55;'>{rsn}</div>"
            f"</div>"
        )

    _render_html_batches(card_blocks)


def render_admin_private_manager_ledger() -> None:
    adm_sp = st.radio(
        "복기 종목",
        ["soccer", "basketball"],
        horizontal=True,
        label_visibility="collapsed",
        format_func=lambda v: "축구 관리자픽 원장" if v == "soccer" else "농구 관리자픽 원장",
        key="adm_priv_mgr_sport_radio",
    )
    sp = _sport_paths(adm_sp)
    mgr_data = load_cached_json(sp["manager_path"], {}) or {}
    ls_data = _load_sport_live_scores(adm_sp)
    all_entries = _load_manager_scorecard_entries(mgr_data, ls_data, sport_mode=adm_sp)

    fin_entries = [e for e in all_entries if e.get("state") == "FINISHED"]
    hit_cnt = sum(1 for e in fin_entries if e.get("hit") == 1)
    miss_cnt = sum(1 for e in fin_entries if e.get("hit") == 0)
    push_cnt = sum(1 for e in fin_entries if e.get("hit") is None)
    live_cnt = sum(1 for e in all_entries if e.get("state") in ("LIVE", "AWAITING_SETTLE"))
    up_cnt = sum(1 for e in all_entries if e.get("state") == "UPCOMING")

    ch1, ch2 = st.columns([3.2, 1])
    ch1.caption(f"대표님 전용 비공개 {sp['label_ko']} 관리자 투자픽 복기 원장 ([채점 노트] 탭에서도 관리자 전용으로 즉시 열람 가능)")
    if ch2.button("즉시 채점 정산", key=f"adm_mgr_sc_sync_{adm_sp}", use_container_width=True):
        with st.spinner(f"{sp['label_ko']} 관리자픽 정산 중..."):
            cyc = _run_sport_cycles(adm_sp, run_master=False)
            res_s = cyc.get("score") or {}
        st.success(
            f"정산 완료: 프로토 {res_s.get('settled', 0)}건 · 관리자픽 {res_s.get('manager_settled', 0)}건"
        )
        st.rerun()

    push_sub = f" · 적특 {push_cnt}" if push_cnt > 0 else ""
    st.markdown(
        f"<div class='admin-stat-grid'>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>종료 채점</div>"
        f"<div style='font-size:19px;font-weight:800;color:#F8FAFC;'>{len(fin_entries)}경기{push_sub}</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>적중</div>"
        f"<div style='font-size:19px;font-weight:800;color:#34D399;'>{hit_cnt}경기</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>미적중</div>"
        f"<div style='font-size:19px;font-weight:800;color:#F87171;'>{miss_cnt}경기</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>LIVE · 예정</div>"
        f"<div style='font-size:19px;font-weight:800;color:#EFE2B2;'>LIVE {live_cnt} · 예정 {up_cnt}</div></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    flt = st.radio(
        "복기 필터",
        ["finished", "active", "all"],
        horizontal=True,
        label_visibility="collapsed",
        format_func=lambda v: {
            "finished": f"종료 완료 ({len(fin_entries)})",
            "active": f"LIVE · 예정 ({live_cnt + up_cnt})",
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

    blocks: List[str] = []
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
            if e.get("void_cancelled"):
                sc_badge = "<span class='vip-subtle-tag'>일정 취소·연기</span>"
                res_badge = "<span class='vip-subtle-tag'>취소·적특</span>"
                border_col = "rgba(148, 163, 184, 0.22)"
            else:
                f_sc = html.escape(str(e.get("final_score") or "-"))
                sc_badge = f"<span class='vip-subtle-tag' style='color:#F8FAFC;font-weight:800;'>{html.escape(sp['final_period_label'])} {f_sc}</span>"
                if e.get("hit") == 1:
                    res_badge = "<span class='vip-green-tag'>적중</span>"
                    border_col = "rgba(16, 185, 129, 0.42)"
                elif e.get("hit") == 0:
                    res_badge = "<span class='vip-red-tag'>미적중</span>"
                    border_col = "rgba(239, 68, 68, 0.35)"
                else:
                    res_badge = "<span class='vip-ice-tag'>적특·환급</span>"
                    border_col = "rgba(56, 189, 248, 0.32)"
        elif st_mode == "LIVE":
            lv = e.get("live") if isinstance(e.get("live"), dict) else {}
            if lv and (lv.get("score") or lv.get("regulation_score") or lv.get("final_score")):
                sc_l, lbl_l, _ = _format_live_state_label(lv, sport_mode=adm_sp)
                sc_badge = f"<span class='vip-gold-tag'>{html.escape(lbl_l)} · {html.escape(sc_l)}</span>"
            else:
                sc_badge = "<span class='vip-gold-tag'>LIVE 진행중</span>"
            res_badge = "<span class='vip-ice-tag'>자동채점 대기</span>"
            border_col = "rgba(212, 175, 55, 0.42)"
        elif st_mode == "AWAITING_SETTLE":
            sc_badge = "<span class='vip-subtle-tag'>종료 스코어 확인중</span>"
            res_badge = "<span class='vip-ice-tag'>정산 대기</span>"
            border_col = "rgba(56, 189, 248, 0.28)"
        else:
            sc_badge = f"<span class='vip-subtle-tag'>{tm} 예정</span>"
            res_badge = "<span class='vip-subtle-tag'>경기 대기</span>"
            border_col = "rgba(148, 163, 184, 0.16)"

        rsn = html.escape(str(e.get("reason") or "").strip())
        clean_no = _display_game_no(e.get("match_id"), e.get("ledger_id"))
        no_pfx = f"#{html.escape(clean_no)} · " if clean_no else ""
        blocks.append(
            f"<div class='match-card' style='border:1px solid {border_col};padding:15px 20px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<span style='color:#94A3B8;font-size:12px;font-weight:700;'>{no_pfx}{lg} · {tm}</span>"
            f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{rk_tag}{exp_tag}{sc_badge}{res_badge}</div></div>"
            f"<div style='font-size:17px;font-weight:800;color:#F8FAFC;margin:7px 0 6px 0;'>{hm} vs {aw}</div>"
            f"<div style='color:#BAE6FD;font-size:14.5px;font-weight:800;margin-bottom:5px;'>관리자 공식픽: {pk}{od_txt}</div>"
            f"<div style='color:#94A3B8;font-size:12.3px;line-height:1.55;'>{rsn}</div>"
            f"</div>"
        )
    _render_html_batches(blocks)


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
    now_ep = time.time()
    rnds = [str(x.get("round_id") or "") for x in toto_rows if isinstance(x, dict) and x.get("round_id")]
    r_txt = f"제 {rnds[0]}회차 · " if rnds else ""
    is_vip = active_role in {ROLE_PREMIUM, ROLE_ADMIN}

    st.markdown(
        f"<div class='section-intro'><div><h2>{html.escape(sp['toto_full_title'])} 정밀 마킹</h2>"
        f"<p>{html.escape(r_txt)}대중 투표율이나 인위적 배분 없이 14경기 모두 실전 데이터와 5단계 {html.escape(sp['logic_ko'])}로 판정한 전용 마킹표입니다.</p></div></div>",
        unsafe_allow_html=True,
    )

    if not toto_rows:
        st.info(
            f"현재 발매 중인 {sp['toto_full_title']} 회차가 없습니다. "
            f"(마감된 지난 회차는 [채점 노트]에서 확인하실 수 있으며, 신규 회차 발매 즉시 자동 분석됩니다)"
        )
        return

    vis_list = toto_rows[: int(toto_limit)] if (not has_full_toto and toto_limit is not None) else toto_rows

    plan_mode = "1k"
    if is_vip:
        plan_mode = st.radio(
            "마킹 플랜 선택",
            ["1k", "4k", "8k"],
            index=1,
            horizontal=True,
            label_visibility="collapsed",
            format_func=lambda v: {
                "1k": "1,000원 단통표 (14단통)",
                "4k": "4,000원 실속표 (초박빙 2복수)",
                "8k": "8,000원 방어표 (초박빙 3복수)",
            }[v],
            key=f"dj_toto14_plan_radio_{sport_mode}",
        )

    def _is_toto_row_pending(row_it: Dict[str, Any]) -> bool:
        raw_m = _clean_toto_mark_str(row_it.get("primary_mark") or row_it.get("prob_pick") or row_it.get("pick"))
        if raw_m not in mark_choices:
            return True
        if row_it.get("locked_initial_pick") is False and str(row_it.get("expected_score") or "").strip() in ("", "-"):
            return True
        return False

    max_swings = 0 if (not is_vip or plan_mode == "1k") else (2 if plan_mode == "4k" else 3)
    swing_games = [
        x for x in vis_list
        if not _is_toto_row_pending(x) and 1 <= int(x.get("swing_rank") or 0) <= max_swings
    ]
    comb_cnt = 2 ** len(swing_games)
    mid_cnt = sum(
        1 for x in vis_list
        if not _is_toto_row_pending(x)
        and _clean_toto_mark_str(x.get("primary_mark") or x.get("prob_pick") or x.get("pick")) == mark_choices[1]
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
        f"<div style='color:#F8FAFC;font-size:17px;font-weight:800;margin-top:6px;'>"
        f"총 {comb_cnt}조합 · 예상 구매금액 {comb_cnt * 1000:,}원</div></div>"
        f"<div style='color:#94A3B8;font-size:12.3px;font-weight:600;'>복수 마킹 {len(swing_games)}경기 · {mid_mark_name} {mid_cnt}경기</div>"
        f"</div></div>",
        unsafe_allow_html=True,
    )

    if active_role == ROLE_ADMIN and swing_games:
        sw_desc = " / ".join(
            f"{x.get('game_no') or x.get('num')}경기 {x.get('home')}vs{x.get('away')}({x.get('candidate_multi_label') or '+'.join(str(m) for m in (x.get('candidate_multi_marks') or []))})"
            for x in swing_games
        )
        st.caption(f"**스윙 복수 배치 경기:** {sw_desc}")

    toto_blocks: List[str] = []
    for idx, it in enumerate(vis_list, start=1):
        gno = int(it.get("game_no") or it.get("num") or idx)
        hm_raw = str(it.get("home") or "")
        aw_raw = str(it.get("away") or "")
        hm = html.escape(hm_raw)
        aw = html.escape(aw_raw)
        lg = html.escape(str(it.get("league") or sp["label_ko"]))
        tm = html.escape(_format_kickoff_short(it))
        row_pending = _is_toto_row_pending(it)

        if row_pending:
            pmk = ""
            marks: List[str] = []
            chip = "<span class='vip-subtle-tag'>실전 스탯 확인 대기</span>"
        else:
            pmk = _clean_toto_mark_str(it.get("primary_mark") or it.get("prob_pick") or it.get("pick"))
            srk = int(it.get("swing_rank") or 0)
            use_multi = is_vip and (1 <= srk <= max_swings)
            raw_multi = it.get("candidate_multi_marks") or it.get("multi_marks")
            if not raw_multi and it.get("ev_pick"):
                raw_multi = [x for x in re.split(r"[+/]", str(it["ev_pick"])) if x.strip()]
            marks = [_clean_toto_mark_str(m) for m in (raw_multi or [pmk]) if _clean_toto_mark_str(m)] if use_multi else [pmk]
            chip = (
                "<span class='vip-subtle-tag'>주력 축 단통</span>"
                if it.get("is_pillar")
                else (
                    f"<span class='vip-gold-tag'>스윙 복수 #{srk} ({'+'.join(marks)})</span>"
                    if use_multi else "<span class='vip-ice-tag'>단통 추천</span>"
                )
            )

        lv_t = _resolve_live_info(it, ls_map, now_ts=now_ep)
        live_tag_html = ""
        if lv_t and (lv_t.get("is_live") or lv_t.get("final")) and (lv_t.get("score") or lv_t.get("regulation_score") or lv_t.get("final_score")):
            sc_t, st_t, col_t = _format_live_state_label(lv_t, sport_mode=sport_mode)
            live_tag_html = f"<span style='color:{col_t};font-size:11.8px;font-weight:800;margin-left:8px;'>[{html.escape(st_t)} {html.escape(sc_t)}]</span>"

        def _box_caption(mk_sym: str) -> str:
            if row_pending:
                return "5점차 · 대기" if (is_bk and mk_sym == "5") else "수집 대기"
            if mk_sym == pmk:
                return "주력 (5점차 이내)" if (is_bk and mk_sym == "5") else "주력 마킹"
            if mk_sym in marks:
                return "복수 (5점차 이내)" if (is_bk and mk_sym == "5") else "복수 방어"
            return "5점차 이내" if (is_bk and mk_sym == "5") else "-"

        boxes_html = "".join(
            f"<div class='vip-wdl-box {'primary' if (pmk and mk == pmk) else ('secondary' if mk in marks else '')}'>"
            f"<div style='font-size:15px;font-weight:800;'>{mk}</div>"
            f"<div style='font-size:11px;margin-top:2px;font-weight:600;'>{_box_caption(mk)}</div></div>"
            for mk in mark_choices
        )
        rsn_raw = str(it.get("reason_ko") or it.get("reason") or it.get("ai_note") or "").strip()
        if row_pending and not rsn_raw:
            rsn_raw = "실전 경기 데이터 수집 완료 후 5단계 논리 마킹이 확정됩니다."
        rsn_t = html.escape(rsn_raw)
        toto_blocks.append(
            f"<div class='vip-toto-card'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<div><span style='color:#EFE2B2;font-weight:800;font-size:12.8px;'>제 {gno:02d}경기</span> "
            f"<span style='color:#64748B;font-size:12px;'>· {lg} · {tm}</span>{live_tag_html}</div>{chip}</div>"
            f"<div style='display:flex;align-items:center;gap:11px;margin:10px 0;'>"
            f"{_logo_img_html(it.get('home_logo'), 34, team_name=hm_raw, sport_mode=sport_mode)}"
            f"<span style='color:#F8FAFC;font-size:16px;font-weight:800;'>{hm} vs {aw}</span>"
            f"{_logo_img_html(it.get('away_logo'), 34, team_name=aw_raw, sport_mode=sport_mode)}</div>"
            f"<div class='vip-wdl-grid'>{boxes_html}</div>"
            f"<div style='color:#94A3B8;font-size:12.2px;margin-top:9px;line-height:1.55;'>{rsn_t}</div>"
            f"</div>"
        )

    _render_html_batches(toto_blocks)

    if not has_full_toto and len(toto_rows) > len(vis_list):
        st.markdown(
            f"<div class='vip-lock-card' style='text-align:center;'>"
            f"<div style='color:#D4AF37;font-size:11px;font-weight:800;'>PRIVATE TOTO 14</div>"
            f"<h4 style='color:#F8FAFC;margin:6px 0;font-size:16px;'>제 {len(vis_list)+1}~14경기 전체 마킹 및 스윙 복수표는 3차·4차 회원 전용입니다</h4>"
            f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>3차 유료회원·4차 VIP회원 전환 시 14경기 전 경기 마킹이 즉시 공개됩니다.</p></div>",
            unsafe_allow_html=True,
        )


def render_proto_live_sport_pane(
    proto_cards: List[Dict[str, Any]],
    live_scores: Dict[str, Any],
    access: Dict[str, Any],
    now_epoch: float,
    *,
    sport_mode: str,
) -> None:
    sp = _sport_paths(sport_mode)
    f_col1, f_col2 = st.columns([2.1, 1.3])
    ph_txt = "팀명 또는 리그 검색 (예: 보스셀틱, 부산KCC, NBA, KBL)" if sport_mode == "basketball" else "팀명 또는 리그 검색 (예: 바르셀로, 나폴리, UCL)"
    kw = f_col1.text_input("검색", key=f"proto_kw_search_{sport_mode}", label_visibility="collapsed", placeholder=ph_txt).strip().lower()
    st_flt = f_col2.radio(
        "경기 상태",
        ["all", "upcoming", "inplay"],
        horizontal=True,
        label_visibility="collapsed",
        format_func=lambda v: {"all": "전체", "upcoming": "예정 경기", "inplay": "LIVE 진행중"}[v],
        key=f"proto_state_flt_{sport_mode}",
    )

    filtered_proto: List[Dict[str, Any]] = []
    for c in proto_cards:
        if kw and kw not in f"{c.get('home','')} {c.get('away','')} {c.get('league','')}".lower():
            continue
        kts = c.get("kickoff_ts") or parse_kst_timestamp(c.get("match_time") or c.get("time"))
        lv_c = _resolve_live_info(c, live_scores, now_ts=now_epoch)
        is_inplay_now = bool((lv_c and lv_c.get("is_live") and not lv_c.get("final")) or (kts is not None and float(kts) <= now_epoch))
        if st_flt == "upcoming" and is_inplay_now:
            continue
        if st_flt == "inplay" and not is_inplay_now:
            continue
        filtered_proto.append(c)

    m_limit = access.get("match_limit")
    shown_proto = filtered_proto[: int(m_limit)] if (not access.get("full_analysis") and m_limit is not None) else filtered_proto

    if not shown_proto:
        st.info(f"현재 조건에 해당하는 예정·진행 {sp['label_ko']} 프로토 경기가 없습니다. (종료된 경기는 [채점 노트] 탭에서 확인 가능합니다)")
        return

    proto_html_blocks = [
        build_proto_match_card_html(c, live_scores, sport_mode=sport_mode, now_ts=now_epoch)
        for c in shown_proto
    ]
    _render_html_batches(proto_html_blocks)

    if not access.get("full_analysis") and len(filtered_proto) > len(shown_proto):
        rem_cnt = len(filtered_proto) - len(shown_proto)
        st.markdown(
            f"<div class='vip-lock-card' style='text-align:center;'>"
            f"<div style='color:#D4AF37;font-size:11px;font-weight:800;'>FULL PROTO ACCESS</div>"
            f"<h4 style='color:#F8FAFC;margin:6px 0;font-size:16px;'>나머지 {rem_cnt}경기 전체 프로토 분석은 2차 유료회원 이상 열람 가능합니다</h4>"
            f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 멤버십 전환을 신청하시면 즉시 전 경기가 공개됩니다.</p></div>",
            unsafe_allow_html=True,
        )

# ---------------------------------------------------------------------------
# 6. Sidebar Lounge (Login / Signup / Membership Upgrade / 1:1 Secret Inquiry)
# ---------------------------------------------------------------------------
def render_sidebar_lounge() -> None:
    st.sidebar.markdown(
        "<div style='padding:12px 14px;background:#0C1322;border:1px solid rgba(212,175,55,0.28);"
        "border-radius:11px;margin-bottom:12px;'>"
        "<div style='color:#D4AF37;font-size:10.5px;font-weight:800;letter-spacing:1.6px;'>PRIVATE VIP LOUNGE</div>"
        "<div style='color:#F8FAFC;font-size:15.5px;font-weight:800;margin-top:2px;'>D.J SPORTS 멤버십</div></div>",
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
        f"<div style='padding:12px 14px;background:#0B111E;border:1px solid rgba(148,163,184,0.16);border-radius:11px;margin-bottom:10px;'>"
        f"<div style='color:#F8FAFC;font-weight:800;font-size:14.5px;'>{html.escape(uname)} 님</div>"
        f"<div style='color:#EFE2B2;font-size:12.2px;font-weight:700;margin-top:3px;'>등급: {html.escape(r_label)}</div>"
        + (f"<div style='color:#94A3B8;font-size:11.3px;margin-top:3px;'>만료일: {html.escape(exp_str)}</div>" if exp_str else "")
        + "</div>",
        unsafe_allow_html=True,
    )

    if cur_role != ROLE_ADMIN:
        with st.sidebar.expander("멤버십 전환 · 연장 신청"):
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

        with st.sidebar.expander("1:1 비밀 문의"):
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

    with st.sidebar.expander("비밀번호 변경"):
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
        with st.sidebar.expander("운영자 권한 인증", expanded=True):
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
        st.sidebar.info(f"승인 대기 {pend_r}건 · 미답변 문의 {pend_i}건\n([회원·운영 관리] 탭에서 처리)")

    if st.sidebar.button("로그아웃", key="sb_logout_btn", use_container_width=True):
        tok = st.session_state.get("auth_token") or read_auth_query_token()
        revoke_login_session(str(tok or ""))
        clear_auth_query_token()
        for k in ("logged_in", "user_id", "username", "display_name", "auth_token", "supporter_expires_at"):
            st.session_state[k] = False if k == "logged_in" else (None if k in ("user_id", "supporter_expires_at") else "")
        st.session_state["role"] = ROLE_GUEST
        st.rerun()


# ---------------------------------------------------------------------------
# 7. Admin Management Center Tab (`회원·운영 관리`)
# ---------------------------------------------------------------------------
def render_admin_management_tab() -> None:
    st.markdown(
        "<div class='section-intro'><div><h2>회원 · 정원 · 공지 · 관리자픽 복기 통합 관리센터</h2>"
        "<p>클럽 정원 잠금, 등급별 화면 미리보기, 입금 승인, 1:1 문의 답변 및 공지를 한곳에서 관리합니다.</p></div></div>",
        unsafe_allow_html=True,
    )

    with st.expander("관리자 투자픽 비공개 복기 원장 (축구 · 농구 실시간/종료 상세 조회)", expanded=False):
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
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>전체 회원 / 정원</div>"
        f"<div style='font-size:19px;font-weight:800;color:#F8FAFC;'>{qi['current']} / {qi['max_members']}명</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>유료·VIP 이용자</div>"
        f"<div style='font-size:19px;font-weight:800;color:#EFE2B2;'>{paid_cnt}명</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>입금 승인 대기</div>"
        f"<div style='font-size:19px;font-weight:800;color:#7DD3FC;'>{len(pend_reqs)}건</div></div>"
        f"<div class='admin-stat-box'><div style='color:#94A3B8;font-size:11.5px;'>1:1 미답변 문의</div>"
        f"<div style='font-size:19px;font-weight:800;color:#F87171;'>{len(pend_inqs)}건</div></div>"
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
            format_func=lambda v: "비공개 잠금" if v else "가입 열림",
            key="adm_lk",
        )
        if k3.button("정원 저장", key="adm_sq", type="primary", use_container_width=True):
            set_club_quota_settings(int(n_mx), bool(lk_m))
            st.rerun()
    with qc2:
        pvo = ["admin", "premium", "tier3", "paid", "free", "guest"]
        cpv = st.session_state.get("admin_preview_tier") if st.session_state.get("admin_preview_tier") in pvo else "admin"
        spv = st.radio(
            "등급별 화면 실시간 미리보기",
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

    st.markdown("<hr style='border-color:rgba(148,163,184,0.12);margin:14px 0;'>", unsafe_allow_html=True)
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown(f"**입금 · 전환 승인 대기 ({len(pend_reqs)}건)**")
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
        st.markdown(f"**회원 1:1 비밀 문의함 (미답변 {len(pend_inqs)}건)**")
        for iq in all_inqs[:8]:
            iid = int(iq["id"])
            isp = iq.get("status") == "pending"
            st.markdown(
                f"<div class='vip-ledger-row' style='padding:10px 14px;'>"
                f"<span style='color:{'#7DD3FC' if isp else '#34D399'};font-weight:800;'>[{'미답변' if isp else '답변완료'}]</span> "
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

    st.markdown("<hr style='border-color:rgba(148,163,184,0.12);margin:14px 0;'>", unsafe_allow_html=True)
    q_kw = st.text_input("회원 아이디 / 닉네임 / 전담메모 검색", key="mgmt_q").strip().lower()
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
                dt_ex = datetime.fromisoformat(ex_r.replace("Z", "+00:00"))
                if dt_ex.tzinfo is None:
                    dt_ex = dt_ex.replace(tzinfo=timezone.utc)
                rem_sec = (dt_ex.astimezone(timezone.utc) - now_u).total_seconds()
                dp = "만료" if rem_sec <= 0 else f"D-{max(1, int((rem_sec + 86399) // 86400))}일"
            except Exception:
                dp = "이용중"
        st_lbl = "정상" if u.get("status") == "active" else "정지"
        trs.append(
            f"<tr><td><b>{html.escape(unm)}</b> <span style='color:#94A3B8;'>({html.escape(dnm)})</span></td>"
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

        mm = a3.text_input("고객 전담 메모", value=unotes.get(su, ""), key=f"m_nt_{su}")
        if a3.button("메모 저장", key="m_nb", use_container_width=True):
            set_admin_user_note(su, mm)
            st.rerun()

        with st.expander("회원 계정 정지/복구 및 임시 비밀번호 초기화"):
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

    with st.expander("상단 공지 배너 · 팝업 등록 및 관리"):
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
# 8. Main App Execution Flow (On-Demand Active Tab Rendering for Instant Load)
# ---------------------------------------------------------------------------
def main() -> None:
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

    access = get_access_profile(active_role)
    now_epoch = time.time()

    sc_dash = load_cached_json(DASHBOARD_JSON_PATH, {}) or {}
    sc_mgr_doc = load_cached_json(MANAGER_JSON_PATH, {}) or {}
    sc_live = _load_sport_live_scores("soccer")

    bk_dash = load_cached_json(BASKETBALL_DASHBOARD_JSON_PATH, {}) or {}
    bk_mgr_doc = load_cached_json(BASKETBALL_MANAGER_JSON_PATH, {}) or {}
    bk_live = _load_sport_live_scores("basketball")

    sc_proto = [c for c in (sc_dash.get("proto") or []) if isinstance(c, dict) and not _is_card_finished(c, sc_live, now_epoch, sport_mode="soccer")]
    bk_proto = [c for c in (bk_dash.get("proto") or []) if isinstance(c, dict) and not _is_card_finished(c, bk_live, now_epoch, sport_mode="basketball")]

    sc_top3 = [c for c in (sc_dash.get("top3") or []) if isinstance(c, dict) and not _is_card_finished(c, sc_live, now_epoch, sport_mode="soccer")]
    bk_top3 = [c for c in (bk_dash.get("top3") or []) if isinstance(c, dict) and not _is_card_finished(c, bk_live, now_epoch, sport_mode="basketball")]

    sc_toto = [c for c in (sc_dash.get("toto14") or []) if isinstance(c, dict)]
    bk_w5l = [c for c in (bk_dash.get("w5l14") or bk_dash.get("toto14") or []) if isinstance(c, dict)]

    sc_mgr = _collect_active_manager_slate(sc_mgr_doc, sc_live, now_epoch, sport_mode="soccer")
    bk_mgr = _collect_active_manager_slate(bk_mgr_doc, bk_live, now_epoch, sport_mode="basketball")

    live_seen_keys: set[str] = set()
    for c_it in sc_proto + sc_toto + sc_mgr:
        lv_it = _resolve_live_info(c_it, sc_live, now_ts=now_epoch)
        if lv_it and lv_it.get("is_live") and not lv_it.get("final"):
            uk = str(
                lv_it.get("fixture_id")
                or c_it.get("api_fixture_id")
                or c_it.get("fixture_id")
                or c_it.get("ledger_id")
                or c_it.get("id")
                or c_it.get("match_id")
                or ""
            )
            if uk:
                live_seen_keys.add(f"sc_{uk}")
    for c_it in bk_proto + bk_w5l + bk_mgr:
        lv_it = _resolve_live_info(c_it, bk_live, now_ts=now_epoch)
        if lv_it and lv_it.get("is_live") and not lv_it.get("final"):
            uk = str(
                lv_it.get("fixture_id")
                or lv_it.get("game_id")
                or c_it.get("api_fixture_id")
                or c_it.get("fixture_id")
                or c_it.get("ledger_id")
                or c_it.get("id")
                or c_it.get("match_id")
                or ""
            )
            if uk:
                live_seen_keys.add(f"bk_{uk}")
    total_live_cnt = len(live_seen_keys)
    total_proto_cnt = len(sc_proto) + len(bk_proto)

    logo_uri = image_data_uri(BRAND_LOGO_PATH)
    mark_html = (
        f"<img class='brand-mark' src='{logo_uri}' alt='DJ'>"
        if logo_uri else "<div class='brand-mark'>DJ</div>"
    )

    st.markdown(
        f"<div id='dj-page-top'></div>"
        f"<div class='back-to-top-wrap'><a class='back-to-top' href='#dj-page-top' target='_self'>↑ TOP</a></div>"
        f"<section class='brand-shell' translate='no'>"
        f"<div class='brand-row'>{mark_html}<div>"
        f"<div class='brand-kicker'>CAUSAL SPORTS INTELLIGENCE</div>"
        f"<div class='brand-title'>D.J SPORTS <span>ANALYTICS</span></div>"
        f"<div class='brand-copy'>베트맨 기준점 설계 해독 · 실전 공수 효율 및 전술 상성 데이터 · 해외 배당 흐름 5단계 인과검증 라운지</div>"
        f"<div class='brand-trust'>"
        f"<span>초기 공식픽 영구고정</span><span>15초 실시간 LIVE 연동</span><span>종료 경기 투명 자동채점</span>"
        f"</div></div></div></section>"
        f"<div class='status-grid'>"
        f"<div class='status-cell'><small>예정 · 진행 프로토 분석</small>"
        f"<strong>{total_proto_cnt}경기 <span class='sub-split'>축구 {len(sc_proto)} · 농구 {len(bk_proto)}</span></strong></div>"
        f"<div class='status-cell'><small>실시간 LIVE</small><strong class='accent'>{total_live_cnt}경기 진행중</strong></div>"
        f"<div class='status-cell'><small>멤버십 상태</small><strong>{html.escape(access['status_label'])}</strong></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    if real_role == ROLE_ADMIN and active_role != ROLE_ADMIN:
        st.info(f"현재 **[{ROLE_LABELS.get(active_role, active_role)}]** 화면 미리보기 모드입니다. ([회원·운영 관리] 탭에서 복귀 가능)")

    if not st.session_state.get("logged_in"):
        st.markdown(
            "<div class='join-strip'>"
            "<strong>오늘의 TOP3 공식픽을 무료로 확인해보세요</strong>"
            "<span>1차 일반회원 무료 가입 후 프로토 LIVE · 승무패/승5패 14 기본 열람 및 VIP 멤버십 전환 신청이 가능합니다.</span>"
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
            f"<div class='notice-strip'><strong>공지 · {html.escape(str(bn.get('title')))}</strong><br>"
            f"{html.escape(str(bn.get('body') or '')[:220])}</div>",
            unsafe_allow_html=True,
        )
        if bn.get("notice_link"):
            st.link_button("공지 자세히 보기", str(bn["notice_link"]))

    if real_role == ROLE_ADMIN:
        sc_meta = sc_dash.get("source_meta") or {}
        bk_meta = bk_dash.get("source_meta") or {}
        api_u = bk_meta.get("api_usage") or sc_meta.get("api_usage") or {}
        api_rem = (
            api_u.get("remaining")
            if api_u.get("remaining") is not None
            else (api_u.get("provider_remaining") if api_u.get("provider_remaining") is not None else "-")
        )
        raw_gen = bk_meta.get("generated_at") or sc_meta.get("generated_at") or api_u.get("updated_at")
        gen_kst = _format_kst_datetime_str(raw_gen, fallback_path=DASHBOARD_JSON_PATH)
        st.caption(
            f"시스템 정상 가동 · 축구 프로토 {len(sc_proto)} / 농구 프로토 {len(bk_proto)} · "
            f"관리자픽(축구 {len(sc_mgr)} · 농구 {len(bk_mgr)}) · "
            f"승무패 {len(sc_toto)} / 승5패 {len(bk_w5l)} · API 잔여 {api_rem}회 · 최근 갱신 {gen_kst}"
        )

    tab_labels: List[str] = []
    if access.get("show_manager"):
        tab_labels.append("관리자픽")
    tab_labels.append("오늘의 TOP3")
    if access.get("show_proto"):
        tab_labels.append("프로토 LIVE")
    if access.get("show_toto14"):
        tab_labels.append("승무패 · 승5패 14")
    tab_labels.extend(["채점 노트", "인증 게시판"])
    if real_role == ROLE_ADMIN:
        tab_labels.append("회원·운영 관리")

    tab_map = dict(zip(tab_labels, st.tabs(tab_labels)))

    # 1) 관리자픽 (Rich Cross-Enriched Cards: Rank, Form, Full Odds Matrix & Tactical Drawer)
    if "관리자픽" in tab_map:
        with tab_map["관리자픽"]:
            st.markdown(
                "<div class='section-intro'><div><h2>관리자픽 · 5단계 인과논리 단독 승부처</h2>"
                "<p>언더/오버 완전 제외 · 최초 확정 타점 영구 고정 · 진행 중(LIVE) 실시간 스코어 추적 및 정예 승부처만 선별합니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            m_sub_sc, m_sub_bk = st.tabs([
                f"축구 승부처 ({len(sc_mgr)})",
                f"농구 승부처 ({len(bk_mgr)})",
            ])
            with m_sub_sc:
                render_manager_section(
                    sc_mgr_doc,
                    active_role,
                    sc_live,
                    proto_cards=sc_dash.get("proto") or [],
                    sport_mode="soccer",
                )
            with m_sub_bk:
                render_manager_section(
                    bk_mgr_doc,
                    active_role,
                    bk_live,
                    proto_cards=bk_dash.get("proto") or [],
                    sport_mode="basketball",
                )

    # 2) 오늘의 TOP3
    if "오늘의 TOP3" in tab_map:
        with tab_map["오늘의 TOP3"]:
            st.markdown(
                "<div class='section-intro'><div><h2>오늘의 TOP3 · DJ 5단계 공식 주력픽</h2>"
                "<p>종목별 전 마켓 예정 경기 중 데이터 완결도와 5단계 전술·기록·시장 근거가 가장 완벽히 일치하는 최상위 3선입니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            t3_sub_sc, t3_sub_bk = st.tabs([
                f"축구 TOP 3 ({len(sc_top3)})",
                f"농구 TOP 3 ({len(bk_top3)})",
            ])
            with t3_sub_sc:
                if not sc_top3:
                    st.info("현재 축구 예정 경기 데이터 수집 또는 마켓 오픈 대기 중입니다.")
                else:
                    blocks = [
                        build_proto_match_card_html(tc, sc_live, highlight_top_rank=rk, sport_mode="soccer", now_ts=now_epoch)
                        for rk, tc in enumerate(sc_top3[:3], start=1)
                    ]
                    _render_html_batches(blocks)
            with t3_sub_bk:
                if not bk_top3:
                    st.info("현재 농구 예정 경기 데이터 수집 또는 마켓 오픈 대기 중입니다.")
                else:
                    blocks = [
                        build_proto_match_card_html(tc, bk_live, highlight_top_rank=rk, sport_mode="basketball", now_ts=now_epoch)
                        for rk, tc in enumerate(bk_top3[:3], start=1)
                    ]
                    _render_html_batches(blocks)

    # 3) 프로토 LIVE
    if "프로토 LIVE" in tab_map:
        with tab_map["프로토 LIVE"]:
            st.markdown(
                "<div class='section-intro'><div><h2>프로토 LIVE · 종목별 전 마켓 정밀 분석</h2>"
                "<p>베트맨에 개설된 축구·농구 전 기준점을 누락 없이 표시하며, 경기 시작 시 확정된 초기 공식픽은 종료 채점까지 영구 고정됩니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            p_sub_sc, p_sub_bk = st.tabs([
                f"축구 프로토 ({len(sc_proto)})",
                f"농구 프로토 ({len(bk_proto)})",
            ])
            with p_sub_sc:
                render_proto_live_sport_pane(sc_proto, sc_live, access, now_epoch, sport_mode="soccer")
            with p_sub_bk:
                render_proto_live_sport_pane(bk_proto, bk_live, access, now_epoch, sport_mode="basketball")

    # 4) 승무패 · 승5패 14
    if "승무패 · 승5패 14" in tab_map:
        with tab_map["승무패 · 승5패 14"]:
            to_sub_sc, to_sub_bk = st.tabs([
                f"축구토토 승무패 14 ({len(sc_toto)})",
                f"농구토토 승5패 14 ({len(bk_w5l)})",
            ])
            with to_sub_sc:
                render_toto14_section(
                    sc_toto,
                    active_role=active_role,
                    has_full_toto=bool(access.get("toto14_full")),
                    toto_limit=access.get("toto14_limit"),
                    live_scores=sc_live,
                    sport_mode="soccer",
                )
            with to_sub_bk:
                render_toto14_section(
                    bk_w5l,
                    active_role=active_role,
                    has_full_toto=bool(access.get("toto14_full")),
                    toto_limit=access.get("toto14_limit"),
                    live_scores=bk_live,
                    sport_mode="basketball",
                )

    # 5) 채점 노트 (Admin sees 4-col with Manager Picks; Regular/VIP members see 3-col public settled only)
    if "채점 노트" in tab_map:
        with tab_map["채점 노트"]:
            st.markdown(
                "<div class='section-intro'><div><h2>공식 채점 노트 · 종료 경기 정산 원장</h2>"
                "<p>경기 시작 시점 확정된 공식픽 기준으로 종료·정산이 완료된 경기만 투명하게 집계합니다. (진행·예정 경기 사전 미노출)</p></div></div>",
                unsafe_allow_html=True,
            )
            sc_sub_soccer, sc_sub_basket = st.tabs([
                "축구 채점 노트",
                "농구 채점 노트",
            ])
            with sc_sub_soccer:
                render_unified_public_scorecard(
                    sport_mode="soccer",
                    real_role=real_role,
                    active_role=active_role,
                    live_scores=sc_live,
                    manager_data=sc_mgr_doc,
                )
            with sc_sub_basket:
                render_unified_public_scorecard(
                    sport_mode="basketball",
                    real_role=real_role,
                    active_role=active_role,
                    live_scores=bk_live,
                    manager_data=bk_mgr_doc,
                )

    # 6) 인증 게시판
    if "인증 게시판" in tab_map:
        with tab_map["인증 게시판"]:
            st.markdown(
                "<div class='section-intro'><div><h2>회원 적중 인증 게시판</h2>"
                "<p>모든 방문자가 열람 가능하며, 2차·3차 유료회원, 4차 VIP회원 및 관리자가 후기와 적중 사진을 남길 수 있습니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            logged_uid = st.session_state.get("user_id") if st.session_state.get("logged_in") else None
            if can_write_board(active_role) and logged_uid:
                with st.expander("새 인증글 / 후기 작성"):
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
                    cat_lbl = "적중 인증" if post.get("category") == "proof" else "자유 후기"
                    hid_lbl = " · 숨김상태" if post.get("status") == "hidden" else ""
                    hc1.markdown(f"**{html.escape(str(post.get('title')))}**")
                    hc2.caption(f"{cat_lbl}{hid_lbl}")
                    st.caption(f"{post.get('display_name')} · {str(post.get('created_at') or '')[:16].replace('T', ' ')}")
                    st.write(str(post.get("body") or ""))
                    if post.get("has_image"):
                        if st.checkbox("첨부 인증사진 보기", key=f"view_img_{pid}"):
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

    # 7) 회원·운영 관리 (Admin Only)
    if "회원·운영 관리" in tab_map and real_role == ROLE_ADMIN:
        with tab_map["회원·운영 관리"]:
            render_admin_management_tab()


if __name__ == "__main__":
    main()

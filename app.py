# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football-Logic & 15s Live Web Application (Streamlit VIP Lounge).

Clean modular replacement (File 8 of 8):
- Zero legacy bridge dependencies and ZERO percentage (`%`) badges, probability bars, 6-ticket mesh, or sub-picks.
- Imports ONLY the clean modular files (`config`, `market_collector`, `collector`, `member_system`, `scorecard`).
- Sub-millisecond `(mtime_ns, size)` in-memory JSON feed cache + built-in 15s silent real-time live watcher.
- Displays ALL Betman markets without omission (`일반`, `±1`, `±2`, 2-way `±3.5`, multi-line `U/O`),
  Betman handicap design-intent notes, real shooting/defensive/tactical match expanders, lineup rotation alerts,
  Standalone Manager Picks (1~10), Toto 14 multi-plan markings, Scorecard, Proof Board, and Admin Center.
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

from collector import (
    COLLECTOR_STATUS_PATH,
    DASHBOARD_JSON_PATH,
    LIVE_SCORES_PATH,
    MANAGER_JSON_PATH,
    run_live_cycle,
    run_master_cycle,
)
from config import DEFAULT_LOGO, KST, WORK_DIR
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
    get_member_storage_status,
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
    revoke_login_session,
    review_support_request,
    set_admin_user_note,
    set_club_quota_settings,
    set_notice_visibility,
    set_post_visibility,
    set_user_role,
    set_user_status,
    sync_member_storage_now,
    update_post,
)
from scorecard import render_scorecard_tab

st.set_page_config(
    page_title="D.J SPORTS ANALYTICS",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="collapsed",
)

AUTH_QUERY_KEY: str = "dj_auth"
BRAND_LOGO_PATH: Path = WORK_DIR / "brand_logo.png"


# ---------------------------------------------------------------------------
# 1. Fast Mtime-Cached Feed Reader & Built-in Silent Live Watcher
# ---------------------------------------------------------------------------
_FEED_MEM_CACHE: Dict[str, Tuple[int, int, Any]] = {}
_WATCHED_FILES: Tuple[str, ...] = (
    "dashboard_data.json",
    "manager_investment_picks.json",
    "live_scores.json",
    "scorecard_epoch.json",
)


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
    for fn in _WATCHED_FILES:
        p = WORK_DIR / fn
        try:
            s = p.stat()
            sig_list.append((fn, s.st_mtime_ns, s.st_size))
        except OSError:
            sig_list.append((fn, 0, 0))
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


# ---------------------------------------------------------------------------
# 2. Environment Secrets, Brand Helpers & CSS Theme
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
            margin-bottom: 14px;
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
        .status-grid {
            display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 16px;
        }
        .status-cell {
            background: #0B101D; border: 1px solid #1C273D; border-radius: 12px;
            padding: 12px 16px; text-align: center;
        }
        .status-cell small { display: block; color: #8B9BB4; font-size: 11.5px; font-weight: 700; }
        .status-cell strong { display: block; color: #F8FAFC; font-size: 16px; font-weight: 900; margin-top: 3px; }
        .status-cell strong.accent { color: #E5C158; }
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
        /* Match & Sniper Cards */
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
        }
        .vip-ice-tag {
            background: rgba(56, 189, 248, 0.13); color: #7DD3FC;
            border: 1px solid rgba(56, 189, 248, 0.36);
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 800;
        }
        .vip-subtle-tag {
            background: #11192B; color: #94A3B8; border: 1px solid #223049;
            padding: 3px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
        }
        .vs-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin: 12px 0 14px 0; }
        .team-box { flex: 1; display: flex; align-items: center; gap: 12px; min-width: 0; }
        .team-box.home { justify-content: flex-end; text-align: right; }
        .team-box.away { justify-content: flex-start; text-align: left; }
        .team-logo { width: 44px; height: 44px; object-fit: contain; flex-shrink: 0; }
        .team-name-text { color: #F8FAFC; font-size: 18px; font-weight: 900; overflow-wrap: anywhere; }
        .team-sub-meta { color: #8B9BB4; font-size: 11.5px; font-weight: 700; margin-top: 2px; }
        .center-time-box { width: 125px; text-align: center; flex-shrink: 0; }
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
        /* Toto14 */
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
            .status-grid { grid-template-columns: 1fr; }
            .admin-stat-grid { grid-template-columns: repeat(2, 1fr); }
            .team-name-text { font-size: 15px; }
            .center-time-box { width: 92px; }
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
# 4. Card Formatting & Multi-Market Rendering Components
# ---------------------------------------------------------------------------
def _logo_img_html(url: Any, size: int = 44) -> str:
    u = str(url or "").strip()
    if not u.startswith("http"):
        u = DEFAULT_LOGO
    return (
        f"<img class='team-logo' src='{html.escape(u)}' alt='' loading='lazy' "
        f"style='width:{size}px;height:{size}px;object-fit:contain;'/>"
    )


def _format_kickoff_short(card: Dict[str, Any]) -> str:
    raw_t = card.get("match_time") or card.get("time") or ""
    dt = parse_kst_kickoff(raw_t)
    if dt is not None:
        wd = ("월", "화", "수", "목", "금", "토", "일")[dt.weekday()]
        return f"{dt.month:02d}.{dt.day:02d}({wd}) {dt.strftime('%H:%M')}"
    return str(raw_t)[:16]


def _resolve_live_info(card: Dict[str, Any], live_scores: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if isinstance(card.get("live"), dict):
        return card["live"]
    mid = str(card.get("id") or card.get("match_id") or "")
    fid = str(card.get("api_fixture_id") or card.get("fixture_id") or "")
    if mid and isinstance(live_scores.get(mid), dict):
        return live_scores[mid]
    if fid and fid != "0" and isinstance(live_scores.get(fid), dict):
        return live_scores[fid]
    return None


def _build_all_markets_table_html(card: Dict[str, Any]) -> str:
    """Render ALL open Betman markets (`일반`, `±1`, `±2`, `±3.5` 2-way, multi-line `U/O`) without hiding anything."""
    um = card.get("ui_display_meta") or {}
    odds = card.get("odds") or {}
    oh = odds.get("h") or um.get("odd_h")
    od = odds.get("d") or um.get("odd_d")
    oa = odds.get("a") or um.get("odd_a")

    h_markets = card.get("handicap_markets") or um.get("handicap_markets") or []
    if not h_markets and um.get("handi_base") not in (None, "", 0):
        h_markets = [{
            "line": um.get("handi_base"),
            "home": um.get("handi_h"),
            "draw": um.get("handi_d"),
            "away": um.get("handi_a"),
        }]

    t_markets = card.get("totals_markets") or um.get("totals_markets") or []
    if not t_markets and um.get("uo_base") not in (None, "", 0):
        t_markets = [{
            "line": um.get("uo_base"),
            "under": um.get("uo_under"),
            "over": um.get("uo_over"),
        }]

    def _fmt_o(v: Any) -> str:
        try:
            fv = float(v)
            return f"{fv:.2f}" if fv > 1.0 else "-"
        except (TypeError, ValueError):
            return "-"

    rows: List[str] = []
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
        is_2w = bool(hm.get("is_two_way") or abs(ln - round(ln)) > 1e-9 or hm.get("draw") is None)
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


def _strip_percent_tokens(text: Any) -> str:
    """Guarantee zero `%` strings leak onto any UI badge, reason, or legacy cached note."""
    s = str(text or "").strip()
    if "%" not in s:
        return s
    s = re.sub(r"\s*·?\s*(?:적중확률|실전확률|순수확률\s*1위|확률)\s*[^\]·)]*?\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\(\s*[+-]?\d+(?:\.\d+)?%[^)]*\)", "", s)
    s = re.sub(r"[+-]?\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s*·\s*·\s*", " · ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" ·-")


def _format_live_state_label(lv: Dict[str, Any]) -> Tuple[str, str, str]:
    """Return `(score_display, status_label, status_color)` for active live or finished matches."""
    raw_sc = str(lv.get("regulation_score") if lv.get("final") and lv.get("regulation_score") else (lv.get("score") or "0 : 0")).strip()
    if ":" in raw_sc and " : " not in raw_sc:
        raw_sc = raw_sc.replace(":", " : ")
    if lv.get("final"):
        return raw_sc, "경기 종료", "#94A3B8"
    st_sh = str(lv.get("status") or "").upper()
    el = lv.get("elapsed")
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
) -> None:
    um = card.get("ui_display_meta") or {}
    hm = str(card.get("home") or "")
    aw = str(card.get("away") or "")
    lg = str(card.get("league") or "축구")
    mid = str(card.get("id") or card.get("match_id") or "")
    ko_txt = _format_kickoff_short(card)
    kts = card.get("kickoff_ts") or parse_kst_timestamp(card.get("match_time") or card.get("time"))
    is_closed = bool(kts is not None and float(kts) <= time.time())

    lv = _resolve_live_info(card, live_scores)
    if lv and (lv.get("is_live") or lv.get("final")) and (lv.get("score") or lv.get("regulation_score")):
        sc_disp, st_lbl, st_color = _format_live_state_label(lv)
        center_html = (
            f"<div class='live-score-txt'>{html.escape(sc_disp)}</div>"
            f"<span style='color:{st_color};font-size:11px;font-weight:900;'>{html.escape(st_lbl)}</span>"
        )
    else:
        dl_badge = (
            "<span style='color:#EF4444;font-size:11px;font-weight:800;'>마감/진행</span>"
            if is_closed
            else "<span style='color:#10B981;font-size:11px;font-weight:800;'>발매중</span>"
        )
        center_html = f"<div style='color:#CBD5E1;font-size:13px;font-weight:800;margin-bottom:4px;'>{html.escape(ko_txt)}</div>{dl_badge}"

    h_meta_parts = [x for x in (um.get("h_rank_html"), card.get("home_form") or um.get("home_form")) if x]
    a_meta_parts = [x for x in (um.get("a_rank_html"), card.get("away_form") or um.get("away_form")) if x]

    top_cls = "match-card top3-glow" if highlight_top_rank else "match-card"
    top_chip = f"<span class='vip-gold-tag'>🏆 오늘의 TOP #{highlight_top_rank}</span>" if highlight_top_rank else ""
    lu_txt = _strip_percent_tokens(card.get("lineup_verification_badge") or "🔮 예상 선발·전술 분석")
    lu_chip = f"<span class='vip-subtle-tag'>{html.escape(lu_txt)}</span>"
    st_b_clean = _strip_percent_tokens(card.get("stat_badge") or "")
    stat_chip = f"<span class='vip-ice-tag'>{html.escape(st_b_clean)}</span>" if st_b_clean else ""

    alert_html = ""
    if card.get("sudden_lineup_alert"):
        al_clean = _strip_percent_tokens(card["sudden_lineup_alert"])
        alert_html = (
            f"<div style='background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);"
            f"color:#FCA5A5;border-radius:9px;padding:8px 12px;font-size:12.5px;font-weight:800;margin-bottom:10px;'>"
            f"{html.escape(al_clean)}</div>"
        )

    mkt_tbl = _build_all_markets_table_html(card)

    # Render verified domain evidence chips (zero `%`!) instead of legacy probability bars
    dom_chips: List[str] = []
    for db_it in (card.get("domain_badges") or [])[:5]:
        if not isinstance(db_it, dict):
            continue
        d_lbl = _strip_percent_tokens(db_it.get("label") or "")
        d_det = _strip_percent_tokens(db_it.get("detail") or "")
        if d_lbl and d_det:
            dom_chips.append(
                f"<span class='domain-chip'><span style='color:#E5C158;'>{html.escape(d_lbl)}</span> {html.escape(d_det)}</span>"
            )
    dom_row_html = f"<div class='domain-chip-row'>{''.join(dom_chips)}</div>" if dom_chips else ""

    pick_txt = card.get("prob_pick") or card.get("pick")
    odd_v = float(card.get("prob_odd") or card.get("odd") or 0.0)
    rsn_txt = _strip_percent_tokens(card.get("reason") or card.get("pick_gate_reason") or "")
    exp_sc = str(card.get("expected_score") or "").strip()

    if pick_txt:
        odd_tag = f" · {odd_v:.2f}배" if odd_v > 1.0 else ""
        right_tag = f"예상결 {html.escape(exp_sc)}" if exp_sc and exp_sc != "-" else "정석 타점 확정"
        pick_box_html = (
            f"<div style='background:linear-gradient(135deg,rgba(212,175,55,0.18),rgba(15,23,42,0.92));"
            f"border:1px solid rgba(212,175,55,0.48);border-radius:11px;padding:13px 16px;margin-top:8px;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
            f"<div><span style='color:#E5C158;font-size:12px;font-weight:900;'>📌 DJ 순수 축구논리 공식픽</span>"
            f"<div style='color:#FFF3C4;font-size:18px;font-weight:900;margin-top:2px;'>{html.escape(str(pick_txt))}{odd_tag}</div></div>"
            f"<span class='vip-gold-tag'>{right_tag}</span></div>"
            f"<div style='color:#CBD5E1;font-size:12.6px;margin-top:8px;line-height:1.5;'>{html.escape(rsn_txt)}</div>"
            f"</div>"
        )
    else:
        pick_box_html = (
            f"<div style='background:#0B101D;border:1px dashed #334155;border-radius:11px;padding:13px 16px;margin-top:8px;'>"
            f"<b style='color:#94A3B8;'>⏳ 공식픽 대기 ({html.escape(str(card.get('pick_gate_state') or 'PENDING'))})</b>"
            f"<div style='color:#64748B;font-size:12.5px;margin-top:4px;'>{html.escape(rsn_txt)}</div></div>"
        )

    st.markdown(
        f"<div class='{top_cls}'>"
        f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
        f"<span style='color:#94A3B8;font-size:12.5px;font-weight:800;'>#{html.escape(mid)} · {html.escape(lg)}</span>"
        f"<div style='display:flex;gap:6px;flex-wrap:wrap;'>{top_chip}{stat_chip}{lu_chip}</div></div>"
        f"<div class='vs-row'>"
        f"<div class='team-box home'><div><div class='team-name-text'>{html.escape(hm)}</div>"
        f"<div class='team-sub-meta'>{html.escape(' · '.join(h_meta_parts))}</div></div>"
        f"{_logo_img_html(card.get('home_logo') or um.get('home_logo'))}</div>"
        f"<div class='center-time-box'>{center_html}</div>"
        f"<div class='team-box away'>{_logo_img_html(card.get('away_logo') or um.get('away_logo'))}"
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
    if any(tsum.get(k) is not None and tsum.get(k) != "" for k in ("home_sot", "away_sot", "home_formation", "away_formation")):
        with st.expander(f"📊 {hm} vs {aw} · 실전 유효슈팅 · 수비허용 · 전술 포메이션 정밀 지표", expanded=False):
            c1, c2, c3 = st.columns(3)
            hsot = f"{tsum['home_sot']:.1f}" if tsum.get("home_sot") is not None else "미수신"
            asot = f"{tsum['away_sot']:.1f}" if tsum.get("away_sot") is not None else "미수신"
            hbox = f"{tsum['home_insidebox']:.1f}" if tsum.get("home_insidebox") is not None else "-"
            abox = f"{tsum['away_insidebox']:.1f}" if tsum.get("away_insidebox") is not None else "-"
            hsot_ag = f"{tsum['home_sot_against']:.1f}" if tsum.get("home_sot_against") is not None else "-"
            asot_ag = f"{tsum['away_sot_against']:.1f}" if tsum.get("away_sot_against") is not None else "-"
            hxg = f"{tsum['home_xg']:.2f}" if tsum.get("home_xg") is not None else "-"
            axg = f"{tsum['away_xg']:.2f}" if tsum.get("away_xg") is not None else "-"
            c1.metric(
                "경기당 유효슈팅 (홈 : 원정)",
                f"{hsot} : {asot}",
                help=f"박스 내 슈팅 {hbox} : {abox} / 수비 허용 유효슈팅 {hsot_ag} : {asot_ag}",
            )
            c2.metric(
                "실전 기대득점 xG",
                f"{hxg} : {axg}",
                help=f"종합 기대득실 {card.get('lambda_home') or '-'} : {card.get('mu_away') or '-'}",
            )
            h_fm = tsum.get("home_formation") or "-"
            a_fm = tsum.get("away_formation") or "-"
            c3.metric(
                "주력·당일 포메이션",
                f"{h_fm} vs {a_fm}",
                help=f"{tsum.get('home_style') or ''} / {tsum.get('away_style') or ''}",
            )
            if card.get("board_intent_ko"):
                st.caption(f"🎯 **기준점 해독:** {_strip_percent_tokens(card['board_intent_ko'])}")
            shifts = [s for s in (tsum.get("home_shift"), tsum.get("away_shift")) if s]
            if shifts:
                st.caption("⚡ **전술 변화 감지:** " + " / ".join(shifts))
            extra_ctx = []
            if tsum.get("home_rest_days") is not None or tsum.get("away_rest_days") is not None:
                extra_ctx.append(f"휴식일 {tsum.get('home_rest_days') or '-'}일 vs {tsum.get('away_rest_days') or '-'}일")
            if tsum.get("home_rotation") is not None or tsum.get("away_rotation") is not None:
                extra_ctx.append(f"선발 교체인원 {tsum.get('home_rotation') if tsum.get('home_rotation') is not None else '-'}명 vs {tsum.get('away_rotation') if tsum.get('away_rotation') is not None else '-'}명")
            if extra_ctx:
                st.caption("🧭 **일정·로테이션 점검:** " + " · ".join(extra_ctx))


def render_manager_section(
    manager_data: Dict[str, Any],
    viewer_role: str,
    live_scores: Optional[Dict[str, Any]] = None,
) -> None:
    role = normalize_role(viewer_role)
    slate = list(manager_data.get("owner_private_slate") or [])
    ls_map = live_scores if isinstance(live_scores, dict) else {}

    if role == ROLE_ADMIN:
        c_head, c_btn = st.columns([3, 1])
        c_head.caption("대표님 전용 순수 축구논리 단독 승부처(1~10선) · 언더/오버 완전 제외 · 억지 개수 채우기 없이 논리 완결 경기만 표시됩니다.")
        if c_btn.button("⚡ 실시간 수집·재분석", key="adm_run_master_now", type="primary", use_container_width=True):
            with st.spinner("베트맨 전 마켓 + 해외 스탯·선발·배당흐름 실시간 재분석 중..."):
                res = run_master_cycle(allow_network=True)
                run_live_cycle(allow_network=True)
                _FEED_MEM_CACHE.clear()
            st.success(f"재분석 완료: 프로토 {res['proto_count']}경기 · 관리자픽 {res['manager_count']}경기")
            st.rerun()

    if not slate:
        st.info("현재 전술·실전슈팅·선발·배당흐름 인과관계를 동시에 충족한 관리자픽이 없습니다. (억지 픽 생성 배제 · 대기 중)")
        return

    limit = 10 if role == ROLE_ADMIN else (2 if role == ROLE_PREMIUM else (1 if role == ROLE_TIER3 else 0))
    visible = slate[:limit]

    for idx, p in enumerate(visible, start=1):
        hm = html.escape(str(p.get("home") or ""))
        aw = html.escape(str(p.get("away") or ""))
        lg = html.escape(str(p.get("league") or p.get("competition") or "축구"))
        tm = html.escape(_format_kickoff_short(p))
        pk = html.escape(str(p.get("raw_pick") or p.get("label") or "-"))
        od = float(p.get("odd") or p.get("decimal_odds") or 0.0)
        role_ko = html.escape(_strip_percent_tokens(p.get("role_ko") or f"핵심 승부처 #{idx:02d}"))
        stat_b = html.escape(_strip_percent_tokens(p.get("stat_badge") or "양팀 실전스탯 검증"))
        rsn = html.escape(_strip_percent_tokens(p.get("reason") or p.get("precision_reason_ko") or ""))
        lu_b = html.escape(_strip_percent_tokens(p.get("lineup_verification_badge") or ""))

        lv_m = _resolve_live_info(p, ls_map)
        if lv_m and (lv_m.get("is_live") or lv_m.get("final")) and (lv_m.get("score") or lv_m.get("regulation_score")):
            sc_m, st_m, col_m = _format_live_state_label(lv_m)
            right_chip = (
                f"<span style='background:rgba(15,23,42,0.9);border:1px solid {col_m};color:{col_m};"
                f"padding:4px 11px;border-radius:999px;font-size:12px;font-weight:900;'>"
                f"{html.escape(st_m)} · {html.escape(sc_m)}</span>"
            )
        else:
            right_chip = (
                f"<span class='vip-subtle-tag'>{lu_b}</span>"
                if lu_b else "<span class='vip-gold-tag'>단독 주력 타점</span>"
            )

        st.markdown(
            f"<div class='vip-sniper-card' style='border-top:2px solid #D4AF37;'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;'>"
            f"<div style='display:flex;gap:6px;align-items:center;flex-wrap:wrap;'>"
            f"<span class='vip-gold-tag'>PICK #{idx:02d} · {role_ko}</span>"
            f"<span style='color:#94A3B8;font-size:12px;font-weight:700;'>{lg} · {tm}</span></div>"
            f"<span class='vip-ice-tag'>{stat_b}</span></div>"
            f"<div style='display:flex;align-items:center;gap:10px;margin:10px 0;'>"
            f"{_logo_img_html(p.get('home_logo'), 32)}"
            f"<span style='color:#F8FAFC;font-size:19px;font-weight:900;'>{hm} vs {aw}</span>"
            f"{_logo_img_html(p.get('away_logo'), 32)}</div>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;"
            f"background:#080C16;border:1px solid rgba(212,175,55,0.42);border-radius:10px;padding:11px 15px;'>"
            f"<div><span style='color:#94A3B8;font-size:12px;'>단독 승부 타점</span>"
            f"<div style='color:#FFF3C4;font-size:18px;font-weight:900;'>{pk} · {od:.2f}배</div></div>"
            f"{right_chip}</div>"
            f"<div style='color:#CBD5E1;font-size:12.6px;margin-top:9px;line-height:1.5;'>{rsn}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    if role == ROLE_TIER3 and len(slate) >= 2:
        st.markdown(
            "<div class='vip-lock-card' style='text-align:center;'>"
            "<div style='color:#E5C158;font-size:11.5px;font-weight:900;'>VIP EXCLUSIVE #02</div>"
            "<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 관리자 고배당 2순위 승부처는 4차 VIP회원 전용입니다</h4>"
            "<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 VIP 멤버십 업그레이드를 신청하실 수 있습니다.</p></div>",
            unsafe_allow_html=True,
        )


def render_toto14_section(
    toto_rows: List[Dict[str, Any]],
    active_role: str,
    has_full_toto: bool,
    toto_limit: Optional[int],
    live_scores: Optional[Dict[str, Any]] = None,
) -> None:
    ls_map = live_scores if isinstance(live_scores, dict) else {}
    rnds = [str(x.get("round_id") or "") for x in toto_rows if isinstance(x, dict) and x.get("round_id")]
    r_txt = f"제 {rnds[0]}회차 · " if rnds else ""
    is_vip = active_role in {ROLE_PREMIUM, ROLE_ADMIN}

    st.markdown(
        f"<div class='section-intro'><div><h2>TOTO 14 · 축구토토 승무패 14경기 정밀 마킹</h2>"
        f"<p>{html.escape(r_txt)}인위적 무승부 할당 없이 양 팀 실전 전력·전술·배당 기준선을 대조한 순수 축구논리 마킹입니다.</p></div></div>",
        unsafe_allow_html=True,
    )

    if not toto_rows:
        st.info("현재 발매 중인 축구토토 승무패 14경기 회차가 없습니다. (새 회차 발매 즉시 자동 수집·분석됩니다)")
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
            key="dj_toto14_plan_radio",
        )

    max_swings = 0 if (not is_vip or plan_mode == "1k") else (2 if plan_mode == "4k" else 3)
    swing_games = [x for x in vis_list if 1 <= int(x.get("swing_rank") or 0) <= max_swings]
    comb_cnt = 2 ** len(swing_games)
    draw_cnt = sum(1 for x in vis_list if (x.get("primary_mark") or x.get("toto14_primary_mark")) == "무")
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
        f"<div style='color:#CBD5E1;font-size:12.5px;'>복수 마킹 {len(swing_games)}경기 · 주력 무승부 {draw_cnt}경기</div>"
        f"</div></div>",
        unsafe_allow_html=True,
    )

    if active_role == ROLE_ADMIN and swing_games:
        sw_desc = " / ".join(
            f"{x.get('game_no')}경기 {x.get('home')}vs{x.get('away')}({x.get('candidate_multi_label')})"
            for x in swing_games
        )
        st.caption(f"📌 **스윙 복수 배치 경기:** {sw_desc}")

    for idx, it in enumerate(vis_list, start=1):
        gno = int(it.get("game_no") or idx)
        hm = html.escape(str(it.get("home") or ""))
        aw = html.escape(str(it.get("away") or ""))
        lg = html.escape(str(it.get("league") or "축구"))
        tm = html.escape(str(it.get("time") or ""))
        pmk = str(it.get("primary_mark") or it.get("toto14_primary_mark") or "승")

        srk = int(it.get("swing_rank") or 0)
        use_multi = is_vip and (1 <= srk <= max_swings)
        marks = list(it.get("candidate_multi_marks") or [pmk]) if use_multi else [pmk]

        chip = (
            "<span class='vip-subtle-tag'>철기둥 단통</span>"
            if it.get("is_pillar")
            else (f"<span class='vip-gold-tag'>스윙 복수 #{srk} ({'+'.join(marks)})</span>" if use_multi else "<span class='vip-ice-tag'>단통 추천</span>")
        )
        lv_t = _resolve_live_info(it, ls_map)
        live_tag_html = ""
        if lv_t and (lv_t.get("is_live") or lv_t.get("final")) and (lv_t.get("score") or lv_t.get("regulation_score")):
            sc_t, st_t, col_t = _format_live_state_label(lv_t)
            live_tag_html = f"<span style='color:{col_t};font-size:12px;font-weight:900;margin-left:8px;'>[{html.escape(st_t)} {html.escape(sc_t)}]</span>"

        boxes_html = "".join(
            f"<div class='vip-wdl-box {'primary' if mk == pmk else ('secondary' if mk in marks else '')}'>"
            f"<div style='font-size:15px;font-weight:900;'>{mk}</div>"
            f"<div style='font-size:11.2px;margin-top:2px;font-weight:700;'>"
            f"{'주력 마킹' if mk == pmk else ('복수 방어' if mk in marks else '-')}</div></div>"
            for mk in ("승", "무", "패")
        )
        rsn_t = html.escape(_strip_percent_tokens(it.get("reason_ko") or ""))
        st.markdown(
            f"<div class='vip-toto-card'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;'>"
            f"<div><span style='color:#E5C158;font-weight:900;font-size:13px;'>제 {gno:02d}경기</span> "
            f"<span style='color:#94A3B8;font-size:12px;'>{lg} · {tm}</span>{live_tag_html}</div>{chip}</div>"
            f"<div style='color:#F8FAFC;font-size:16.5px;font-weight:900;margin:6px 0;'>{hm} vs {aw}</div>"
            f"<div class='vip-wdl-grid'>{boxes_html}</div>"
            f"<div style='color:#94A3B8;font-size:12px;margin-top:8px;'>{rsn_t}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    if not has_full_toto and len(toto_rows) > len(vis_list):
        st.markdown(
            f"<div class='vip-lock-card' style='text-align:center;'>"
            f"<div style='color:#E5C158;font-size:11px;font-weight:900;'>PRIVATE TOTO 14</div>"
            f"<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 제 {len(vis_list)+1}~14경기 전체 마킹 및 스윙 복수표는 VIP회원 전용입니다</h4>"
            f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>3차·4차 유료 멤버십 전환 시 14경기 전 경기 마킹이 즉시 공개됩니다.</p></div>",
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# 5. Sidebar Lounge (Login / Signup / Membership Upgrade / 1:1 Secret Inquiry)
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

    # Logged-in view
    cur_role = normalize_role(st.session_state.get("role", ROLE_FREE))
    uname = str(st.session_state.get("username") or "회원")
    r_label = ROLE_LABELS.get(cur_role, "일반회원")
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
        with st.sidebar.expander("💳 유료 멤버십 전환·연장 신청"):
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

    # One-time owner admin promotion if username matches configured ADMIN_ID / DJ_ADMIN_USERNAME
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
# 6. Admin Management Center Tab (`⚙️ 회원·운영 관리`)
# ---------------------------------------------------------------------------
def render_admin_management_tab() -> None:
    st.markdown(
        "<div class='section-intro'><div><h2>⚙️ PRIVATE CLUB · 회원 · 정원 · 공지 통합 관리센터</h2>"
        "<p>클럽 정원 잠금, 등급별 화면 미리보기, 입금 승인(자동 만료일 부여), 1:1 문의 답변 및 공지를 한곳에서 관리합니다.</p></div></div>",
        unsafe_allow_html=True,
    )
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
            format_func=lambda v: {"admin": "관리자", "premium": "4차VIP", "tier3": "3차유료", "paid": "2차유료", "free": "1차무료", "guest": "비회원"}[v],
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
# 7. Main App Execution Flow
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
    dashboard_data = load_cached_json(DASHBOARD_JSON_PATH, {}) or {}
    manager_data = load_cached_json(MANAGER_JSON_PATH, {}) or {}
    live_scores = load_cached_json(LIVE_SCORES_PATH, {}) or {}

    proto_cards: List[Dict[str, Any]] = list(dashboard_data.get("proto") or [])
    top3_cards: List[Dict[str, Any]] = list(dashboard_data.get("top3") or [])
    toto14_rows: List[Dict[str, Any]] = list(dashboard_data.get("toto14") or [])

    live_seen_keys: set[str] = set()
    for c_it in proto_cards + toto14_rows:
        if not isinstance(c_it, dict):
            continue
        lv_it = _resolve_live_info(c_it, live_scores)
        if lv_it and lv_it.get("is_live") and not lv_it.get("final"):
            uk = str(lv_it.get("fixture_id") or c_it.get("id") or c_it.get("match_id") or "")
            if uk:
                live_seen_keys.add(uk)
    live_cnt = len(live_seen_keys)

    logo_uri = image_data_uri(BRAND_LOGO_PATH)
    mark_html = (
        f"<img class='brand-mark' src='{logo_uri}' alt='DJ'>"
        if logo_uri else "<div class='brand-mark'>DJ</div>"
    )

    st.markdown(
        f"<div id='dj-page-top'></div>"
        f"<div class='back-to-top-wrap'><a class='back-to-top' href='#dj-page-top' target='_self'>↑ 맨 위로</a></div>"
        f"<section class='brand-shell' translate='no'>"
        f"<div class='brand-row'>{mark_html}<div>"
        f"<div class='brand-kicker'>MULTI-SPORT DATA INTELLIGENCE</div>"
        f"<div class='brand-title'>D.J SPORTS <span>ANALYTICS</span></div>"
        f"<div class='brand-copy'>베트맨 기준점 설계 해독 · 실전 유효슈팅·전술 데이터 · 해외 배당 흐름 교차검증 플랫폼</div>"
        f"<div class='brand-trust'>"
        f"<span>전 마켓 무억제 정밀분석</span><span>유효슈팅·전술 실시간 대조</span><span>정규 90분 투명 자동채점</span>"
        f"</div></div></div></section>"
        f"<div class='status-grid'>"
        f"<div class='status-cell'><small>오늘 분석</small><strong>{len(proto_cards)}경기</strong></div>"
        f"<div class='status-cell'><small>현재 LIVE</small><strong class='accent'>{live_cnt}경기</strong></div>"
        f"<div class='status-cell'><small>이용 상태</small><strong>{html.escape(access['status_label'])}</strong></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    if real_role == ROLE_ADMIN and active_role != ROLE_ADMIN:
        st.info(f"🖥️ 현재 **[{ROLE_LABELS.get(active_role, active_role)}]** 화면 미리보기 모드입니다. ([⚙️ 회원·운영 관리] 탭에서 복귀 가능)")

    # Mobile-friendly top signup/login strip for guests
    if not st.session_state.get("logged_in"):
        st.markdown(
            "<div class='join-strip'>"
            "<strong>오늘의 TOP3 공식픽을 무료로 확인해보세요</strong>"
            "<span>무료 회원가입 후 프로토 LIVE·승무패 14 맛보기 및 유료·VIP 고배당 관리자픽 전환 신청이 가능합니다.</span>"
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

    # Active Banner Notice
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

    # Admin Diagnostics Strip
    if real_role == ROLE_ADMIN:
        smeta = dashboard_data.get("source_meta") or {}
        api_u = smeta.get("api_usage") or {}
        gen_t = str(smeta.get("generated_at") or "")[:19].replace("T", " ")
        st.caption(
            f"시스템 연동 정상 · 엔진 `{smeta.get('engine_version') or 'dj_pure_football_logic_v21'}` · "
            f"15초 실시간 LIVE 가동 · 프로토 {len(proto_cards)}경기 · 승무패 {len(toto14_rows)}경기 · "
            f"API 잔여 {api_u.get('remaining', '-')}회 · 최근 갱신 {gen_t}"
        )

    # Build Dynamic Tabs
    tab_labels: List[str] = []
    if access.get("show_manager"):
        tab_labels.append("관리자픽")
    tab_labels.append("오늘의 TOP3")
    if access.get("show_proto"):
        tab_labels.append("프로토 LIVE")
    if access.get("show_toto14"):
        tab_labels.append("승무패 14")
    tab_labels.extend(["채점 노트", "인증 게시판"])
    if real_role == ROLE_ADMIN:
        tab_labels.append("⚙️ 회원·운영 관리")

    tab_map = dict(zip(tab_labels, st.tabs(tab_labels)))

    # 1) 관리자픽 Tab
    if "관리자픽" in tab_map:
        with tab_map["관리자픽"]:
            st.markdown(
                "<div class='section-intro'><div><h2>관리자픽 · 순수 축구논리 고배당 승부처</h2>"
                "<p>언더/오버 제외 · 베트맨 기준점 의도와 양 팀 실전 유효슈팅·전술 상성·선발·해외배당 흐름이 완벽히 일치하는 단독 승부처입니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            render_manager_section(manager_data, active_role, live_scores)

    # 2) 오늘의 TOP3 Tab
    with tab_map["오늘의 TOP3"]:
        st.markdown(
            "<div class='section-intro'><div><h2>오늘의 TOP3 · DJ 순수 축구논리 공식픽</h2>"
            "<p>전 마켓(승무패 · ±핸디캡 · 언더/오버) 중 수집자료 완결도와 전술·기록 근거 합치도가 가장 확실한 최상위 3선입니다.</p></div></div>",
            unsafe_allow_html=True,
        )
        if not top3_cards:
            st.info("현재 예정 경기 데이터 수집 또는 마켓 오픈 대기 중입니다.")
        else:
            for rk, tc in enumerate(top3_cards[:3], start=1):
                render_proto_match_card(tc, live_scores, highlight_top_rank=rk)

    # 3) 프로토 LIVE Tab
    if "프로토 LIVE" in tab_map:
        with tab_map["프로토 LIVE"]:
            st.markdown(
                "<div class='section-intro'><div><h2>프로토 LIVE · 전 마켓 무억제 정밀 분석</h2>"
                "<p>베트맨에 개설된 모든 핸디캡(±1 · ±2 · ±3.5)과 언더/오버 기준점을 숨김없이 대조해 최적의 정석 타점을 제시합니다.</p></div></div>",
                unsafe_allow_html=True,
            )
            f_col1, f_col2 = st.columns([2, 1.4])
            kw = f_col1.text_input("🔍 팀명 또는 리그 검색", key="proto_kw_search", placeholder="예: 전북, 인테르, ACLE...").strip().lower()
            st_flt = f_col2.radio(
                "경기 상태", ["all", "upcoming", "live_done"],
                horizontal=True,
                format_func=lambda v: {"all": "전체", "upcoming": "예정 경기", "live_done": "진행·마감"}[v],
                key="proto_state_flt",
            )
            now_epoch = time.time()
            filtered_proto: List[Dict[str, Any]] = []
            for c in proto_cards:
                if kw and kw not in f"{c.get('home','')} {c.get('away','')} {c.get('league','')}".lower():
                    continue
                kts = parse_kst_timestamp(c.get("match_time") or c.get("time"))
                started = bool(kts is not None and kts <= now_epoch)
                if st_flt == "upcoming" and started:
                    continue
                if st_flt == "live_done" and not started:
                    continue
                filtered_proto.append(c)

            m_limit = access.get("match_limit")
            shown_proto = filtered_proto[: int(m_limit)] if (not access.get("full_analysis") and m_limit is not None) else filtered_proto

            if not shown_proto:
                st.info("조건에 해당하는 프로토 경기가 없습니다.")
            for c in shown_proto:
                render_proto_match_card(c, live_scores)

            if not access.get("full_analysis") and len(filtered_proto) > len(shown_proto):
                rem_cnt = len(filtered_proto) - len(shown_proto)
                st.markdown(
                    f"<div class='vip-lock-card' style='text-align:center;'>"
                    f"<div style='color:#E5C158;font-size:11px;font-weight:900;'>FULL PROTO ACCESS</div>"
                    f"<h4 style='color:#F8FAFC;margin:6px 0;'>🔒 나머지 {rem_cnt}경기 전체 프로토 분석은 유료회원 이상 열람 가능합니다</h4>"
                    f"<p style='color:#94A3B8;font-size:12.5px;margin:0;'>좌측 사이드바에서 2차 유료회원 이상 전환을 신청하시면 즉시 전 경기가 공개됩니다.</p></div>",
                    unsafe_allow_html=True,
                )

    # 4) 승무패 14 Tab
    if "승무패 14" in tab_map:
        with tab_map["승무패 14"]:
            render_toto14_section(
                toto14_rows,
                active_role=active_role,
                has_full_toto=bool(access.get("toto14_full")),
                toto_limit=access.get("toto14_limit"),
                live_scores=live_scores,
            )

    # 5) 채점 노트 Tab
    with tab_map["채점 노트"]:
        render_scorecard_tab(
            st,
            viewer_role=active_role,
            dashboard_data=dashboard_data,
            manager_data=manager_data,
        )

    # 6) 인증 게시판 Tab
    with tab_map["인증 게시판"]:
        st.markdown(
            "<div class='section-intro'><div><h2>회원 적중 인증 게시판</h2>"
            "<p>모든 방문자가 열람 가능하며, 결제·VIP 회원 및 관리자가 후기와 적중 사진을 남길 수 있습니다.</p></div></div>",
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

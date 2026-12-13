# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Zero-Percent Official Ledger, Postmortem & Scorecard UI Module.

Clean modular replacement (File 7 of 8 — v43 Official Ledger):
- ZERO percentage symbols, win-rate figures, or probability bars anywhere in KPI cards, pick labels,
  badges, or postmortem notes.
- Read-only safe viewer connected directly to v22/v43 storage (`dj_v22_predictions.db`, `dj_v22_cache.db`,
  `locked_initial_picks.json`, `dashboard_data.json`, `manager_investment_picks.json`, `live_scores.json`).
- Round-isolated `ledger_id` (`G101_...`, `G011_...`) & canonical fixture deduplication:
  * Eliminates duplicate Proto/DB rows while preserving finished picks across rounds even when 3-digit
    Betman game numbers (`001`~`150`) repeat in a new round.
  * Integrates dedicated `manager_predictions` SQLite table for permanent role-filtered Manager history.
  * Blocks unlocked previews (`PREVIEW_1X2`, `DATA_PENDING`, `MARKET_WAIT`, `SALE_BLOCKED`) from entering
    the official grading ledger.
  * Settles cancelled/postponed fixtures (`CANCELLED`, `PST`, `CANC`, `ABD`, `VOID`) cleanly as `VOID`
    (`취소·적특`) instead of leaving them in `PENDING` forever.
  * Aligns post-match official Shots on Target & xG (`completed_fixture_stats_v22_{fid}`) strictly to
    `(home, away)` team order, and orders `승무패 14` by latest round + `1~14경기` slip number.
- Strict tier access control (`admin` -> 10, `premium` -> 2, `tier3` -> 1, `paid/free/guest` -> 0).
"""
from __future__ import annotations

import html
import json
import math
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import config as _cfg
from collector import grade_pick_label
from config import (
    AI_PREDICTIONS_DB,
    API_RUNTIME_DB,
    KST,
    WORK_DIR,
    connect_sqlite,
    normalize_alias_key,
)
from logic_brain import ENGINE_VERSION
from market_collector import parse_kst_timestamp, read_json_safe
from member_system import (
    get_access_profile,
    normalize_role,
)

LOCKED_PICKS_PATH: Path = WORK_DIR / "locked_initial_picks.json"
LIVE_SCORES_PATH: Path = WORK_DIR / "live_scores.json"
DASHBOARD_JSON_PATH: Path = WORK_DIR / "dashboard_data.json"
MANAGER_JSON_PATH: Path = WORK_DIR / "manager_investment_picks.json"

UNIFIED_ENGINE_LABEL: str = "DJ 5단계 순수 축구논리 공식픽"
TRACK_ORDER: Tuple[str, ...] = ("manager", "top3", "proto", "toto14")
TRACK_TITLES: Dict[str, Tuple[str, str]] = {
    "manager": ("관리자픽 채점", "언더/오버 완전 제외 · 5단계 축구 인과관계 및 스코어 결 단독 타점 정산"),
    "top3": ("오늘의 TOP3 채점", "전 마켓 통합 전술·슈팅·시장 근거 완결도 최상위 3선 정산"),
    "proto": ("프로토 LIVE 채점", "전 경기 가장 순리적인 정석 타점 · 정규 90분 투명 자동 정산"),
    "toto14": ("승무패 14 채점", "실전 데이터 기반 승·무·패 단통 및 초박빙 복수마킹 정규 90분 정산"),
}

_VOID_SCORE_TOKENS = {"CANC", "ABD", "PST", "POST", "SUSP", "WO", "AWD", "VOID", "CANCELLED"}
_LEDGER_KEY_PREFIXES = ("G101_", "BK101_", "G011_", "TOTO14_", "T14_", "BK_W5L_", "W5L_")


# ---------------------------------------------------------------------------
# 1. Score Parsing, 90m Settlement Status & Post-Match Stats Postmortem
# ---------------------------------------------------------------------------
def parse_score_pair(raw_score: Any) -> Optional[Tuple[int, int]]:
    s = str(raw_score or "").strip().replace(" ", "")
    if not s or s.upper() in ({"-", "-:-", "NONE", "NULL", "PENDING"} | _VOID_SCORE_TOKENS):
        return None
    m = re.match(r"^(\d+):(\d+)$", s)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def format_kst_display(raw_time: Any, ts_hint: Optional[float] = None) -> str:
    ts = ts_hint if (ts_hint and ts_hint > 1_000_000_000) else parse_kst_timestamp(raw_time)
    if ts is not None:
        return datetime.fromtimestamp(float(ts), tz=KST).strftime("%Y-%m-%d %H:%M")
    s = str(raw_time or "").strip()
    return s[:16].replace("T", " ") if s else "-"


def _pair_day_signature(home: Any, away: Any, raw_time: Any, ts_hint: Optional[float] = None) -> str:
    hm_k = normalize_alias_key(home)
    aw_k = normalize_alias_key(away)
    if not hm_k or not aw_k:
        return ""
    ts = ts_hint if (ts_hint and ts_hint > 1_000_000_000) else parse_kst_timestamp(raw_time)
    if ts is not None:
        day_s = datetime.fromtimestamp(float(ts), tz=KST).strftime("%Y-%m-%d")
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


def settle_pick_status(
    pick_text: Optional[str],
    score_str: Optional[str],
    *,
    actual_result: Optional[str] = None,
) -> Tuple[Optional[bool], str]:
    """Return `(hit_bool_or_None, status_code)` where `status_code` is `HIT`, `MISS`, `PUSH`, `VOID`, or `PENDING`."""
    res_u = str(actual_result or "").strip().upper()
    sc_u = str(score_str or "").strip().upper()
    if res_u in ("CANCELLED", "VOID") or sc_u in _VOID_SCORE_TOKENS:
        return None, "VOID"

    pair = parse_score_pair(score_str)
    if pair is None:
        return None, "PENDING"
    hg, ag = pair
    s = str(pick_text or "").strip()
    if not s or s.upper() in ("PASS", "PENDING", "-", "NONE"):
        return None, "PENDING"
    if s.upper() in ("VOID", "CANCELLED"):
        return None, "VOID"

    # Integer totals line exact push (`2.0 오버` on `1:1`)
    m_tot = re.search(r"(\d+(?:\.\d+)?)\s*(오버|언더)", s)
    if m_tot:
        ln = float(m_tot.group(1))
        if abs((hg + ag) - ln) < 1e-9:
            return None, "PUSH"

    res = grade_pick_label(s, hg, ag)
    if res == 1:
        return True, "HIT"
    if res == 0:
        return False, "MISS"
    if any(tok in s for tok in ("핸", "오버", "언더", "승", "무", "패")):
        return None, "PUSH"
    return None, "PENDING"


def _translate_ko_team_norm(team_ko: Any) -> str:
    raw = str(team_ko or "").strip()
    if not raw:
        return ""
    norm_map = getattr(_cfg, "_NORMALIZED_TEAM_MAP", {}) or {}
    en = _cfg.TEAM_NAME_MAP.get(raw) or norm_map.get(normalize_alias_key(raw)) or raw
    return normalize_alias_key(en)


def _load_postmatch_stats_brief(
    fixture_id: Optional[int],
    runtime_conn: Optional[sqlite3.Connection],
    *,
    home_name: Any = "",
    away_name: Any = "",
    home_team_id: Optional[int] = None,
    away_team_id: Optional[int] = None,
) -> str:
    """Read cached post-match official Shots on Target & xG aligned strictly to `(home, away)` order."""
    fid = int(fixture_id or 0)
    if fid <= 0 or runtime_conn is None:
        return ""
    try:
        row = runtime_conn.execute(
            "SELECT cache_value FROM general_cache WHERE cache_key = ? LIMIT 1",
            (f"completed_fixture_stats_v22_{fid}",),
        ).fetchone()
        if not row or not row[0]:
            return ""
        arr = json.loads(row[0])
        if not isinstance(arr, list) or len(arr) < 2:
            return ""

        entries = list(arr[:2])
        t0 = (entries[0].get("team") or {}) if isinstance(entries[0], dict) else {}
        t1 = (entries[1].get("team") or {}) if isinstance(entries[1], dict) else {}
        id0 = _si_safe(t0.get("id"))
        id1 = _si_safe(t1.get("id"))
        h_tid = _si_safe(home_team_id)
        a_tid = _si_safe(away_team_id)

        should_swap = False
        if (h_tid and id1 == h_tid) or (a_tid and id0 == a_tid):
            should_swap = True
        elif not ((h_tid and id0 == h_tid) or (a_tid and id1 == a_tid)):
            h_en = _translate_ko_team_norm(home_name)
            a_en = _translate_ko_team_norm(away_name)
            n0 = normalize_alias_key(t0.get("name"))
            n1 = normalize_alias_key(t1.get("name"))
            if h_en and n1 and (h_en == n1 or h_en in n1 or n1 in h_en) and not (h_en == n0 or h_en in n0):
                should_swap = True
            elif a_en and n0 and (a_en == n0 or a_en in n0 or n0 in a_en) and not (a_en == n1 or a_en in n1):
                should_swap = True

        if should_swap:
            entries = [entries[1], entries[0]]

        sot: List[str] = []
        xg: List[str] = []
        for t_entry in entries:
            st_map = {
                str(it.get("type") or "").strip().casefold(): it.get("value")
                for it in ((t_entry.get("statistics") if isinstance(t_entry, dict) else None) or [])
                if isinstance(it, dict)
            }
            s_v = st_map.get("shots on goal")
            x_v = st_map.get("expected_goals") or st_map.get("expected goals")
            if s_v not in (None, ""):
                sot.append(str(s_v))
            if x_v not in (None, ""):
                try:
                    xg.append(f"{float(x_v):.2f}")
                except (TypeError, ValueError):
                    pass
        parts = []
        if len(sot) == 2:
            parts.append(f"유효슈팅 {sot[0]}:{sot[1]}")
        if len(xg) == 2:
            parts.append(f"xG {xg[0]}:{xg[1]}")
        return " · ".join(parts)
    except Exception:
        return ""


def build_postmortem_note(
    pick_text: str,
    score_str: str,
    status_code: str,
    *,
    stats_brief: str = "",
    void_reason: str = "",
) -> str:
    """Generate factual, human-readable 90-minute settlement note in Korean (zero percent symbols)."""
    if status_code == "VOID":
        v_tok = str(void_reason or score_str or "").strip().upper()
        v_lbl = {
            "PST": "경기연기",
            "POST": "경기연기",
            "CANC": "경기취소",
            "ABD": "경기중단",
            "SUSP": "경기중단",
            "WO": "부전·몰수",
            "AWD": "몰수·판정",
        }.get(v_tok, "취소·연기")
        return f"공식 일정 {v_lbl} 마감 → 적특·무효 정산 처리"

    pair = parse_score_pair(score_str)
    if pair is None or status_code == "PENDING":
        return "경기 종료 후 정규 90분 스코어 기준 자동 정산됩니다."

    hg, ag = pair
    diff = hg - ag
    tot = hg + ag
    tail = f" ({stats_brief})" if stats_brief else ""
    is_handi = bool(re.search(r"(?:핸디캡|핸디|핸|H\s*[+-]?\d)", pick_text, flags=re.IGNORECASE))

    if status_code == "PUSH":
        return f"정규 90분 {hg}:{ag} (합계 {tot}골) 기준선 일치 적특·환급{tail}"

    if status_code == "HIT":
        if is_handi:
            return f"정규 90분 {hg}:{ag} ({diff:+d}골 차) → [{pick_text}] 기준 통과 적중{tail}"
        if "오버" in pick_text or "언더" in pick_text:
            return f"정규 90분 {hg}:{ag} (합계 {tot}골) → [{pick_text}] 적중{tail}"
        return f"정규 90분 {hg}:{ag} → [{pick_text}] 정방향 적중{tail}"

    hc_val: Optional[float] = None
    hc_oc: Optional[str] = None
    m_hc = re.search(
        r"(?:\[([+-]?\d+(?:\.\d+)?)\]|([+-]?\d+(?:\.\d+)?))\s*(?:핸디캡|핸디|핸)\s*(승|무|패)",
        pick_text,
    )
    if m_hc:
        hc_val = float(m_hc.group(1) if m_hc.group(1) is not None else m_hc.group(2))
        hc_oc = m_hc.group(3)
    else:
        m_hc_alt = re.search(
            r"(?:핸디캡|핸디|핸|H)\s*([+-]?\d+(?:\.\d+)?)\s*(?:핸디캡|핸디|핸)?\s*(승|무|패)",
            pick_text,
            flags=re.IGNORECASE,
        )
        if m_hc_alt:
            hc_val = float(m_hc_alt.group(1))
            hc_oc = m_hc_alt.group(2)

    if hc_val is not None and hc_oc is not None:
        adj = (hg + hc_val) - ag
        if abs(hc_val - round(hc_val)) < 1e-9 and abs(adj) < 1e-9 and hc_oc != "무":
            return f"정규 90분 {hg}:{ag} → 핸디 반영 동률(핸디무 구간)로 [{pick_text}] 미적중{tail}"
        return f"정규 90분 {hg}:{ag} (핸디 반영 {adj:+.1f}) → [{pick_text}] 기준 이탈{tail}"
    if "오버" in pick_text or "언더" in pick_text:
        return f"정규 90분 {hg}:{ag} (합계 {tot}골) → [{pick_text}] 기준 이탈{tail}"
    return f"정규 90분 {hg}:{ag} 종료 → [{pick_text}] 미적중{tail}"


# ---------------------------------------------------------------------------
# 2. Summary Metrics Calculator (Pure Counts & Average Odds — Zero Percent)
# ---------------------------------------------------------------------------
def summarize_ledger_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    graded = 0
    hits = 0
    misses = 0
    pushes = 0
    voids = 0
    pending = 0
    odds_samples: List[float] = []
    hit_odds_samples: List[float] = []

    for r in rows:
        st_code = r.get("status_code")
        od = float(r.get("odd") or 0.0)
        if st_code == "HIT":
            graded += 1
            hits += 1
            if od > 1.0:
                odds_samples.append(od)
                hit_odds_samples.append(od)
        elif st_code == "MISS":
            graded += 1
            misses += 1
            if od > 1.0:
                odds_samples.append(od)
        elif st_code == "PUSH":
            pushes += 1
        elif st_code == "VOID":
            pushes += 1
            voids += 1
        else:
            pending += 1

    avg_odd = round(sum(odds_samples) / len(odds_samples), 2) if odds_samples else None
    avg_hit_odd = round(sum(hit_odds_samples) / len(hit_odds_samples), 2) if hit_odds_samples else None

    return {
        "total": len(rows),
        "graded": graded,
        "hits": hits,
        "misses": misses,
        "pushes": pushes,
        "voids": voids,
        "pending": pending,
        "avg_odd": avg_odd,
        "avg_hit_odd": avg_hit_odd,
    }


# ---------------------------------------------------------------------------
# 3. Unified 4-Track Official Ledger Builder (`manager`, `top3`, `proto`, `toto14`)
# ---------------------------------------------------------------------------
def _allowed_manager_rank(viewer_role: str) -> int:
    """Strictly mirror `member_system.ACCESS_RULES` (`admin`=10, `premium`=2, `tier3`=1, else 0)."""
    prof = get_access_profile(viewer_role)
    if not prof.get("show_manager"):
        return 0
    return int(prof.get("manager_pick_limit") or 0)


def _is_started_ts(ts_val: Optional[float], raw_time: Any, now_ts: float) -> bool:
    kts = ts_val if (ts_val and ts_val > 1_000_000_000) else parse_kst_timestamp(raw_time)
    if kts is not None:
        return float(kts) <= now_ts
    return False


def _is_valid_engine_entry(obj: Dict[str, Any]) -> bool:
    ver = str(obj.get("engine_version") or obj.get("analysis_version") or "").strip()
    return (not ver) or (ver == ENGINE_VERSION)


def _is_prefixed_ledger_key(key_str: Any) -> bool:
    s = str(key_str or "").strip()
    return bool(s and s.startswith(_LEDGER_KEY_PREFIXES))


def _display_match_no(mid: Any, ledger_id: Any = "") -> str:
    m_s = str(mid or "").strip()
    if m_s and not _is_prefixed_ledger_key(m_s):
        return m_s
    src = m_s or str(ledger_id or "").strip()
    m_tail = re.search(r"_(\d{2,4})$", src)
    if m_tail:
        return m_tail.group(1)
    return src


def _extract_toto14_round_and_game(mid: Any, round_hint: Any = None, game_hint: Any = None) -> Tuple[str, int]:
    r_str = str(round_hint or "").strip()
    g_no = _si_safe(game_hint) or 0
    s = str(mid or "").strip()
    if s.startswith("TOTO14_"):
        s = s[len("TOTO14_"):]
    m_g011 = re.match(r"^(?:G011|T14|BK_W5L|W5L)_([A-Za-z0-9]+)_(\d{1,2})$", s)
    if m_g011:
        if not r_str:
            r_str = m_g011.group(1)
        if g_no <= 0:
            g_no = int(m_g011.group(2))
    return r_str, g_no


def _canonical_fixture_tokens(
    *,
    ledger_id: Any,
    mid: Any,
    fid: Any,
    home: Any,
    away: Any,
    raw_time: Any,
    ts_val: Optional[float] = None,
) -> List[str]:
    """Build collision-free deduplication tokens so same-round Proto/DB merge while cross-round 3-digit IDs never collide."""
    tokens: List[str] = []
    for cand_k in (ledger_id, mid):
        cs = str(cand_k or "").strip()
        if _is_prefixed_ledger_key(cs):
            tokens.append(f"LKEY:{cs}")
            if cs.startswith("TOTO14_"):
                tokens.append(f"LKEY:{cs[len('TOTO14_'):]}")
            elif cs.startswith("G011_"):
                tokens.append(f"LKEY:TOTO14_{cs}")
    fid_i = _si_safe(fid)
    if fid_i and fid_i > 0:
        tokens.append(f"FID:{fid_i}")
    psig = _pair_day_signature(home, away, raw_time, ts_val)
    if psig and not psig.endswith("__"):
        tokens.append(f"PAIR:{psig}")
    if not tokens:
        hm_k = normalize_alias_key(home)
        aw_k = normalize_alias_key(away)
        ms = str(mid or "").strip()
        if ms or hm_k or aw_k:
            tokens.append(f"FALLBACK:{ms}:{hm_k}:{aw_k}")
    return tokens


def _find_matching_proto_lock(
    proto_locks: Dict[str, Any],
    *,
    ledger_id: Any,
    mid: Any,
    home: Any,
    away: Any,
    raw_time: Any,
    ts_val: Optional[float],
) -> Dict[str, Any]:
    lkey_s = str(ledger_id or "").strip()
    if lkey_s and isinstance(proto_locks.get(lkey_s), dict):
        cand = proto_locks[lkey_s]
        if _is_valid_engine_entry(cand):
            return cand
    mid_s = str(mid or "").strip()
    if mid_s and isinstance(proto_locks.get(mid_s), dict):
        cand = proto_locks[mid_s]
        if _is_valid_engine_entry(cand):
            if normalize_alias_key(cand.get("home")) == normalize_alias_key(home) and normalize_alias_key(cand.get("away")) == normalize_alias_key(away):
                return cand
    target_psig = _pair_day_signature(home, away, raw_time, ts_val)
    if target_psig:
        for v_lk in proto_locks.values():
            if not isinstance(v_lk, dict) or not _is_valid_engine_entry(v_lk):
                continue
            cand_psig = _pair_day_signature(
                v_lk.get("home"),
                v_lk.get("away"),
                v_lk.get("match_time"),
                _sf_safe(v_lk.get("kickoff_ts") or v_lk.get("kickoff_timestamp")),
            )
            if cand_psig == target_psig:
                return v_lk
    return {}


def build_scorecard_ledger(
    *,
    viewer_role: str = "guest",
    dashboard_data: Optional[Dict[str, Any]] = None,
    manager_data: Optional[Dict[str, Any]] = None,
    predictions_db: Optional[Path] = None,
    runtime_db: Optional[Path] = None,
    locks_path: Optional[Path] = None,
    live_scores_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Assemble role-filtered, deduplicated, zero-percent grading ledgers across all 4 tracks (read-only safe)."""
    norm_role = normalize_role(viewer_role)
    now_ts = time.time()
    dd = dashboard_data if isinstance(dashboard_data, dict) else (read_json_safe(DASHBOARD_JSON_PATH, {}) or {})
    mb = manager_data if isinstance(manager_data, dict) else (read_json_safe(MANAGER_JSON_PATH, {}) or {})
    lk = read_json_safe(locks_path or LOCKED_PICKS_PATH, {}) or {}
    ls_doc = read_json_safe(live_scores_path or LIVE_SCORES_PATH, {}) or {}

    pr_db = Path(predictions_db) if predictions_db else AI_PREDICTIONS_DB
    rt_db = Path(runtime_db) if runtime_db else API_RUNTIME_DB

    # 1) Index final 90m scores, cancelled/void statuses & in-play live scores without 3-digit cross-round contamination
    score_by_lkey: Dict[str, str] = {}
    score_by_fid: Dict[int, str] = {}
    score_by_pair: Dict[str, str] = {}
    score_by_raw_mid: Dict[str, Tuple[str, Optional[int]]] = {}

    void_by_lkey: Dict[str, str] = {}
    void_by_fid: Dict[int, str] = {}
    void_by_pair: Dict[str, str] = {}
    void_by_raw_mid: Dict[str, Tuple[str, Optional[int]]] = {}

    live_by_lkey: Dict[str, str] = {}
    live_by_fid: Dict[int, str] = {}
    live_by_raw_mid: Dict[str, Tuple[str, Optional[int]]] = {}

    db_proto_rows: List[Dict[str, Any]] = []
    db_mgr_rows: List[Dict[str, Any]] = []
    db_toto_rows: List[Dict[str, Any]] = []

    if isinstance(ls_doc, dict):
        for k_ls, v_ls in ls_doc.items():
            if not isinstance(v_ls, dict):
                continue
            ks = str(k_ls or "").strip()
            v_fid = _si_safe(v_ls.get("fixture_id"))
            st_sh = str(v_ls.get("status") or "").strip().upper()
            is_cancelled = bool(v_ls.get("cancelled") or st_sh in _VOID_SCORE_TOKENS)

            if is_cancelled:
                v_tok = st_sh if st_sh in _VOID_SCORE_TOKENS else "CANC"
                if v_fid:
                    void_by_fid[v_fid] = v_tok
                if _is_prefixed_ledger_key(ks):
                    void_by_lkey[ks] = v_tok
                elif ks and not ks.isdigit():
                    void_by_lkey[ks] = v_tok
                elif ks and (not v_fid or ks != str(v_fid)):
                    void_by_raw_mid[ks] = (v_tok, v_fid)
            elif v_ls.get("final") is True:
                sc_raw = v_ls.get("regulation_score") or v_ls.get("score")
                if parse_score_pair(sc_raw):
                    sc_clean = str(sc_raw).replace(" ", "")
                    if v_fid:
                        score_by_fid[v_fid] = sc_clean
                    if _is_prefixed_ledger_key(ks):
                        score_by_lkey[ks] = sc_clean
                    elif ks and (not v_fid or ks != str(v_fid)):
                        score_by_raw_mid[ks] = (sc_clean, v_fid)
            elif v_ls.get("is_live") and v_ls.get("score"):
                sc_live = str(v_ls["score"]).replace(" ", "")
                el = v_ls.get("elapsed")
                st_live = st_sh or "LIVE"
                lv_tag = f"LIVE {sc_live} ({'HT' if st_live == 'HT' else f'{el}분' if el else st_live})"
                if v_fid:
                    live_by_fid[v_fid] = lv_tag
                if _is_prefixed_ledger_key(ks):
                    live_by_lkey[ks] = lv_tag
                elif ks and (not v_fid or ks != str(v_fid)):
                    live_by_raw_mid[ks] = (lv_tag, v_fid)

    if pr_db.is_file():
        try:
            with connect_sqlite(pr_db, readonly=True) as pconn:
                tables = {
                    str(r_t[0])
                    for r_t in pconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "predictions" in tables:
                    for r in pconn.execute("SELECT * FROM predictions ORDER BY id DESC LIMIT 2000").fetchall():
                        d = dict(r)
                        if not _is_valid_engine_entry(d):
                            continue
                        mid_db = str(d.get("match_id") or "").strip()
                        if not mid_db:
                            continue
                        fid_db = _si_safe(d.get("api_fixture_id"))
                        res_u = str(d.get("actual_result") or "").strip().upper()
                        sc_raw = str(d.get("actual_score") or "").strip().replace(" ", "")
                        psig = _pair_day_signature(d.get("home_team"), d.get("away_team"), d.get("match_time"))

                        if res_u == "FINISHED" and parse_score_pair(sc_raw):
                            if _is_prefixed_ledger_key(mid_db):
                                score_by_lkey.setdefault(mid_db, sc_raw)
                                if mid_db.startswith("TOTO14_"):
                                    score_by_lkey.setdefault(mid_db[len("TOTO14_"):], sc_raw)
                            if fid_db:
                                score_by_fid.setdefault(fid_db, sc_raw)
                            if psig:
                                score_by_pair.setdefault(psig, sc_raw)
                        elif res_u in ("CANCELLED", "VOID") or sc_raw.upper() in _VOID_SCORE_TOKENS:
                            v_tok = sc_raw.upper() if sc_raw.upper() in _VOID_SCORE_TOKENS else (res_u or "VOID")
                            if _is_prefixed_ledger_key(mid_db):
                                void_by_lkey.setdefault(mid_db, v_tok)
                                if mid_db.startswith("TOTO14_"):
                                    void_by_lkey.setdefault(mid_db[len("TOTO14_"):], v_tok)
                            if fid_db:
                                void_by_fid.setdefault(fid_db, v_tok)
                            if psig:
                                void_by_pair.setdefault(psig, v_tok)

                        if int(d.get("is_toto14") or 0) == 1:
                            db_toto_rows.append(d)
                        else:
                            db_proto_rows.append(d)

                if "manager_predictions" in tables:
                    for rm in pconn.execute("SELECT * FROM manager_predictions ORDER BY id DESC LIMIT 1000").fetchall():
                        dm = dict(rm)
                        if not _is_valid_engine_entry(dm):
                            continue
                        mid_m = str(dm.get("match_id") or "").strip()
                        if not mid_m:
                            continue
                        fid_m = _si_safe(dm.get("api_fixture_id"))
                        res_um = str(dm.get("actual_result") or "").strip().upper()
                        sc_m = str(dm.get("actual_score") or "").strip().replace(" ", "")
                        kts_m = _sf_safe(dm.get("kickoff_ts"))
                        psig_m = _pair_day_signature(dm.get("home_team"), dm.get("away_team"), dm.get("match_time"), kts_m)

                        if res_um == "FINISHED" and parse_score_pair(sc_m):
                            if _is_prefixed_ledger_key(mid_m):
                                score_by_lkey.setdefault(mid_m, sc_m)
                            if fid_m:
                                score_by_fid.setdefault(fid_m, sc_m)
                            if psig_m:
                                score_by_pair.setdefault(psig_m, sc_m)
                        elif res_um in ("CANCELLED", "VOID") or sc_m.upper() in _VOID_SCORE_TOKENS:
                            v_tok = sc_m.upper() if sc_m.upper() in _VOID_SCORE_TOKENS else (res_um or "VOID")
                            if _is_prefixed_ledger_key(mid_m):
                                void_by_lkey.setdefault(mid_m, v_tok)
                            if fid_m:
                                void_by_fid.setdefault(fid_m, v_tok)
                            if psig_m:
                                void_by_pair.setdefault(psig_m, v_tok)

                        db_mgr_rows.append(dm)
        except Exception:
            pass

    rconn: Optional[sqlite3.Connection] = None
    if rt_db.is_file():
        try:
            rconn = connect_sqlite(rt_db, readonly=True)
        except Exception:
            rconn = None

    try:
        def _can_use_raw_mid_fallback(
            raw_mid: str,
            entry_fid: Optional[int],
            item_fid: Optional[int],
            kts: Optional[float],
        ) -> bool:
            if not raw_mid:
                return False
            if item_fid and entry_fid and item_fid != entry_fid:
                return False
            if kts is not None and float(kts) > now_ts + 600.0:
                if not item_fid or item_fid != entry_fid:
                    return False
            return True

        def _lookup_settlement(
            *,
            ledger_id: Any,
            mid: Any,
            fid: Any,
            home: Any = "",
            away: Any = "",
            raw_time: Any = "",
            ts_val: Optional[float] = None,
            db_actual_result: Any = None,
            db_actual_score: Any = None,
        ) -> Tuple[str, str]:
            """Return `(score_str, void_token)` safely across rounds."""
            res_u = str(db_actual_result or "").strip().upper()
            sc_db = str(db_actual_score or "").strip().replace(" ", "")
            if res_u in ("CANCELLED", "VOID") or sc_db.upper() in _VOID_SCORE_TOKENS:
                v_t = sc_db.upper() if sc_db.upper() in _VOID_SCORE_TOKENS else (res_u or "VOID")
                return "", v_t
            if res_u == "FINISHED" and parse_score_pair(sc_db):
                return sc_db, ""

            lks = str(ledger_id or "").strip()
            ms = str(mid or "").strip()
            fid_i = _si_safe(fid)
            kts = ts_val if (ts_val and ts_val > 1_000_000_000) else parse_kst_timestamp(raw_time)
            psig = _pair_day_signature(home, away, raw_time, kts)

            for cand_lk in (lks, ms, f"TOTO14_{ms}" if ms.startswith("G011_") else ""):
                if cand_lk and _is_prefixed_ledger_key(cand_lk):
                    if cand_lk in score_by_lkey:
                        return score_by_lkey[cand_lk], ""
                    if cand_lk in void_by_lkey:
                        return "", void_by_lkey[cand_lk]

            if fid_i:
                if fid_i in score_by_fid:
                    return score_by_fid[fid_i], ""
                if fid_i in void_by_fid:
                    return "", void_by_fid[fid_i]

            if psig:
                if psig in score_by_pair:
                    return score_by_pair[psig], ""
                if psig in void_by_pair:
                    return "", void_by_pair[psig]

            raw_m = ms if (ms and not _is_prefixed_ledger_key(ms)) else ""
            if raw_m in score_by_raw_mid:
                sc_cand, efid = score_by_raw_mid[raw_m]
                if _can_use_raw_mid_fallback(raw_m, efid, fid_i, kts):
                    return sc_cand, ""
            if raw_m in void_by_raw_mid:
                vt_cand, efid = void_by_raw_mid[raw_m]
                if _can_use_raw_mid_fallback(raw_m, efid, fid_i, kts):
                    return "", vt_cand

            return "", ""

        def _lookup_live(
            *,
            ledger_id: Any,
            mid: Any,
            fid: Any,
            ts_val: Optional[float],
            raw_time: Any,
        ) -> str:
            lks = str(ledger_id or "").strip()
            ms = str(mid or "").strip()
            fid_i = _si_safe(fid)
            kts = ts_val if (ts_val and ts_val > 1_000_000_000) else parse_kst_timestamp(raw_time)

            for cand_lk in (lks, ms):
                if cand_lk and _is_prefixed_ledger_key(cand_lk) and cand_lk in live_by_lkey:
                    return live_by_lkey[cand_lk]
            if fid_i and fid_i in live_by_fid:
                return live_by_fid[fid_i]
            raw_m = ms if (ms and not _is_prefixed_ledger_key(ms)) else ""
            if raw_m in live_by_raw_mid:
                lv_cand, efid = live_by_raw_mid[raw_m]
                if _can_use_raw_mid_fallback(raw_m, efid, fid_i, kts):
                    return lv_cand
            return ""

        def _register_tokens(seen_set: set[str], tokens: Sequence[str]) -> bool:
            if any(t in seen_set for t in tokens):
                return False
            seen_set.update(tokens)
            return True

        def _make_row(
            *,
            mid: Any,
            ledger_id: Any = "",
            fid: Any,
            league: Any,
            home: Any,
            away: Any,
            raw_time: Any,
            ts_val: Optional[float],
            pick_text: Any,
            odd: Any,
            badge: str = "",
            reason: str = "",
            home_team_id: Any = None,
            away_team_id: Any = None,
            db_actual_result: Any = None,
            db_actual_score: Any = None,
            toto_round_id: str = "",
            toto_game_no: int = 0,
        ) -> Dict[str, Any]:
            pk_s = str(pick_text or "").strip()
            kts = ts_val if (ts_val and ts_val > 1_000_000_000) else parse_kst_timestamp(raw_time)
            sc_s, void_tok = _lookup_settlement(
                ledger_id=ledger_id,
                mid=mid,
                fid=fid,
                home=home,
                away=away,
                raw_time=raw_time,
                ts_val=kts,
                db_actual_result=db_actual_result,
                db_actual_score=db_actual_score,
            )
            lv_s = "" if (sc_s or void_tok) else _lookup_live(
                ledger_id=ledger_id, mid=mid, fid=fid, ts_val=kts, raw_time=raw_time
            )
            hit_b, st_code = settle_pick_status(
                pk_s,
                void_tok if void_tok else sc_s,
                actual_result="CANCELLED" if void_tok else db_actual_result,
            )
            st_brief = (
                _load_postmatch_stats_brief(
                    _si_safe(fid),
                    rconn,
                    home_name=home,
                    away_name=away,
                    home_team_id=_si_safe(home_team_id),
                    away_team_id=_si_safe(away_team_id),
                )
                if st_code in ("HIT", "MISS", "PUSH")
                else ""
            )
            clean_reason = str(reason or "").strip()
            clean_badge = str(badge or "").strip()
            pm_note = (
                build_postmortem_note(pk_s, sc_s, st_code, stats_brief=st_brief, void_reason=void_tok)
                if st_code != "PENDING"
                else (clean_reason or "경기 종료 후 정규 90분 스코어 기준 자동 정산")
            )
            od_f = float(odd or 0.0) if _is_num(odd) else 0.0
            disp_mid = _display_match_no(mid, ledger_id)
            lkey_final = str(ledger_id or (mid if _is_prefixed_ledger_key(mid) else "") or disp_mid)
            return {
                "match_id": disp_mid,
                "ledger_id": lkey_final,
                "fixture_id": _si_safe(fid),
                "league": str(league or "축구"),
                "home": str(home or ""),
                "away": str(away or ""),
                "time_kst": format_kst_display(raw_time, kts),
                "day_kst": datetime.fromtimestamp(kts, tz=KST).strftime("%Y-%m-%d") if kts else "날짜 미상",
                "_ts": kts or 0.0,
                "_toto_round": toto_round_id,
                "_toto_game_no": int(toto_game_no or 0),
                "pick": pk_s,
                "odd": round(od_f, 2) if od_f > 1.0 else 0.0,
                "score": sc_s,
                "void_status": void_tok,
                "live_display": lv_s,
                "hit": hit_b,
                "status_code": st_code,
                "badge": clean_badge,
                "note": pm_note,
            }

        proto_locks = lk.get("proto_locks") if isinstance(lk.get("proto_locks"), dict) else {}
        mgr_locks = lk.get("manager_locks") if isinstance(lk.get("manager_locks"), dict) else {}
        top3_locks = lk.get("top3_locks") if isinstance(lk.get("top3_locks"), dict) else {}
        toto14_locks = lk.get("toto14_locks") if isinstance(lk.get("toto14_locks"), dict) else {}

        # --- A. Manager Track (`active slate` + `manager_locks` + `manager_predictions` DB, Role-Filtered) ---
        max_mgr_rk = _allowed_manager_rank(norm_role)
        mgr_rows: List[Dict[str, Any]] = []
        mgr_seen: set[str] = set()
        if max_mgr_rk > 0:
            cur_slate = mb.get("owner_private_slate") or mb.get("manager_analyst_picks") or dd.get("manager_analyst_picks") or []
            active_mgr_tokens: set[str] = set()
            for x in cur_slate:
                if isinstance(x, dict):
                    active_mgr_tokens.update(
                        _canonical_fixture_tokens(
                            ledger_id=x.get("ledger_id"),
                            mid=x.get("match_id") or x.get("id"),
                            fid=x.get("fixture_id"),
                            home=x.get("home"),
                            away=x.get("away"),
                            raw_time=x.get("match_time") or x.get("kickoff_at"),
                            ts_val=_sf_safe(x.get("kickoff_timestamp") or x.get("kickoff_ts")),
                        )
                    )

            combined_mgr: List[Tuple[bool, str, Dict[str, Any]]] = [
                (True, str(x.get("ledger_id") or ""), x)
                for x in cur_slate
                if isinstance(x, dict) and _is_valid_engine_entry(x)
            ] + [
                (False, str(k_m or ""), x)
                for k_m, x in reversed(list(mgr_locks.items()))
                if isinstance(x, dict) and _is_valid_engine_entry(x)
            ]

            for from_active_slate, k_hint, m_it in combined_mgr:
                if from_active_slate and m_it.get("locked_initial_pick") is False:
                    continue
                rk = int(m_it.get("owner_rank") or m_it.get("rank") or 99)
                if rk > max_mgr_rk:
                    continue
                mid = str(m_it.get("match_id") or m_it.get("id") or "")
                lkey = str(m_it.get("ledger_id") or (k_hint if _is_prefixed_ledger_key(k_hint) else "") or "")
                hm, aw = str(m_it.get("home") or ""), str(m_it.get("away") or "")
                pk_s = str(m_it.get("raw_pick") or m_it.get("label") or "").strip()
                if not hm or not pk_s or pk_s.upper() == "PASS":
                    continue
                ts_m = _sf_safe(m_it.get("kickoff_timestamp") or m_it.get("kickoff_ts"))
                rt_m = m_it.get("match_time") or m_it.get("kickoff_at")
                toks = _canonical_fixture_tokens(
                    ledger_id=lkey, mid=mid, fid=m_it.get("fixture_id"), home=hm, away=aw, raw_time=rt_m, ts_val=ts_m
                )
                sc_chk, vd_chk = _lookup_settlement(
                    ledger_id=lkey, mid=mid, fid=m_it.get("fixture_id"), home=hm, away=aw, raw_time=rt_m, ts_val=ts_m
                )
                if (
                    not from_active_slate
                    and not any(t in active_mgr_tokens for t in toks)
                    and not _is_started_ts(ts_m, rt_m, now_ts)
                    and not sc_chk
                    and not vd_chk
                ):
                    continue
                if not _register_tokens(mgr_seen, toks):
                    continue
                mgr_rows.append(_make_row(
                    mid=mid,
                    ledger_id=lkey,
                    fid=m_it.get("fixture_id"),
                    league=m_it.get("league") or m_it.get("competition"),
                    home=hm,
                    away=aw,
                    raw_time=rt_m,
                    ts_val=ts_m,
                    pick_text=pk_s,
                    odd=m_it.get("odd") or m_it.get("decimal_odds"),
                    badge=str(m_it.get("role_ko") or m_it.get("stat_badge") or f"PICK #{rk:02d}"),
                    reason=str(m_it.get("reason") or m_it.get("precision_reason_ko") or m_it.get("reason_ko") or ""),
                    home_team_id=m_it.get("home_team_id"),
                    away_team_id=m_it.get("away_team_id"),
                ))

            for dm in db_mgr_rows:
                rk_db = int(dm.get("owner_rank") or 0)
                if rk_db <= 0 or rk_db > max_mgr_rk:
                    continue
                mid_db = str(dm.get("match_id") or "").strip()
                hm, aw = str(dm.get("home_team") or ""), str(dm.get("away_team") or "")
                pk_s = str(dm.get("raw_pick") or "").strip()
                if not hm or not pk_s or pk_s.upper() == "PASS":
                    continue
                ts_db = _sf_safe(dm.get("kickoff_ts"))
                rt_db_m = dm.get("match_time")
                toks = _canonical_fixture_tokens(
                    ledger_id=mid_db,
                    mid=mid_db,
                    fid=dm.get("api_fixture_id"),
                    home=hm,
                    away=aw,
                    raw_time=rt_db_m,
                    ts_val=ts_db,
                )
                sc_chk, vd_chk = _lookup_settlement(
                    ledger_id=mid_db,
                    mid=mid_db,
                    fid=dm.get("api_fixture_id"),
                    home=hm,
                    away=aw,
                    raw_time=rt_db_m,
                    ts_val=ts_db,
                    db_actual_result=dm.get("actual_result"),
                    db_actual_score=dm.get("actual_score"),
                )
                if (
                    not any(t in active_mgr_tokens for t in toks)
                    and not _is_started_ts(ts_db, rt_db_m, now_ts)
                    and not sc_chk
                    and not vd_chk
                ):
                    continue
                if not _register_tokens(mgr_seen, toks):
                    continue
                mgr_rows.append(_make_row(
                    mid=mid_db,
                    ledger_id=mid_db,
                    fid=dm.get("api_fixture_id"),
                    league=dm.get("league"),
                    home=hm,
                    away=aw,
                    raw_time=rt_db_m,
                    ts_val=ts_db,
                    pick_text=pk_s,
                    odd=dm.get("decimal_odds"),
                    badge=str(dm.get("role_ko") or dm.get("stat_badge") or f"PICK #{rk_db:02d}"),
                    reason=str(dm.get("ai_note") or ""),
                    db_actual_result=dm.get("actual_result"),
                    db_actual_score=dm.get("actual_score"),
                ))

        # --- B. TOP 3 Track (`dd["top3"]` + `top3_locks`) ---
        t3_rows: List[Dict[str, Any]] = []
        t3_seen: set[str] = set()
        cur_t3 = [
            x for x in (dd.get("top3") or [])
            if isinstance(x, dict) and _is_valid_engine_entry(x) and x.get("locked_initial_pick") is not False
        ]
        active_t3_tokens: set[str] = set()
        for x in cur_t3:
            active_t3_tokens.update(
                _canonical_fixture_tokens(
                    ledger_id=x.get("ledger_id"),
                    mid=x.get("id") or x.get("match_id"),
                    fid=x.get("api_fixture_id") or x.get("fixture_id"),
                    home=x.get("home"),
                    away=x.get("away"),
                    raw_time=x.get("match_time") or x.get("time"),
                    ts_val=_sf_safe(x.get("kickoff_ts") or x.get("kickoff_timestamp")),
                )
            )

        combined_t3: List[Tuple[bool, str, Dict[str, Any]]] = [
            (True, str(x.get("ledger_id") or ""), x) for x in cur_t3
        ] + [
            (False, str(k_t3 or ""), x)
            for k_t3, x in reversed(list(top3_locks.items()))
            if isinstance(x, dict) and _is_valid_engine_entry(x)
        ]
        for from_active_t3, k_hint, c in combined_t3:
            mid = str(c.get("id") or c.get("match_id") or "")
            lkey = str(c.get("ledger_id") or (k_hint if _is_prefixed_ledger_key(k_hint) else "") or "")
            hm, aw = str(c.get("home") or ""), str(c.get("away") or "")
            pk_s = str(c.get("prob_pick") or c.get("raw_pick") or c.get("label") or "").strip()
            if not hm or not pk_s or pk_s.upper() == "PASS":
                continue
            ts_c = _sf_safe(c.get("kickoff_ts") or c.get("kickoff_timestamp"))
            rt_c = c.get("match_time") or c.get("time")
            fid_c = c.get("api_fixture_id") or c.get("fixture_id")
            toks = _canonical_fixture_tokens(
                ledger_id=lkey, mid=mid, fid=fid_c, home=hm, away=aw, raw_time=rt_c, ts_val=ts_c
            )
            sc_chk, vd_chk = _lookup_settlement(
                ledger_id=lkey, mid=mid, fid=fid_c, home=hm, away=aw, raw_time=rt_c, ts_val=ts_c
            )
            if (
                not from_active_t3
                and not any(t in active_t3_tokens for t in toks)
                and not _is_started_ts(ts_c, rt_c, now_ts)
                and not sc_chk
                and not vd_chk
            ):
                continue
            if not _register_tokens(t3_seen, toks):
                continue
            t3_rows.append(_make_row(
                mid=mid,
                ledger_id=lkey,
                fid=fid_c,
                league=c.get("league") or c.get("competition"),
                home=hm,
                away=aw,
                raw_time=rt_c,
                ts_val=ts_c,
                pick_text=pk_s,
                odd=c.get("prob_odd") or c.get("odd") or c.get("decimal_odds"),
                badge=f"TOP #{c.get('top3_rank') or c.get('top_rank') or ''}".strip(),
                reason=str(c.get("reason") or ""),
                home_team_id=c.get("home_team_id"),
                away_team_id=c.get("away_team_id"),
            ))

        # --- C. Proto LIVE Track (Locked Active Feed + `proto_locks` with Exact Odds + Long-Term SQLite DB) ---
        pr_rows: List[Dict[str, Any]] = []
        pr_seen: set[str] = set()
        for c in (dd.get("proto") or []):
            if not isinstance(c, dict):
                continue
            # Strictly exclude unlocked previews (`PREVIEW_1X2`, `DATA_PENDING`, `MARKET_WAIT`, `SALE_BLOCKED`)
            if not c.get("locked_initial_pick"):
                continue
            mid = str(c.get("id") or c.get("match_id") or "")
            lkey = str(c.get("ledger_id") or "")
            hm, aw = str(c.get("home") or ""), str(c.get("away") or "")
            ts_c = _sf_safe(c.get("kickoff_ts"))
            rt_c = c.get("match_time") or c.get("time")
            fid_c = c.get("api_fixture_id") or c.get("fixture_id")
            started_c = _is_started_ts(ts_c, rt_c, now_ts)
            lk_p = _find_matching_proto_lock(
                proto_locks, ledger_id=lkey, mid=mid, home=hm, away=aw, raw_time=rt_c, ts_val=ts_c
            )
            if not lkey and lk_p.get("ledger_id"):
                lkey = str(lk_p["ledger_id"])

            if started_c and lk_p:
                pk_s = str(lk_p.get("raw_pick") or lk_p.get("label") or c.get("prob_pick") or c.get("pick") or "").strip()
                odd_c = lk_p.get("decimal_odds") or c.get("prob_odd") or c.get("odd")
            else:
                pk_s = str(c.get("prob_pick") or c.get("pick") or lk_p.get("raw_pick") or "").strip()
                odd_c = c.get("prob_odd") or c.get("odd") or lk_p.get("decimal_odds")

            if not hm or not pk_s or pk_s.upper() == "PASS":
                continue
            toks = _canonical_fixture_tokens(
                ledger_id=lkey, mid=mid, fid=fid_c, home=hm, away=aw, raw_time=rt_c, ts_val=ts_c
            )
            if not _register_tokens(pr_seen, toks):
                continue
            pr_rows.append(_make_row(
                mid=mid,
                ledger_id=lkey,
                fid=fid_c,
                league=c.get("league"),
                home=hm,
                away=aw,
                raw_time=rt_c,
                ts_val=ts_c,
                pick_text=pk_s,
                odd=odd_c,
                badge=str(c.get("stat_badge") or ""),
                reason=str(c.get("reason") or ""),
                home_team_id=c.get("home_team_id"),
                away_team_id=c.get("away_team_id"),
            ))

        for k_pl, v_pl in reversed(list(proto_locks.items())):
            if not isinstance(v_pl, dict) or not _is_valid_engine_entry(v_pl):
                continue
            lkey = str(v_pl.get("ledger_id") or (k_pl if _is_prefixed_ledger_key(k_pl) else "") or "")
            mid = str(v_pl.get("match_id") or k_pl or "")
            hm, aw = str(v_pl.get("home") or ""), str(v_pl.get("away") or "")
            pk_s = str(v_pl.get("raw_pick") or v_pl.get("label") or "").strip()
            if not hm or not pk_s or pk_s.upper() == "PASS":
                continue
            ts_pl = _sf_safe(v_pl.get("kickoff_ts") or v_pl.get("kickoff_timestamp"))
            rt_pl = v_pl.get("match_time")
            fid_pl = v_pl.get("fixture_id")
            sc_chk, vd_chk = _lookup_settlement(
                ledger_id=lkey, mid=mid, fid=fid_pl, home=hm, away=aw, raw_time=rt_pl, ts_val=ts_pl
            )
            if not _is_started_ts(ts_pl, rt_pl, now_ts) and not sc_chk and not vd_chk:
                continue
            toks = _canonical_fixture_tokens(
                ledger_id=lkey, mid=mid, fid=fid_pl, home=hm, away=aw, raw_time=rt_pl, ts_val=ts_pl
            )
            if not _register_tokens(pr_seen, toks):
                continue
            pr_rows.append(_make_row(
                mid=mid,
                ledger_id=lkey,
                fid=fid_pl,
                league=v_pl.get("competition"),
                home=hm,
                away=aw,
                raw_time=rt_pl,
                ts_val=ts_pl,
                pick_text=pk_s,
                odd=v_pl.get("decimal_odds"),
                badge=str(v_pl.get("stat_badge") or ""),
                reason=str(v_pl.get("reason_ko") or ""),
            ))

        for d in db_proto_rows:
            mid_db = str(d.get("match_id") or "").strip()
            hm, aw = str(d.get("home_team") or ""), str(d.get("away_team") or "")
            pk_s = str(d.get("prob_pick") or "").strip()
            if not hm or not pk_s or pk_s.upper() == "PASS":
                continue
            rt_db_p = d.get("match_time")
            fid_db_p = d.get("api_fixture_id")
            toks = _canonical_fixture_tokens(
                ledger_id=mid_db, mid=mid_db, fid=fid_db_p, home=hm, away=aw, raw_time=rt_db_p
            )
            if not _register_tokens(pr_seen, toks):
                continue
            lk_p_db = _find_matching_proto_lock(
                proto_locks, ledger_id=mid_db, mid=mid_db, home=hm, away=aw, raw_time=rt_db_p, ts_val=None
            )
            od_guess = float(lk_p_db.get("decimal_odds") or 0.0) if lk_p_db else 0.0
            if od_guess <= 1.0:
                if pk_s in ("일반 승", "단통 승", "승"):
                    od_guess = float(d.get("odd_h") or 0.0)
                elif pk_s in ("일반 무", "단통 무", "무", "일반 무승부", "무승부"):
                    od_guess = float(d.get("odd_d") or 0.0)
                elif pk_s in ("일반 패", "단통 패", "패"):
                    od_guess = float(d.get("odd_a") or 0.0)
            pr_rows.append(_make_row(
                mid=mid_db,
                ledger_id=mid_db,
                fid=fid_db_p,
                league=d.get("league"),
                home=hm,
                away=aw,
                raw_time=rt_db_p or d.get("created_at"),
                ts_val=None,
                pick_text=pk_s,
                odd=od_guess,
                badge=str(lk_p_db.get("stat_badge") or "") if lk_p_db else "",
                reason=str(d.get("ai_note") or ""),
                db_actual_result=d.get("actual_result"),
                db_actual_score=d.get("actual_score"),
            ))

        # --- D. Toto 14 Track (`dd["toto14"]` + `toto14_locks` + Past Rounds SQLite DB, Round + 1~14 Ordered) ---
        t14_rows: List[Dict[str, Any]] = []
        t14_seen: set[str] = set()

        def _format_toto_badge(round_s: str, game_n: int) -> str:
            if round_s and game_n > 0:
                return f"{round_s}회차 · {game_n:02d}경기"
            if game_n > 0:
                return f"{game_n:02d}경기"
            if round_s:
                return f"{round_s}회차"
            return ""

        combined_t14_feed: List[Dict[str, Any]] = [
            t_it for t_it in (dd.get("toto14") or [])
            if isinstance(t_it, dict) and t_it.get("locked_initial_pick") is not False
        ] + [
            t_lk for t_lk in toto14_locks.values()
            if isinstance(t_lk, dict) and _is_valid_engine_entry(t_lk)
        ]

        for t_it in combined_t14_feed:
            if not t_it.get("home") or t_it.get("expected_score") == "-":
                continue
            mid = str(t_it.get("id") or "").strip()
            hm, aw = str(t_it.get("home") or ""), str(t_it.get("away") or "")
            raw_mk = str(t_it.get("multi_pick_label") or t_it.get("primary_mark") or t_it.get("pick") or "").strip()
            if not raw_mk:
                continue
            disp_mk = raw_mk if raw_mk.startswith(("단통", "복수", "일반")) else (f"복수 {raw_mk}" if "+" in raw_mk else f"단통 {raw_mk}")
            rt_t = t_it.get("match_time") or t_it.get("time")
            toks = _canonical_fixture_tokens(
                ledger_id=mid, mid=mid, fid=t_it.get("fixture_id"), home=hm, away=aw, raw_time=rt_t
            )
            if not _register_tokens(t14_seen, toks):
                continue
            r_id_t, g_no_t = _extract_toto14_round_and_game(mid, t_it.get("round_id"), t_it.get("game_no"))
            t14_rows.append(_make_row(
                mid=mid,
                ledger_id=mid,
                fid=t_it.get("fixture_id"),
                league=t_it.get("league") or "승무패14",
                home=hm,
                away=aw,
                raw_time=rt_t,
                ts_val=None,
                pick_text=disp_mk,
                odd=0.0,
                badge=_format_toto_badge(r_id_t, g_no_t),
                reason=str(t_it.get("reason_ko") or ""),
                home_team_id=t_it.get("home_team_id"),
                away_team_id=t_it.get("away_team_id"),
                toto_round_id=r_id_t,
                toto_game_no=g_no_t,
            ))

        for d in db_toto_rows:
            mid_db = str(d.get("match_id") or "").strip()
            hm, aw = str(d.get("home_team") or ""), str(d.get("away_team") or "")
            pk_t = str(d.get("ev_pick") or d.get("prob_pick") or "").strip()
            if not hm or not pk_t:
                continue
            rt_db_t = d.get("match_time")
            toks = _canonical_fixture_tokens(
                ledger_id=mid_db, mid=mid_db, fid=d.get("api_fixture_id"), home=hm, away=aw, raw_time=rt_db_t
            )
            if not _register_tokens(t14_seen, toks):
                continue
            disp_mk = pk_t if pk_t.startswith(("단통", "복수", "일반")) else (f"복수 {pk_t}" if "+" in pk_t else f"단통 {pk_t}")
            r_id_t, g_no_t = _extract_toto14_round_and_game(mid_db)
            t14_rows.append(_make_row(
                mid=mid_db,
                ledger_id=mid_db,
                fid=d.get("api_fixture_id"),
                league=d.get("league") or "승무패14",
                home=hm,
                away=aw,
                raw_time=rt_db_t or d.get("created_at"),
                ts_val=None,
                pick_text=disp_mk,
                odd=0.0,
                badge=_format_toto_badge(r_id_t, g_no_t),
                reason=str(d.get("ai_note") or ""),
                db_actual_result=d.get("actual_result"),
                db_actual_score=d.get("actual_score"),
                toto_round_id=r_id_t,
                toto_game_no=g_no_t,
            ))

        tracks_raw = {
            "manager": mgr_rows,
            "top3": t3_rows,
            "proto": pr_rows,
            "toto14": t14_rows,
        }

        def _toto14_sort_key(row_item: Dict[str, Any]) -> Tuple[int, int, float]:
            r_str = str(row_item.get("_toto_round") or "")
            r_num = int(r_str) if r_str.isdigit() else 0
            g_num = int(row_item.get("_toto_game_no") or 0)
            if r_num > 0 or g_num > 0:
                return (-r_num, g_num if g_num > 0 else 99, -float(row_item.get("_ts") or 0.0))
            return (0, 99, -float(row_item.get("_ts") or 0.0))

        tracks_out: Dict[str, Dict[str, Any]] = {}
        for tk, r_list in tracks_raw.items():
            if tk == "toto14":
                sorted_all = sorted(r_list, key=_toto14_sort_key)
            else:
                sorted_all = sorted(r_list, key=lambda x: float(x.get("_ts") or 0.0), reverse=True)
            tracks_out[tk] = {
                "rows": sorted_all,
                "all_rows_count": len(sorted_all),
                "summary": summarize_ledger_rows(sorted_all),
            }

        visible_tracks = [tk for tk in TRACK_ORDER if (tk != "manager" or max_mgr_rk > 0)]
        return {
            "viewer_role": norm_role,
            "visible_tracks": visible_tracks,
            "tracks": tracks_out,
        }
    finally:
        if rconn is not None:
            try:
                rconn.close()
            except Exception:
                pass


def _si_safe(val: Any) -> Optional[int]:
    try:
        return int(val) if val not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        return None


def _sf_safe(val: Any) -> Optional[float]:
    try:
        fv = float(val)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


def _is_num(val: Any) -> bool:
    try:
        return val is not None and math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# 4. Streamlit Dark-Gold VIP Scorecard Tab Renderer (`render_scorecard_tab`)
# ---------------------------------------------------------------------------
def render_scorecard_tab(
    st_mod: Any,
    *,
    viewer_role: str = "guest",
    dashboard_data: Optional[Dict[str, Any]] = None,
    manager_data: Optional[Dict[str, Any]] = None,
) -> None:
    """Render the complete `채점 노트` tab cleanly inside `app.py` with ZERO percent figures."""
    norm_role = normalize_role(viewer_role)

    st_mod.markdown(
        "<div class='section-intro'><div>"
        "<h2>OFFICIAL LEDGER · 채점 노트</h2>"
        "<p>경기 시작 시점 확정된 공식픽 기준으로 정규 90분 종료 즉시 투명하게 자동 채점됩니다.</p>"
        "</div></div>",
        unsafe_allow_html=True,
    )

    ledger = build_scorecard_ledger(
        viewer_role=norm_role,
        dashboard_data=dashboard_data,
        manager_data=manager_data,
    )
    vis_tracks = ledger["visible_tracks"]
    tracks_map = ledger["tracks"]

    # KPI Summary Cards (Pure Hit/Graded Counts + Average Odds — ZERO percent figures!)
    cols = st_mod.columns(len(vis_tracks))
    for idx, tk in enumerate(vis_tracks):
        title_ko, _ = TRACK_TITLES[tk]
        sm = tracks_map[tk]["summary"]
        graded = sm["graded"]
        hits = sm["hits"]
        main_txt = f"적중 {hits} / {graded}경기" if graded > 0 else f"채점 대기 {sm['pending']}건"
        odd_part = ""
        if sm.get("avg_hit_odd"):
            odd_part = f" · 적중평균 {sm['avg_hit_odd']:.2f}배"
        elif sm.get("avg_odd"):
            odd_part = f" · 평균 {sm['avg_odd']:.2f}배"
        push_part = f" · 적특 {sm['pushes']}건" if sm["pushes"] else ""
        cols[idx].markdown(
            f"<div class='vip-stat-card' style='padding:14px 16px;background:#0B0F19;border:1px solid #1E293B;border-radius:12px;'>"
            f"<div style='color:#94A3B8;font-size:12px;font-weight:700;'>{html.escape(title_ko)}</div>"
            f"<div style='font-size:20px;font-weight:900;color:#F8FAFC;margin:6px 0;'>{html.escape(main_txt)}</div>"
            f"<div style='color:#64748B;font-size:12px;'>미적중 {sm['misses']}건{push_part} · 대기 {sm['pending']}건{html.escape(odd_part)}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    sub_tabs = st_mod.tabs([TRACK_TITLES[tk][0] for tk in vis_tracks])
    for idx, tk in enumerate(vis_tracks):
        with sub_tabs[idx]:
            _, desc_ko = TRACK_TITLES[tk]
            st_mod.caption(desc_ko)
            rows = tracks_map[tk]["rows"]
            flt = st_mod.radio(
                "상태 필터",
                ["all", "done", "wait"],
                horizontal=True,
                key=f"dj_sc_flt_{tk}",
                format_func=lambda v: {"all": "전체 보기", "done": "채점 완료", "wait": "채점 대기"}[v],
            )
            if flt == "done":
                selected = [r for r in rows if r["status_code"] in ("HIT", "MISS", "PUSH", "VOID")]
            elif flt == "wait":
                selected = [r for r in rows if r["status_code"] == "PENDING"]
            else:
                selected = list(rows)

            if not selected:
                st_mod.info("해당 조건의 채점 내역이 없습니다.")
                continue

            days = sorted({r["day_kst"] for r in selected if r.get("day_kst")}, reverse=True)
            if len(days) > 1:
                chosen_day = st_mod.selectbox("날짜 선택", ["전체"] + days, key=f"dj_sc_day_{tk}")
                if chosen_day != "전체":
                    selected = [r for r in selected if r["day_kst"] == chosen_day]

            pages = max(1, (len(selected) + 29) // 30)
            page = st_mod.selectbox("페이지 (30경기 단위)", list(range(1, pages + 1)), key=f"dj_sc_pg_{tk}") if pages > 1 else 1
            chunk = selected[(page - 1) * 30 : page * 30]

            cards_html: List[str] = []
            for r in chunk:
                st_c = r["status_code"]
                is_inplay = bool(st_c == "PENDING" and r.get("live_display"))
                if st_c == "HIT":
                    bd, bg, st_lbl = "#10B981", "rgba(16,185,129,0.15)", "적중 완료"
                elif st_c == "MISS":
                    bd, bg, st_lbl = "#EF4444", "rgba(239,68,68,0.14)", "미적중"
                elif st_c == "PUSH":
                    bd, bg, st_lbl = "#38BDF8", "rgba(56,189,248,0.14)", "적특·환급"
                elif st_c == "VOID":
                    bd, bg, st_lbl = "#94A3B8", "rgba(148,163,184,0.16)", "취소·적특"
                elif is_inplay:
                    bd, bg, st_lbl = "#E5C158", "rgba(212,175,55,0.16)", "진행중 · 대기"
                else:
                    bd, bg, st_lbl = "#F59E0B", "rgba(245,158,11,0.14)", "채점 대기"

                odd_s = f" · {r['odd']:.2f}배" if r["odd"] > 1.0 else ""
                if st_c == "VOID":
                    sc_disp = "일정 취소·연기"
                elif r["score"]:
                    sc_disp = f"스코어 {r['score']}"
                elif r.get("live_display"):
                    sc_disp = r["live_display"]
                else:
                    sc_disp = "스코어 대기"
                sc_color = "#E5C158" if is_inplay else ("#94A3B8" if st_c == "VOID" else "#E2E8F0")
                bdg_extra = (
                    f"<span style='color:#FBBF24;font-size:11.5px;margin-left:8px;'>[{html.escape(r['badge'])}]</span>"
                    if r.get("badge") else ""
                )
                cards_html.append(
                    f"<div style='background:#0B0F19;border:1px solid #1E293B;border-left:4px solid {bd};"
                    f"border-radius:11px;padding:13px 17px;margin-bottom:9px;'>"
                    f"<div style='display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;'>"
                    f"<div><span style='color:#94A3B8;font-size:12px;'>{html.escape(r['league'])} · {html.escape(r['time_kst'])}</span>"
                    f"{bdg_extra}"
                    f"<div style='color:#F8FAFC;font-size:15.5px;font-weight:800;margin-top:2px;'>"
                    f"{html.escape(r['home'])} vs {html.escape(r['away'])}</div></div>"
                    f"<div style='display:flex;align-items:center;gap:8px;'>"
                    f"<span style='color:{sc_color};font-size:13.5px;font-weight:800;background:#111827;"
                    f"border:1px solid #1E293B;padding:4px 10px;border-radius:7px;'>{html.escape(sc_disp)}</span>"
                    f"<span style='background:{bg};color:{bd};border:1px solid {bd};padding:4px 11px;"
                    f"border-radius:999px;font-size:12px;font-weight:900;'>{st_lbl}</span>"
                    f"</div></div>"
                    f"<div style='margin-top:8px;padding-top:8px;border-top:1px solid #1E293B;"
                    f"display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;font-size:12.8px;'>"
                    f"<div><span style='color:#38BDF8;font-weight:800;'>공식픽: {html.escape(r['pick'])}{odd_s}</span></div>"
                    f"<div style='color:#CBD5E1;font-size:12px;'>{html.escape(r['note'])}</div>"
                    f"</div></div>"
                )
            st_mod.markdown("".join(cards_html), unsafe_allow_html=True)
            st_mod.caption(f"총 {len(selected)}경기 중 {(page - 1) * 30 + 1}–{min(page * 30, len(selected))} 표시 · {UNIFIED_ENGINE_LABEL}")
# DJ_V43_EXPORT_READY

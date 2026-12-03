# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Zero-Percent Official Ledger, Postmortem & Scorecard UI Module.

Clean modular replacement (File 7 of 8):
- ZERO percentage (`%`) figures anywhere in KPI cards, pick labels, badges, or postmortem notes.
- 100% compatible with existing `ai_predictions.db`, `api_runtime.db`, `locked_initial_picks.json`,
  `dashboard_data.json`, `manager_investment_picks.json`, `live_scores.json`, and `scorecard_epoch.json`.
- Exact 90-minute regulation grading across all Betman markets:
  * Standard 1X2 (`일반 승 / 무 / 패`)
  * 3-way integer handicaps (`홈 ±1, ±2, ±3 핸디승/무/패`)
  * 2-way fractional handicaps (`홈 ±1.5, ±2.5, ±3.5 핸디승/패`)
  * Multi-line Under/Over (`1.5, 2.5, 3.5, 4.5 언더/오버`)
  * Soccer Toto 14 single (`단통 승`) and swing double (`복수 승+무`) marks.
- Strict tier access control (`admin` -> 10, `premium` -> 2, `tier3` -> 1, `paid/free/guest` -> 0),
  unstarted superseded-lock filtering, real-time in-play score display on pending rows, and verified
  post-match shooting/xG postmortem notes.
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

from collector import grade_pick_label
from config import (
    AI_PREDICTIONS_DB,
    API_RUNTIME_DB,
    KST,
    WORK_DIR,
    connect_sqlite,
)
from market_collector import atomic_write_json, parse_kst_timestamp, read_json_safe
from member_system import (
    ROLE_ADMIN,
    ROLE_PREMIUM,
    ROLE_TIER3,
    get_access_profile,
    normalize_role,
)

SCORECARD_EPOCH_PATH: Path = WORK_DIR / "scorecard_epoch.json"
LOCKED_PICKS_PATH: Path = WORK_DIR / "locked_initial_picks.json"
LIVE_SCORES_PATH: Path = WORK_DIR / "live_scores.json"
DASHBOARD_JSON_PATH: Path = WORK_DIR / "dashboard_data.json"
MANAGER_JSON_PATH: Path = WORK_DIR / "manager_investment_picks.json"

UNIFIED_ENGINE_LABEL: str = "DJ 순수 축구논리 공식픽"
TRACK_ORDER: Tuple[str, ...] = ("manager", "top3", "proto", "toto14")
TRACK_TITLES: Dict[str, Tuple[str, str]] = {
    "manager": ("관리자픽 채점", "언더/오버 제외 · 실전 전술·슈팅·선발·배당흐름 검증 고배당 승부처 정산"),
    "top3": ("오늘의 TOP3 채점", "전 마켓 통합 논리·근거 완결도 최상위 3선 정산"),
    "proto": ("프로토 LIVE 채점", "전 경기 가장 쉬운 정석 타점 · 정규 90분 투명 정산"),
    "toto14": ("승무패 14 채점", "무억제 순수 승·무·패 단통 및 초박빙 복수마킹 정산"),
}


# ---------------------------------------------------------------------------
# 1. Text Sanitizer, Score Parsing, Epoch Management & Postmortem Notes
# ---------------------------------------------------------------------------
def _strip_percent_tokens(text: Any) -> str:
    """Remove any legacy `%` tokens from older DB notes or pre-upgrade lock badges."""
    s = str(text or "").strip()
    if "%" not in s:
        return s
    s = re.sub(r"\s*·?\s*(?:적중확률|실전확률|순수확률\s*1위|확률)\s*[^\]·)]*?\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\(\s*[+-]?\d+(?:\.\d+)?%[^)]*\)", "", s)
    s = re.sub(r"[+-]?\d+(?:\.\d+)?%", "", s)
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s*·\s*·\s*", " · ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" ·-")


def parse_score_pair(raw_score: Any) -> Optional[Tuple[int, int]]:
    s = str(raw_score or "").strip().replace(" ", "")
    if not s or s in ("-", "-:-", "None", "null", "PENDING"):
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


def get_scorecard_epoch(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or SCORECARD_EPOCH_PATH
    doc = read_json_safe(target, {})
    if not isinstance(doc, dict):
        return {"epoch_ts": 0.0, "epoch_kst": ""}
    ep_ts = float(doc.get("epoch_ts") or 0.0)
    ep_kst = str(doc.get("epoch_kst") or "")
    if ep_ts > 0 and not ep_kst:
        ep_kst = datetime.fromtimestamp(ep_ts, tz=KST).strftime("%Y-%m-%d %H:%M:%S")
    return {"epoch_ts": ep_ts, "epoch_kst": ep_kst}


def set_scorecard_epoch(epoch_ts: Optional[float] = None, path: Optional[Path] = None) -> Dict[str, Any]:
    """Set or clear (`epoch_ts=0.0`) the display baseline timestamp without deleting DB rows."""
    target = path or SCORECARD_EPOCH_PATH
    ts = float(time.time() if epoch_ts is None else epoch_ts)
    kst_str = datetime.fromtimestamp(ts, tz=KST).strftime("%Y-%m-%d %H:%M:%S") if ts > 0 else ""
    payload = {"epoch_ts": round(ts, 3), "epoch_kst": kst_str}
    atomic_write_json(target, payload)
    return payload


def settle_pick_status(pick_text: Optional[str], score_str: Optional[str]) -> Tuple[Optional[bool], str]:
    """Return `(hit_bool_or_None, status_code)` where `status_code` is `HIT`, `MISS`, `PUSH`, or `PENDING`."""
    pair = parse_score_pair(score_str)
    if pair is None:
        return None, "PENDING"
    hg, ag = pair
    s = str(pick_text or "").strip()
    if not s or s.upper() in ("PASS", "PENDING", "-"):
        return None, "PENDING"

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
    return None, "PENDING"


def _load_postmatch_stats_brief(
    fixture_id: Optional[int],
    runtime_conn: Optional[sqlite3.Connection],
) -> str:
    """Read cached post-match official shots on target / xG if present (zero network calls, zero fake 0.00)."""
    fid = int(fixture_id or 0)
    if fid <= 0 or runtime_conn is None:
        return ""
    try:
        row = runtime_conn.execute(
            "SELECT cache_value FROM general_cache WHERE cache_key = ? LIMIT 1",
            (f"completed_fixture_stats_v1_{fid}",),
        ).fetchone()
        if not row or not row[0]:
            return ""
        arr = json.loads(row[0])
        if not isinstance(arr, list) or len(arr) < 2:
            return ""
        sot: List[str] = []
        xg: List[str] = []
        for t_entry in arr[:2]:
            st_map = {
                str(it.get("type") or "").strip().casefold(): it.get("value")
                for it in (t_entry.get("statistics") or [])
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
) -> str:
    """Generate factual, human-readable 90-minute settlement note in Korean (zero `%`)."""
    pair = parse_score_pair(score_str)
    if pair is None or status_code == "PENDING":
        return "경기 종료 후 정규 90분 스코어 기준 자동 정산됩니다."

    hg, ag = pair
    diff = hg - ag
    tot = hg + ag
    tail = f" ({stats_brief})" if stats_brief else ""

    if status_code == "PUSH":
        return f"정규 90분 {hg}:{ag} (합계 {tot}골) 기준선 일치 적특·환급{tail}"

    if status_code == "HIT":
        if "핸디" in pick_text:
            return f"정규 90분 {hg}:{ag} ({diff:+d}골차) → [{pick_text}] 기준 통과 적중{tail}"
        if "오버" in pick_text or "언더" in pick_text:
            return f"정규 90분 {hg}:{ag} (합계 {tot}골) → [{pick_text}] 적중{tail}"
        return f"정규 90분 {hg}:{ag} → [{pick_text}] 정방향 적중{tail}"

    # MISS explanation
    m_hc = re.search(r"([+-]?\d+(?:\.\d+)?)\s*핸디\s*(승|무|패)", pick_text)
    if m_hc:
        hc = float(m_hc.group(1))
        oc = m_hc.group(2)
        adj = (hg + hc) - ag
        if abs(hc - round(hc)) < 1e-9 and abs(adj) < 1e-9 and oc != "무":
            return f"정규 90분 {hg}:{ag} → 핸디 반영 동률(핸디무 구간)로 [{pick_text}] 미적중{tail}"
        return f"정규 90분 {hg}:{ag} (핸디 반영 {adj:+.1f}) → [{pick_text}] 기준 이탈{tail}"
    if "오버" in pick_text or "언더" in pick_text:
        return f"정규 90분 {hg}:{ag} (합계 {tot}골) → [{pick_text}] 기준 이탈{tail}"
    return f"정규 90분 {hg}:{ag} 종료 → [{pick_text}] 미적중{tail}"


# ---------------------------------------------------------------------------
# 2. Summary Metrics Calculator (Counts, Hit Odds Average & Net Units — Zero `%`)
# ---------------------------------------------------------------------------
def summarize_ledger_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    graded = 0
    hits = 0
    misses = 0
    pushes = 0
    pending = 0
    odds_samples: List[float] = []
    hit_odds_samples: List[float] = []
    staked_units = 0
    returned_units = 0.0

    for r in rows:
        st_code = r.get("status_code")
        od = float(r.get("odd") or 0.0)
        if st_code == "HIT":
            graded += 1
            hits += 1
            if od > 1.0:
                odds_samples.append(od)
                hit_odds_samples.append(od)
                staked_units += 1
                returned_units += od
        elif st_code == "MISS":
            graded += 1
            misses += 1
            if od > 1.0:
                odds_samples.append(od)
                staked_units += 1
        elif st_code == "PUSH":
            pushes += 1
        else:
            pending += 1

    avg_odd = round(sum(odds_samples) / len(odds_samples), 2) if odds_samples else None
    avg_hit_odd = round(sum(hit_odds_samples) / len(hit_odds_samples), 2) if hit_odds_samples else None
    net_units = round(returned_units - staked_units, 2) if staked_units > 0 else None

    return {
        "total": len(rows),
        "graded": graded,
        "hits": hits,
        "misses": misses,
        "pushes": pushes,
        "pending": pending,
        "avg_odd": avg_odd,
        "avg_hit_odd": avg_hit_odd,
        "returned_units": round(returned_units, 2) if staked_units > 0 else None,
        "net_units": net_units,
    }


# ---------------------------------------------------------------------------
# 3. Unified 4-Track Ledger Builder (`manager`, `top3`, `proto`, `toto14`)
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
    return True


def build_scorecard_ledger(
    *,
    viewer_role: str = "guest",
    dashboard_data: Optional[Dict[str, Any]] = None,
    manager_data: Optional[Dict[str, Any]] = None,
    predictions_db: Optional[Path] = None,
    runtime_db: Optional[Path] = None,
    locks_path: Optional[Path] = None,
    live_scores_path: Optional[Path] = None,
    epoch_path: Optional[Path] = None,
    apply_epoch: bool = True,
) -> Dict[str, Any]:
    """Assemble role-filtered, deduplicated, zero-`%` grading ledgers across all 4 tracks."""
    norm_role = normalize_role(viewer_role)
    now_ts = time.time()
    dd = dashboard_data if isinstance(dashboard_data, dict) else (read_json_safe(DASHBOARD_JSON_PATH, {}) or {})
    mb = manager_data if isinstance(manager_data, dict) else (read_json_safe(MANAGER_JSON_PATH, {}) or {})
    lk = read_json_safe(locks_path or LOCKED_PICKS_PATH, {}) or {}
    ls_doc = read_json_safe(live_scores_path or LIVE_SCORES_PATH, {}) or {}
    ep_info = get_scorecard_epoch(epoch_path)
    ep_ts = float(ep_info["epoch_ts"]) if apply_epoch else 0.0

    pr_db = Path(predictions_db) if predictions_db else AI_PREDICTIONS_DB
    rt_db = Path(runtime_db) if runtime_db else API_RUNTIME_DB

    # 1) Map all known final 90m scores & active in-play live scores by `match_id` and `fixture_id`
    score_map: Dict[str, str] = {}
    live_inplay_map: Dict[str, str] = {}
    db_proto_rows: List[Dict[str, Any]] = []
    db_toto_rows: List[Dict[str, Any]] = []

    if isinstance(ls_doc, dict):
        for k_ls, v_ls in ls_doc.items():
            if not isinstance(v_ls, dict):
                continue
            if v_ls.get("final") is True:
                sc_raw = v_ls.get("regulation_score") or v_ls.get("score")
                if parse_score_pair(sc_raw):
                    sc_clean = str(sc_raw).replace(" ", "")
                    score_map[str(k_ls)] = sc_clean
                    if v_ls.get("fixture_id"):
                        score_map[str(v_ls["fixture_id"])] = sc_clean
            elif v_ls.get("is_live") and v_ls.get("score"):
                sc_live = str(v_ls["score"]).replace(" ", "")
                el = v_ls.get("elapsed")
                st_sh = str(v_ls.get("status") or "LIVE").upper()
                lv_tag = f"LIVE {sc_live} ({'HT' if st_sh == 'HT' else f'{el}분' if el else st_sh})"
                live_inplay_map[str(k_ls)] = lv_tag
                if v_ls.get("fixture_id"):
                    live_inplay_map[str(v_ls["fixture_id"])] = lv_tag

    if pr_db.is_file():
        try:
            with connect_sqlite(pr_db, readonly=True) as pconn:
                for r in pconn.execute(
                    "SELECT * FROM predictions ORDER BY id DESC LIMIT 600"
                ).fetchall():
                    d = dict(r)
                    mid = str(d.get("match_id") or "").strip()
                    if not mid or mid.startswith("WORLD_"):
                        continue
                    fid = str(d.get("api_fixture_id") or "").strip()
                    sc_raw = str(d.get("actual_score") or "").strip().replace(" ", "")
                    if str(d.get("actual_result") or "").upper() == "FINISHED" and parse_score_pair(sc_raw):
                        score_map.setdefault(mid, sc_raw)
                        if fid and fid != "0":
                            score_map.setdefault(fid, sc_raw)
                    if int(d.get("is_toto14") or 0) == 1:
                        db_toto_rows.append(d)
                    else:
                        db_proto_rows.append(d)
        except Exception:
            pass

    rconn: Optional[sqlite3.Connection] = None
    if rt_db.is_file():
        try:
            rconn = connect_sqlite(rt_db, readonly=True)
        except Exception:
            rconn = None

    try:
        def _lookup_score(mid: Any, fid: Any) -> str:
            ms = str(mid or "").strip()
            fs = str(fid or "").strip()
            if ms and ms in score_map:
                return score_map[ms]
            if fs and fs != "0" and fs in score_map:
                return score_map[fs]
            return ""

        def _lookup_live(mid: Any, fid: Any) -> str:
            ms = str(mid or "").strip()
            fs = str(fid or "").strip()
            if ms and ms in live_inplay_map:
                return live_inplay_map[ms]
            if fs and fs != "0" and fs in live_inplay_map:
                return live_inplay_map[fs]
            return ""

        def _make_row(
            *,
            mid: Any,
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
        ) -> Dict[str, Any]:
            pk_s = str(pick_text or "").strip()
            sc_s = _lookup_score(mid, fid)
            lv_s = "" if sc_s else _lookup_live(mid, fid)
            hit_b, st_code = settle_pick_status(pk_s, sc_s)
            kts = ts_val if (ts_val and ts_val > 1_000_000_000) else parse_kst_timestamp(raw_time)
            st_brief = _load_postmatch_stats_brief(_si_safe(fid), rconn) if st_code in ("HIT", "MISS", "PUSH") else ""
            clean_reason = _strip_percent_tokens(reason)
            clean_badge = _strip_percent_tokens(badge)
            pm_note = (
                build_postmortem_note(pk_s, sc_s, st_code, stats_brief=st_brief)
                if st_code != "PENDING"
                else (clean_reason or "경기 종료 후 정규 90분 스코어 기준 자동 정산")
            )
            od_f = float(odd or 0.0) if _is_num(odd) else 0.0
            return {
                "match_id": str(mid or ""),
                "fixture_id": _si_safe(fid),
                "league": str(league or "축구"),
                "home": str(home or ""),
                "away": str(away or ""),
                "time_kst": format_kst_display(raw_time, kts),
                "day_kst": datetime.fromtimestamp(kts, tz=KST).strftime("%Y-%m-%d") if kts else "날짜 미상",
                "_ts": kts or 0.0,
                "pick": pk_s,
                "odd": round(od_f, 2) if od_f > 1.0 else 0.0,
                "score": sc_s,
                "live_display": lv_s,
                "hit": hit_b,
                "status_code": st_code,
                "badge": clean_badge,
                "note": pm_note,
            }

        proto_locks = lk.get("proto_locks") if isinstance(lk.get("proto_locks"), dict) else {}
        mgr_locks = lk.get("manager_locks") if isinstance(lk.get("manager_locks"), dict) else {}
        top3_locks = lk.get("top3_locks") if isinstance(lk.get("top3_locks"), dict) else {}

        # --- A. Manager Track (Role-Filtered; Unstarted Superseded Locks Excluded) ---
        max_mgr_rk = _allowed_manager_rank(norm_role)
        mgr_rows: List[Dict[str, Any]] = []
        mgr_seen: set[str] = set()
        if max_mgr_rk > 0:
            cur_slate = mb.get("owner_private_slate") or mb.get("manager_analyst_picks") or dd.get("manager_analyst_picks") or []
            active_mgr_mids = {str(x.get("match_id") or x.get("id") or "") for x in cur_slate if isinstance(x, dict)}
            combined_mgr: List[Tuple[bool, Dict[str, Any]]] = [(True, x) for x in cur_slate if isinstance(x, dict)] + [
                (False, x) for x in reversed(list(mgr_locks.values())) if isinstance(x, dict)
            ]
            for from_active_slate, m_it in combined_mgr:
                rk = int(m_it.get("owner_rank") or m_it.get("rank") or 99)
                if rk > max_mgr_rk:
                    continue
                mid = str(m_it.get("match_id") or m_it.get("id") or "")
                hm, aw = str(m_it.get("home") or ""), str(m_it.get("away") or "")
                pk_s = str(m_it.get("raw_pick") or m_it.get("label") or "").strip()
                ukey = mid or f"{hm}_{aw}"
                if not hm or not pk_s or ukey in mgr_seen:
                    continue
                ts_m = _sf_safe(m_it.get("kickoff_timestamp") or m_it.get("kickoff_ts"))
                rt_m = m_it.get("match_time") or m_it.get("kickoff_at") or m_it.get("locked_at")
                # Ignore unstarted locks that are NOT in the current active slate (revised/cancelled pre-kickoff)
                if not from_active_slate and mid not in active_mgr_mids and not _is_started_ts(ts_m, rt_m, now_ts) and not _lookup_score(mid, m_it.get("fixture_id")):
                    continue
                mgr_seen.add(ukey)
                mgr_rows.append(_make_row(
                    mid=mid,
                    fid=m_it.get("fixture_id"),
                    league=m_it.get("league") or m_it.get("competition"),
                    home=hm,
                    away=aw,
                    raw_time=rt_m,
                    ts_val=ts_m,
                    pick_text=pk_s,
                    odd=m_it.get("odd") or m_it.get("decimal_odds"),
                    badge=str(m_it.get("role_ko") or m_it.get("stat_badge") or f"PICK #{rk:02d}"),
                    reason=str(m_it.get("reason") or m_it.get("reason_ko") or ""),
                ))

        # --- B. TOP 3 Track ---
        t3_rows: List[Dict[str, Any]] = []
        t3_seen: set[str] = set()
        cur_t3 = [x for x in (dd.get("top3") or []) if isinstance(x, dict)]
        active_t3_mids = {str(x.get("id") or x.get("match_id") or "") for x in cur_t3}
        combined_t3: List[Tuple[bool, Dict[str, Any]]] = [(True, x) for x in cur_t3] + [
            (False, x) for x in reversed(list(top3_locks.values())) if isinstance(x, dict)
        ]
        for from_active_t3, c in combined_t3:
            mid = str(c.get("id") or c.get("match_id") or "")
            hm, aw = str(c.get("home") or ""), str(c.get("away") or "")
            pk_s = str(c.get("prob_pick") or c.get("raw_pick") or c.get("label") or "").strip()
            ukey = mid or f"{hm}_{aw}"
            if not hm or not pk_s or pk_s.upper() == "PASS" or ukey in t3_seen:
                continue
            ts_c = _sf_safe(c.get("kickoff_ts") or c.get("kickoff_timestamp"))
            rt_c = c.get("match_time") or c.get("time") or c.get("locked_at")
            if not from_active_t3 and mid not in active_t3_mids and not _is_started_ts(ts_c, rt_c, now_ts) and not _lookup_score(mid, c.get("api_fixture_id") or c.get("fixture_id")):
                continue
            t3_seen.add(ukey)
            t3_rows.append(_make_row(
                mid=mid,
                fid=c.get("api_fixture_id") or c.get("fixture_id"),
                league=c.get("league") or c.get("competition"),
                home=hm,
                away=aw,
                raw_time=rt_c,
                ts_val=ts_c,
                pick_text=pk_s,
                odd=c.get("prob_odd") or c.get("odd") or c.get("decimal_odds"),
                badge=f"TOP #{c.get('top3_rank') or c.get('top_rank') or ''}".strip(),
                reason=str(c.get("reason") or ""),
            ))

        # --- C. Proto LIVE Track ---
        pr_rows: List[Dict[str, Any]] = []
        pr_seen: set[str] = set()
        for c in (dd.get("proto") or []):
            if not isinstance(c, dict):
                continue
            mid = str(c.get("id") or c.get("match_id") or "")
            hm, aw = str(c.get("home") or ""), str(c.get("away") or "")
            ts_c = _sf_safe(c.get("kickoff_ts"))
            rt_c = c.get("match_time") or c.get("time")
            started_c = _is_started_ts(ts_c, rt_c, now_ts)
            lk_p = proto_locks.get(mid) if isinstance(proto_locks.get(mid), dict) else {}

            # Started match -> frozen lock wins; upcoming match -> latest pre-kickoff pick wins!
            if started_c and lk_p:
                pk_s = str(lk_p.get("raw_pick") or lk_p.get("label") or c.get("prob_pick") or c.get("pick") or "").strip()
                odd_c = lk_p.get("decimal_odds") or c.get("prob_odd") or c.get("odd")
            else:
                pk_s = str(c.get("prob_pick") or c.get("pick") or lk_p.get("raw_pick") or "").strip()
                odd_c = c.get("prob_odd") or c.get("odd") or lk_p.get("decimal_odds")

            if not hm or not pk_s or pk_s.upper() == "PASS" or mid in pr_seen:
                continue
            pr_seen.add(mid)
            pr_rows.append(_make_row(
                mid=mid,
                fid=c.get("api_fixture_id") or c.get("fixture_id"),
                league=c.get("league"),
                home=hm,
                away=aw,
                raw_time=rt_c,
                ts_val=ts_c,
                pick_text=pk_s,
                odd=odd_c,
                badge=str(c.get("stat_badge") or ""),
                reason=str(c.get("reason") or ""),
            ))

        for k_pl, v_pl in reversed(list(proto_locks.items())):
            if not isinstance(v_pl, dict):
                continue
            mid = str(v_pl.get("match_id") or k_pl or "")
            hm, aw = str(v_pl.get("home") or ""), str(v_pl.get("away") or "")
            pk_s = str(v_pl.get("raw_pick") or v_pl.get("label") or "").strip()
            if not hm or not pk_s or pk_s.upper() == "PASS" or mid in pr_seen:
                continue
            ts_pl = _sf_safe(v_pl.get("kickoff_ts") or v_pl.get("kickoff_timestamp"))
            rt_pl = v_pl.get("match_time") or v_pl.get("locked_at")
            if not _is_started_ts(ts_pl, rt_pl, now_ts) and not _lookup_score(mid, v_pl.get("fixture_id")):
                continue
            pr_seen.add(mid)
            pr_rows.append(_make_row(
                mid=mid,
                fid=v_pl.get("fixture_id"),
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
            mid = str(d.get("match_id") or "")
            hm, aw = str(d.get("home_team") or ""), str(d.get("away_team") or "")
            pk_s = str(d.get("prob_pick") or "").strip()
            if not hm or not pk_s or pk_s.upper() == "PASS" or mid in pr_seen:
                continue
            pr_seen.add(mid)
            od_guess = 0.0
            if pk_s == "일반 승":
                od_guess = float(d.get("odd_h") or 0.0)
            elif pk_s == "일반 무":
                od_guess = float(d.get("odd_d") or 0.0)
            elif pk_s == "일반 패":
                od_guess = float(d.get("odd_a") or 0.0)
            pr_rows.append(_make_row(
                mid=mid,
                fid=d.get("api_fixture_id"),
                league=d.get("league"),
                home=hm,
                away=aw,
                raw_time=d.get("match_time") or d.get("created_at"),
                ts_val=None,
                pick_text=pk_s,
                odd=od_guess,
                reason=str(d.get("ai_note") or ""),
            ))

        # --- D. Toto 14 Track ---
        t14_rows: List[Dict[str, Any]] = []
        t14_seen: set[str] = set()
        for t_it in (dd.get("toto14") or []):
            if not isinstance(t_it, dict) or not t_it.get("home"):
                continue
            mid = str(t_it.get("id") or "")
            hm, aw = str(t_it.get("home") or ""), str(t_it.get("away") or "")
            raw_mk = str(t_it.get("multi_pick_label") or t_it.get("primary_mark") or t_it.get("pick") or "").strip()
            if not raw_mk:
                continue
            disp_mk = raw_mk if raw_mk.startswith(("단통", "복수", "일반")) else (f"복수 {raw_mk}" if "+" in raw_mk else f"단통 {raw_mk}")
            pair_sig = f"{hm}__{aw}__{str(t_it.get('time') or '')[:10]}"
            t14_seen.update([mid, f"TOTO14_{mid}", pair_sig])
            t14_rows.append(_make_row(
                mid=mid,
                fid=t_it.get("fixture_id"),
                league=t_it.get("league") or "승무패14",
                home=hm,
                away=aw,
                raw_time=t_it.get("time"),
                ts_val=None,
                pick_text=disp_mk,
                odd=0.0,
                badge=f"{t_it.get('game_no') or ''}경기".strip(),
                reason=str(t_it.get("reason_ko") or ""),
            ))

        for d in db_toto_rows:
            mid = str(d.get("match_id") or "")
            hm, aw = str(d.get("home_team") or ""), str(d.get("away_team") or "")
            pk_t = str(d.get("ev_pick") or d.get("prob_pick") or "").strip()
            pair_sig = f"{hm}__{aw}__{str(d.get('match_time') or '')[:10]}"
            if not hm or not pk_t or mid in t14_seen or pair_sig in t14_seen:
                continue
            t14_seen.update([mid, pair_sig])
            disp_mk = pk_t if pk_t.startswith(("단통", "복수", "일반")) else (f"복수 {pk_t}" if "+" in pk_t else f"단통 {pk_t}")
            t14_rows.append(_make_row(
                mid=mid,
                fid=d.get("api_fixture_id"),
                league=d.get("league") or "승무패14",
                home=hm,
                away=aw,
                raw_time=d.get("match_time") or d.get("created_at"),
                ts_val=None,
                pick_text=disp_mk,
                odd=0.0,
                reason=str(d.get("ai_note") or ""),
            ))

        tracks_raw = {
            "manager": mgr_rows,
            "top3": t3_rows,
            "proto": pr_rows,
            "toto14": t14_rows,
        }

        tracks_out: Dict[str, Dict[str, Any]] = {}
        for tk, r_list in tracks_raw.items():
            sorted_all = sorted(r_list, key=lambda x: float(x.get("_ts") or 0.0), reverse=True)
            filtered = [r for r in sorted_all if float(r.get("_ts") or 0.0) >= ep_ts] if ep_ts > 0 else sorted_all
            tracks_out[tk] = {
                "rows": filtered,
                "all_rows_count": len(sorted_all),
                "summary": summarize_ledger_rows(filtered),
            }

        visible_tracks = [tk for tk in TRACK_ORDER if (tk != "manager" or max_mgr_rk > 0)]
        return {
            "viewer_role": norm_role,
            "epoch": ep_info,
            "epoch_applied": bool(ep_ts > 0),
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
    """Render the complete `채점 노트` tab cleanly inside `app.py` with ZERO `%` figures."""
    norm_role = normalize_role(viewer_role)
    ep_doc = get_scorecard_epoch()
    has_epoch = float(ep_doc.get("epoch_ts") or 0.0) > 0.0

    st_mod.markdown(
        "<div class='section-intro'><div>"
        "<h2>OFFICIAL LEDGER · 채점 노트</h2>"
        "<p>경기 시작 시점 확정된 공식픽 기준으로 정규 90분 종료 즉시 투명하게 자동 채점됩니다.</p>"
        "</div></div>",
        unsafe_allow_html=True,
    )

    use_epoch = True
    if has_epoch:
        scope_choice = st_mod.radio(
            "집계 범위",
            ["현재 시즌 기준점 이후", "전체 누적 원장"],
            horizontal=True,
            key="dj_sc_scope_mode",
        )
        use_epoch = scope_choice.startswith("현재")

    if norm_role == ROLE_ADMIN:
        with st_mod.expander("⚙️ 관리자 전용 · 채점 시즌 기준점(Epoch) 설정", expanded=False):
            cur_ep_txt = ep_doc.get("epoch_kst") or "미설정 (전체 기록 표시 중)"
            st_mod.caption(f"현재 기준 시각: {cur_ep_txt} (과거 DB 데이터는 삭제되지 않고 화면 집계 시점만 조절됩니다)")
            c1, c2 = st_mod.columns(2)
            if c1.button("현재 시각부터 새 시즌 집계 시작", key="dj_sc_set_epoch", use_container_width=True):
                set_scorecard_epoch(time.time())
                st_mod.success("현재 시각으로 채점 기준점이 갱신되었습니다.")
                st_mod.rerun()
            if c2.button("기준점 해제 (전체 누적 보기)", key="dj_sc_clear_epoch", use_container_width=True):
                set_scorecard_epoch(0.0)
                st_mod.success("시즌 기준점이 해제되었습니다.")
                st_mod.rerun()

    ledger = build_scorecard_ledger(
        viewer_role=norm_role,
        dashboard_data=dashboard_data,
        manager_data=manager_data,
        apply_epoch=use_epoch,
    )
    vis_tracks = ledger["visible_tracks"]
    tracks_map = ledger["tracks"]

    # KPI Summary Cards (Pure Hit/Graded Counts + Average Odds — ZERO `%`)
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
                selected = [r for r in rows if r["status_code"] in ("HIT", "MISS", "PUSH")]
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
                elif is_inplay:
                    bd, bg, st_lbl = "#E5C158", "rgba(212,175,55,0.16)", "진행중 · 대기"
                else:
                    bd, bg, st_lbl = "#F59E0B", "rgba(245,158,11,0.14)", "채점 대기"

                odd_s = f" · {r['odd']:.2f}배" if r["odd"] > 1.0 else ""
                sc_disp = (
                    f"스코어 {r['score']}"
                    if r["score"]
                    else (r["live_display"] if r.get("live_display") else "스코어 대기")
                )
                sc_color = "#E5C158" if is_inplay else "#E2E8F0"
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

# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — 5-Stage Pure Football Causal Reasoning & Score-Grain Brain.

Clean modular replacement (File 4 of 8 — v22 Clean Slate):
- ZERO percentage symbols, probability numbers, or probability bars anywhere.
- ZERO `probability * odds` (EV) formulas, ZERO public `vote` fallbacks, ZERO minimum/maximum odds cutoffs,
  ZERO arbitrary indicator-count hurdles, ZERO conviction-score cutoffs, ZERO 6-ticket mesh, and ZERO sub-picks.
- 100% Data Utilization across all 8 real-world football domains extracted by `stats_extractor.py`
  and `market_collector.py` (including GK saves, shot blocks, pass accuracy, European 3-way & Asian 2-way
  handicap flows, formation shifts, new manager bounce, H2H rematches, rest/lookahead, and Confirmed XI rotations).
- Reasons every match through the strict 5-Stage Causal Chain:
  Stage 1: Match Context & Motivation Decoding (Competition gap, venue extremes, table urgency, rest/lookahead)
  Stage 2: Confirmed XI Rotation & Tactical Style Matchup (Unilateral/bilateral rotation, 4-style pitch clash)
  Stage 3: Attacking Shot Quality vs Defensive Suppression & Counter-Resistance -> Concrete Score Grain
  Stage 4: Betman Line Design Intent & Overseas Multi-Market Odds Flow Verification
  Stage 5: Honest Target Locking Matched to Score Grain + Cohesive Korean Causal Narrative
"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board

ENGINE_VERSION: str = "dj_pure_football_logic_v22"
MAX_GOALS_GRID: int = 8  # 0..8 goals per team


# ---------------------------------------------------------------------------
# 1. Score-Distribution Primitives (Internal Score-Grain Calibration)
# ---------------------------------------------------------------------------
def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def _nb_pmf(k: int, mu: float, dispersion_r: float) -> float:
    """Negative-Binomial PMF modeling realistic multi-goal right tails (`Var = mu + mu^2 / r`)."""
    if mu <= 1e-6:
        return 1.0 if k == 0 else 0.0
    if dispersion_r >= 200.0:
        return math.exp(-mu) * (mu ** k) / math.factorial(k)
    r = max(1.2, dispersion_r)
    p = r / (r + mu)
    log_c = math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
    return math.exp(log_c + r * math.log(p) + k * math.log(1.0 - p))


def build_score_matrix(
    lambda_home: float,
    mu_away: float,
    *,
    rho: float = -0.04,
    disp_home: float = 12.0,
    disp_away: float = 12.0,
) -> List[List[float]]:
    """Build normalized `(0..8) x (0..8)` score grid with Dixon-Coles low-score correlation & NB dispersion."""
    lam = _clamp(lambda_home, 0.18, 4.85)
    mu = _clamp(mu_away, 0.15, 4.65)
    r_corr = _clamp(rho, -0.18, 0.16)

    ph = [_nb_pmf(g, lam, disp_home) for g in range(MAX_GOALS_GRID + 1)]
    pa = [_nb_pmf(g, mu, disp_away) for g in range(MAX_GOALS_GRID + 1)]

    mat: List[List[float]] = []
    total_mass = 0.0
    for h in range(MAX_GOALS_GRID + 1):
        row: List[float] = []
        for a in range(MAX_GOALS_GRID + 1):
            base = ph[h] * pa[a]
            tau = 1.0
            if h == 0 and a == 0:
                tau = 1.0 - (lam * mu * r_corr)
            elif h == 0 and a == 1:
                tau = 1.0 + (lam * r_corr)
            elif h == 1 and a == 0:
                tau = 1.0 + (mu * r_corr)
            elif h == 1 and a == 1:
                tau = 1.0 - r_corr
            val = max(0.0, base * max(0.25, tau))
            row.append(val)
            total_mass += val
        mat.append(row)

    if total_mass > 0.0:
        for h in range(MAX_GOALS_GRID + 1):
            for a in range(MAX_GOALS_GRID + 1):
                mat[h][a] /= total_mass
    return mat


def option_settlement_share(opt: Dict[str, Any], matrix: List[List[float]]) -> float:
    """Internal score-grid coverage share (`0.0 ~ 1.0`) of a Betman option (`1x2`, `±handicap`, `totals`)."""
    mk = str(opt.get("market_key") or "").lower()
    sd = str(opt.get("selection_side") or "").lower()
    ln = float(opt["line"]) if opt.get("line") is not None else 0.0

    mass = 0.0
    for h in range(len(matrix)):
        for a in range(len(matrix[h])):
            p = matrix[h][a]
            if mk == "1x2":
                if (sd == "home" and h > a) or (sd == "draw" and h == a) or (sd == "away" and h < a):
                    mass += p
            elif mk == "handicap":
                diff = (h + ln) - a
                if sd == "home" and diff > 1e-9:
                    mass += p
                elif sd == "away" and diff < -1e-9:
                    mass += p
                elif sd == "draw" and abs(diff) <= 1e-9:
                    mass += p
            elif mk == "totals":
                tot = h + a
                if sd == "over" and (tot - ln) > 1e-9:
                    mass += p
                elif sd == "under" and (ln - tot) > 1e-9:
                    mass += p
    return round(_clamp(mass, 0.001, 0.995), 4)


def summarize_matrix(matrix: List[List[float]]) -> Dict[str, Any]:
    s_home = s_draw = s_away = 0.0
    scores: List[Tuple[float, int, int]] = []
    margin_shares: Dict[str, float] = {
        "home_1": 0.0, "home_2plus": 0.0, "home_3plus": 0.0, "home_4plus": 0.0,
        "away_1": 0.0, "away_2plus": 0.0, "away_3plus": 0.0, "away_4plus": 0.0,
        "shutout_home_win": 0.0, "shutout_away_win": 0.0,
        "contested_home_win": 0.0, "contested_away_win": 0.0,
    }
    btts_share = 0.0
    for h in range(len(matrix)):
        for a in range(len(matrix[h])):
            p = matrix[h][a]
            scores.append((p, h, a))
            if h > 0 and a > 0:
                btts_share += p
            diff = h - a
            if diff > 0:
                s_home += p
                if a == 0:
                    margin_shares["shutout_home_win"] += p
                else:
                    margin_shares["contested_home_win"] += p
                if diff == 1:
                    margin_shares["home_1"] += p
                if diff >= 2:
                    margin_shares["home_2plus"] += p
                if diff >= 3:
                    margin_shares["home_3plus"] += p
                if diff >= 4:
                    margin_shares["home_4plus"] += p
            elif diff < 0:
                s_away += p
                ad = -diff
                if h == 0:
                    margin_shares["shutout_away_win"] += p
                else:
                    margin_shares["contested_away_win"] += p
                if ad == 1:
                    margin_shares["away_1"] += p
                if ad >= 2:
                    margin_shares["away_2plus"] += p
                if ad >= 3:
                    margin_shares["away_3plus"] += p
                if ad >= 4:
                    margin_shares["away_4plus"] += p
            else:
                s_draw += p

    scores.sort(key=lambda x: x[0], reverse=True)
    top_scores = [{"score": f"{h}:{a}", "pair": (h, a), "share": round(p, 4)} for p, h, a in scores[:8]]

    exp_score = top_scores[0]["score"] if top_scores else "1:1"
    if s_home >= s_away + 0.11 and s_home >= s_draw + 0.10:
        hw_scores = [s["score"] for s in top_scores if s["pair"][0] > s["pair"][1]]
        if hw_scores:
            exp_score = hw_scores[0]
    elif s_away >= s_home + 0.10 and s_away >= s_draw + 0.10:
        aw_scores = [s["score"] for s in top_scores if s["pair"][0] < s["pair"][1]]
        if aw_scores:
            exp_score = aw_scores[0]

    return {
        "share_1x2": {"home": round(s_home, 4), "draw": round(s_draw, 4), "away": round(s_away, 4)},
        "prob_1x2": {"home": round(s_home, 4), "draw": round(s_draw, 4), "away": round(s_away, 4)},
        "btts_share": round(btts_share, 4),
        "margin_shares": {k: round(v, 4) for k, v in margin_shares.items()},
        "top_scores": top_scores[:6],
        "all_ranked_scores": [(h, a, round(p, 4)) for p, h, a in scores[:20]],
        "expected_score": exp_score,
    }


def _matching_score_flow_str(opt: Dict[str, Any], mat_sum: Dict[str, Any], limit: int = 2) -> str:
    """Return top `limit` concrete scorelines (e.g. `2:1 / 1:0` or `3:0 / 2:0`) matching `opt`."""
    mk = str(opt.get("market_key") or "").lower()
    sd = str(opt.get("selection_side") or "").lower()
    ln = float(opt["line"]) if opt.get("line") is not None else 0.0
    matched: List[str] = []
    for h, a, _ in (mat_sum.get("all_ranked_scores") or []):
        ok = False
        if mk == "1x2":
            ok = (sd == "home" and h > a) or (sd == "draw" and h == a) or (sd == "away" and h < a)
        elif mk == "handicap":
            diff = (h + ln) - a
            ok = (sd == "home" and diff > 1e-9) or (sd == "away" and diff < -1e-9) or (sd == "draw" and abs(diff) <= 1e-9)
        elif mk == "totals":
            tot = h + a
            ok = (sd == "over" and tot > ln + 1e-9) or (sd == "under" and tot < ln - 1e-9)
        if ok:
            matched.append(f"{h}:{a}")
            if len(matched) >= limit:
                break
    return "·".join(matched) if matched else (mat_sum.get("expected_score") or "1:0")


def _dedup_keep_order(items: Sequence[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


# ---------------------------------------------------------------------------
# 2. 5-Stage Pure Football Causal Synthesis & Score-Grain Determination
# ---------------------------------------------------------------------------
def synthesize_evidence_and_distribution(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute Stages 1~4 across 100% of collected data to establish the concrete Score Grain."""
    h = dossier.get("home") or {}
    a = dossier.get("away") or {}
    h2h = dossier.get("h2h") or {}
    ov = dossier.get("overseas") or {}
    env = dossier.get("environment") or {}
    is_cup_intl = bool(dossier.get("is_cup_or_intl"))
    home_ko = str(dossier.get("home_ko") or h.get("name") or "홈팀")
    away_ko = str(dossier.get("away_ko") or a.get("name") or "원정팀")

    pro_signals: Dict[str, List[str]] = {"home": [], "draw": [], "away": []}
    tot_signals: Dict[str, List[str]] = {"over": [], "under": []}
    stage_notes: Dict[str, List[str]] = {
        "stage1": [],  # 판의 성격 · 체급 · 안방/원정 · 순위 동기부여 · 일정 체력
        "stage2": [],  # 확정 선발 · 로테이션 · 감독/포메이션 변화 · 전술 상성
        "stage3": [],  # 공·수 슈팅 품질 · 골키퍼 선방 · 상대 반격 저항력
        "stage4": [],  # 베트맨 기준점 개설 의도 · 해외 1X2/아시안/유러피언/언오버 배당 흐름
    }
    stage_notes_by_side: Dict[str, Dict[str, List[str]]] = {
        s_k: {"stage1": [], "stage2": [], "stage3": [], "stage4": []}
        for s_k in ("home", "away", "draw", "over", "under")
    }

    def _add_stage_note(stg_k: str, side_k: str, note_txt: str) -> None:
        stage_notes[stg_k].append(note_txt)
        if side_k in stage_notes_by_side:
            stage_notes_by_side[side_k][stg_k].append(note_txt)
    blowout_force: Dict[str, int] = {"home": 0, "away": 0}
    tight_guard: Dict[str, int] = {"home": 0, "away": 0}
    scoring_resistance: Dict[str, int] = {"home": 0, "away": 0}
    defensive_breakdown: Dict[str, int] = {"home": 0, "away": 0}
    upset_catalyst: Dict[str, int] = {"home": 0, "away": 0}
    domain_badges: List[Dict[str, Any]] = []

    def _badge(key: str, label: str, lean: str, detail: str) -> None:
        domain_badges.append({"key": key, "label": label, "collected": True, "lean": lean, "detail": detail})

    # =========================================================================
    # STAGE 1: 판의 성격 · 체급 격차 · 홈/원정 전용 흐름 · 순위 동기부여 · 일정 체력
    # =========================================================================
    h_gf_v = h.get("venue_gf_pg") if (h.get("venue_matches") or 0) >= 2 and h.get("venue_gf_pg") is not None else h.get("gf5")
    h_ga_v = h.get("venue_ga_pg") if (h.get("venue_matches") or 0) >= 2 and h.get("venue_ga_pg") is not None else h.get("ga5")
    a_gf_v = a.get("venue_gf_pg") if (a.get("venue_matches") or 0) >= 2 and a.get("venue_gf_pg") is not None else a.get("gf5")
    a_ga_v = a.get("venue_ga_pg") if (a.get("venue_matches") or 0) >= 2 and a.get("venue_ga_pg") is not None else a.get("ga5")

    def _blend_rate(r5: Any, rv: Any, r3: Any, r10: Any, default_v: float) -> float:
        base = float(r5) if r5 is not None else (float(rv) if rv is not None else (float(r10) if r10 is not None else default_v))
        if r5 is not None and rv is not None:
            base = 0.52 * float(r5) + 0.48 * float(rv)
        if r10 is not None:
            base = 0.82 * base + 0.18 * float(r10)
        if r3 is not None:
            base = 0.76 * base + 0.24 * float(r3)
        return base

    h_att_raw = _blend_rate(h.get("gf5"), h_gf_v, h.get("gf3"), h.get("gf10"), 1.32)
    h_def_raw = _blend_rate(h.get("ga5"), h_ga_v, h.get("ga3"), h.get("ga10"), 1.20)
    a_att_raw = _blend_rate(a.get("gf5"), a_gf_v, a.get("gf3"), a.get("gf10"), 1.15)
    a_def_raw = _blend_rate(a.get("ga5"), a_ga_v, a.get("ga3"), a.get("ga10"), 1.28)

    lam = 0.55 * h_att_raw + 0.45 * a_def_raw + 0.08
    mu = 0.55 * a_att_raw + 0.45 * h_def_raw

    tier_gap = float(dossier.get("tier_gap_home_minus_away") or 0.0)
    if abs(tier_gap) >= 0.04:
        scale = 2.40 if is_cup_intl else 1.75
        lam *= math.exp(tier_gap * scale * 0.55)
        mu *= math.exp(-tier_gap * scale * 0.55)
        fav_sd = "home" if tier_gap > 0 else "away"
        fav_nm = home_ko if fav_sd == "home" else away_ko
        comp_kind = "컵·대륙대회 체급 우위" if is_cup_intl else "고유 전력 체급 우위"
        pro_signals[fav_sd].append(f"{fav_nm} {comp_kind}({h.get('tier', 0.8):.2f}:{a.get('tier', 0.8):.2f})")
        _add_stage_note("stage1", fav_sd, f"{fav_nm}의 {comp_kind}")
        _badge("tier", "전력·체급", fav_sd, f"{h.get('tier', 0.8):.2f} vs {a.get('tier', 0.8):.2f}")
        if abs(tier_gap) >= 0.13:
            blowout_force[fav_sd] += 2
        elif abs(tier_gap) >= 0.07:
            blowout_force[fav_sd] += 1

    h_ppg, a_ppg = h.get("ppg5"), a.get("ppg5")
    if h_ppg is not None and a_ppg is not None:
        ppg_gap = float(h_ppg) - float(a_ppg)
        if abs(ppg_gap) >= 0.48:
            sd = "home" if ppg_gap > 0 else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 최근 흐름 우위(경기당 승점 {h_ppg:.1f}:{a_ppg:.1f})")
            _add_stage_note("stage1", sd, f"{nm} 최근 5경기 승점 흐름({h_ppg:.1f}:{a_ppg:.1f}) 우세")
            _badge("form", "최근흐름", sd, f"{h.get('form_str') or '-'} vs {a.get('form_str') or '-'}")
        elif abs(ppg_gap) <= 0.22:
            pro_signals["draw"].append(f"양 팀 최근 승점 흐름 백중({h_ppg:.1f}:{a_ppg:.1f})")
            _add_stage_note("stage1", "draw", f"양 팀 최근 5경기 승점 흐름({h_ppg:.1f}:{a_ppg:.1f}) 백중")

    h_oadj, a_oadj = h.get("opp_adj_goal_diff"), a.get("opp_adj_goal_diff")
    if h_oadj is not None and a_oadj is not None:
        oadj_gap = float(h_oadj) - float(a_oadj)
        if abs(oadj_gap) >= 0.72:
            sd = "home" if oadj_gap > 0 else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 상대 체급 보정 득실 우위({h_oadj:+.2f}:{a_oadj:+.2f})")
            blowout_force[sd] += 1

    # Domestic standings, goal diff & urgency motivation
    if not is_cup_intl and h.get("rank") and a.get("rank"):
        rk_h, rk_a = int(h["rank"]), int(a["rank"])
        gd_h, gd_a = h.get("goals_diff"), a.get("goals_diff")
        if abs(rk_h - rk_a) >= 4:
            sd = "home" if rk_h < rk_a else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 리그 순위 우위({rk_h}위 vs {rk_a}위)")
            _add_stage_note("stage1", sd, f"{nm} 리그 순위 우위({rk_h}위 vs {rk_a}위)")
            _badge("rank", "리그순위", sd, f"{rk_h}위 vs {rk_a}위")
            if gd_h is not None and gd_a is not None and abs(int(gd_h) - int(gd_a)) >= 14:
                blowout_force[sd] += 1
        elif abs(rk_h - rk_a) <= 2:
            pro_signals["draw"].append(f"인접 순위 맞대결 접전({rk_h}위 vs {rk_a}위)")
            _add_stage_note("stage1", "draw", f"인접 순위 맞대결({rk_h}위 vs {rk_a}위) 팽팽")

        mot_h, mot_a = str(h.get("motivation") or "NORMAL"), str(a.get("motivation") or "NORMAL")
        if mot_h in ("TITLE_PROMOTION", "SURVIVAL") and mot_a == "MIDTABLE":
            lam *= 1.05
            mot_lbl = "선두·승격 경쟁" if mot_h == "TITLE_PROMOTION" else "강등권 잔류 사투"
            pro_signals["home"].append(f"{home_ko} {mot_lbl} 절실함 우위(상대 중위권)")
            _add_stage_note("stage1", "home", f"{home_ko}의 {mot_lbl} 동기부여 우위")
            upset_catalyst["home"] += 1
        elif mot_a in ("TITLE_PROMOTION", "SURVIVAL") and mot_h == "MIDTABLE":
            mu *= 1.05
            mot_lbl = "선두·승격 경쟁" if mot_a == "TITLE_PROMOTION" else "강등권 잔류 사투"
            pro_signals["away"].append(f"{away_ko} {mot_lbl} 절실함 우위(상대 중위권)")
            _add_stage_note("stage1", "away", f"{away_ko}의 {mot_lbl} 동기부여 우위")
            upset_catalyst["away"] += 1

    # H2H & 14-day immediate rematch
    if h2h.get("available") and int(h2h.get("total") or 0) >= 1:
        tot_h2h = int(h2h["total"])
        hw, dr_h, aw = int(h2h.get("home_wins") or 0), int(h2h.get("draws") or 0), int(h2h.get("away_wins") or 0)
        if h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
            lsc = str(h2h["last_score_for_current_pair"])
            try:
                lh, la = [int(x) for x in lsc.split(":")]
                if lh - la >= 2:
                    lam += 0.14
                    blowout_force["home"] += 2
                    pro_signals["home"].append(f"직전 리턴매치 {home_ko} 완승 흐름({lsc})")
                    _add_stage_note("stage1", "home", f"2주 내 직전 맞대결({lsc}) {home_ko} 완승 기세")
                elif la - lh >= 2:
                    mu += 0.14
                    blowout_force["away"] += 2
                    pro_signals["away"].append(f"직전 리턴매치 {away_ko} 완승 흐름({lsc})")
                    _add_stage_note("stage1", "away", f"2주 내 직전 맞대결({lsc}) {away_ko} 원정 완승 기세")
                elif lh == la:
                    pro_signals["draw"].append(f"직전 리턴매치 무승부 팽팽({lsc})")
                    _add_stage_note("stage1", "draw", f"2주 내 직전 맞대결({lsc}) 무승부 백중")
            except Exception:
                pass
        if tot_h2h >= 3:
            if hw >= aw + 2:
                pro_signals["home"].append(f"{home_ko} 맞대결 천적 우위({tot_h2h}전 {hw}승 {dr_h}무 {aw}패)")
                _badge("h2h", "맞대결상성", "home", f"{hw}승 {dr_h}무 {aw}패")
                if int(h2h.get("home_2plus_wins") or 0) >= 2:
                    blowout_force["home"] += 1
            elif aw >= hw + 2:
                pro_signals["away"].append(f"{away_ko} 맞대결 천적 우위({tot_h2h}전 {aw}승 {dr_h}무 {hw}패)")
                _badge("h2h", "맞대결상성", "away", f"{hw}승 {dr_h}무 {aw}패")
                if int(h2h.get("away_2plus_wins") or 0) >= 2:
                    blowout_force["away"] += 1
            elif dr_h * 2 >= tot_h2h:
                pro_signals["draw"].append(f"맞대결 무승부 빈발 상성({tot_h2h}전 {dr_h}무)")
            if (h2h.get("avg_goals") or 0.0) >= 3.2 and (h2h.get("btts_rate") or 0.0) >= 0.65:
                tot_signals["over"].append(f"맞대결 다득점 난타전 흐름(평균 {h2h['avg_goals']:.1f}골)")
            elif h2h.get("avg_goals") is not None and float(h2h["avg_goals"]) <= 1.8:
                tot_signals["under"].append(f"맞대결 저득점 견제 흐름(평균 {h2h['avg_goals']:.1f}골)")

    # Rest fatigue, next cup/continental lookahead & referee/weather environment
    for sd, prof, opp_prof, nm in (("home", h, a, home_ko), ("away", a, h, away_ko)):
        opp = "away" if sd == "home" else "home"
        if prof.get("short_rest_fatigue") and not opp_prof.get("short_rest_fatigue"):
            opp_rest = opp_prof.get("rest_days")
            if opp_rest is None or float(opp_rest) >= 4.5:
                if sd == "home":
                    lam *= 0.94
                    mu *= 1.03
                else:
                    mu *= 0.94
                    lam *= 1.03
                tight_guard[sd] += 1
                defensive_breakdown[sd] += 1
                upset_catalyst[opp] += 1
                pro_signals[opp].append(f"{nm} 단기 휴식({prof.get('rest_days')}일) 체력 열세")
                _add_stage_note("stage1", opp, f"{nm} 단기 일정 체력 부담({prof.get('rest_days')}일 휴식)")

        if (
            not prof.get("confirmed_xi")
            and prof.get("tight_next_schedule")
            and prof.get("next_is_cup_or_intl")
            and not (opp_prof.get("tight_next_schedule") and opp_prof.get("next_is_cup_or_intl"))
        ):
            tight_guard[sd] += 1
            upset_catalyst[opp] += 1
            pro_signals[opp].append(f"{nm} 차기 컵·대륙대회({prof.get('days_until_next')}일 후) 체력 분배 변수")
            _add_stage_note("stage1", opp, f"{nm} 차기 컵대회 대비 로테이션·체력 안배 변수")

    if env.get("bad_weather"):
        lam *= 0.92
        mu *= 0.92
        tight_guard["home"] += 1
        tight_guard["away"] += 1
        tot_signals["under"].append(f"악천후 기상 변수({env.get('weather')})")
    if env.get("strict_referee") and env.get("referee"):
        pro_signals["draw"].append(f"엄격 성향 주심 배정({env['referee']})")

    # =========================================================================
    # STAGE 2: 선발 라인업 · 로테이션(단측/양측 비교) · 감독/포메이션 변화 · 전술 상성
    # =========================================================================
    h_rot = h.get("rotation_count")
    a_rot = a.get("rotation_count")
    both_xi_confirmed = bool(h.get("confirmed_xi") and a.get("confirmed_xi"))

    if both_xi_confirmed and h_rot is not None and a_rot is not None and (h.get("heavy_rotation") or a.get("heavy_rotation")):
        rot_diff = int(a_rot) - int(h_rot)
        h_pen = _clamp(1.0 - max(0, int(h_rot) - 2) * 0.032, 0.76, 1.0)
        a_pen = _clamp(1.0 - max(0, int(a_rot) - 2) * 0.032, 0.76, 1.0)
        lam *= h_pen * (1.0 + max(0, int(a_rot) - 4) * 0.018)
        mu *= a_pen * (1.0 + max(0, int(h_rot) - 4) * 0.018)

        for sd_r, p_r in (("home", h), ("away", a)):
            if p_r.get("heavy_rotation"):
                tight_guard[sd_r] += 1
                blowout_force[sd_r] = max(0, blowout_force[sd_r] - 2)
                scoring_resistance[sd_r] = max(0, scoring_resistance[sd_r] - 1)
                defensive_breakdown[sd_r] += 1

        if h.get("heavy_rotation") and a.get("heavy_rotation"):
            tot_signals["under"].append(f"양 팀 동시 로테이션({h_rot}명·{a_rot}명 교체) 공격 조직력 둔화")
        if abs(rot_diff) >= 3:
            adv_sd = "home" if rot_diff > 0 else "away"
            dis_nm = away_ko if rot_diff > 0 else home_ko
            adv_nm = home_ko if rot_diff > 0 else away_ko
            pro_signals[adv_sd].append(f"확정 선발 주전 가동률 우위({adv_nm} {min(int(h_rot), int(a_rot))}명 vs {dis_nm} {max(int(h_rot), int(a_rot))}명 교체)")
            _add_stage_note("stage2", adv_sd, f"{dis_nm} 대거 로테이션({max(int(h_rot), int(a_rot))}명 교체) 대비 {adv_nm} 주전 유지 우위")
            upset_catalyst[adv_sd] += 3
            _badge("lineup", "확정선발비교", adv_sd, f"교체 {h_rot}명 vs {a_rot}명")
        else:
            # Both rotated similarly: compare backup class tier & attacking formation!
            if abs(tier_gap) >= 0.08:
                dp_sd = "home" if tier_gap > 0 else "away"
                dp_nm = home_ko if dp_sd == "home" else away_ko
                pro_signals[dp_sd].append(f"양 팀 로테이션 속 {dp_nm} 스쿼드 백업 체급 우위")
                _add_stage_note("stage2", dp_sd, f"양 팀 로테이션({h_rot}명·{a_rot}명) 속 {dp_nm} 백업 전력 우세")
            else:
                pro_signals["draw"].append(f"양 팀 동시 대거 로테이션({h_rot}명 vs {a_rot}명)")
                _add_stage_note("stage2", "draw", f"양 팀 동시 로테이션({h_rot}명·{a_rot}명) 접전")
            _badge("lineup", "확정선발비교", "draw", f"양팀 교체 {h_rot}명 vs {a_rot}명")
    else:
        for sd, prof, nm in (("home", h, home_ko), ("away", a, away_ko)):
            opp = "away" if sd == "home" else "home"
            if prof.get("heavy_rotation"):
                rcnt = int(prof.get("rotation_count") or 5)
                if sd == "home":
                    lam *= 0.82
                    mu *= 1.06
                else:
                    mu *= 0.82
                    lam *= 1.06
                tight_guard[sd] += 2
                blowout_force[sd] = max(0, blowout_force[sd] - 2)
                scoring_resistance[sd] = max(0, scoring_resistance[sd] - 1)
                defensive_breakdown[sd] += 1
                upset_catalyst[opp] += 3
                pro_signals[opp].append(f"{nm} 확정 선발 대거 로테이션({rcnt}명 교체) 전력 반감")
                _add_stage_note("stage2", opp, f"{nm} 대거 로테이션({rcnt}명 교체) 전력 반감")
                _badge("lineup", "확정선발", opp, f"{nm} {rcnt}명 로테이션")
            elif prof.get("moderate_rotation"):
                rcnt = int(prof.get("rotation_count") or 3)
                if sd == "home":
                    lam *= 0.93
                else:
                    mu *= 0.93
                tight_guard[sd] += 1
                upset_catalyst[opp] += 1
                pro_signals[opp].append(f"{nm} 선발 부분 로테이션({rcnt}명 교체)")
                _add_stage_note("stage2", opp, f"{nm} 선발 부분 로테이션({rcnt}명 교체)")
            elif prof.get("confirmed_xi") and (prof.get("rotation_count") is not None and int(prof["rotation_count"]) <= 2):
                pro_signals[sd].append(f"{nm} 주전 베스트11 총출동")
                _add_stage_note("stage2", sd, f"{nm} 주전 베스트11 가동")
                scoring_resistance[sd] += 1

    # Ace striker, key injuries, new manager bounce, formation shifts & 4-way tactical style clash
    for sd, prof, opp_prof, nm in (("home", h, a, home_ko), ("away", a, h, away_ko)):
        opp = "away" if sd == "home" else "home"
        if prof.get("ace_missing"):
            if sd == "home":
                lam *= 0.90
            else:
                mu *= 0.90
            tight_guard[sd] += 1
            scoring_resistance[sd] = max(0, scoring_resistance[sd] - 1)
            upset_catalyst[opp] += 1
            ace_lbl = f"({prof['ace_name']})" if prof.get("ace_name") else ""
            pro_signals[opp].append(f"{nm} 핵심 주포{ace_lbl} 결장 결정력 누수")
            _add_stage_note("stage2", opp, f"{nm} 핵심 주포{ace_lbl} 결장 공백")

        key_inj = int(prof.get("key_injuries_count") or 0)
        tot_inj = int(prof.get("injuries_count") or 0)
        if key_inj >= 2 or tot_inj >= 5:
            if sd == "home":
                lam *= 0.95
                mu *= 1.04
            else:
                mu *= 0.95
                lam *= 1.04
            defensive_breakdown[sd] += 1
            upset_catalyst[opp] += 1
            pro_signals[opp].append(f"{nm} 주축 부상 이탈({max(key_inj, tot_inj)}명 결장)")
            _add_stage_note("stage2", opp, f"{nm} 주축 {max(key_inj, tot_inj)}명 결장 공백")

        if prof.get("is_new_manager"):
            if sd == "home":
                lam += 0.10
            else:
                mu += 0.10
            pro_signals[sd].append(f"{nm} 신임 감독 부임 반등 효과")
            _add_stage_note("stage2", sd, f"{nm} 신임 감독 부임 반등세")
            upset_catalyst[sd] += 1

        if prof.get("formation_changed") and prof.get("tactical_shift_note"):
            delta_gf = float(prof.get("shift_gf_delta") or 0.0)
            cur_fm = str(prof.get("recent_formation") or "")
            if delta_gf >= 0.35:
                if sd == "home":
                    lam += 0.11
                else:
                    mu += 0.11
                pro_signals[sd].append(f"{nm} {prof['tactical_shift_note']}")
                _add_stage_note("stage2", sd, f"{nm} {prof['tactical_shift_note']}")
                blowout_force[sd] += 1
            elif delta_gf <= -0.35:
                tight_guard[sd] += 1
            elif cur_fm.startswith(("3-", "5-")) and "당일선발" in str(prof.get("tactical_shift_note") or ""):
                tight_guard[opp] += 1
                tot_signals["under"].append(f"{nm} {prof['tactical_shift_note']} 수비블록 강화")
                _add_stage_note("stage2", "under", f"{nm} 당일 {cur_fm} 수비블록 전환")
            elif cur_fm.startswith("4-3-3") and "당일선발" in str(prof.get("tactical_shift_note") or ""):
                if sd == "home":
                    lam += 0.06
                else:
                    mu += 0.06

        st_own = prof.get("tactical_style")
        st_opp = opp_prof.get("tactical_style")
        if st_own == "직선역습·고효율타격형" and st_opp == "점유비효율·지공형":
            if sd == "home":
                lam += 0.12
                mu *= 0.94
            else:
                mu += 0.12
                lam *= 0.94
            pro_signals[sd].append(f"{nm} 직선 역습 타격 vs 상대 비효율 지공 상성 우위")
            _add_stage_note("stage2", sd, f"상대 비효율 지공을 찌르는 {nm} 직선 역습 상성")
            upset_catalyst[sd] += 2
            scoring_resistance[sd] += 1
        elif st_own == "점유·화력압도형" and (st_opp == "맞불·공격개방형" or defensive_breakdown[opp] >= 2):
            blowout_force[sd] += 1
            pro_signals[sd].append(f"{nm} 주도형 화력 vs 상대 수비 노출 상성 우위")
            _add_stage_note("stage2", sd, f"{nm} 주도형 화력 전술 우위")
        elif st_own == "점유비효율·지공형":
            tight_guard[sd] += 1

        if st_own == "수비블록·저득점잠그기형":
            tot_signals["under"].append(f"{nm} 수비블록 저득점 잠그기 전술")
            tight_guard[opp] += 1
            if st_opp == "수비블록·저득점잠그기형":
                pro_signals["draw"].append("양 팀 수비블록 잠그기 맞물림")
                _add_stage_note("stage2", "draw", "양 팀 모두 수비블록 중심 잠그기 구도")
                _add_stage_note("stage2", "under", "양 팀 수비블록 중심 저득점 잠그기 구도")

    if h.get("tactical_style") == "맞불·공격개방형" and a.get("tactical_style") == "맞불·공격개방형":
        lam += 0.11
        mu += 0.11
        tot_signals["over"].append("양 팀 뒷공간 개방 맞불 난타전 전술")
        _add_stage_note("stage2", "over", "양 팀 맞불 개방형 난타전 상성")
        scoring_resistance["home"] += 1
        scoring_resistance["away"] += 1

    # =========================================================================
    # STAGE 3: 공·수 슈팅 품질 · 골키퍼 선방 · 상대 반격 저항력 대조 -> 스코어 결
    # =========================================================================
    for sd, prof, opp_prof, nm, v_lbl in (
        ("home", h, a, home_ko, "안방"),
        ("away", a, h, away_ko, "원정"),
    ):
        opp = "away" if sd == "home" else "home"

        mom = float(prof.get("form_momentum") or 0.0)
        if mom >= 0.60 and (prof.get("ppg3") or 0.0) >= 2.0:
            pro_signals[sd].append(f"{nm} 최근 3경기 급상승세")
            upset_catalyst[sd] += 1
        elif mom <= -0.65 and (prof.get("ppg3") or 3.0) <= 0.7:
            pro_signals[opp].append(f"{nm} 최근 3경기 급추락")
            upset_catalyst[opp] += 1

        v_matches = int(prof.get("venue_matches") or 0)
        v_ppg = prof.get("venue_ppg")
        v_unb = prof.get("venue_unbeaten_rate")
        if v_matches >= 3 and v_ppg is not None and v_ppg >= 1.80:
            pro_signals[sd].append(f"{nm} {v_lbl} 강세(승점 {v_ppg:.1f})")
            _add_stage_note("stage1", sd, f"{nm} {v_lbl} 강세(경기당 승점 {v_ppg:.1f})")
            scoring_resistance[sd] += 1
            upset_catalyst[sd] += 1
        elif v_matches >= 3 and v_unb is not None and v_unb >= 0.75:
            pro_signals[sd].append(f"{nm} {v_lbl} 무패 저력")
            upset_catalyst[sd] += 1

        v_gf = prof.get("venue_gf_pg") if v_matches >= 2 else None
        gf_ref = float(v_gf if v_gf is not None else (prof.get("gf5") or 0.0))
        v_sc_rate = prof.get("venue_scored_rate")
        sc_rate = prof.get("scored_rate")
        fts_rate = float(prof.get("failed_to_score_rate") or 0.0)
        opp_cs_rate = float(
            opp_prof.get("venue_clean_sheet_rate")
            if (opp_prof.get("venue_matches") or 0) >= 3 and opp_prof.get("venue_clean_sheet_rate") is not None
            else (opp_prof.get("clean_sheet_rate") or 0.0)
        )

        if gf_ref >= 1.25:
            scoring_resistance[sd] += 1
        if (v_sc_rate is not None and v_sc_rate >= 0.70) or (sc_rate is not None and sc_rate >= 0.75):
            scoring_resistance[sd] += 1
        if (prof.get("scored_streak") or 0) >= 3:
            scoring_resistance[sd] += 1
        if (opp_prof.get("conceded_streak") or 0) >= 3 or opp_cs_rate <= 0.20:
            scoring_resistance[sd] += 1
        if fts_rate >= 0.45 or gf_ref <= 0.80:
            scoring_resistance[sd] = max(0, scoring_resistance[sd] - 2)

        c_strk = int(prof.get("conceded_streak") or 0)
        c2_rate = float(prof.get("conceded_2plus_rate") or 0.0)
        vc2_rate = float(prof.get("venue_conceded_2plus_rate") or 0.0)
        l2_rate = float(prof.get("loss_2plus_rate") or 0.0)
        ga_ref = float((prof.get("venue_ga_pg") if v_matches >= 2 and prof.get("venue_ga_pg") is not None else prof.get("ga5")) or 0.0)

        if c_strk >= 3:
            if sd == "home":
                mu += 0.13
            else:
                lam += 0.13
            pro_signals[opp].append(f"{nm} {c_strk}경기 연속 실점 수비 흔들림")
            _add_stage_note("stage3", opp, f"{nm} {c_strk}경기 연속 실점 수비 균열")
            defensive_breakdown[sd] += 1
            blowout_force[opp] += 1
        if ga_ref >= 1.75 or (ga_ref >= 1.40 and (c2_rate >= 0.40 or (v_matches >= 3 and vc2_rate >= 0.50))):
            defensive_breakdown[sd] += 2
            pro_signals[opp].append(f"{nm} 멀티실점 수비 불안(평균 실점 {ga_ref:.1f}골)")
            _add_stage_note("stage3", opp, f"{nm} 반복된 멀티실점 불안(평균 {ga_ref:.1f}실점)")
            blowout_force[opp] += 1
        elif c2_rate >= 0.35 or ga_ref >= 1.45:
            defensive_breakdown[sd] += 1
        if l2_rate >= 0.30:
            defensive_breakdown[sd] += 1

        if (prof.get("clean_sheet_rate") or 0.0) >= 0.40 and ga_ref <= 0.90:
            tight_guard[opp] += 1
            tot_signals["under"].append(f"{nm} 무실점 수비 제어 강점")
            _add_stage_note("stage3", sd, f"{nm} 탄탄한 무실점 수비 제어력(평균 {ga_ref:.1f}실점)")
            _add_stage_note("stage3", "under", f"{nm} 무실점 수비 제어 강점")

        if (prof.get("one_goal_margin_rate") or 0.0) >= 0.50:
            tight_guard[sd] += 1

        if (prof.get("red_cards_recent") or 0) >= 2:
            defensive_breakdown[sd] += 1
            pro_signals[opp].append(f"{nm} 최근 퇴장 징계 수비 리스크")

    if (h.get("win_2plus_rate") or 0.0) >= 0.38 and (a.get("loss_2plus_rate") or 0.0) >= 0.28:
        blowout_force["home"] += 2
        pro_signals["home"].append(f"{home_ko} 다득점 완승 vs {away_ko} 멀티골 패배 습성 맞물림")
    if (a.get("win_2plus_rate") or 0.0) >= 0.38 and (h.get("loss_2plus_rate") or 0.0) >= 0.28:
        blowout_force["away"] += 2
        pro_signals["away"].append(f"{away_ko} 다득점 완승 vs {home_ko} 멀티골 패배 습성 맞물림")

    if (h.get("btts_rate") or 0.0) >= 0.65 and (a.get("btts_rate") or 0.0) >= 0.60:
        tot_signals["over"].append("양 팀 맞불 동시득점 패턴 빈발")
        scoring_resistance["home"] += 1
        scoring_resistance["away"] += 1

    # Bilateral Shooting Quality + Defensive Shot Allowance + GK Saves + Pass/Block Metrics
    h_sot, a_sot = h.get("sot_for_pg"), a.get("sot_for_pg")
    h_sot_ag, a_sot_ag = h.get("sot_against_pg"), a.get("sot_against_pg")

    if h_sot is not None and a_sot is not None:
        sot_gap = float(h_sot) - float(a_sot)
        lam += _clamp((float(h_sot) - 4.3) * 0.075, -0.22, 0.34)
        mu += _clamp((float(a_sot) - 4.0) * 0.075, -0.22, 0.34)

        if float(h_sot) >= 4.4:
            scoring_resistance["home"] += 1
        elif float(h_sot) <= 2.9:
            scoring_resistance["home"] = max(0, scoring_resistance["home"] - 1)
        if float(a_sot) >= 4.2:
            scoring_resistance["away"] += 1
        elif float(a_sot) <= 2.7:
            scoring_resistance["away"] = max(0, scoring_resistance["away"] - 1)

        if abs(sot_gap) >= 1.35:
            sd = "home" if sot_gap > 0 else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 유효슈팅 창출 우위({h_sot:.1f}:{a_sot:.1f})")
            _add_stage_note("stage3", sd, f"{nm} 유효슈팅({h_sot:.1f}:{a_sot:.1f}) 창출 우위")
            _badge("sot", "유효슈팅", sd, f"{h_sot:.1f} vs {a_sot:.1f}")
            blowout_force[sd] += 2 if abs(sot_gap) >= 2.7 else 1

        if (float(h_sot) + float(a_sot)) >= 9.6:
            tot_signals["over"].append(f"양 팀 유효슈팅 화력 풍부(합계 {h_sot + a_sot:.1f}개)")
        elif (float(h_sot) + float(a_sot)) <= 6.8:
            tot_signals["under"].append(f"양 팀 유효슈팅 빈공(합계 {h_sot + a_sot:.1f}개)")

    if h_sot_ag is not None and a_sot_ag is not None:
        if float(a_sot_ag) >= 5.1 and (h_sot is not None and float(h_sot) >= 4.7):
            lam += 0.11
            defensive_breakdown["away"] += 1
            blowout_force["home"] += 1
            pro_signals["home"].append(f"{away_ko} 수비 유효슈팅 허용 과다({a_sot_ag:.1f}개)")
            _add_stage_note("stage3", "home", f"{away_ko} 수비 유효슈팅 허용 과다({a_sot_ag:.1f}개)")
        if float(h_sot_ag) >= 5.1 and (a_sot is not None and float(a_sot) >= 4.5):
            mu += 0.11
            defensive_breakdown["home"] += 1
            blowout_force["away"] += 1
            pro_signals["away"].append(f"{home_ko} 수비 유효슈팅 허용 과다({h_sot_ag:.1f}개)")
            _add_stage_note("stage3", "away", f"{home_ko} 수비 유효슈팅 허용 과다({h_sot_ag:.1f}개)")

    h_box, a_box = h.get("insidebox_for_pg"), a.get("insidebox_for_pg")
    h_box_ag, a_box_ag = h.get("insidebox_against_pg"), a.get("insidebox_against_pg")
    if h_box is not None and a_box is not None:
        box_gap = float(h_box) - float(a_box)
        if abs(box_gap) >= 2.2:
            sd = "home" if box_gap > 0 else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 박스 내 슈팅 타격 우위({h_box:.1f}:{a_box:.1f})")
            _add_stage_note("stage3", sd, f"{nm} 박스 안 슈팅 타격({h_box:.1f}:{a_box:.1f}) 우세")
            blowout_force[sd] += 1
            scoring_resistance[sd] += 1
    if h_box_ag is not None and float(h_box_ag) >= 9.0:
        defensive_breakdown["home"] += 1
    if a_box_ag is not None and float(a_box_ag) >= 9.0:
        defensive_breakdown["away"] += 1

    h_xg, a_xg = h.get("xg_for_pg"), a.get("xg_for_pg")
    h_xga, a_xga = h.get("xg_against_pg"), a.get("xg_against_pg")
    if h_xg is not None and a_xg is not None and float(h_xg) > 0.05 and float(a_xg) > 0.05:
        h_xg_eff = 0.65 * float(h_xg) + 0.35 * float(a_xga) if (a_xga is not None and float(a_xga) > 0.05) else float(h_xg)
        a_xg_eff = 0.65 * float(a_xg) + 0.35 * float(h_xga) if (h_xga is not None and float(h_xga) > 0.05) else float(a_xg)
        lam = 0.66 * lam + 0.34 * h_xg_eff
        mu = 0.66 * mu + 0.34 * a_xg_eff
        if abs(float(h_xg) - float(a_xg)) >= 0.40:
            sd = "home" if float(h_xg) > float(a_xg) else "away"
            nm = home_ko if sd == "home" else away_ko
            pro_signals[sd].append(f"{nm} 실전 기대득점(xG) 우위({h_xg:.2f}:{a_xg:.2f})")
            _add_stage_note("stage3", sd, f"{nm} 실전 기대득점 xG({h_xg:.2f}:{a_xg:.2f}) 우위")
            _badge("xg", "기대득점xG", sd, f"{h_xg:.2f} vs {a_xg:.2f}")
        if h_xga is not None and float(h_xga) >= 1.65:
            defensive_breakdown["home"] += 1
        if a_xga is not None and float(a_xga) >= 1.65:
            defensive_breakdown["away"] += 1

    # Goalkeeper saves (`saves_pg`), shot blocks (`blocked_shots_pg`), pass build-up (`pass_acc_pct`), SOT surge & conversion
    for sd, prof, opp_prof, nm in (("home", h, a, home_ko), ("away", a, h, away_ko)):
        opp = "away" if sd == "home" else "home"

        saves = prof.get("saves_pg")
        ga_cur = prof.get("ga5")
        if saves is not None and float(saves) >= 3.6 and (ga_cur is not None and float(ga_cur) <= 1.15):
            # Strong GK shot-stopping resilience suppresses opponent goals & supports low-score / plus-handicap defense!
            if sd == "home":
                mu *= 0.94
            else:
                lam *= 0.94
            tight_guard[opp] += 1
            upset_catalyst[sd] += 1
            tot_signals["under"].append(f"{nm} 골키퍼 선방 방어력 우위(경기당 {float(saves):.1f}선방)")
            pro_signals[sd].append(f"{nm} 골키퍼 선방 버티기 강점({float(saves):.1f}선방)")
            _add_stage_note("stage3", sd, f"{nm} 골키퍼 선방({float(saves):.1f}회) 수비 저항력"); _add_stage_note("stage3", "under", f"{nm} 골키퍼 선방({float(saves):.1f}회) 방어력")

        blk_shots = prof.get("blocked_shots_pg")
        if blk_shots is not None and float(blk_shots) >= 4.2 and (ga_cur is not None and float(ga_cur) <= 1.10):
            tight_guard[opp] += 1

        p_acc = prof.get("pass_acc_pct")
        opp_p_acc = opp_prof.get("pass_acc_pct")
        if p_acc is not None and opp_p_acc is not None and (float(p_acc) - float(opp_p_acc)) >= 7.5 and (prof.get("sot_for_pg") or 0.0) >= 4.5:
            pro_signals[sd].append(f"{nm} 빌드업 패스 장악 우위")

        if (prof.get("sot_trend_delta") or 0.0) >= 1.4:
            if sd == "home":
                lam += 0.09
            else:
                mu += 0.09
            pro_signals[sd].append(f"{nm} 최근 유효슈팅 급증(+{prof['sot_trend_delta']:.1f}개)")
            upset_catalyst[sd] += 1

        conv = prof.get("conversion_rate")
        if conv is not None:
            if float(conv) >= 0.37 and (prof.get("gf5") or 0.0) >= 1.5:
                pro_signals[sd].append(f"{nm} 박스 결정력 고효율")
                scoring_resistance[sd] += 1
            elif float(conv) <= 0.17 and (prof.get("gf5") or 2.0) <= 0.9:
                tight_guard[sd] += 1
                pro_signals[opp].append(f"{nm} 유효슈팅 대비 골 결정력 빈공")
                _add_stage_note("stage3", opp, f"{nm} 유효슈팅 대비 골 결정력 빈공"); _add_stage_note("stage3", "under", f"{nm} 골 결정력 빈공")

        if (prof.get("corners_for_pg") or 0.0) >= 6.5 and (opp_prof.get("corners_for_pg") or 5.0) <= 3.8:
            pro_signals[sd].append(f"{nm} 측면·세트피스 코너킥 압박 우위")

    # =========================================================================
    # STAGE 4: 베트맨 기준점 개설 의도 & 해외 1X2 / 아시안 / 유러피언 / 언오버 배당 흐름
    # =========================================================================
    fair_mkt_1x2 = (ov.get("fair_1x2") if ov.get("available") and ov.get("fair_1x2") else None) or board.get("fair_1x2") or {}
    mkt_tot_line = ov.get("main_totals_line") or board.get("main_totals_line") or 2.5
    mkt_fair_tot = (
        (ov.get("fair_totals") or {}).get(mkt_tot_line)
        or (board.get("tot_by_line") or {}).get(mkt_tot_line, {}).get("fair")
        or {}
    )

    est_total_mkt = float(mkt_tot_line)
    if mkt_fair_tot.get("over") and mkt_fair_tot.get("under"):
        est_total_mkt += (float(mkt_fair_tot["over"]) - 0.50) * 1.35

    if fair_mkt_1x2.get("home") and fair_mkt_1x2.get("away"):
        fh = float(fair_mkt_1x2["home"])
        fd = float(fair_mkt_1x2.get("draw") or 0.25)
        share_h = _clamp((fh + 0.5 * fd), 0.14, 0.86)
        mkt_lam = est_total_mkt * share_h
        mkt_mu = est_total_mkt * (1.0 - share_h)
        w_mkt = 0.34 if dossier.get("both_shots_observed") else 0.42
        if h.get("heavy_rotation") or a.get("heavy_rotation"):
            w_mkt = 0.24  # Confirmed XI rotation overrides pre-lineup market anchor!
        lam = (1.0 - w_mkt) * lam + w_mkt * mkt_lam
        mu = (1.0 - w_mkt) * mu + w_mkt * mkt_mu

    op_1x2_ov = ov.get("opening_1x2") or {}
    cur_1x2_ov = ov.get("odds_1x2") or {}
    for st_sd in (ov.get("steam_sides") or []):
        if st_sd in ("home", "away", "draw"):
            lbl_sd = {"home": "홈승", "draw": "무승부", "away": "원정승"}[st_sd]
            op_v = op_1x2_ov.get(st_sd)
            cu_v = cur_1x2_ov.get(st_sd)
            if op_v and cu_v and float(op_v) > float(cu_v):
                flow_txt = f"해외 {lbl_sd} 배당 하락 지지({float(op_v):.2f}→{float(cu_v):.2f})"
                bdg_txt = f"{lbl_sd} {float(op_v):.2f}→{float(cu_v):.2f}"
            else:
                flow_txt = f"해외 {lbl_sd} 배당 흐름 지지"
                bdg_txt = f"{lbl_sd} 배당지지"
            pro_signals[st_sd].append(flow_txt)
            _add_stage_note("stage4", st_sd, flow_txt)
            _badge("overseas", "해외배당흐름", st_sd, bdg_txt)
            if st_sd == "home":
                lam *= 1.04
                upset_catalyst["home"] += 1
            elif st_sd == "away":
                mu *= 1.04
                upset_catalyst["away"] += 1

    # Overseas Asian Handicap main line & line shift verification
    main_ah = ov.get("main_asian_line")
    ah_shift = ov.get("ah_line_shift_home")
    if ah_shift is not None:
        if float(ah_shift) <= -0.25:
            txt_ah = f"해외 아시안핸디 홈 기준선 강화({ov.get('opening_main_asian_line'):+g}→{main_ah:+g})"
            pro_signals["home"].append(txt_ah)
            _add_stage_note("stage4", "home", txt_ah)
            blowout_force["home"] += 1
            upset_catalyst["home"] += 1
        elif float(ah_shift) >= 0.25:
            txt_ah = f"해외 아시안핸디 원정 기준선 강화({ov.get('opening_main_asian_line'):+g}→{main_ah:+g})"
            pro_signals["away"].append(txt_ah)
            _add_stage_note("stage4", "away", txt_ah)
            blowout_force["away"] += 1
            upset_catalyst["away"] += 1

    if main_ah is not None:
        fl_ah = float(main_ah)
        oh_bm = float((board.get("odds_1x2") or {}).get("home") or 0.0)
        oa_bm = float((board.get("odds_1x2") or {}).get("away") or 0.0)
        if fl_ah <= -1.75:
            blowout_force["home"] += 2
            pro_signals["home"].append(f"해외 아시안핸디 다득점 기준선 지지(AH {fl_ah:+g})")
            _add_stage_note("stage4", "home", f"해외 아시안핸디 깊은 기준선(AH {fl_ah:+g}) 지지")
        elif fl_ah >= 1.75:
            blowout_force["away"] += 2
            pro_signals["away"].append(f"해외 아시안핸디 원정 다득점 기준선 지지(AH {fl_ah:+g})")
            _add_stage_note("stage4", "away", f"해외 아시안핸디 원정 깊은 기준선(AH {fl_ah:+g}) 지지")
        elif 1.0 < oh_bm <= 1.85 and fl_ah >= -0.25:
            pro_signals["away"].append(f"국내 홈 정배 거품 감지(해외 기준선 AH {fl_ah:+g} 팽팽)")
            _add_stage_note("stage4", "away", f"국내 홈 정배 대비 해외 기준선(AH {fl_ah:+g}) 거품 경계")
            upset_catalyst["away"] += 2
            tight_guard["home"] += 1
        elif 1.0 < oa_bm <= 1.85 and fl_ah <= 0.25:
            pro_signals["home"].append(f"국내 원정 정배 거품 감지(해외 기준선 AH {fl_ah:+g} 팽팽)")
            _add_stage_note("stage4", "home", f"국내 원정 정배 대비 해외 기준선(AH {fl_ah:+g}) 거품 경계")
            upset_catalyst["home"] += 2
            tight_guard["away"] += 1

    # Overseas European 3-way Handicap steam (`eh_drop_pct`) cross-check
    for eh_ln, eh_dp_map in (ov.get("eh_drop_pct") or {}).items():
        if not isinstance(eh_dp_map, dict):
            continue
        fl_eh = float(eh_ln)
        if fl_eh <= -1.0 and (eh_dp_map.get("home") or 0.0) >= 0.04:
            blowout_force["home"] += 1
            pro_signals["home"].append(f"해외 유러피언 {fl_eh:g} 핸디승 배당 하락 지지")
        elif fl_eh >= 1.0 and (eh_dp_map.get("away") or 0.0) >= 0.04:
            blowout_force["away"] += 1
            pro_signals["away"].append(f"해외 유러피언 +{fl_eh:g} 원정 마핸 배당 하락 지지")
        elif fl_eh >= 1.0 and (eh_dp_map.get("home") or 0.0) >= 0.04:
            upset_catalyst["home"] += 1
            pro_signals["home"].append(f"해외 유러피언 +{fl_eh:g} 홈 플핸 배당 하락 지지")
        elif fl_eh <= -1.0 and (eh_dp_map.get("away") or 0.0) >= 0.04:
            upset_catalyst["away"] += 1
            pro_signals["away"].append(f"해외 유러피언 원정 플핸 배당 하락 지지")

    if ov.get("reverse_line_movement"):
        for r_sd in (ov.get("reverse_drift_sides") or []):
            if r_sd in ("home", "away"):
                opp_r = "away" if r_sd == "home" else "home"
                r_lbl = home_ko if r_sd == "home" else away_ko
                pro_signals[opp_r].append(f"{r_lbl} 해외 배당 역주행 상승(시장 이탈 경계)")
                _add_stage_note("stage4", opp_r, f"{r_lbl} 해외 배당 역주행 상승 감지")

    ov_tdrop = ov.get("totals_drop_pct") or {}
    if (ov_tdrop.get("over") or 0.0) >= 0.035 or board.get("tot_lean") == "over":
        tot_signals["over"].append(board.get("tot_intent_ko") or "해외 오버 배당 하락 지지")
    elif (ov_tdrop.get("under") or 0.0) >= 0.035 or board.get("tot_lean") == "under":
        tot_signals["under"].append(board.get("tot_intent_ko") or "해외 언더 배당 방어 지지")
        if board.get("main_totals_line", 2.5) >= 3.5 and (ov_tdrop.get("under") or 0.0) >= 0.035:
            tight_guard["home"] += 1
            tight_guard["away"] += 1

    for sd_k, lbl_k in (("home", "홈승"), ("away", "원정승"), ("draw", "무승부")):
        dr_b = float((board.get("drift_1x2") or {}).get(sd_k) or 0.0)
        op_b = float((board.get("odds_1x2") or {}).get(sd_k) or 0.0) - dr_b
        if op_b > 1.0 and dr_b <= -max(0.05, round(op_b * 0.03, 3)):
            pro_signals[sd_k].append(f"베트맨 {lbl_k} 배당 하락({dr_b:+.2f})")

    for k_s in ("home", "draw", "away"):
        pro_signals[k_s] = _dedup_keep_order(pro_signals[k_s])
    for k_t in ("over", "under"):
        tot_signals[k_t] = _dedup_keep_order(tot_signals[k_t])
    for stg_k in stage_notes:
        stage_notes[stg_k] = _dedup_keep_order(stage_notes[stg_k])
    for sd_n in stage_notes_by_side:
        for stg_k in stage_notes_by_side[sd_n]:
            stage_notes_by_side[sd_n][stg_k] = _dedup_keep_order(stage_notes_by_side[sd_n][stg_k])

    # =========================================================================
    # Concrete Score-Grain Determination (Stage 3 + Stage 4 Synthesis)
    # =========================================================================
    regime = str(board.get("regime") or "")
    disp_h, disp_a = 14.0, 14.0
    rho = -0.04

    if regime == "DEEP_HOME_MINUS_OPEN":
        blowout_force["home"] += 2
    elif regime == "DEEP_AWAY_MINUS_OPEN":
        blowout_force["away"] += 2
    elif regime == "SINGLE_HOME_MINUS1_GUARD":
        tight_guard["home"] += 1

    net_blowout_h = blowout_force["home"] + defensive_breakdown["away"] - tight_guard["home"] - scoring_resistance["away"]
    net_blowout_a = blowout_force["away"] + defensive_breakdown["home"] - tight_guard["away"] - scoring_resistance["home"]

    if net_blowout_h >= 4 and not h.get("heavy_rotation"):
        disp_h = 3.2
        lam *= 1.06
    elif net_blowout_h >= 2 and not h.get("heavy_rotation"):
        disp_h = 5.5
    elif tight_guard["home"] >= 2:
        disp_h = 35.0

    if net_blowout_a >= 4 and not a.get("heavy_rotation"):
        disp_a = 3.2
        mu *= 1.06
    elif net_blowout_a >= 2 and not a.get("heavy_rotation"):
        disp_a = 5.5
    elif tight_guard["away"] >= 2:
        disp_a = 35.0

    steam_all = set(ov.get("steam_sides") or []) | set(ov.get("ah_steam_sides") or [])
    rev_sides_set = set(ov.get("reverse_drift_sides") or [])
    h_sig, a_sig = len(pro_signals["home"]), len(pro_signals["away"])
    is_even_signals = abs(h_sig - a_sig) <= 1
    is_close_rates = abs(lam - mu) <= 0.25
    has_draw_catalyst = (
        len(pro_signals["draw"]) >= 2
        or "draw" in steam_all
        or (tight_guard["home"] + tight_guard["away"] >= 2 and (lam + mu) <= 2.42)
        or (bool(board.get("is_tight_1x2_balance")) and len(pro_signals["draw"]) >= 1 and (lam + mu) <= 2.48)
    )
    if is_even_signals and is_close_rates and has_draw_catalyst:
        rho = -0.12
    elif len(pro_signals["draw"]) >= 2 or regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
        rho = -0.08

    matrix = build_score_matrix(lam, mu, rho=rho, disp_home=disp_h, disp_away=disp_a)
    mat_sum = summarize_matrix(matrix)

    plus1_verdict = "N/A"
    plus1_note = ""
    if regime in ("HOME_PLUS1_BAIT_OR_RESIST", "BALANCED_PLUS_HCAP_HOME_SHIELD", "MODERATE_AWAY_MULTI_MINUS"):
        p1_slot = (board.get("hcap_by_line") or {}).get(1.0) or (board.get("hcap_by_line") or {}).get(1.5) or {}
        h1_opt_drift = float((p1_slot.get("drift") or {}).get("home") or 0.0)
        away_steam = "away" in steam_all
        home_steam = ("home" in steam_all) or (h1_opt_drift <= -0.05)

        home_edge_pts = (
            h_sig
            + upset_catalyst["home"]
            + (1 if home_steam else 0)
            + (1 if (h.get("venue_unbeaten_rate") or 0.0) >= 0.70 else 0)
        )
        away_edge_pts = (
            a_sig
            + (2 if away_steam else 0)
            + (1 if tier_gap <= -0.06 else 0)
            + (2 if h.get("heavy_rotation") and not a.get("heavy_rotation") else 0)
        )

        if away_edge_pts >= home_edge_pts + 2 and not a.get("heavy_rotation"):
            if blowout_force["away"] >= 3 and defensive_breakdown["home"] >= 2 and scoring_resistance["home"] <= 1:
                plus1_verdict = "BAIT_AWAY_CRUSH"
                plus1_note = "홈 +1 플핸 미끼 간파(원정 화력 압도 + 홈 빈공·수비 균열 → 0:2·0:3 완승 결)"
            else:
                plus1_verdict = "AWAY_1GOAL_EDGE"
                plus1_note = "원정 주도권 우위이나 홈 반격 득점 저항 생존(무리한 마핸 배제 → 1:2 1골 차 승부 결)"
        elif home_edge_pts >= away_edge_pts:
            plus1_verdict = "TRUE_HOME_RESIST"
            plus1_note = "홈 안방 저력·전술 상성 우위(원정 정배 거품 → 홈 주도·방어 결)"
        else:
            plus1_verdict = "AWAY_1GOAL_EDGE" if a_sig > h_sig else "TRUE_HOME_RESIST"
            plus1_note = (
                "원정 근소 우세 속 홈 반격 저항 공존(1골 차 승부 결)"
                if plus1_verdict == "AWAY_1GOAL_EDGE"
                else "팽팽한 공방 속 홈 안방 버티기 저항 유효"
            )

    # Explicit 5-Stage Score Grain Classification
    odds_1x2 = board.get("odds_1x2") or {}
    oh = float(odds_1x2.get("home") or 99.0)
    oa = float(odds_1x2.get("away") or 99.0)
    is_tight_board = bool(board.get("is_tight_1x2_balance")) or (
        oh < 90.0 and oa < 90.0 and abs(oh - oa) <= 0.55 and min(oh, oa) >= 2.05
    )
    # True market favorite (excludes 50:50 balanced matches like 2.55 vs 2.40 so balanced winners take clean 1X2!)
    if not is_tight_board and oh < oa and (oh <= 1.98 or (oa - oh >= 0.65 and oh <= 2.15)):
        mkt_fav = "home"
    elif not is_tight_board and oa < oh and (oa <= 1.98 or (oh - oa >= 0.65 and oa <= 2.15)):
        mkt_fav = "away"
    else:
        mkt_fav = "neutral"

    score_grain = "BALANCED_CONTEST"
    grain_protagonist = "neutral"

    # 1) True Favorite Bubble -> Direct Upset or Genuine Underdog Plus-Handicap Shield
    if mkt_fav in ("home", "away"):
        dog = "away" if mkt_fav == "home" else "home"
        fav_p = h if mkt_fav == "home" else a
        dog_p = a if mkt_fav == "home" else h
        fav_rot = int(fav_p.get("rotation_count") or 0)
        dog_rot = int(dog_p.get("rotation_count") or 0)
        fav_compromised = (
            (fav_p.get("heavy_rotation") and (not dog_p.get("heavy_rotation") or fav_rot - dog_rot >= 3))
            or (fav_p.get("moderate_rotation") and fav_p.get("ace_missing") and not dog_p.get("heavy_rotation"))
        )
        dog_leads = len(pro_signals[dog]) > len(pro_signals[mkt_fav]) or (
            fav_compromised and len(pro_signals[dog]) >= len(pro_signals[mkt_fav])
        )
        if (
            not dog_p.get("heavy_rotation")
            and dog_leads
            and (fav_compromised or (upset_catalyst[dog] >= 2 and not (dog == "home" and plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE"))))
        ):
            grain_protagonist = dog
            if (defensive_breakdown[mkt_fav] >= 2 and scoring_resistance[dog] >= 2 and (dog in steam_all or fav_compromised)) or (
                fav_compromised and dog in steam_all
            ):
                score_grain = "FAV_BUBBLE_DIRECT_UPSET"
            else:
                score_grain = "FAV_BUBBLE_PLUS_SHIELD"

    # 2) Stalemate / Low-Scoring Deadlock Draw (`0:0 / 1:1` 결)
    s1x2_now = mat_sum["share_1x2"]
    win_gap_now = abs(s1x2_now["home"] - s1x2_now["away"])
    if (
        score_grain == "BALANCED_CONTEST"
        and is_even_signals
        and is_close_rates
        and win_gap_now <= 0.075
        and max(blowout_force["home"], blowout_force["away"]) <= 1
        and not (bool(h.get("heavy_rotation")) != bool(a.get("heavy_rotation")))
        and (
            len(pro_signals["draw"]) >= 2
            or "draw" in steam_all
            or ((lam + mu) <= 2.38 and (tight_guard["home"] + tight_guard["away"] >= 2 or len(pro_signals["draw"]) >= 1))
            or (is_tight_board and (lam + mu) <= 2.46 and len(pro_signals["draw"]) >= 1)
        )
    ):
        score_grain = "TIGHT_DEADLOCK_DRAW"
        grain_protagonist = "draw"

    # 3) Protagonist Win Grains (`BLOWOUT_ROUT`, `CLEAN_2GOAL_WIN`, `CONTESTED_1GOAL_WIN`)
    if score_grain == "BALANCED_CONTEST":
        dom: Optional[str] = None
        if h_sig > a_sig and (
            h_sig >= a_sig + 2
            or "home" in steam_all
            or tier_gap >= 0.06
            or lam >= mu + 0.18
            or (oh < 90.0 and oa < 90.0 and oh <= oa - 0.12 and "home" not in rev_sides_set)
            or (plus1_verdict == "TRUE_HOME_RESIST" and "home" not in rev_sides_set)
        ):
            dom = "home"
        elif a_sig > h_sig and (
            a_sig >= h_sig + 2
            or "away" in steam_all
            or tier_gap <= -0.06
            or mu >= lam + 0.18
            or (oh < 90.0 and oa < 90.0 and oa <= oh - 0.12 and "away" not in rev_sides_set)
        ):
            dom = "away"
        elif h_sig == a_sig and h_sig >= 1:
            if lam >= mu + 0.32 and "home" not in rev_sides_set:
                dom = "home"
            elif mu >= lam + 0.32 and "away" not in rev_sides_set:
                dom = "away"

        if dom is not None:
            opp = "away" if dom == "home" else "home"
            dom_p = h if dom == "home" else a
            opp_p = a if dom == "home" else h
            dom_rot = int(dom_p.get("rotation_count") or 0)
            opp_rot = int(opp_p.get("rotation_count") or 0)
            dom_intact = not dom_p.get("heavy_rotation") or (opp_p.get("heavy_rotation") and opp_rot - dom_rot >= 3)

            if dom_intact:
                grain_protagonist = dom
                m_sh = mat_sum["margin_shares"]
                m_2p = m_sh["home_2plus"] if dom == "home" else m_sh["away_2plus"]
                m_3p = m_sh["home_3plus"] if dom == "home" else m_sh["away_3plus"]

                if (
                    not dom_p.get("heavy_rotation")
                    and not dom_p.get("moderate_rotation")
                    and regime in ("DEEP_HOME_MINUS_OPEN", "DEEP_AWAY_MINUS_OPEN", "MODERATE_HOME_MULTI_MINUS", "MODERATE_AWAY_MULTI_MINUS")
                    and blowout_force[dom] >= 4
                    and defensive_breakdown[opp] >= 3
                    and scoring_resistance[opp] <= 1
                    and tight_guard[dom] <= 1
                    and m_3p >= 0.24
                ):
                    score_grain = "BLOWOUT_ROUT"
                elif (
                    not dom_p.get("moderate_rotation")
                    and blowout_force[dom] >= 2
                    and (scoring_resistance[opp] <= 1 or (defensive_breakdown[opp] >= 2 and blowout_force[dom] >= 3))
                    and tight_guard[dom] <= 1
                    and m_2p >= 0.34
                    and not (dom == "away" and plus1_verdict == "AWAY_1GOAL_EDGE")
                    and not (dom == "home" and regime == "SINGLE_HOME_MINUS1_GUARD" and scoring_resistance[opp] >= 2)
                ):
                    score_grain = "CLEAN_2GOAL_WIN"
                else:
                    score_grain = "CONTESTED_1GOAL_WIN"

    if score_grain == "BALANCED_CONTEST":
        if not is_tight_board and regime == "HOME_PLUS1_BAIT_OR_RESIST" and plus1_verdict == "TRUE_HOME_RESIST" and not h.get("heavy_rotation"):
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
            grain_protagonist = "home"
        elif not is_tight_board and regime == "SINGLE_HOME_MINUS1_GUARD" and a_sig >= h_sig + 1 and not a.get("heavy_rotation"):
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
            grain_protagonist = "away"

    return {
        "lambda_home": round(lam, 3),
        "mu_away": round(mu, 3),
        "rho": round(rho, 3),
        "disp_home": round(disp_h, 2),
        "disp_away": round(disp_a, 2),
        "matrix": matrix,
        "summary": mat_sum,
        "pro_signals": pro_signals,
        "tot_signals": tot_signals,
        "stage_notes": stage_notes,
        "stage_notes_by_side": stage_notes_by_side,
        "score_grain": score_grain,
        "grain_protagonist": grain_protagonist,
        "blowout_force": blowout_force,
        "tight_guard": tight_guard,
        "scoring_resistance": scoring_resistance,
        "defensive_breakdown": defensive_breakdown,
        "upset_catalyst": upset_catalyst,
        "plus1_verdict": plus1_verdict,
        "plus1_note": plus1_note,
        "domain_badges": domain_badges,
    }


# ---------------------------------------------------------------------------
# 3. Cohesive Korean 5-Stage Causal Narrative Builder & Target Evaluators
# ---------------------------------------------------------------------------
_GRAIN_LABELS_KO: Dict[str, str] = {
    "BLOWOUT_ROUT": "다득점 대승 결",
    "CLEAN_2GOAL_WIN": "무실점·2골 차 완승 결",
    "CONTESTED_1GOAL_WIN": "상대 저항 동반 1골 차 승부 결",
    "FAV_BUBBLE_DIRECT_UPSET": "정배 균열 역배 직격 결",
    "FAV_BUBBLE_PLUS_SHIELD": "정배 거품·언더독 플핸 저항 결",
    "TIGHT_DEADLOCK_DRAW": "저득점 잠그기·무승부 교착 결",
    "BALANCED_CONTEST": "공수 백중 접전 결",
}


def build_causal_narrative_ko(
    *,
    opt: Dict[str, Any],
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    role_ko: str = "",
) -> str:
    """Compose a strictly uni-directional 5-stage Korean causal narrative with zero opposing-side contamination."""
    home_ko = str(dossier.get("home_ko") or "홈팀")
    away_ko = str(dossier.get("away_ko") or "원정팀")
    by_side = synth.get("stage_notes_by_side") or {}
    pro_sig = synth.get("pro_signals") or {}
    tot_sig = synth.get("tot_signals") or {}
    sr = synth.get("scoring_resistance") or {"home": 0, "away": 0}
    dbk = synth.get("defensive_breakdown") or {"home": 0, "away": 0}
    grain = str(synth.get("score_grain") or "BALANCED_CONTEST")
    grain_ko = _GRAIN_LABELS_KO.get(grain, "실전 스코어 결")

    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    raw_pick = str(opt.get("raw_pick") or "")
    odd = float(opt.get("decimal_odds") or 0.0)
    score_flow = _matching_score_flow_str(opt, synth["summary"], limit=2)

    # 1) Ground Matchup & Tactical/Shot Evidence strictly aligned to the chosen target side
    evidence_clauses: List[str] = []
    focus_sd = sd
    if mk == "totals":
        sd_notes = by_side.get(sd) or {}
        for k_st in ("stage2", "stage3"):
            for it in (sd_notes.get(k_st) or []):
                if len(evidence_clauses) < 3 and it not in evidence_clauses:
                    evidence_clauses.append(it)
        for t_it in (tot_sig.get(sd) or []):
            if len(evidence_clauses) < 3 and t_it not in evidence_clauses:
                evidence_clauses.append(t_it)
    else:
        if focus_sd not in ("home", "away", "draw"):
            focus_sd = str(synth.get("grain_protagonist") or "home")
        if focus_sd == "draw" and mk == "handicap" and opt.get("line") is not None:
            focus_sd = "home" if float(opt["line"]) < 0 else "away"

        sd_notes = by_side.get(focus_sd) or {}
        for k_st in ("stage1", "stage2", "stage3"):
            for it in (sd_notes.get(k_st) or []):
                if len(evidence_clauses) < 3 and it not in evidence_clauses:
                    evidence_clauses.append(it)
        for sig_it in (pro_sig.get(focus_sd) or []):
            if len(evidence_clauses) < 3 and sig_it not in evidence_clauses:
                evidence_clauses.append(sig_it)

        # For plus-handicap shields or draw picks, allow neutral stalemate (`draw`) notes — NEVER opposing side notes!
        is_plus_hcap = bool(
            mk == "handicap"
            and opt.get("line") is not None
            and ((focus_sd == "home" and float(opt["line"]) > 0) or (focus_sd == "away" and float(opt["line"]) < 0))
        )
        if len(evidence_clauses) < 3 and (focus_sd == "draw" or is_plus_hcap):
            dr_notes = by_side.get("draw") or {}
            for k_st in ("stage1", "stage2"):
                for it in (dr_notes.get(k_st) or []):
                    if len(evidence_clauses) < 3 and it not in evidence_clauses:
                        evidence_clauses.append(it)
            for sig_it in (pro_sig.get("draw") or []):
                if len(evidence_clauses) < 3 and sig_it not in evidence_clauses:
                    evidence_clauses.append(sig_it)

    ev_body = ", ".join(evidence_clauses[:3]) if evidence_clauses else f"{home_ko}와 {away_ko}의 실전 공수·전술 상성"

    # 2) Resistance vs Breakdown Score-Grain Clause (Stage 3)
    if mk == "totals":
        ln_v = float(opt.get("line") or 2.5)
        if sd == "under":
            grain_clause = f"골 결정력 억제와 수비 제어 흐름 속 {score_flow} 저득점 결로 수렴하며"
        else:
            grain_clause = f"양 팀 공격 타격이 맞물리는 {score_flow} 다득점({ln_v:g} 기준 돌파) 결이 열리며"
    elif mk == "1x2" and sd == "draw":
        grain_clause = f"어느 한쪽의 일방적 균열 없이 {score_flow} 흐름의 저득점·무승부 교착 결로 수렴하며"
    elif mk == "1x2" and sd in ("home", "away") and grain == "CONTESTED_1GOAL_WIN":
        opp_sd = "away" if sd == "home" else "home"
        opp_nm = away_ko if sd == "home" else home_ko
        if sr.get(opp_sd, 0) >= 2:
            grain_clause = f"{opp_nm}의 반격 득점 저항도 살아 있어 무리한 마핸 대신 {score_flow} 흐름의 정석 승부 결이 도출되며"
        else:
            grain_clause = f"{score_flow} 흐름의 1골 차 이상 정석 승리 결이 형성되며"
    elif mk == "1x2" and sd in ("home", "away") and grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN"):
        grain_clause = f"{score_flow} 흐름의 주도권 완승 결이 뚜렷하며"
    elif mk == "handicap" and opt.get("line") is not None:
        eff_ln = float(opt["line"]) if sd == "home" else (-float(opt["line"]) if sd == "away" else 0.0)
        opp_sd = "away" if sd == "home" else "home"
        opp_nm = away_ko if sd == "home" else home_ko
        if eff_ln <= -2.0:
            grain_clause = f"{opp_nm}의 반격 무력화와 수비 붕괴가 겹쳐 {score_flow} 이상의 {grain_ko}이 열리며"
        elif eff_ln < 0:
            grain_clause = f"{opp_nm}의 득점 억제와 수비 균열({max(1, dbk.get(opp_sd, 0))}중 약점)이 맞물려 {score_flow} 완승 결이 서며"
        elif eff_ln > 0:
            grain_clause = f"정배 팀의 공략 비효율을 제어하는 {score_flow} 플핸 방어 결이 뚜렷하며"
        else:
            grain_clause = f"{score_flow} 전후 1골 차 승부 결이 형성되며"
    else:
        grain_clause = f"{score_flow} 흐름의 {grain_ko}로 귀결되며"

    # 3) Market Design Intent & Uni-Directional Overseas Flow Verification (Stage 4)
    if mk == "totals":
        board_short = str(board.get("tot_intent_ko") or "").strip()
        s4_list = (by_side.get(sd) or {}).get("stage4") or []
    else:
        board_short = str(board.get("intent_ko") or "").split("—")[0].strip()
        s4_list = (by_side.get(focus_sd) or {}).get("stage4") or []

    if s4_list and board_short:
        mkt_clause = f"{board_short} 및 {s4_list[0]} 흐름이 일치해"
    elif s4_list:
        mkt_clause = f"{s4_list[0]} 검증이 뒷받침되어"
    elif board_short:
        mkt_clause = f"{board_short} 설계와 부합해"
    else:
        mkt_clause = "시장 기준선과 부합해"

    prefix = f"[{role_ko}] " if role_ko else ""
    odd_str = f" ({odd:.2f}배)" if odd > 1.0 else ""
    return f"{prefix}{ev_body} 바탕으로 {grain_clause}, {mkt_clause} [{raw_pick}{odd_str}] 타점으로 직결됩니다."


def _overseas_fair_for_option(opt: Dict[str, Any], ov: Dict[str, Any]) -> Optional[float]:
    if not ov.get("available"):
        return None
    mk = opt["market_key"]
    sd = opt["selection_side"]
    ln = opt.get("line")
    if mk == "1x2":
        return (ov.get("fair_1x2") or {}).get(sd)
    if mk == "totals" and ln is not None:
        return ((ov.get("fair_totals") or {}).get(float(ln)) or {}).get(sd)
    if mk == "handicap" and ln is not None:
        fl = float(ln)
        if opt.get("is_two_way"):
            return ((ov.get("fair_asian_hcap") or {}).get(fl) or {}).get(sd)
        return ((ov.get("fair_euro_hcap") or {}).get(fl) or {}).get(sd)
    return None


def evaluate_all_options(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Evaluate every open Betman option on pure football causal alignment (ZERO EV multiplication)."""
    matrix = synth["matrix"]
    ov = dossier.get("overseas") or {}
    rev_sides = set(ov.get("reverse_drift_sides") or [])
    steam_sides = set(ov.get("steam_sides") or [])
    pro_sig = synth["pro_signals"]
    tot_sig = synth["tot_signals"]
    bf = synth["blowout_force"]
    tg = synth["tight_guard"]
    sr = synth["scoring_resistance"]
    dbk = synth["defensive_breakdown"]
    ucat = synth["upset_catalyst"]
    regime = board["regime"]
    plus1_verdict = synth["plus1_verdict"]

    evaluated: List[Dict[str, Any]] = []
    for opt in (board.get("offered_options") or []):
        od = float(opt["decimal_odds"])
        mk = opt["market_key"]
        sd = opt["selection_side"]
        ln = opt.get("line")
        bm_fair = float(opt.get("betman_fair_prob") or (1.0 / od))
        grid_share = option_settlement_share(opt, matrix)
        ov_fair = _overseas_fair_for_option(opt, ov)

        eff_share = round(0.80 * grid_share + 0.20 * ov_fair, 4) if ov_fair is not None else grid_share
        edge_vs_betman = round(eff_share - bm_fair, 4)

        reasons: List[str] = []
        sup_cnt = 0
        con_cnt = 0
        reverse_flag = False

        if mk == "1x2":
            reasons.extend(pro_sig.get(sd, [])[:4])
            if sd in ("home", "away"):
                oth = "away" if sd == "home" else "home"
                sup_cnt = len(pro_sig.get(sd, []))
                con_cnt = len(pro_sig.get(oth, []))
                if sd == "away" and plus1_verdict in ("AWAY_1GOAL_EDGE", "BAIT_AWAY_CRUSH") and synth["plus1_note"]:
                    reasons.insert(0, synth["plus1_note"])
                    sup_cnt += 1
                elif sd == "home" and plus1_verdict == "TRUE_HOME_RESIST" and synth["plus1_note"]:
                    reasons.insert(0, synth["plus1_note"])
                    sup_cnt += 1
            else:
                # Symmetric home/away strengths cancel out toward stalemate; only side asymmetry conflicts with Draw!
                sup_cnt = (
                    len(pro_sig.get("draw", []))
                    + (1 if tg.get("home", 0) + tg.get("away", 0) >= 2 else 0)
                    + (1 if abs(synth["lambda_home"] - synth["mu_away"]) <= 0.22 else 0)
                )
                con_cnt = abs(len(pro_sig["home"]) - len(pro_sig["away"])) + (
                    1 if max(bf.get("home", 0), bf.get("away", 0)) >= 3 else 0
                )
            if sd in rev_sides or opt.get("betman_reverse_rise"):
                reverse_flag = True
                con_cnt += 1
            if sd in steam_sides or opt.get("betman_steam_drop"):
                sup_cnt += 1

        elif mk == "handicap" and ln is not None:
            fl = float(ln)
            if sd in ("home", "away"):
                eff_ln = fl if sd == "home" else -fl
                oth = "away" if sd == "home" else "home"
                if eff_ln < 0:
                    reasons.extend(pro_sig.get(sd, [])[:4])
                    sup_cnt = len(pro_sig.get(sd, [])) + (1 if bf.get(sd, 0) >= 3 else 0) + (1 if dbk.get(oth, 0) >= 2 else 0)
                    con_cnt = len(pro_sig.get(oth, [])) + (1 if tg.get(sd, 0) >= 2 else 0) + (1 if sr.get(oth, 0) >= 2 else 0)
                    if sd == "away" and plus1_verdict == "BAIT_AWAY_CRUSH":
                        sup_cnt += 1
                        reasons.insert(0, synth["plus1_note"])
                    elif sd == "away" and plus1_verdict == "AWAY_1GOAL_EDGE":
                        con_cnt += 2
                    if sd in rev_sides or opt.get("betman_reverse_rise"):
                        reverse_flag = True
                        con_cnt += 1
                else:
                    reasons.extend((pro_sig.get(sd, []) + pro_sig.get("draw", []))[:4])
                    sup_cnt = len(pro_sig.get(sd, [])) + len(pro_sig.get("draw", [])) + (1 if ucat.get(sd, 0) >= 2 else 0)
                    con_cnt = len(pro_sig.get(oth, []))
                    if sd == "home" and plus1_verdict == "TRUE_HOME_RESIST":
                        sup_cnt += 1
                        reasons.insert(0, synth["plus1_note"])
                    elif sd == "home" and plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE"):
                        con_cnt += 3 if plus1_verdict == "BAIT_AWAY_CRUSH" else 2
                        if plus1_verdict == "BAIT_AWAY_CRUSH":
                            reverse_flag = True
                    if sd == "away" and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
                        sup_cnt += 1
                        reasons.insert(0, "백중세 배당판 원정 플핸(승·무 동시 방어) 우위")
            else:
                fav_sd = "home" if fl < 0 else "away"
                oth_sd = "away" if fav_sd == "home" else "home"
                reasons.extend(pro_sig.get(fav_sd, [])[:3])
                if tg.get(fav_sd, 0) >= 1 or sr.get(oth_sd, 0) >= 2:
                    reasons.insert(0, f"{abs(int(fl))}골 차 접전 승부 흐름")
                sup_cnt = len(pro_sig.get(fav_sd, [])) + tg.get(fav_sd, 0)
                con_cnt = len(pro_sig.get(oth_sd, [])) + max(0, bf.get(fav_sd, 0) - 2)

        elif mk == "totals":
            oth_t = "under" if sd == "over" else "over"
            reasons.extend(tot_sig.get(sd, [])[:4])
            sup_cnt = len(tot_sig.get(sd, [])) + (1 if board.get("tot_lean") == sd else 0)
            con_cnt = len(tot_sig.get(oth_t, [])) + (1 if board.get("tot_lean") == oth_t else 0)
            if opt.get("betman_reverse_rise"):
                reverse_flag = True

        evaluated.append({
            **opt,
            "model_prob": eff_share,
            "raw_matrix_prob": grid_share,
            "overseas_fair_prob": ov_fair,
            "edge_fair": edge_vs_betman,
            "support_count": sup_cnt,
            "conflict_count": con_cnt,
            "reverse_drift": reverse_flag,
            "triggers": _dedup_keep_order(reasons)[:5],
        })

    return evaluated


def select_proto_live_pick(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    evaluated: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Select the single most natural, orthodox road for Proto LIVE (`일반 승·패` first on protagonist wins,
    never forcing `-1 마핸` or bloated `3.5/4.5 언더` over open `1X2`!)."""
    if not evaluated:
        return None

    regime = board["regime"]
    plus1_verdict = synth["plus1_verdict"]
    grain = synth["score_grain"]
    protag = synth["grain_protagonist"]
    ov = dossier.get("overseas") or {}
    steam_all = set(ov.get("steam_sides") or []) | set(ov.get("ah_steam_sides") or [])
    main_tot_ln = float(board.get("main_totals_line") or 2.5)
    tot_lines_all = board.get("totals_lines") or []

    # Filter out exposed traps, reverse-drifting lines & bloated extreme alt-lines when standard lines exist
    clean_pool: List[Dict[str, Any]] = []
    for o in evaluated:
        mk = o["market_key"]
        sd = o["selection_side"]
        ln = o.get("line")

        if plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE") and mk == "handicap" and sd == "home" and (ln or 0) > 0:
            continue
        if protag in ("home", "away") and grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "CONTESTED_1GOAL_WIN"):
            if mk in ("1x2", "handicap") and sd != protag:
                continue
        if mk == "totals" and ln is not None and len(tot_lines_all) > 1:
            # Block bloated alt-totals (`3.5/4.5 언더`, `1.5 오버`) when standard balanced goal lines are open
            if (sd == "under" and float(ln) >= 3.5 and main_tot_ln < 3.5) or (sd == "over" and float(ln) <= 1.5):
                continue
            if abs(float(ln) - main_tot_ln) > 0.55 and abs(float(ln) - 2.5) > 0.55:
                continue
        if mk == "handicap" and ln is not None and sd in ("home", "away"):
            eff_l = float(ln) if sd == "home" else -float(ln)
            if eff_l >= 2.0:  # Block bloated `+2 / +3.5` filler shields on Proto LIVE
                continue
        if int(o["support_count"]) < int(o["conflict_count"]):
            continue
        clean_pool.append(o)

    non_rev = [o for o in clean_pool if not o["reverse_drift"]]
    pool = non_rev if non_rev else (clean_pool if clean_pool else list(evaluated))

    def _p_1x2(side: str) -> Optional[Dict[str, Any]]:
        for o in pool:
            if o["market_key"] == "1x2" and o["selection_side"] == side:
                return o
        return None

    def _p_hcap(side: str, mode: str) -> Optional[Dict[str, Any]]:
        cands = []
        for o in pool:
            if o["market_key"] == "handicap" and o["selection_side"] == side and o.get("line") is not None:
                eff = float(o["line"]) if side == "home" else -float(o["line"])
                if mode == "minus" and -1.5 - 1e-9 <= eff < 0.0:
                    cands.append(o)
                elif mode == "plus" and 0.0 < eff <= 1.5 + 1e-9:
                    cands.append(o)
        cands.sort(key=lambda x: abs(float(x["line"])))
        return cands[0] if cands else None

    def _p_main_tot(side: str) -> Optional[Dict[str, Any]]:
        cands = [
            o for o in pool
            if o["market_key"] == "totals"
            and o["selection_side"] == side
            and o.get("line") is not None
            and (float(o["line"]) <= 2.5 if side == "under" else 2.0 <= float(o["line"]) <= 3.0)
        ]
        if not cands and len(tot_lines_all) == 1:
            cands = [o for o in pool if o["market_key"] == "totals" and o["selection_side"] == side]
        cands.sort(key=lambda x: abs(float(x["line"]) - 2.5))
        return cands[0] if cands else None

    chosen: Optional[Dict[str, Any]] = None

    # --- Strict Stage-5 Orthodox Road Selection for Proto LIVE ---
    if grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "CONTESTED_1GOAL_WIN") and protag in ("home", "away"):
        # Rule 5.2: Always choose easy, straightforward `일반 승·패` first whenever `1X2` is open!
        chosen = _p_1x2(protag)
        if chosen is None:
            if grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN"):
                chosen = _p_hcap(protag, "minus")
            else:
                if len(synth["tot_signals"]["over"]) > len(synth["tot_signals"]["under"]) and (synth["lambda_home"] + synth["mu_away"]) >= 2.65:
                    chosen = _p_main_tot("over")
                if chosen is None:
                    chosen = _p_hcap(protag, "minus")

    elif grain == "FAV_BUBBLE_DIRECT_UPSET" and protag in ("home", "away"):
        opp_fav = "away" if protag == "home" else "home"
        fav_prof = (dossier.get("home") if opp_fav == "home" else dossier.get("away")) or {}
        dog_1x2 = _p_1x2(protag)
        dog_plus = _p_hcap(protag, "plus")
        if dog_1x2 and (fav_prof.get("heavy_rotation") or (protag in steam_all and float(dog_1x2["model_prob"]) >= 0.42) or dog_plus is None):
            chosen = dog_1x2
        elif dog_plus is not None:
            chosen = dog_plus
        else:
            chosen = dog_1x2

    elif grain == "FAV_BUBBLE_PLUS_SHIELD" and protag in ("home", "away"):
        chosen = _p_hcap(protag, "plus") or _p_1x2(protag) or _p_1x2("draw")

    elif grain == "TIGHT_DEADLOCK_DRAW":
        draw_1x2 = _p_1x2("draw")
        u_main = _p_main_tot("under")
        if draw_1x2 and ("draw" in steam_all or len(synth["pro_signals"]["draw"]) >= 3 or u_main is None):
            chosen = draw_1x2
        elif u_main and len(synth["tot_signals"]["under"]) >= len(synth["tot_signals"]["over"]):
            chosen = u_main
        else:
            chosen = draw_1x2

    if chosen is None:
        # Balanced fallback: prioritize genuine `1X2` leader or clear `2.5` totals direction
        tot_g_exp = synth["lambda_home"] + synth["mu_away"]
        if tot_g_exp >= 2.95 and len(synth["tot_signals"]["over"]) >= len(synth["tot_signals"]["under"]) + 2:
            chosen = _p_main_tot("over")
        elif tot_g_exp <= 2.15 and len(synth["tot_signals"]["under"]) >= len(synth["tot_signals"]["over"]) + 2:
            chosen = _p_main_tot("under")
        if chosen is None:
            one_x_two_cands = [
                o for o in pool
                if o["market_key"] == "1x2" and int(o["support_count"]) > int(o["conflict_count"])
            ]
            if one_x_two_cands:
                one_x_two_cands.sort(
                    key=lambda o: (int(o["support_count"]) - int(o["conflict_count"]), float(o["model_prob"])),
                    reverse=True,
                )
                chosen = one_x_two_cands[0]
        if chosen is None and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
            chosen = _p_hcap("away", "plus")
        if chosen is None:
            ranked_fb = sorted(
                pool,
                key=lambda o: (
                    1 if o["market_key"] == "1x2" else 0,
                    int(o["support_count"]) - int(o["conflict_count"]),
                    float(o["model_prob"]),
                ),
                reverse=True,
            )
            chosen = ranked_fb[0]

    best = dict(chosen)
    col_c = dossier.get("domains_collected", 0)
    app_c = dossier.get("domains_applicable", 0)
    best["score_grain"] = grain
    best["stat_badge"] = f"실전검증 {col_c}/{app_c}개 영역 · 논리우위 {best['support_count']}:{best['conflict_count']}"
    best["reason_ko"] = build_causal_narrative_ko(
        opt=best,
        board=board,
        dossier=dossier,
        synth=synth,
        role_ko="정석 타점",
    )
    return best


def select_manager_honeypot_pick(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    evaluated: Sequence[Dict[str, Any]],
    proto_pick: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Select ONE optimal Manager Investment Pick (`1X2` or `±Handicap` ONLY — Totals 100% excluded)
    strictly matched to the 5-Stage Score Grain, separating balanced `1X2` winners from bloated `+1` shields."""
    _ = proto_pick
    if dossier.get("data_state") == "DATA_PENDING":
        return None

    both_shots = bool(dossier.get("both_shots_observed"))
    h_prof = dossier.get("home") or {}
    a_prof = dossier.get("away") or {}
    ov = dossier.get("overseas") or {}
    steam_all = set(ov.get("steam_sides") or []) | set(ov.get("ah_steam_sides") or [])

    pro_sig = synth["pro_signals"]
    bf = synth["blowout_force"]
    tg = synth["tight_guard"]
    sr = synth["scoring_resistance"]
    dbk = synth["defensive_breakdown"]
    ucat = synth["upset_catalyst"]
    plus1_verdict = synth["plus1_verdict"]
    regime = board["regime"]
    is_tight_board = bool(board.get("is_tight_1x2_balance"))
    grain = synth["score_grain"]
    protag = synth["grain_protagonist"]

    # Rule 5.1: Exclude Under/Over 100%; ZERO arbitrary numeric odds cutoffs!
    eligible = [
        o for o in evaluated
        if o["market_key"] in ("1x2", "handicap")
        and not o["reverse_drift"]
    ]
    if not eligible:
        return None

    def _find_1x2(side: str) -> Optional[Dict[str, Any]]:
        for o in eligible:
            if o["market_key"] == "1x2" and o["selection_side"] == side:
                return o
        return None

    def _find_minus_hcap(side: str, min_depth: float, max_depth: float) -> List[Dict[str, Any]]:
        out = []
        for o in eligible:
            if o["market_key"] == "handicap" and o["selection_side"] == side and o.get("line") is not None:
                eff = float(o["line"]) if side == "home" else -float(o["line"])
                if -max_depth - 1e-9 <= eff <= -min_depth + 1e-9:
                    out.append(o)
        out.sort(key=lambda x: abs(float(x["line"])))
        return out

    def _find_plus_hcap(side: str) -> List[Dict[str, Any]]:
        out = []
        for o in eligible:
            if o["market_key"] == "handicap" and o["selection_side"] == side and o.get("line") is not None:
                eff = float(o["line"]) if side == "home" else -float(o["line"])
                if 0.0 < eff <= 1.5 + 1e-9:
                    out.append(o)
        out.sort(key=lambda x: abs(float(x["line"])))
        return out

    chosen_opt: Optional[Dict[str, Any]] = None
    role_ko = ""

    # --- Direct Stage-5 Manager Target Mapping (Role-Separated from Defensive Shields) ---
    if grain == "FAV_BUBBLE_DIRECT_UPSET" and protag in ("home", "away"):
        dog_1x2 = _find_1x2(protag)
        dog_plus = _find_plus_hcap(protag)
        if dog_1x2:
            chosen_opt = dog_1x2
            role_ko = "정배 균열·선발/전술 우위 일반 역배 직격"
        elif dog_plus and not is_tight_board:
            chosen_opt = dog_plus[0]
            role_ko = "강팀 거품·역습 상성 플핸 타점"

    elif grain == "FAV_BUBBLE_PLUS_SHIELD" and protag in ("home", "away"):
        dog_plus = _find_plus_hcap(protag)
        dog_1x2 = _find_1x2(protag)
        true_heavy_fav_board = (not is_tight_board) and regime in (
            "DEEP_HOME_MINUS_OPEN",
            "DEEP_AWAY_MINUS_OPEN",
            "MODERATE_HOME_MULTI_MINUS",
            "MODERATE_AWAY_MULTI_MINUS",
            "SINGLE_HOME_MINUS1_GUARD",
            "HOME_PLUS1_BAIT_OR_RESIST",
        )
        if dog_1x2 and (is_tight_board or (protag in steam_all and ucat[protag] >= 3)):
            chosen_opt = dog_1x2
            role_ko = "전술·배당 역전 역배 단통 승부처"
        elif dog_plus and true_heavy_fav_board:
            chosen_opt = dog_plus[0]
            role_ko = "강팀 정배 거품·실전 저항 검증 플핸 타점"
        elif dog_1x2:
            chosen_opt = dog_1x2
            role_ko = "정배 거품 공략 역배 승부처"

    elif grain == "BLOWOUT_ROUT" and protag in ("home", "away"):
        opp = "away" if protag == "home" else "home"
        hcap_deep = _find_minus_hcap(protag, 2.0, 4.5)
        hcap_1 = _find_minus_hcap(protag, 1.0, 1.5)
        opt_1x2 = _find_1x2(protag)
        m_sh = synth["summary"]["margin_shares"]
        m_4p = m_sh["home_4plus"] if protag == "home" else m_sh["away_4plus"]
        dom_lam = synth["lambda_home"] if protag == "home" else synth["mu_away"]

        if hcap_deep and both_shots:
            ultra_deep = [x for x in hcap_deep if abs(float(x["line"])) >= 2.5]
            two_line = [x for x in hcap_deep if abs(float(x["line"])) == 2.0]
            if ultra_deep and bf[protag] >= 6 and dbk[opp] >= 4 and dom_lam >= 3.05 and m_4p >= 0.26:
                chosen_opt = ultra_deep[-1]
            else:
                chosen_opt = two_line[0] if two_line else hcap_deep[0]
            eff_d = abs(float(chosen_opt["line"]))
            role_ko = f"주전화력·수비붕괴 일치 {eff_d:g}골차+ 깊은 마핸 직격"
        elif hcap_1:
            chosen_opt = hcap_1[0]
            role_ko = "화력 압도·상대 빈공 2골차+ 마핸 타점"
        elif opt_1x2:
            chosen_opt = opt_1x2
            role_ko = "전력·전술 완승 정석 승부처"

    elif grain == "CLEAN_2GOAL_WIN" and protag in ("home", "away"):
        opp = "away" if protag == "home" else "home"
        hcap_1 = _find_minus_hcap(protag, 1.0, 1.5)
        opt_1x2 = _find_1x2(protag)
        if hcap_1 and (both_shots or protag in steam_all) and sr[opp] <= 1:
            chosen_opt = hcap_1[0]
            role_ko = (
                "홈 +1 미끼 간파 원정 마핸 완승"
                if (protag == "away" and plus1_verdict == "BAIT_AWAY_CRUSH")
                else "무실점 제어·화력 우위 -1 마핸 타점"
            )
        elif opt_1x2:
            chosen_opt = opt_1x2
            role_ko = "공수 우위 검증 단통 승부처"

    elif grain == "CONTESTED_1GOAL_WIN" and protag in ("home", "away"):
        # Rule 4.5: Opponent scoring resistance alive (`2:1 / 1:2`) -> NEVER force `-1` minus handicap; pick honest 1X2!
        # Also skip ultra-compressed heavy mismatches (`DEEP_*_MINUS_OPEN`) where 1-goal risk blocks `-1` and `1X2` belongs to Proto LIVE.
        if regime not in ("DEEP_HOME_MINUS_OPEN", "DEEP_AWAY_MINUS_OPEN"):
            opt_1x2 = _find_1x2(protag)
            if opt_1x2:
                chosen_opt = opt_1x2
                role_ko = "상대 득점저항 감안 1골 차 정직 단통"

    elif grain == "TIGHT_DEADLOCK_DRAW":
        draw_1x2 = _find_1x2("draw")
        if draw_1x2 and ("draw" in steam_all or tg["home"] + tg["away"] >= 2 or len(pro_sig.get("draw") or []) >= 2):
            chosen_opt = draw_1x2
            role_ko = "수비블록·선방 상쇄 무승부 직격"

    elif grain == "BALANCED_CONTEST":
        # Rescue balanced 1X2 matchups when overseas/Betman flow and 5-stage signals align on a clean 1X2 side
        for cand_sd, cand_role in (
            ("home", "백중세 안방 전술·배당 우위 단통"),
            ("away", "백중세 원정 전술·배당 우위 단통"),
            ("draw", "백중세 수비 상쇄 무승부 승부처"),
        ):
            c_opt = _find_1x2(cand_sd)
            if c_opt and (cand_sd in steam_all or c_opt.get("betman_steam_drop")) and int(c_opt["support_count"]) >= int(c_opt["conflict_count"]) + 2:
                chosen_opt = c_opt
                role_ko = cand_role
                break

    if chosen_opt is None:
        return None

    # Pure Causal Consistency Requirement (Supporting evidence must strictly exceed conflicting evidence)
    sup_c = int(chosen_opt["support_count"])
    con_c = int(chosen_opt["conflict_count"])
    if sup_c <= con_c or sup_c == 0:
        return None

    col_c = int(dossier.get("domains_collected") or 0)
    app_c = max(1, int(dossier.get("domains_applicable") or 1))

    # Internal ordering key for ranking Top-10 valid causal picks without any odds multiplication
    grain_priority = {
        "BLOWOUT_ROUT": 6.0,
        "CLEAN_2GOAL_WIN": 5.6,
        "FAV_BUBBLE_DIRECT_UPSET": 5.5,
        "CONTESTED_1GOAL_WIN": 5.3,
        "FAV_BUBBLE_PLUS_SHIELD": 5.0,
        "TIGHT_DEADLOCK_DRAW": 4.9,
        "BALANCED_CONTEST": 4.7,
    }.get(grain, 4.5)
    xi_align = 1.5 if dossier.get("lineup_confirmed") else (0.7 if dossier.get("partial_lineup_confirmed") else 0.0)
    shots_align = 1.2 if both_shots else 0.0
    mkt_align = 1.0 if (chosen_opt["selection_side"] in steam_all or chosen_opt.get("betman_steam_drop")) else 0.0
    causal_order_score = round(
        grain_priority + (sup_c - con_c) * 1.35 + (col_c / app_c) * 2.5 + xi_align + shots_align + mkt_align,
        3,
    )

    badge = f"실전검증 {col_c}/{app_c}개 영역 · 논리우위 {sup_c}:{con_c}"
    reason_ko = build_causal_narrative_ko(
        opt=chosen_opt,
        board=board,
        dossier=dossier,
        synth=synth,
        role_ko=role_ko,
    )

    return {
        **chosen_opt,
        "conviction_score": causal_order_score,
        "score_grain": grain,
        "role_ko": role_ko,
        "stat_badge": badge,
        "reason_ko": reason_ko,
        "secondary_honeypot": None,
    }


# ---------------------------------------------------------------------------
# 4. Single-Match & Full-Round Batch Orchestrator (Proto + TOP3 + Manager + Toto14)
# ---------------------------------------------------------------------------
def analyze_single_match(
    betman_match: Dict[str, Any],
    dossier: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Run full unsuppressed 5-stage causal analysis on one match without pre-excluding any fixture."""
    ref_now = now_ts if now_ts is not None else time.time()
    board = analyze_betman_board(betman_match)
    kts = dossier.get("kickoff_ts")
    sec_to_ko = (float(kts) - ref_now) if kts is not None else 999999.0
    within_3h = bool(kts is not None and sec_to_ko <= 10800.0)

    data_state = str(dossier.get("data_state") or "DATA_PENDING")
    if data_state == "DATA_PENDING":
        return {
            "match_id": str(betman_match.get("id") or dossier.get("match_id") or ""),
            "fixture_id": dossier.get("fixture_id"),
            "home": dossier.get("home_ko") or betman_match.get("home"),
            "away": dossier.get("away_ko") or betman_match.get("away"),
            "league": dossier.get("league_ko") or betman_match.get("league"),
            "match_time": betman_match.get("match_time") or betman_match.get("time"),
            "kickoff_ts": kts,
            "home_logo": dossier.get("home_logo"),
            "away_logo": dossier.get("away_logo"),
            "gate_state": "DATA_PENDING",
            "gate_reason": dossier.get("data_reason") or "양 팀 실전 스탯 수집 대기 중입니다.",
            "board": board,
            "proto_pick": None,
            "manager_pick": None,
            "evaluated_options": [],
            "synth": None,
            "lineup_badge": dossier.get("lineup_badge"),
        }

    if not board["full_markets_open"] and not within_3h and board["has_1x2"]:
        missing_mk = [
            nm for ok, nm in (
                (board["has_1x2"], "승무패"),
                (board["has_handicap"], "핸디캡"),
                (board["has_totals"], "언오버"),
            ) if not ok
        ]
        synth_pre = synthesize_evidence_and_distribution(board, dossier)
        return {
            "match_id": str(betman_match.get("id") or dossier.get("match_id") or ""),
            "fixture_id": dossier.get("fixture_id"),
            "home": dossier.get("home_ko") or betman_match.get("home"),
            "away": dossier.get("away_ko") or betman_match.get("away"),
            "league": dossier.get("league_ko") or betman_match.get("league"),
            "match_time": betman_match.get("match_time") or betman_match.get("time"),
            "kickoff_ts": kts,
            "home_logo": dossier.get("home_logo"),
            "away_logo": dossier.get("away_logo"),
            "gate_state": "MARKET_WAIT",
            "gate_reason": f"베트맨 {'·'.join(missing_mk)} 기준점 오픈 대기 중 (전 마켓 오픈 또는 마감 3시간 전 확정)",
            "board": board,
            "proto_pick": None,
            "manager_pick": None,
            "evaluated_options": [],
            "synth": synth_pre,
            "lineup_badge": dossier.get("lineup_badge"),
        }

    synth = synthesize_evidence_and_distribution(board, dossier)
    evaluated = evaluate_all_options(board, dossier, synth)
    proto_pick = select_proto_live_pick(board, dossier, synth, evaluated)
    manager_pick = select_manager_honeypot_pick(board, dossier, synth, evaluated, proto_pick)

    gate_st = "T3H_1X2_ONLY" if (not board["full_markets_open"] and within_3h) else "READY"
    return {
        "match_id": str(betman_match.get("id") or dossier.get("match_id") or ""),
        "fixture_id": dossier.get("fixture_id"),
        "home": dossier.get("home_ko") or betman_match.get("home"),
        "away": dossier.get("away_ko") or betman_match.get("away"),
        "league": dossier.get("league_ko") or betman_match.get("league"),
        "match_time": betman_match.get("match_time") or betman_match.get("time"),
        "kickoff_ts": kts,
        "home_logo": dossier.get("home_logo"),
        "away_logo": dossier.get("away_logo"),
        "gate_state": gate_st,
        "gate_reason": "",
        "board": board,
        "synth": synth,
        "evaluated_options": evaluated,
        "proto_pick": proto_pick,
        "manager_pick": manager_pick,
        "lineup_badge": dossier.get("lineup_badge"),
        "domains_collected": dossier.get("domains_collected"),
        "domains_applicable": dossier.get("domains_applicable"),
    }


def _norm_pair_token(name: Any) -> str:
    return "".join(ch for ch in str(name or "").strip().casefold() if ch.isalnum())


def analyze_toto14_round(
    toto_matches: Sequence[Dict[str, Any]],
    dossiers_by_id: Dict[str, Dict[str, Any]],
    proto_lookup_by_pair: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Analyze Soccer Toto 14 strictly via real collected data & 5-stage logic (ZERO public-poll fallback!)."""
    m_ord = {"승": 0, "무": 1, "패": 2}
    slate: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[float, int]] = []

    norm_proto_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (ph, pa), pv in (proto_lookup_by_pair or {}).items():
        norm_proto_lookup[(_norm_pair_token(ph), _norm_pair_token(pa))] = pv

    for idx, tm in enumerate(toto_matches):
        mid = str(tm.get("id") or f"TOTO_{idx + 1:02d}")
        hm = str(tm.get("home") or "").strip()
        aw = str(tm.get("away") or "").strip()
        lg = str(tm.get("league") or "축구").strip()
        dos = dict(dossiers_by_id.get(mid) or {})
        dos.setdefault("home_ko", hm)
        dos.setdefault("away_ko", aw)
        dos.setdefault("league_ko", lg)

        nh, na = _norm_pair_token(hm), _norm_pair_token(aw)
        pm_ref = (
            (proto_lookup_by_pair or {}).get((hm, aw))
            or norm_proto_lookup.get((nh, na))
        )
        if pm_ref is None and nh and na:
            for (k_h, k_a), pv in norm_proto_lookup.items():
                if (k_h.startswith(nh) or nh.startswith(k_h)) and (k_a.startswith(na) or na.startswith(k_a)):
                    pm_ref = pv
                    break
        board = analyze_betman_board(pm_ref or {})

        # Run 5-stage synthesis strictly on real stats, tactics, H2H & overseas/Proto odds
        synth = synthesize_evidence_and_distribution(board, dos)
        s1x2 = synth["summary"]["share_1x2"]
        sh, sd_w, sa = s1x2["home"], s1x2["draw"], s1x2["away"]
        exp_sc = synth["summary"]["expected_score"]
        badges = synth["domain_badges"]
        pro_sig = synth["pro_signals"]
        ov = dos.get("overseas") or {}
        steam_all = set(ov.get("steam_sides") or []) | set(ov.get("ah_steam_sides") or [])
        grain = synth["score_grain"]
        protag = synth["grain_protagonist"]
        tot_exp_g = synth["lambda_home"] + synth["mu_away"]

        share_map = {"승": sh, "무": sd_w, "패": sa}
        ordered_marks = sorted(("승", "무", "패"), key=lambda k: share_map[k], reverse=True)
        prim = ordered_marks[0]
        sec = ordered_marks[1]

        # 5-Stage Causal Mark Determination (prevents 36-cell vs 9-cell grid sum bias from erasing true `무` deadlocks!)
        win_gap = abs(sh - sa)
        sig_gap = abs(len(pro_sig["home"]) - len(pro_sig["away"]))
        is_causal_draw_deadlock = (
            grain == "TIGHT_DEADLOCK_DRAW"
            or (
                grain in ("BALANCED_CONTEST", "FAV_BUBBLE_PLUS_SHIELD")
                and win_gap <= 0.068
                and sig_gap <= 1
                and sd_w >= 0.248
                and (
                    len(pro_sig["draw"]) >= 1
                    or "draw" in steam_all
                    or tot_exp_g <= 2.48
                    or exp_sc in ("0:0", "1:1")
                )
            )
            or (win_gap <= 0.095 and "draw" in steam_all and len(pro_sig["draw"]) >= 2)
        )

        if is_causal_draw_deadlock:
            prim = "무"
            sec = "승" if sh >= sa else "패"
            if ":" in exp_sc:
                eh_s, ea_s = exp_sc.split(":", 1)
                if eh_s != ea_s:
                    exp_sc = "0:0" if tot_exp_g < 1.55 else "1:1"
        elif grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "CONTESTED_1GOAL_WIN", "FAV_BUBBLE_DIRECT_UPSET") and protag in ("home", "away"):
            prim = "승" if protag == "home" else "패"
            if grain in ("CONTESTED_1GOAL_WIN", "FAV_BUBBLE_DIRECT_UPSET") and sd_w >= 0.245 and win_gap <= 0.16 and tot_exp_g <= 2.95:
                sec = "무"
            else:
                rem_marks = sorted([m for m in ("승", "무", "패") if m != prim], key=lambda k: share_map[k], reverse=True)
                sec = rem_marks[0]
        elif grain == "FAV_BUBBLE_PLUS_SHIELD" and protag in ("home", "away"):
            dog_mk = "승" if protag == "home" else "패"
            if len(pro_sig[protag]) > len(pro_sig["away" if protag == "home" else "home"]) and share_map[dog_mk] >= sd_w:
                prim = dog_mk
                sec = "무"
            else:
                prim = "무"
                sec = dog_mk
                if ":" in exp_sc and exp_sc.split(":")[0] != exp_sc.split(":")[1]:
                    exp_sc = "1:1"

        gap_12 = abs(share_map[prim] - share_map[sec])
        lead_side = {"승": "home", "무": "draw", "패": "away"}[prim]
        oth_side = "away" if lead_side == "home" else ("home" if lead_side == "away" else "draw")
        net_lead_sig = len(pro_sig.get(lead_side) or []) - (len(pro_sig.get(oth_side) or []) if lead_side in ("home", "away") else 0)

        is_pillar = bool(
            prim in ("승", "패")
            and grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN")
            and (gap_12 >= 0.16 or net_lead_sig >= 3)
        )
        cand_mm = sorted([prim, sec], key=lambda k: m_ord[k])

        mock_opt = {"market_key": "1x2", "selection_side": lead_side, "raw_pick": f"단통 {prim}", "decimal_odds": 0.0}
        reason_ko = build_causal_narrative_ko(
            opt=mock_opt,
            board=board,
            dossier=dos,
            synth=synth,
            role_ko=f"주력 {prim} · 유력결 {exp_sc}",
        )

        row = {
            "game_no": int(tm.get("num") or tm.get("game_no") or (idx + 1)),
            "id": mid,
            "toto_match_id": mid,
            "round_id": tm.get("round_id"),
            "fixture_id": dos.get("fixture_id"),
            "league": lg,
            "home": hm,
            "away": aw,
            "time": tm.get("match_time") or tm.get("time") or "",
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "selection_side": lead_side,
            "pick": f"일반 {prim}",
            "label": f"일반 {prim}",
            "primary_mark": prim,
            "secondary_mark": sec,
            "is_pillar": is_pillar,
            "score_grain": grain,
            "ticket_double_active": False,
            "ticket_marks": [prim],
            "multi_marks": [prim],
            "multi_pick_label": prim,
            "candidate_multi_marks": cand_mm,
            "candidate_multi_label": "+".join(cand_mm),
            "prob": 0.0,
            "secondary_prob": 0.0,
            "multi_prob": 0.0,
            "expected_score": exp_sc,
            "reason_ko": reason_ko,
            "domain_badges": badges,
        }
        slate.append(row)
        if not is_pillar:
            closeness = (
                (1.0 - gap_12)
                + share_map[sec]
                + (0.14 if grain in ("FAV_BUBBLE_PLUS_SHIELD", "BALANCED_CONTEST", "TIGHT_DEADLOCK_DRAW") else 0.0)
                + (0.08 if len(pro_sig.get("draw") or []) >= 2 else 0.0)
            )
            swing_candidates.append((closeness, idx))

    swing_candidates.sort(key=lambda x: x[0], reverse=True)
    max_doubles = min(3, len(swing_candidates))
    for rk, (_, s_idx) in enumerate(swing_candidates[:max_doubles], start=1):
        it = slate[s_idx]
        c_mm = it["candidate_multi_marks"]
        it.update({
            "swing_rank": rk,
            "ticket_double_active": True,
            "ticket_marks": c_mm,
            "multi_marks": c_mm,
            "multi_pick_label": "+".join(c_mm),
        })

    return slate


def analyze_full_round(
    proto_matches: Sequence[Dict[str, Any]],
    proto_dossiers: Dict[str, Dict[str, Any]],
    *,
    toto_matches: Sequence[Dict[str, Any]] = (),
    toto_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Master batch orchestrator returning Proto LIVE, TOP 3, Standalone Manager Picks, and Toto 14."""
    ref_now = now_ts if now_ts is not None else time.time()
    proto_results: List[Dict[str, Any]] = []
    top3_pool: List[Tuple[Tuple[float, ...], Dict[str, Any]]] = []
    manager_pool: List[Tuple[float, Dict[str, Any]]] = []
    proto_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}

    for pm in proto_matches:
        mid = str(pm.get("id") or "")
        hm, aw = str(pm.get("home") or "").strip(), str(pm.get("away") or "").strip()
        proto_by_pair[(hm, aw)] = pm
        dos = proto_dossiers.get(mid) or {}
        res = analyze_single_match(pm, dos, now_ts=ref_now)
        proto_results.append(res)

        kts = res.get("kickoff_ts")
        is_upcoming = bool(kts is None or float(kts) > ref_now)

        p_pick = res.get("proto_pick")
        if (
            p_pick
            and is_upcoming
            and dos.get("data_state") != "DATA_PENDING"
            and not p_pick.get("reverse_drift")
            and int(p_pick["support_count"]) > int(p_pick["conflict_count"])
        ):
            both_shots_bonus = 1 if dos.get("both_shots_observed") else 0
            xi_bonus = 1 if dos.get("lineup_confirmed") else 0
            t3_key = (
                both_shots_bonus,
                xi_bonus,
                int(p_pick["support_count"]) - int(p_pick["conflict_count"]),
                int(dos.get("domains_collected") or 0),
                round(float(p_pick["model_prob"]), 4),
            )
            top3_pool.append((t3_key, {
                **p_pick,
                "match_id": mid,
                "fixture_id": res.get("fixture_id"),
                "home": res["home"],
                "away": res["away"],
                "league": res["league"],
                "match_time": res["match_time"],
                "kickoff_ts": kts,
                "home_logo": res.get("home_logo"),
                "away_logo": res.get("away_logo"),
                "lineup_badge": res.get("lineup_badge"),
            }))

        m_pick = res.get("manager_pick")
        if m_pick and is_upcoming:
            manager_pool.append((float(m_pick["conviction_score"]), {
                **m_pick,
                "match_id": mid,
                "fixture_id": res.get("fixture_id"),
                "home": res["home"],
                "away": res["away"],
                "match": f"{res['home']} vs {res['away']}",
                "league": res["league"],
                "competition": res["league"],
                "match_time": res["match_time"],
                "kickoff_ts": kts,
                "home_logo": res.get("home_logo"),
                "away_logo": res.get("away_logo"),
                "lineup_badge": res.get("lineup_badge"),
            }))

    top3_pool.sort(key=lambda x: x[0], reverse=True)
    proto_top3 = [{**item, "top_rank": i} for i, (_, item) in enumerate(top3_pool[:3], start=1)]

    manager_pool.sort(key=lambda x: x[0], reverse=True)
    owner_slate = [{**item, "owner_rank": i, "member_rank": i} for i, (_, item) in enumerate(manager_pool[:10], start=1)]

    toto14_slate = analyze_toto14_round(
        toto_matches,
        toto_dossiers or {},
        proto_lookup_by_pair=proto_by_pair,
    ) if toto_matches else []

    return {
        "engine_version": ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_slate,
        "paid_member_top1": owner_slate[0] if owner_slate else None,
        "premium_member_top2": owner_slate[:2],
        "six_ticket_guide": [],
        "toto14_slate": toto14_slate,
    }

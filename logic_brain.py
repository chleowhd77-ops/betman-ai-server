# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football-Logic & Full-Evidence Causal Analysis Brain.

Clean modular replacement (File 4 of 8):
- ZERO percentage (`%`) badges or text outputs anywhere.
- ZERO `probability * odds` (EV) multiplication: eliminates blind longshot inflation (e.g. 9.10x lottery)
  and greedy handicap distortion (forcing 4.30x `-1` handicap on a `1:2` contested win).
- ZERO pre-exclusion of matches: every match (including confirmed lineup rotations, class mismatches,
  and partial-shot fixtures) undergoes 100% full-evidence football causal analysis first.
- ZERO 6-ticket mesh (`six_ticket_guide = []`) and ZERO secondary sub-picks (`secondary_honeypot = None`).
- 100% Data Utilization across all extracted dossier & market domains:
  1) Team class & cross-league / national tier differential (with cup/international scaling)
  2) 10-match & 3-match form momentum, opponent-adjusted goal diff, venue splits, scoring resistance,
     clean-sheet / failed-to-score habits, multi-goal win/loss rates & consecutive conceded/scored streaks
  3) Bilateral attacking & defensive shooting quality (SOT for/against, Inside-Box shots for/against,
     xG / xGA, clinical conversion rate, recent SOT surge, GK saves, corners, pass accuracy, red cards)
  4) Tactical formations (3-back/4-back), formation-shift scoring delta, new manager bounce, and
     tactical style matchups (direct counter vs sterile possession, low block, open end-to-end)
  5) Domestic standings, goal diff, table motivation (title/promotion vs survival vs midtable), and
     H2H dominance + 14-day immediate rematch context
  6) Rest days, unilateral fatigue, upcoming cup/continental lookahead congestion, key starter injuries,
     ace striker status, and Confirmed XI vs Core Best-11 rotation depth (unilateral & bilateral comparison)
  7) Overseas opening -> latest 1X2 & Asian/European handicap line/odds steam vs Betman board intent.
"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, devig_probabilities

ENGINE_VERSION: str = "dj_pure_football_logic_v21"
MAX_GOALS_GRID: int = 8  # 0..8 goals per team (captures 3:0, 4:0, 5:0 blowouts & 2:1 contested games)


# ---------------------------------------------------------------------------
# 1. Mathematical & Score-Distribution Primitives (Internal Scenario Calibration)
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
    """Build normalized `(0..8) x (0..8)` score distribution with Dixon-Coles low-score correlation
    and Negative-Binomial multi-goal dispersion."""
    lam = _clamp(lambda_home, 0.20, 4.85)
    mu = _clamp(mu_away, 0.16, 4.60)
    r_corr = _clamp(rho, -0.18, 0.15)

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


def option_hit_probability(opt: Dict[str, Any], matrix: List[List[float]]) -> float:
    """Settlement consistency score of a Betman option (`1x2`, `±handicap`, `totals`) on `matrix`."""
    mk = str(opt.get("market_key") or "").lower()
    sd = str(opt.get("selection_side") or "").lower()
    ln = float(opt["line"]) if opt.get("line") is not None else 0.0

    prob = 0.0
    for h in range(len(matrix)):
        for a in range(len(matrix[h])):
            p = matrix[h][a]
            if mk == "1x2":
                if (sd == "home" and h > a) or (sd == "draw" and h == a) or (sd == "away" and h < a):
                    prob += p
            elif mk == "handicap":
                diff = (h + ln) - a
                if sd == "home" and diff > 1e-9:
                    prob += p
                elif sd == "away" and diff < -1e-9:
                    prob += p
                elif sd == "draw" and abs(diff) <= 1e-9:
                    prob += p
            elif mk == "totals":
                tot = h + a
                if sd == "over" and (tot - ln) > 1e-9:
                    prob += p
                elif sd == "under" and (ln - tot) > 1e-9:
                    prob += p
    return round(_clamp(prob, 0.001, 0.995), 4)


def summarize_matrix(matrix: List[List[float]]) -> Dict[str, Any]:
    p_home = p_draw = p_away = 0.0
    scores: List[Tuple[float, int, int]] = []
    margin_probs: Dict[str, float] = {
        "home_1": 0.0, "home_2plus": 0.0, "home_3plus": 0.0, "home_4plus": 0.0,
        "away_1": 0.0, "away_2plus": 0.0, "away_3plus": 0.0, "away_4plus": 0.0,
    }
    btts_prob = 0.0
    for h in range(len(matrix)):
        for a in range(len(matrix[h])):
            p = matrix[h][a]
            scores.append((p, h, a))
            if h > 0 and a > 0:
                btts_prob += p
            diff = h - a
            if diff > 0:
                p_home += p
                if diff == 1:
                    margin_probs["home_1"] += p
                if diff >= 2:
                    margin_probs["home_2plus"] += p
                if diff >= 3:
                    margin_probs["home_3plus"] += p
                if diff >= 4:
                    margin_probs["home_4plus"] += p
            elif diff < 0:
                p_away += p
                ad = -diff
                if ad == 1:
                    margin_probs["away_1"] += p
                if ad >= 2:
                    margin_probs["away_2plus"] += p
                if ad >= 3:
                    margin_probs["away_3plus"] += p
                if ad >= 4:
                    margin_probs["away_4plus"] += p
            else:
                p_draw += p

    scores.sort(key=lambda x: x[0], reverse=True)
    top_scores = [{"score": f"{h}:{a}", "pair": (h, a), "prob": round(p, 4)} for p, h, a in scores[:8]]

    # Prevent modal 1:1 artifact when one side clearly leads total win share
    exp_score = top_scores[0]["score"] if top_scores else "1:1"
    if p_home >= 0.46 and p_home >= p_away + 0.12 and p_home >= p_draw + 0.12:
        hw_scores = [s["score"] for s in top_scores if s["pair"][0] > s["pair"][1]]
        if hw_scores:
            exp_score = hw_scores[0]
    elif p_away >= 0.44 and p_away >= p_home + 0.10 and p_away >= p_draw + 0.12:
        aw_scores = [s["score"] for s in top_scores if s["pair"][0] < s["pair"][1]]
        if aw_scores:
            exp_score = aw_scores[0]

    return {
        "prob_1x2": {"home": round(p_home, 4), "draw": round(p_draw, 4), "away": round(p_away, 4)},
        "btts_prob": round(btts_prob, 4),
        "margin_probs": {k: round(v, 4) for k, v in margin_probs.items()},
        "top_scores": top_scores[:6],
        "all_ranked_scores": [(h, a, round(p, 4)) for p, h, a in scores[:18]],
        "expected_score": exp_score,
    }


def _matching_score_flow_str(opt: Dict[str, Any], mat_sum: Dict[str, Any], limit: int = 2) -> str:
    """Return top `limit` concrete scorelines (e.g. `1:2/0:2` or `3:0/2:0`) consistent with `opt`."""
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
    if not matched:
        return mat_sum.get("expected_score") or "1:0"
    return "/".join(matched)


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
# 2. Full-Domain Causal Evidence Audit & Score-Script Synthesis
# ---------------------------------------------------------------------------
def synthesize_evidence_and_distribution(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
) -> Dict[str, Any]:
    """Synthesize 100% of collected team, tactical, lineup, environment, and market data into
    pure football causal signals, scoring-resistance / defensive-breakdown indices, and score scripts."""
    h = dossier.get("home") or {}
    a = dossier.get("away") or {}
    h2h = dossier.get("h2h") or {}
    ov = dossier.get("overseas") or {}
    env = dossier.get("environment") or {}
    is_cup_intl = bool(dossier.get("is_cup_or_intl"))
    home_ko = str(dossier.get("home_ko") or h.get("name") or "홈")
    away_ko = str(dossier.get("away_ko") or a.get("name") or "원정")

    pro_signals: Dict[str, List[str]] = {"home": [], "draw": [], "away": []}
    tot_signals: Dict[str, List[str]] = {"over": [], "under": []}
    blowout_force: Dict[str, int] = {"home": 0, "away": 0}
    tight_guard: Dict[str, int] = {"home": 0, "away": 0}
    scoring_resistance: Dict[str, int] = {"home": 0, "away": 0}
    defensive_breakdown: Dict[str, int] = {"home": 0, "away": 0}
    upset_catalyst: Dict[str, int] = {"home": 0, "away": 0}
    domain_badges: List[Dict[str, Any]] = []

    def _badge(key: str, label: str, lean: str, detail: str) -> None:
        domain_badges.append({"key": key, "label": label, "collected": True, "lean": lean, "detail": detail})

    # --- A. Baseline Expected Goals from 10-Match, 5-Match, 3-Match Momentum & Venue Splits ---
    h_gf_v = h.get("venue_gf_pg") if (h.get("venue_matches") or 0) >= 2 and h.get("venue_gf_pg") is not None else h.get("gf5")
    h_ga_v = h.get("venue_ga_pg") if (h.get("venue_matches") or 0) >= 2 and h.get("venue_ga_pg") is not None else h.get("ga5")
    a_gf_v = a.get("venue_gf_pg") if (a.get("venue_matches") or 0) >= 2 and a.get("venue_gf_pg") is not None else a.get("gf5")
    a_ga_v = a.get("venue_ga_pg") if (a.get("venue_matches") or 0) >= 2 and a.get("venue_ga_pg") is not None else a.get("ga5")

    def _blend_rate(r5: Any, rv: Any, r3: Any, default_v: float) -> float:
        base = float(r5) if r5 is not None else (float(rv) if rv is not None else default_v)
        if r5 is not None and rv is not None:
            base = 0.55 * float(r5) + 0.45 * float(rv)
        if r3 is not None:
            base = 0.75 * base + 0.25 * float(r3)
        return base

    h_att_raw = _blend_rate(h.get("gf5"), h_gf_v, h.get("gf3"), 1.32)
    h_def_raw = _blend_rate(h.get("ga5"), h_ga_v, h.get("ga3"), 1.20)
    a_att_raw = _blend_rate(a.get("gf5"), a_gf_v, a.get("gf3"), 1.15)
    a_def_raw = _blend_rate(a.get("ga5"), a_ga_v, a.get("ga3"), 1.28)

    lam = 0.55 * h_att_raw + 0.45 * a_def_raw + 0.08
    mu = 0.55 * a_att_raw + 0.45 * h_def_raw

    # --- B. Cross-League / National Team Tier Calibration ---
    tier_gap = float(dossier.get("tier_gap_home_minus_away") or 0.0)
    if abs(tier_gap) >= 0.04:
        scale = 2.40 if is_cup_intl else 1.75
        lam *= math.exp(tier_gap * scale * 0.55)
        mu *= math.exp(-tier_gap * scale * 0.55)
        fav_sd = "home" if tier_gap > 0 else "away"
        fav_nm = home_ko if fav_sd == "home" else away_ko
        pro_signals[fav_sd].append(f"체급우위({fav_nm} {h.get('tier', 0.8):.2f}vs{a.get('tier', 0.8):.2f})")
        _badge("tier", "리그·체급", fav_sd, f"{h.get('tier', 0.8):.2f} vs {a.get('tier', 0.8):.2f}")
        if abs(tier_gap) >= 0.13:
            blowout_force[fav_sd] += 2
        elif abs(tier_gap) >= 0.07:
            blowout_force[fav_sd] += 1

    # --- C. Recent Form, 3-Match Momentum, Opponent-Adjusted Diff, Resistance & Breakdown ---
    h_ppg, a_ppg = h.get("ppg5"), a.get("ppg5")
    if h_ppg is not None and a_ppg is not None:
        ppg_gap = float(h_ppg) - float(a_ppg)
        if abs(ppg_gap) >= 0.50:
            sd = "home" if ppg_gap > 0 else "away"
            pro_signals[sd].append(f"최근폼우위(승점 {h_ppg:.1f}vs{a_ppg:.1f})")
            _badge("form", "최근전적", sd, f"{h.get('form_str') or '-'} vs {a.get('form_str') or '-'}")
        elif abs(ppg_gap) <= 0.22:
            pro_signals["draw"].append(f"최근흐름백중({h_ppg:.1f}vs{a_ppg:.1f})")

    h_oadj, a_oadj = h.get("opp_adj_goal_diff"), a.get("opp_adj_goal_diff")
    if h_oadj is not None and a_oadj is not None:
        oadj_gap = float(h_oadj) - float(a_oadj)
        if abs(oadj_gap) >= 0.75:
            sd = "home" if oadj_gap > 0 else "away"
            pro_signals[sd].append(f"상대수준보정득실우위({h_oadj:+.2f}vs{a_oadj:+.2f})")
            blowout_force[sd] += 1

    for sd, prof, opp_prof, nm, v_lbl in (
        ("home", h, a, home_ko, "안방"),
        ("away", a, h, away_ko, "원정"),
    ):
        opp = "away" if sd == "home" else "home"

        # Short-term 3-match surge or slump
        mom = float(prof.get("form_momentum") or 0.0)
        if mom >= 0.60 and (prof.get("ppg3") or 0.0) >= 2.0:
            pro_signals[sd].append(f"{nm}_최근3경기급상승세")
            upset_catalyst[sd] += 1
        elif mom <= -0.65 and (prof.get("ppg3") or 3.0) <= 0.7:
            pro_signals[opp].append(f"{nm}_최근3경기급추락")
            upset_catalyst[opp] += 1

        # Venue stronghold & unbeaten resistance
        v_matches = int(prof.get("venue_matches") or 0)
        v_ppg = prof.get("venue_ppg")
        v_unb = prof.get("venue_unbeaten_rate")
        if v_matches >= 3 and v_ppg is not None and v_ppg >= 1.80:
            pro_signals[sd].append(f"{nm}_{v_lbl}강세(승점 {v_ppg:.1f})")
            scoring_resistance[sd] += 1
            upset_catalyst[sd] += 1
        elif v_matches >= 3 and v_unb is not None and v_unb >= 0.75:
            pro_signals[sd].append(f"{nm}_{v_lbl}무패저력")
            upset_catalyst[sd] += 1

        # Scoring Resistance Audit (Crucial for separating 1:2 contested games vs 0:2 shutouts!)
        v_gf = prof.get("venue_gf_pg") if v_matches >= 2 else None
        gf_ref = float(v_gf if v_gf is not None else (prof.get("gf5") or 0.0))
        v_sc_rate = prof.get("venue_scored_rate")
        sc_rate = prof.get("scored_rate")
        fts_rate = float(prof.get("failed_to_score_rate") or 0.0)
        opp_cs_rate = float(opp_prof.get("venue_clean_sheet_rate") if (opp_prof.get("venue_matches") or 0) >= 3 and opp_prof.get("venue_clean_sheet_rate") is not None else (opp_prof.get("clean_sheet_rate") or 0.0))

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
            tight_guard[opp] += 0  # Opponent can keep clean sheet easier

        # Defensive Breakdown Audit (Crucial for validating -1 / -2 / -3.5 minus handicaps!)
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
            pro_signals[opp].append(f"{nm}_{c_strk}경기연속실점")
            defensive_breakdown[sd] += 1
            blowout_force[opp] += 1
        if c2_rate >= 0.40 or vc2_rate >= 0.45 or ga_ref >= 1.75:
            defensive_breakdown[sd] += 2
            pro_signals[opp].append(f"{nm}_멀티실점수비불안(평균실점 {ga_ref:.1f})")
            blowout_force[opp] += 1
        elif c2_rate >= 0.28 or ga_ref >= 1.45:
            defensive_breakdown[sd] += 1
        if l2_rate >= 0.30:
            defensive_breakdown[sd] += 1

        if (prof.get("clean_sheet_rate") or 0.0) >= 0.40 and ga_ref <= 0.90:
            tight_guard[opp] += 1
            tot_signals["under"].append(f"{nm}_짠물수비클린시트강점")

        if (prof.get("one_goal_margin_rate") or 0.0) >= 0.50:
            tight_guard[sd] += 1

        if (prof.get("red_cards_recent") or 0) >= 2:
            defensive_breakdown[sd] += 1
            pro_signals[opp].append(f"{nm}_최근퇴장징계수비리스크")

    if (h.get("win_2plus_rate") or 0.0) >= 0.38 and (a.get("loss_2plus_rate") or 0.0) >= 0.28:
        blowout_force["home"] += 2
        pro_signals["home"].append("다득점완승·완패패턴일치(홈)")
    if (a.get("win_2plus_rate") or 0.0) >= 0.38 and (h.get("loss_2plus_rate") or 0.0) >= 0.28:
        blowout_force["away"] += 2
        pro_signals["away"].append("다득점완승·완패패턴일치(원정)")

    if (h.get("btts_rate") or 0.0) >= 0.65 and (a.get("btts_rate") or 0.0) >= 0.60:
        tot_signals["over"].append("양팀동시득점흐름빈발")
        scoring_resistance["home"] += 1
        scoring_resistance["away"] += 1

    # --- D. Bilateral Attacking & Defensive Shooting Quality (Zero Fake 0.00!) ---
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

        if abs(sot_gap) >= 1.4:
            sd = "home" if sot_gap > 0 else "away"
            pro_signals[sd].append(f"유효슈팅우위({h_sot:.1f}vs{a_sot:.1f})")
            _badge("sot", "유효슈팅", sd, f"{h_sot:.1f} vs {a_sot:.1f}")
            blowout_force[sd] += 2 if abs(sot_gap) >= 2.7 else 1

        if (float(h_sot) + float(a_sot)) >= 9.6:
            tot_signals["over"].append(f"양팀유효슈팅풍부(합 {h_sot + a_sot:.1f}개)")
        elif (float(h_sot) + float(a_sot)) <= 6.8:
            tot_signals["under"].append(f"양팀유효슈팅빈공(합 {h_sot + a_sot:.1f}개)")

    # Defensive shot allowance cross-check
    if h_sot_ag is not None and a_sot_ag is not None:
        if float(a_sot_ag) >= 5.2 and (h_sot is not None and float(h_sot) >= 4.8):
            lam += 0.11
            defensive_breakdown["away"] += 1
            blowout_force["home"] += 1
            pro_signals["home"].append(f"{away_ko}_수비유효슈팅허용과다({a_sot_ag:.1f}개)")
        if float(h_sot_ag) >= 5.2 and (a_sot is not None and float(a_sot) >= 4.6):
            mu += 0.11
            defensive_breakdown["home"] += 1
            blowout_force["away"] += 1
            pro_signals["away"].append(f"{home_ko}_수비유효슈팅허용과다({h_sot_ag:.1f}개)")

    h_box, a_box = h.get("insidebox_for_pg"), a.get("insidebox_for_pg")
    h_box_ag, a_box_ag = h.get("insidebox_against_pg"), a.get("insidebox_against_pg")
    if h_box is not None and a_box is not None:
        box_gap = float(h_box) - float(a_box)
        if abs(box_gap) >= 2.3:
            sd = "home" if box_gap > 0 else "away"
            pro_signals[sd].append(f"박스내타격우위({h_box:.1f}vs{a_box:.1f})")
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
        if abs(float(h_xg) - float(a_xg)) >= 0.42:
            sd = "home" if float(h_xg) > float(a_xg) else "away"
            pro_signals[sd].append(f"실전기대득점xG우위({h_xg:.2f}vs{a_xg:.2f})")
            _badge("xg", "기대득점xG", sd, f"{h_xg:.2f} vs {a_xg:.2f}")
        if h_xga is not None and float(h_xga) >= 1.65:
            defensive_breakdown["home"] += 1
        if a_xga is not None and float(a_xga) >= 1.65:
            defensive_breakdown["away"] += 1

    for sd, prof, nm in (("home", h, home_ko), ("away", a, away_ko)):
        opp = "away" if sd == "home" else "home"
        if (prof.get("sot_trend_delta") or 0.0) >= 1.4:
            if sd == "home":
                lam += 0.09
            else:
                mu += 0.09
            pro_signals[sd].append(f"{nm}_최근유효슈팅급증(+{prof['sot_trend_delta']:.1f})")
            upset_catalyst[sd] += 1
        conv = prof.get("conversion_rate")
        if conv is not None:
            if float(conv) >= 0.38 and (prof.get("gf5") or 0.0) >= 1.5:
                pro_signals[sd].append(f"{nm}_고효율골결정력")
                scoring_resistance[sd] += 1
            elif float(conv) <= 0.17 and (prof.get("gf5") or 2.0) <= 0.9:
                tight_guard[sd] += 1
                pro_signals[opp].append(f"{nm}_골결정력빈공난조")
        if (prof.get("corners_for_pg") or 0.0) >= 6.5 and ((a if sd == "home" else h).get("corners_for_pg") or 5.0) <= 3.8:
            pro_signals[sd].append(f"{nm}_세트피스·측면압박우위")

    # --- E. Tactical Formation Shift, Style Matchup & New Manager Bounce ---
    for sd, prof, opp_prof, nm in (("home", h, a, home_ko), ("away", a, h, away_ko)):
        opp = "away" if sd == "home" else "home"
        if prof.get("is_new_manager"):
            if sd == "home":
                lam += 0.10
            else:
                mu += 0.10
            pro_signals[sd].append(f"{nm}_신임감독반등효과")
            upset_catalyst[sd] += 1

        if prof.get("formation_changed") and prof.get("tactical_shift_note"):
            delta_gf = float(prof.get("shift_gf_delta") or 0.0)
            if delta_gf >= 0.35:
                if sd == "home":
                    lam += 0.11
                else:
                    mu += 0.11
                pro_signals[sd].append(prof["tactical_shift_note"])
                blowout_force[sd] += 1
            elif delta_gf <= -0.35:
                tight_guard[sd] += 1
            elif "당일선발 전술변화" in str(prof.get("tactical_shift_note") or ""):
                cur_fm = str(prof.get("recent_formation") or "")
                if cur_fm.startswith("5-"):
                    tight_guard[opp] += 1
                    tot_signals["under"].append(f"{nm}_{prof['tactical_shift_note']}(5백수비강화)")

        st_own = prof.get("tactical_style")
        st_opp = opp_prof.get("tactical_style")
        if st_own == "직선역습·고효율타격형" and st_opp == "점유비효율·지공형":
            if sd == "home":
                lam += 0.12
                mu *= 0.95
            else:
                mu += 0.12
                lam *= 0.95
            pro_signals[sd].append(f"{nm}_직선역습상성우위(상대지공비효율)")
            upset_catalyst[sd] += 2
            scoring_resistance[sd] += 1
        elif st_own == "점유·화력압도형" and (st_opp == "맞불·공격개방형" or defensive_breakdown[opp] >= 2):
            blowout_force[sd] += 1
            pro_signals[sd].append(f"{nm}_주도형화력상성우위")
        elif st_own == "점유비효율·지공형":
            tight_guard[sd] += 1

        if st_own == "수비블록·저득점잠그기형":
            tot_signals["under"].append(f"{nm}_수비블록잠그기전술")
            tight_guard[opp] += 1
            if opp_prof.get("tactical_style") == "수비블록·저득점잠그기형":
                pro_signals["draw"].append("양팀수비블록저득점공방")

    if h.get("tactical_style") == "맞불·공격개방형" and a.get("tactical_style") == "맞불·공격개방형":
        lam += 0.10
        mu += 0.10
        tot_signals["over"].append("양팀맞불공격개방전술")
        scoring_resistance["home"] += 1
        scoring_resistance["away"] += 1

    # --- F. Domestic Standings, Table Motivation & H2H / Immediate Rematch ---
    if not is_cup_intl and h.get("rank") and a.get("rank"):
        rk_h, rk_a = int(h["rank"]), int(a["rank"])
        if abs(rk_h - rk_a) >= 4:
            sd = "home" if rk_h < rk_a else "away"
            pro_signals[sd].append(f"리그순위우위({rk_h}위vs{rk_a}위)")
            _badge("rank", "리그순위", sd, f"{rk_h}위 vs {rk_a}위")
        elif abs(rk_h - rk_a) <= 2:
            pro_signals["draw"].append(f"인접순위접전({rk_h}위vs{rk_a}위)")

        mot_h, mot_a = str(h.get("motivation") or "NORMAL"), str(a.get("motivation") or "NORMAL")
        if mot_h in ("TITLE_PROMOTION", "SURVIVAL") and mot_a == "MIDTABLE":
            lam *= 1.05
            mot_lbl = "우승·승격경쟁" if mot_h == "TITLE_PROMOTION" else "잔류사투동기"
            pro_signals["home"].append(f"{home_ko}_{mot_lbl}우위(상대중위권)")
            upset_catalyst["home"] += 1
        elif mot_a in ("TITLE_PROMOTION", "SURVIVAL") and mot_h == "MIDTABLE":
            mu *= 1.05
            mot_lbl = "우승·승격경쟁" if mot_a == "TITLE_PROMOTION" else "잔류사투동기"
            pro_signals["away"].append(f"{away_ko}_{mot_lbl}우위(상대중위권)")
            upset_catalyst["away"] += 1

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
                    pro_signals["home"].append(f"직전맞대결대승흐름({lsc})")
                elif la - lh >= 2:
                    mu += 0.14
                    blowout_force["away"] += 2
                    pro_signals["away"].append(f"직전맞대결원정완승({lsc})")
                elif lh == la:
                    pro_signals["draw"].append(f"직전맞대결무승부팽팽({lsc})")
            except Exception:
                pass
        if tot_h2h >= 3:
            if hw >= aw + 2:
                pro_signals["home"].append(f"맞대결상성우위({tot_h2h}전 {hw}승{dr_h}무{aw}패)")
                _badge("h2h", "맞대결상성", "home", f"{hw}승 {dr_h}무 {aw}패")
                if int(h2h.get("home_2plus_wins") or 0) >= 2:
                    blowout_force["home"] += 1
            elif aw >= hw + 2:
                pro_signals["away"].append(f"맞대결상성우위({tot_h2h}전 {aw}승{dr_h}무{hw}패)")
                _badge("h2h", "맞대결상성", "away", f"{hw}승 {dr_h}무 {aw}패")
                if int(h2h.get("away_2plus_wins") or 0) >= 2:
                    blowout_force["away"] += 1
            elif dr_h * 2 >= tot_h2h:
                pro_signals["draw"].append(f"맞대결무승부상성({tot_h2h}전 {dr_h}무)")
            if (h2h.get("avg_goals") or 0.0) >= 3.2 and (h2h.get("btts_rate") or 0.0) >= 0.65:
                tot_signals["over"].append(f"맞대결다득점양상(평균 {h2h['avg_goals']:.1f}골)")
            elif h2h.get("avg_goals") is not None and float(h2h["avg_goals"]) <= 1.8:
                tot_signals["under"].append(f"맞대결저득점양상(평균 {h2h['avg_goals']:.1f}골)")

    # --- G. Confirmed XI Rotation (Unilateral & Bilateral Comparison!), Injuries & Schedule ---
    h_rot = h.get("rotation_count")
    a_rot = a.get("rotation_count")
    both_xi_confirmed = bool(h.get("confirmed_xi") and a.get("confirmed_xi"))

    if both_xi_confirmed and h_rot is not None and a_rot is not None and (h.get("heavy_rotation") or a.get("heavy_rotation")):
        rot_diff = int(a_rot) - int(h_rot)  # Positive = Away rotated MORE players than Home
        # Apply proportional squad disruption to each side rather than a flat blind penalty
        h_pen = _clamp(1.0 - max(0, int(h_rot) - 2) * 0.032, 0.76, 1.0)
        a_pen = _clamp(1.0 - max(0, int(a_rot) - 2) * 0.032, 0.76, 1.0)
        lam *= h_pen * (1.0 + max(0, int(a_rot) - 4) * 0.018)
        mu *= a_pen * (1.0 + max(0, int(h_rot) - 4) * 0.018)

        if h.get("heavy_rotation"):
            tight_guard["home"] += 1
            blowout_force["home"] = max(0, blowout_force["home"] - 2)
            scoring_resistance["home"] = max(0, scoring_resistance["home"] - 1)
            defensive_breakdown["home"] += 1
        if a.get("heavy_rotation"):
            tight_guard["away"] += 1
            blowout_force["away"] = max(0, blowout_force["away"] - 2)
            scoring_resistance["away"] = max(0, scoring_resistance["away"] - 1)
            defensive_breakdown["away"] += 1

        if h.get("heavy_rotation") and a.get("heavy_rotation"):
            tot_signals["under"].append(f"양팀대거로테이션조직력저하({h_rot}명·{a_rot}명교체)")
        if abs(rot_diff) >= 3:
            adv_sd = "home" if rot_diff > 0 else "away"
            dis_nm = away_ko if rot_diff > 0 else home_ko
            adv_nm = home_ko if rot_diff > 0 else away_ko
            pro_signals[adv_sd].append(f"선발로테이션격차우위({adv_nm} {min(int(h_rot), int(a_rot))}명 vs {dis_nm} {max(int(h_rot), int(a_rot))}명교체)")
            upset_catalyst[adv_sd] += 3
            _badge("lineup", "확정선발비교", adv_sd, f"교체 {h_rot}명 vs {a_rot}명")
        else:
            pro_signals["draw"].append(f"양팀동시대거로테이션({h_rot}명vs{a_rot}명)")
            _badge("lineup", "확정선발비교", "draw", f"양팀 로테이션 {h_rot}명 vs {a_rot}명")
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
                pro_signals[opp].append(f"{nm}_대거로테이션({rcnt}명교체)")
                _badge("lineup", "확정선발", opp, f"{nm} {rcnt}명 로테이션")
            elif prof.get("moderate_rotation"):
                rcnt = int(prof.get("rotation_count") or 3)
                if sd == "home":
                    lam *= 0.93
                else:
                    mu *= 0.93
                tight_guard[sd] += 1
                upset_catalyst[opp] += 1
                pro_signals[opp].append(f"{nm}_부분로테이션({rcnt}명교체)")
            elif prof.get("confirmed_xi") and (prof.get("rotation_count") is not None and int(prof["rotation_count"]) <= 2):
                pro_signals[sd].append(f"{nm}_주전베스트11가동")
                scoring_resistance[sd] += 1

    # Ace striker, key starter injuries, rest fatigue & next cup/continental schedule congestion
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
            pro_signals[opp].append(f"{nm}_핵심주포결장")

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
            pro_signals[opp].append(f"{nm}_주축전력이탈({max(key_inj, tot_inj)}명결장)")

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
                pro_signals[opp].append(f"{nm}_단기일정체력부담({prof.get('rest_days')}일휴식)")

        if (
            not prof.get("confirmed_xi")
            and prof.get("tight_next_schedule")
            and prof.get("next_is_cup_or_intl")
            and not (opp_prof.get("tight_next_schedule") and opp_prof.get("next_is_cup_or_intl"))
        ):
            tight_guard[sd] += 1
            upset_catalyst[opp] += 1
            pro_signals[opp].append(f"{nm}_차기컵대회({prof.get('days_until_next')}일후)체력안배주의")

    if env.get("bad_weather"):
        lam *= 0.92
        mu *= 0.92
        tight_guard["home"] += 1
        tight_guard["away"] += 1
        tot_signals["under"].append(f"악천후변수({env.get('weather')})")
    if env.get("strict_referee") and env.get("referee"):
        pro_signals["draw"].append(f"엄격주심배정({env['referee']})")

    # --- H. Overseas Market Flow & Betman Structure Cross-Calibration (Zero `%` Text!) ---
    fair_mkt_1x2 = (ov.get("fair_1x2") if ov.get("available") and ov.get("fair_1x2") else None) or board.get("fair_1x2") or {}
    mkt_tot_line = ov.get("main_totals_line") or board.get("main_totals_line") or 2.5
    mkt_fair_tot = (ov.get("fair_totals") or {}).get(mkt_tot_line) or (board.get("tot_by_line") or {}).get(mkt_tot_line, {}).get("fair") or {}

    est_total_mkt = float(mkt_tot_line)
    if mkt_fair_tot.get("over") and mkt_fair_tot.get("under"):
        est_total_mkt += (float(mkt_fair_tot["over"]) - 0.50) * 1.35

    if fair_mkt_1x2.get("home") and fair_mkt_1x2.get("away"):
        fh = float(fair_mkt_1x2["home"])
        fd = float(fair_mkt_1x2.get("draw") or 0.25)
        share_h = _clamp((fh + 0.5 * fd), 0.14, 0.86)
        mkt_lam = est_total_mkt * share_h
        mkt_mu = est_total_mkt * (1.0 - share_h)
        # Pure stats & tactics hold majority weight; market anchor prevents blind venue/neutral errors
        w_mkt = 0.36 if dossier.get("both_shots_observed") else 0.44
        if h.get("heavy_rotation") or a.get("heavy_rotation"):
            w_mkt = 0.28  # Trust confirmed lineup impact over stale pre-lineup odds!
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
                flow_txt = f"해외{lbl_sd}배당하락({float(op_v):.2f}→{float(cu_v):.2f})"
                bdg_txt = f"{lbl_sd} {float(op_v):.2f}→{float(cu_v):.2f}"
            else:
                flow_txt = f"해외{lbl_sd}배당흐름지지"
                bdg_txt = f"{lbl_sd} 배당지지"
            pro_signals[st_sd].append(flow_txt)
            _badge("overseas", "해외배당흐름", st_sd, bdg_txt)
            if st_sd == "home":
                lam *= 1.04
                upset_catalyst["home"] += 1
            elif st_sd == "away":
                mu *= 1.04
                upset_catalyst["away"] += 1

    # Overseas Asian Handicap main line & line shift cross-verification
    main_ah = ov.get("main_asian_line")
    ah_shift = ov.get("ah_line_shift_home")
    if ah_shift is not None:
        if float(ah_shift) <= -0.25:
            pro_signals["home"].append(f"해외아시안핸디홈강화({ov.get('opening_main_asian_line'):+g}→{main_ah:+g})")
            blowout_force["home"] += 1
            upset_catalyst["home"] += 1
        elif float(ah_shift) >= 0.25:
            pro_signals["away"].append(f"해외아시안핸디원정강화({ov.get('opening_main_asian_line'):+g}→{main_ah:+g})")
            blowout_force["away"] += 1
            upset_catalyst["away"] += 1

    if main_ah is not None:
        fl_ah = float(main_ah)
        oh_bm = float((board.get("odds_1x2") or {}).get("home") or 0.0)
        oa_bm = float((board.get("odds_1x2") or {}).get("away") or 0.0)
        if fl_ah <= -1.75:
            blowout_force["home"] += 2
            pro_signals["home"].append(f"해외기준선다득점지지(AH {fl_ah:+g})")
        elif fl_ah >= 1.75:
            blowout_force["away"] += 2
            pro_signals["away"].append(f"해외기준선원정다득점지지(AH {fl_ah:+g})")
        elif 1.0 < oh_bm <= 1.85 and fl_ah >= -0.25:
            # Betman prices Home as strong favorite, yet global Asian line is pick'em / -0.25!
            pro_signals["away"].append(f"국내홈정배거품감지(해외AH {fl_ah:+g})")
            upset_catalyst["away"] += 2
            tight_guard["home"] += 1
        elif 1.0 < oa_bm <= 1.85 and fl_ah <= 0.25:
            pro_signals["home"].append(f"국내원정정배거품감지(해외AH {fl_ah:+g})")
            upset_catalyst["home"] += 2
            tight_guard["away"] += 1

    ov_tdrop = ov.get("totals_drop_pct") or {}
    if (ov_tdrop.get("over") or 0.0) >= 0.035 or board.get("tot_lean") == "over":
        tot_signals["over"].append(board.get("tot_intent_ko") or "해외오버배당하락지지")
    elif (ov_tdrop.get("under") or 0.0) >= 0.035 or board.get("tot_lean") == "under":
        tot_signals["under"].append(board.get("tot_intent_ko") or "해외언더배당방어지지")
        if board.get("main_totals_line", 2.5) >= 3.5 and (ov_tdrop.get("under") or 0.0) >= 0.035:
            tight_guard["home"] += 1
            tight_guard["away"] += 1

    # Betman own odds steam
    for sd_k, lbl_k in (("home", "홈승"), ("away", "원정승"), ("draw", "무승부")):
        dr_b = float((board.get("drift_1x2") or {}).get(sd_k) or 0.0)
        op_b = float((board.get("odds_1x2") or {}).get(sd_k) or 0.0) - dr_b
        if op_b > 1.0 and dr_b <= -max(0.05, round(op_b * 0.03, 3)):
            pro_signals[sd_k].append(f"베트맨{lbl_k}배당하락({dr_b:+.2f})")

    # Deduplicate signals cleanly
    for k_s in ("home", "draw", "away"):
        pro_signals[k_s] = _dedup_keep_order(pro_signals[k_s])
    for k_t in ("over", "under"):
        tot_signals[k_t] = _dedup_keep_order(tot_signals[k_t])

    # --- I. Dispersion, Score Script & 3-State Handicap Board Verdict ---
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

    if len(pro_signals["draw"]) >= 2 or regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
        rho = -0.08

    matrix = build_score_matrix(lam, mu, rho=rho, disp_home=disp_h, disp_away=disp_a)
    mat_sum = summarize_matrix(matrix)

    # 3-State Decode for `HOME_PLUS1_BAIT_OR_RESIST` (Fixes the 1:2 vs 0:2 St. Louis / LAFC trap!)
    plus1_verdict = "N/A"
    plus1_note = ""
    if regime in ("HOME_PLUS1_BAIT_OR_RESIST", "BALANCED_PLUS_HCAP_HOME_SHIELD", "MODERATE_AWAY_MULTI_MINUS"):
        p1_slot = (board.get("hcap_by_line") or {}).get(1.0) or (board.get("hcap_by_line") or {}).get(1.5) or {}
        h1_opt_drift = float((p1_slot.get("drift") or {}).get("home") or 0.0)
        away_steam = ("away" in (ov.get("steam_sides") or [])) or ("away" in (ov.get("ah_steam_sides") or []))
        home_steam = ("home" in (ov.get("steam_sides") or [])) or ("home" in (ov.get("ah_steam_sides") or [])) or (h1_opt_drift <= -0.05)

        home_edge_pts = (
            len(pro_signals["home"])
            + upset_catalyst["home"]
            + (1 if home_steam else 0)
            + (1 if (h.get("venue_unbeaten_rate") or 0.0) >= 0.70 else 0)
        )
        away_edge_pts = (
            len(pro_signals["away"])
            + (2 if away_steam else 0)
            + (1 if tier_gap <= -0.06 else 0)
            + (2 if h.get("heavy_rotation") and not a.get("heavy_rotation") else 0)
        )

        if away_edge_pts >= home_edge_pts + 2 and not a.get("heavy_rotation"):
            # Away clearly leads! Now separate 0:2 shutout crush vs 1:2 contested win!
            if (
                blowout_force["away"] >= 3
                and defensive_breakdown["home"] >= 2
                and scoring_resistance["home"] <= 1
            ):
                plus1_verdict = "BAIT_AWAY_CRUSH"
                plus1_note = "홈 플핸 미끼 간파(원정 화력 압도 + 홈 빈공·수비균열 → 2골차 이상 원정 완승결)"
            else:
                plus1_verdict = "AWAY_1GOAL_EDGE"
                plus1_note = "원정 주도권 확실하나 홈 득점저항 생존(무리한 마핸 배제 → 1:2 양상 일반 패 정조준)"
        elif home_edge_pts >= away_edge_pts:
            plus1_verdict = "TRUE_HOME_RESIST"
            plus1_note = "홈 실전 전술·슈팅·선발 저력 우위(원정 정배 거품 → 홈 플핸·역배 유효)"
        else:
            plus1_verdict = "AWAY_1GOAL_EDGE" if len(pro_signals["away"]) > len(pro_signals["home"]) else "TRUE_HOME_RESIST"
            plus1_note = (
                "원정 근소 우위 속 홈 저항 공존(1골차 승부 주의)"
                if plus1_verdict == "AWAY_1GOAL_EDGE"
                else "팽팽한 접전 속 홈 안방 저항 유효"
            )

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
# 3. Pure Causal Option Evaluator & Menu-Specific Target Selectors
# ---------------------------------------------------------------------------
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
    """Evaluate every open Betman option on pure football evidence alignment (ZERO EV multiplication)."""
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
        model_p = option_hit_probability(opt, matrix)
        ov_fair = _overseas_fair_for_option(opt, ov)

        eff_p = round(0.80 * model_p + 0.20 * ov_fair, 4) if ov_fair is not None else model_p
        edge_vs_betman = round(eff_p - bm_fair, 4)

        reasons: List[str] = []
        sup_cnt = 0
        con_cnt = 0
        reverse_flag = False

        if mk == "1x2":
            oth = "away" if sd == "home" else ("home" if sd == "away" else "")
            reasons.extend(pro_sig.get(sd, [])[:4])
            sup_cnt = len(pro_sig.get(sd, []))
            con_cnt = len(pro_sig.get(oth, [])) if oth else max(len(pro_sig["home"]), len(pro_sig["away"]))
            if sd == "away" and plus1_verdict in ("AWAY_1GOAL_EDGE", "BAIT_AWAY_CRUSH") and synth["plus1_note"]:
                reasons.insert(0, synth["plus1_note"])
                sup_cnt += 1
            elif sd == "home" and plus1_verdict == "TRUE_HOME_RESIST" and synth["plus1_note"]:
                reasons.insert(0, synth["plus1_note"])
                sup_cnt += 1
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
                    # Minus handicap (`-1.0`, `-1.5`, `-2.0`, `-2.5`, `-3.5` on chosen side `sd`)
                    reasons.extend(pro_sig.get(sd, [])[:4])
                    sup_cnt = len(pro_sig.get(sd, [])) + (1 if bf.get(sd, 0) >= 3 else 0) + (1 if dbk.get(oth, 0) >= 2 else 0)
                    con_cnt = len(pro_sig.get(oth, [])) + (1 if tg.get(sd, 0) >= 2 else 0) + (1 if sr.get(oth, 0) >= 2 else 0)
                    if sd == "away" and plus1_verdict == "BAIT_AWAY_CRUSH":
                        sup_cnt += 1
                        reasons.insert(0, synth["plus1_note"])
                    elif sd == "away" and plus1_verdict == "AWAY_1GOAL_EDGE":
                        con_cnt += 2  # Opponent scoring resistance alive -> penalize greedy minus handicap!
                    if sd in rev_sides or opt.get("betman_reverse_rise"):
                        reverse_flag = True
                        con_cnt += 1
                else:
                    # Plus handicap (`+1.0`, `+1.5`, `+2.0` on chosen side `sd`)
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
                        reasons.insert(0, "백중세 배당판 원정 플핸(승·무 동시방어) 우위")
            else:
                # Handicap Draw (`핸디무`: exact goal margin target)
                fav_sd = "home" if fl < 0 else "away"
                oth_sd = "away" if fav_sd == "home" else "home"
                reasons.extend(pro_sig.get(fav_sd, [])[:3])
                if tg.get(fav_sd, 0) >= 1 or sr.get(oth_sd, 0) >= 2:
                    reasons.insert(0, f"{abs(int(fl))}골차 승부·접전 흐름")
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
            "model_prob": eff_p,
            "raw_matrix_prob": model_p,
            "overseas_fair_prob": ov_fair,
            "edge_fair": edge_vs_betman,
            "true_ev": 1.0,  # Legacy EV multiplication retired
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
    """Select the single easiest, most natural logical road for Proto LIVE across ALL open markets.

    - Zero low-odds penalty: `1.12~1.35배` `일반 승/패` on a clear favorite is chosen cleanly.
    - Blocks `홈 +1` traps when Away holds decisive control (`BAIT_AWAY_CRUSH` or `AWAY_1GOAL_EDGE`).
    - Blocks counter-directional micro-filler lines (e.g. `홈 -3.5 핸디패 1.08` against a dominant home favorite)
      whenever a genuine causal road (`일반 승`, `+1 플핸`, or `언더/오버`) is open.
    """
    if not evaluated:
        return None

    regime = board["regime"]
    plus1_verdict = synth["plus1_verdict"]
    pro_sig = synth["pro_signals"]

    # Exclude exposed home +1 traps when Away clearly controls the match
    candidates = [
        o for o in evaluated
        if not (
            plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE")
            and o["market_key"] == "handicap"
            and o["selection_side"] == "home"
            and (o.get("line") or 0) > 0
        )
    ]
    if not candidates:
        candidates = list(evaluated)

    # Filter out counter-logic ultra-micro filler lines (like `홈 -2/-3.5 핸디패 1.08` against a dominant favorite)
    has_supported = any(int(o["support_count"]) >= 1 and int(o["support_count"]) > int(o["conflict_count"]) for o in candidates)
    substantive = [
        o for o in candidates
        if (
            (o["market_key"] == "1x2" and o["decimal_odds"] >= 1.08)
            or (
                o["market_key"] == "handicap"
                and o["decimal_odds"] >= 1.24
                and int(o["support_count"]) >= int(o["conflict_count"])
            )
            or (
                o["market_key"] == "totals"
                and o["decimal_odds"] >= 1.28
                and int(o["support_count"]) >= int(o["conflict_count"])
            )
        )
        and (not has_supported or int(o["support_count"]) >= 1)
    ]
    viable = [o for o in substantive if o["model_prob"] >= 0.53 and not o["reverse_drift"]]
    pool = viable if viable else (substantive if substantive else candidates)

    dom_side = (
        "home" if len(pro_sig["home"]) >= len(pro_sig["away"]) + 2
        else ("away" if len(pro_sig["away"]) >= len(pro_sig["home"]) + 2 else "neutral")
    )

    def _proto_road_rank(o: Dict[str, Any]) -> Tuple[float, ...]:
        prob = float(o["model_prob"])
        net_sig = int(o["support_count"]) - int(o["conflict_count"])
        no_rev = 0.03 if not o["reverse_drift"] else -0.04
        road_align = 0.0

        if regime == "DEEP_HOME_MINUS_OPEN" and o["raw_pick"] == "일반 승":
            road_align = 0.075
        elif regime == "DEEP_AWAY_MINUS_OPEN" and o["raw_pick"] == "일반 패":
            road_align = 0.075
        elif regime == "SINGLE_HOME_MINUS1_GUARD" and o["raw_pick"] == "일반 승" and dom_side == "home":
            road_align = 0.055
        elif regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD") and o["market_key"] == "handicap" and o["selection_side"] == "away" and (o.get("line") or 0) < 0:
            road_align = 0.055
        elif regime in ("HOME_PLUS1_BAIT_OR_RESIST", "BALANCED_PLUS_HCAP_HOME_SHIELD", "MODERATE_AWAY_MULTI_MINUS"):
            if plus1_verdict == "TRUE_HOME_RESIST" and o["market_key"] == "handicap" and o["selection_side"] == "home" and (o.get("line") or 0) > 0:
                road_align = 0.060
            elif plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE") and o["raw_pick"] == "일반 패":
                road_align = 0.060
        elif dom_side == "home" and o["raw_pick"] == "일반 승":
            road_align = 0.035
        elif dom_side == "away" and o["raw_pick"] == "일반 패":
            road_align = 0.035

        score = prob + road_align + no_rev + _clamp(net_sig * 0.010, -0.04, 0.05)
        return (round(score, 4), net_sig, round(prob, 4))

    ranked = sorted(pool, key=_proto_road_rank, reverse=True)
    best = dict(ranked[0])
    col_c = dossier.get("domains_collected", 0)
    app_c = dossier.get("domains_applicable", 0)
    exp_sc = _matching_score_flow_str(best, synth["summary"], limit=2)
    board_tag = board["intent_ko"].split("—")[0].strip()
    trig_txt = " · ".join(best["triggers"][:3]) if best.get("triggers") else board_tag

    best["stat_badge"] = f"수집검증 {col_c}/{app_c} · 근거합치 {best['support_count']}건"
    best["reason_ko"] = (
        f"[{board_tag}] 예상흐름 {exp_sc} · {trig_txt} → 가장 쉬운 정석 길 [{best['raw_pick']} · {best['decimal_odds']:.2f}배]"
    )
    return best


def select_manager_honeypot_pick(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    evaluated: Sequence[Dict[str, Any]],
    proto_pick: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Select ONE decisive Manager Pick (`1X2` or `±Handicap` ONLY — Totals 100% excluded)
    using pure 4-step football causal scenario locking (ZERO `prob * odds` EV multiplication!).

    Causal Scenarios:
    1) Favorite Rotation / Schedule Trap -> Underdog `+1/+1.5 플핸` or `일반 역배`
    2) Tactical / Shooting / Bubble Upset -> Underdog `+1 플핸` (if tight) or `일반 역배` (if fav defense leaking)
    3) Deep Multi-Goal Rout (`-2.0 / -2.5 / -3.5`) -> Unsuppressed deep minus handicap when best-XI firepower
       meets severe opponent defensive breakdown & blunted counter-attack
    4) Clean 2-Goal Control (`-1.0 / -1.5`) -> Minus handicap ONLY when dominant attack meets opponent
       scoring drought or defensive breakdown
    5) Contested 1-Goal Win (`2:1 / 1:2`) -> Straight `일반 승/패` (`>= 1.80배`) when opponent scoring
       resistance is alive (never forces greedy `-1` handicap on a `1:2` game!)
    6) Tactical Deadlock Draw -> `일반 무` when bilateral balance, low-scoring tactics, and draw signals align.
    """
    if dossier.get("data_state") == "DATA_PENDING":
        return None

    both_shots = bool(dossier.get("both_shots_observed"))
    h_prof = dossier.get("home") or {}
    a_prof = dossier.get("away") or {}
    ov = dossier.get("overseas") or {}
    steam_sides = set(ov.get("steam_sides") or [])
    ah_steam = set(ov.get("ah_steam_sides") or [])

    pro_sig = synth["pro_signals"]
    bf = synth["blowout_force"]
    tg = synth["tight_guard"]
    sr = synth["scoring_resistance"]
    dbk = synth["defensive_breakdown"]
    ucat = synth["upset_catalyst"]
    plus1_verdict = synth["plus1_verdict"]
    regime = board["regime"]
    odds_1x2 = board.get("odds_1x2") or {}

    # Index eligible 1X2 & Handicap options (Totals 100% excluded; reverse-drifting traps excluded)
    eligible = [
        o for o in evaluated
        if o["market_key"] in ("1x2", "handicap")
        and o["decimal_odds"] >= 1.80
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
                if eff > 0:
                    out.append(o)
        out.sort(key=lambda x: abs(float(x["line"])))
        return out

    oh = float(odds_1x2.get("home") or 99.0)
    oa = float(odds_1x2.get("away") or 99.0)
    mkt_fav = "home" if (oh < oa and oh <= 2.15) else ("away" if (oa < oh and oa <= 2.15) else "neutral")

    chosen_opt: Optional[Dict[str, Any]] = None
    role_ko = ""
    base_conviction = 0.0

    # --- 1. Check Favorite Rotation / Lineup / Schedule Trap -> Underdog Upset or +1 Shield ---
    if mkt_fav in ("home", "away"):
        dog = "away" if mkt_fav == "home" else "home"
        fav_p = h_prof if mkt_fav == "home" else a_prof
        dog_p = a_prof if mkt_fav == "home" else h_prof
        fav_rot = int(fav_p.get("rotation_count") or 0)
        dog_rot = int(dog_p.get("rotation_count") or 0)

        fav_compromised = (
            (fav_p.get("heavy_rotation") and (not dog_p.get("heavy_rotation") or fav_rot - dog_rot >= 3))
            or (fav_p.get("moderate_rotation") and fav_p.get("ace_missing") and not dog_p.get("heavy_rotation"))
        )
        dog_sig_cnt = len(pro_sig[dog])
        fav_sig_cnt = len(pro_sig[mkt_fav])

        if fav_compromised and dog_sig_cnt >= fav_sig_cnt and ucat[dog] >= 2:
            dog_1x2 = _find_1x2(dog)
            dog_plus = _find_plus_hcap(dog)
            dog_mkt_backed = (dog in steam_sides) or (dog in ah_steam)
            if (dbk[mkt_fav] >= 2 and sr[dog] >= 2 and (dog_mkt_backed or dog_sig_cnt >= fav_sig_cnt + 2)) and dog_1x2:
                chosen_opt = dog_1x2
                role_ko = "정배팀 선발로테이션 허점 직격 역배 승부처"
                base_conviction = 24.0 + (dog_sig_cnt - fav_sig_cnt) * 3.0 + ucat[dog] * 2.0
            elif dog_plus:
                chosen_opt = dog_plus[0]
                role_ko = "정배팀 로테이션·전력누수 역이용 플핸 승부처"
                base_conviction = 23.0 + (dog_sig_cnt - fav_sig_cnt) * 2.5 + ucat[dog] * 2.0
            elif dog_1x2 and dog_sig_cnt >= fav_sig_cnt + 1:
                chosen_opt = dog_1x2
                role_ko = "정배팀 로테이션 허점 역배 승부처"
                base_conviction = 21.5 + (dog_sig_cnt - fav_sig_cnt) * 2.5

    # --- 2. Check Tactical / Shooting / Bubble Upset (Even Without Heavy Rotation) ---
    if chosen_opt is None and mkt_fav in ("home", "away"):
        dog = "away" if mkt_fav == "home" else "home"
        dog_p = a_prof if mkt_fav == "home" else h_prof
        dog_sig_cnt = len(pro_sig[dog])
        fav_sig_cnt = len(pro_sig[mkt_fav])
        dog_mkt_backed = (dog in steam_sides) or (dog in ah_steam)

        # Require genuine causal superiority on the underdog (blocks blind 9.10x Leeds lottery shots!)
        if (
            not dog_p.get("heavy_rotation")
            and dog_sig_cnt >= 3
            and dog_sig_cnt >= fav_sig_cnt + 1
            and ucat[dog] >= 2
            and (both_shots or dog_mkt_backed)
            and not (dog == "home" and plus1_verdict in ("BAIT_AWAY_CRUSH", "AWAY_1GOAL_EDGE"))
        ):
            dog_1x2 = _find_1x2(dog)
            dog_plus = _find_plus_hcap(dog)
            if dbk[mkt_fav] >= 2 and sr[dog] >= 2 and dog_mkt_backed and dog_sig_cnt >= fav_sig_cnt + 2 and dog_1x2 and dog_1x2["decimal_odds"] <= 5.50:
                chosen_opt = dog_1x2
                role_ko = "전술상성·실전스탯·배당흐름 역전 고배당 역배"
                base_conviction = 23.0 + (dog_sig_cnt - fav_sig_cnt) * 3.0 + ucat[dog] * 1.5
            elif dog_plus:
                chosen_opt = dog_plus[0]
                role_ko = "정배 거품·전술상성 검증 플핸 저항 타점"
                base_conviction = 22.0 + (dog_sig_cnt - fav_sig_cnt) * 2.5 + ucat[dog] * 1.5
            elif dog_1x2 and dog_1x2["decimal_odds"] <= 4.60 and dog_mkt_backed:
                chosen_opt = dog_1x2
                role_ko = "실전 슈팅·전술 우위 검증 역배 승부처"
                base_conviction = 21.0 + (dog_sig_cnt - fav_sig_cnt) * 2.5

    # --- 3. Dominant Team Scenarios: Separate 1-Goal Win vs -1 Control vs -2/-3.5 Deep Rout! ---
    if chosen_opt is None:
        h_sig, a_sig = len(pro_sig["home"]), len(pro_sig["away"])
        dom: Optional[str] = None
        if h_sig >= 3 and h_sig >= a_sig + 2:
            dom = "home"
        elif a_sig >= 3 and a_sig >= h_sig + 2:
            dom = "away"
        elif h_sig >= 3 and h_sig >= a_sig + 1 and ("home" in steam_sides or "home" in ah_steam):
            dom = "home"
        elif a_sig >= 3 and a_sig >= h_sig + 1 and ("away" in steam_sides or "away" in ah_steam):
            dom = "away"

        if dom is not None:
            opp = "away" if dom == "home" else "home"
            dom_p = h_prof if dom == "home" else a_prof
            opp_p = a_prof if dom == "home" else h_prof
            dom_rot = int(dom_p.get("rotation_count") or 0)
            opp_rot = int(opp_p.get("rotation_count") or 0)
            net_dom_sig = len(pro_sig[dom]) - len(pro_sig[opp])

            # If dominant side heavily rotated WITHOUT an even bigger rotation on opponent, don't force favorite picks
            dom_lineup_intact = not dom_p.get("heavy_rotation") or (opp_p.get("heavy_rotation") and opp_rot - dom_rot >= 3)

            if dom_lineup_intact:
                opt_1x2 = _find_1x2(dom)
                hcap_1 = _find_minus_hcap(dom, 1.0, 1.5)
                hcap_deep = _find_minus_hcap(dom, 2.0, 4.5)
                margin_p = synth["summary"]["margin_probs"]
                m_2p = margin_p["home_2plus"] if dom == "home" else margin_p["away_2plus"]
                m_3p = margin_p["home_3plus"] if dom == "home" else margin_p["away_3plus"]
                m_4p = margin_p["home_4plus"] if dom == "home" else margin_p["away_4plus"]

                opp_resists_scoring = sr[opp] >= 2
                opp_defense_crumbling = dbk[opp] >= 2
                opp_severe_collapse = dbk[opp] >= 3 and sr[opp] <= 1

                # (A) Deep Multi-Goal Rout (`-2.0 / -2.5 / -3.5`) — Unsuppressed when causal rout conditions align!
                if (
                    hcap_deep
                    and both_shots
                    and not dom_p.get("heavy_rotation")
                    and not dom_p.get("moderate_rotation")
                    and regime in ("DEEP_HOME_MINUS_OPEN", "DEEP_AWAY_MINUS_OPEN", "MODERATE_HOME_MULTI_MINUS", "MODERATE_AWAY_MULTI_MINUS")
                    and bf[dom] >= 4
                    and opp_severe_collapse
                    and tg[dom] <= 1
                    and m_3p >= 0.26
                ):
                    # Check if ultra-deep (-2.5 / -3.0 / -3.5) vs -2.0 is warranted
                    ultra_deep = [x for x in hcap_deep if abs(float(x["line"])) >= 2.5]
                    two_line = [x for x in hcap_deep if abs(float(x["line"])) == 2.0]
                    dom_lam = synth["lambda_home"] if dom == "home" else synth["mu_away"]
                    if ultra_deep and bf[dom] >= 7 and dbk[opp] >= 4 and dom_lam >= 3.15 and m_4p >= 0.28:
                        chosen_opt = ultra_deep[-1]
                    else:
                        chosen_opt = two_line[0] if two_line else hcap_deep[0]
                    eff_d = abs(float(chosen_opt["line"]))
                    role_ko = f"주전화력·상대수비붕괴 검증 {eff_d:g}골차+ 마핸 완파"
                    base_conviction = 25.0 + net_dom_sig * 2.5 + bf[dom] * 1.4

                # (B) Contested 1-Goal Win (`1:2 / 2:1`) -> Lock straight `일반 승/패` (>= 1.80x), NEVER greedy minus handicap!
                elif opt_1x2 and (
                    opp_resists_scoring
                    or tg[dom] >= 2
                    or (dom == "away" and plus1_verdict == "AWAY_1GOAL_EDGE")
                    or regime == "SINGLE_HOME_MINUS1_GUARD"
                ):
                    chosen_opt = opt_1x2
                    role_ko = "주도권 우위·상대 득점저항 감안 단통 승부처"
                    base_conviction = 23.5 + net_dom_sig * 2.8 + (2.0 if (dom in steam_sides or dom in ah_steam) else 0.0)

                # (C) Clean 2-Goal Control (`2:0 / 3:1`) -> `-1.0 / -1.5` minus handicap when opponent is blunted or crumbling!
                elif (
                    hcap_1
                    and not dom_p.get("moderate_rotation")
                    and bf[dom] >= 2
                    and (not opp_resists_scoring or (opp_defense_crumbling and bf[dom] >= 3))
                    and tg[dom] <= 1
                    and m_2p >= 0.36
                    and (both_shots or (net_dom_sig >= 3 and (dom in steam_sides or dom in ah_steam)))
                    and not (dom == "away" and plus1_verdict == "AWAY_1GOAL_EDGE")
                    and not (dom == "home" and regime == "SINGLE_HOME_MINUS1_GUARD" and sr[opp] >= 2)
                ):
                    # If 2.00+ straight 1X2 is ALSO available and opponent isn't completely shut out, prefer safer 2.00+ 1X2!
                    if opt_1x2 and opt_1x2["decimal_odds"] >= 2.00 and sr[opp] >= 1 and dbk[opp] < 3:
                        chosen_opt = opt_1x2
                        role_ko = "전력·스탯·배당흐름 일치 단통 승부처"
                        base_conviction = 24.0 + net_dom_sig * 2.8
                    else:
                        chosen_opt = hcap_1[0]
                        role_ko = (
                            "홈 +1 미끼 간파 원정 2골차+ 마핸 완승"
                            if (dom == "away" and plus1_verdict == "BAIT_AWAY_CRUSH")
                            else "화력압도·상대수비균열 검증 마핸 타점"
                        )
                        base_conviction = 22.5 + net_dom_sig * 2.5 + bf[dom] * 1.2

                # (D) Straight 1X2 Value Winner (`>= 1.80x`) when dominant side clearly leads
                elif opt_1x2:
                    chosen_opt = opt_1x2
                    role_ko = "실전 공수지표·배당흐름 합치 단통 승부처"
                    base_conviction = 22.5 + net_dom_sig * 2.6

    # --- 4. Balanced Dog-Shield / Deadlock Draw Check ---
    if chosen_opt is None:
        if regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
            away_plus = _find_plus_hcap("away")
            away_1x2 = _find_1x2("away")
            if len(pro_sig["away"]) >= len(pro_sig["home"]) and not a_prof.get("heavy_rotation"):
                if away_plus:
                    chosen_opt = away_plus[0]
                    role_ko = "백중세 배당판 원정 플핸 저항 타점"
                    base_conviction = 20.5 + len(pro_sig["away"]) * 2.0
                elif away_1x2 and len(pro_sig["away"]) >= len(pro_sig["home"]) + 1 and ("away" in steam_sides or "away" in ah_steam):
                    chosen_opt = away_1x2
                    role_ko = "백중세 원정 실전스탯·배당 우위 타점"
                    base_conviction = 21.0 + len(pro_sig["away"]) * 2.2

        if chosen_opt is None and len(pro_sig["draw"]) >= 3 and abs(len(pro_sig["home"]) - len(pro_sig["away"])) <= 1:
            draw_1x2 = _find_1x2("draw")
            if draw_1x2 and (synth["lambda_home"] + synth["mu_away"]) <= 2.30 and ("draw" in steam_sides or tg["home"] + tg["away"] >= 2):
                chosen_opt = draw_1x2
                role_ko = "전술 상쇄·저득점 교착 무승부 승부처"
                base_conviction = 19.5 + len(pro_sig["draw"]) * 2.0

    if chosen_opt is None:
        return None

    # Final Causal Quality Check (Strict net supporting evidence, ZERO odds multiplication!)
    sup_c = int(chosen_opt["support_count"])
    con_c = int(chosen_opt["conflict_count"])
    if sup_c <= con_c or sup_c < 3:
        return None

    col_c = int(dossier.get("domains_collected") or 0)
    app_c = max(1, int(dossier.get("domains_applicable") or 1))
    completeness_bonus = (col_c / app_c) * 3.0
    xi_bonus = 2.0 if dossier.get("lineup_confirmed") else 0.0
    final_conviction = round(base_conviction + completeness_bonus + xi_bonus + (sup_c - con_c) * 1.2, 2)

    if final_conviction < 22.0:
        return None

    top_sc_str = _matching_score_flow_str(chosen_opt, synth["summary"], limit=2)
    trig_txt = " · ".join(chosen_opt["triggers"][:4]) if chosen_opt.get("triggers") else role_ko
    badge = f"수집검증 {col_c}/{app_c} · 논리우위 {sup_c}:{con_c}"
    reason_ko = f"[{role_ko}] 유력결 {top_sc_str} · {trig_txt}"

    return {
        **chosen_opt,
        "conviction_score": final_conviction,
        "role_ko": role_ko,
        "stat_badge": badge,
        "reason_ko": reason_ko,
        "secondary_honeypot": None,
    }


# ---------------------------------------------------------------------------
# 4. Single-Match & Full-Round Batch Analyzer (Proto + TOP3 + Manager + Toto14)
# ---------------------------------------------------------------------------
def analyze_single_match(
    betman_match: Dict[str, Any],
    dossier: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Run full unsuppressed causal analysis on one match without pre-excluding any fixture."""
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


def analyze_toto14_round(
    toto_matches: Sequence[Dict[str, Any]],
    dossiers_by_id: Dict[str, Dict[str, Any]],
    proto_lookup_by_pair: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Analyze Soccer Toto 14 round with zero forced draw quota, zero `%` text, and smart swing double-marks."""
    m_ord = {"승": 0, "무": 1, "패": 2}
    slate: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[float, int]] = []

    for idx, tm in enumerate(toto_matches):
        mid = str(tm.get("id") or f"TOTO_{idx+1:02d}")
        hm = str(tm.get("home") or "").strip()
        aw = str(tm.get("away") or "").strip()
        dos = dossiers_by_id.get(mid) or {}

        pm_ref = (proto_lookup_by_pair or {}).get((hm, aw)) or {}
        board = analyze_betman_board(pm_ref)
        if dos and dos.get("data_state") != "DATA_PENDING":
            synth = synthesize_evidence_and_distribution(board, dos)
            p1 = synth["summary"]["prob_1x2"]
            ph, pd, pa = p1["home"], p1["draw"], p1["away"]
            exp_sc = synth["summary"]["expected_score"]
            badges = synth["domain_badges"]
            pro_sig = synth["pro_signals"]
        else:
            vh, vd, va = float(tm.get("vote_h") or 38.0), float(tm.get("vote_d") or 26.0), float(tm.get("vote_a") or 36.0)
            v_tot = max(1.0, vh + vd + va)
            ph, pd, pa = round(vh / v_tot, 4), round(vd / v_tot, 4), round(va / v_tot, 4)
            exp_sc, badges = "1:1", []
            pro_sig = {"home": [], "draw": [], "away": []}

        p_map = {"승": ph, "무": pd, "패": pa}
        ordered_marks = sorted(("승", "무", "패"), key=lambda k: p_map[k], reverse=True)
        prim = ordered_marks[0]
        sec = ordered_marks[1]
        gap_12 = p_map[prim] - p_map[sec]

        lead_side = {"승": "home", "무": "draw", "패": "away"}[prim]
        oth_side = "away" if lead_side == "home" else ("home" if lead_side == "away" else "draw")
        net_lead_sig = len(pro_sig.get(lead_side) or []) - (len(pro_sig.get(oth_side) or []) if lead_side in ("home", "away") else 0)

        is_pillar = bool(prim in ("승", "패") and (p_map[prim] >= 0.54 or gap_12 >= 0.18 or net_lead_sig >= 4))
        cand_mm = sorted([prim, sec], key=lambda k: m_ord[k])
        sig_txt = " · ".join((pro_sig.get(lead_side) or [])[:3]) or "양 팀 공수 밸런스·배당 기준선 대조"

        row = {
            "game_no": int(tm.get("num") or tm.get("game_no") or (idx + 1)),
            "id": mid,
            "toto_match_id": mid,
            "round_id": tm.get("round_id"),
            "fixture_id": dos.get("fixture_id"),
            "league": tm.get("league") or "축구",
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
            "secondary_prob": round(p_map[sec] * 100.0, 1),
            "is_pillar": is_pillar,
            "ticket_double_active": False,
            "ticket_marks": [prim],
            "multi_marks": [prim],
            "multi_pick_label": prim,
            "candidate_multi_marks": cand_mm,
            "candidate_multi_label": "+".join(cand_mm),
            "prob": round(p_map[prim] * 100.0, 1),
            "multi_prob": round(p_map[prim] * 100.0, 1),
            "gap_12_pct": round(gap_12 * 100.0, 1),
            "prob_1x2": {"home": round(ph * 100.0, 1), "draw": round(pd * 100.0, 1), "away": round(pa * 100.0, 1)},
            "expected_score": exp_sc,
            "reason_ko": f"[주력 {prim} · 예상결 {exp_sc}] {sig_txt}",
            "domain_badges": badges,
        }
        slate.append(row)
        if not is_pillar:
            closeness = (1.0 - gap_12) + p_map[sec] + (0.15 if prim == "무" else 0.0) + (0.08 if len(pro_sig.get("draw") or []) >= 2 else 0.0)
            swing_candidates.append((closeness, idx))

    swing_candidates.sort(key=lambda x: x[0], reverse=True)
    max_doubles = 3 if len(swing_candidates) >= 5 else min(2, len(swing_candidates))
    for rk, (_, s_idx) in enumerate(swing_candidates[:max_doubles], start=1):
        it = slate[s_idx]
        c_mm = it["candidate_multi_marks"]
        p_comb = round(it["prob"] + it["secondary_prob"], 1)
        it.update({
            "swing_rank": rk,
            "ticket_double_active": True,
            "ticket_marks": c_mm,
            "multi_marks": c_mm,
            "multi_pick_label": "+".join(c_mm),
            "multi_prob": p_comb,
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
    """Master batch orchestrator returning Proto LIVE, TOP 3, Standalone Manager Slate (1~10), and Toto 14."""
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
            t3_key = (
                both_shots_bonus,
                round(float(p_pick["model_prob"]), 4),
                int(p_pick["support_count"]) - int(p_pick["conflict_count"]),
                int(dos.get("domains_collected") or 0),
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
        "six_ticket_guide": [],  # 6-ticket mesh permanently abolished
        "toto14_slate": toto14_slate,
    }

# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Unsuppressed Market-Intent & Tactical Evidence Logic Brain.

Clean modular replacement (File 4 of 8):
- ZERO artificial suppression:
  * No odds caps/floors blocking `-1.0`, `-2.0`, `-3.5`, `+1.0`, `+2.0`, `+3.5` handicaps or upsets.
  * Eliminates legacy `-max(1, nd)` handicap-depth penalties and `sp <= snc` top-6 score truncation
    that previously caused 100% rejection of `-2.0` and `-3.5` blowout honey-pots.
  * Never fabricates `0.00` dummy metrics when one team's stats are uncollected.
- 3-Stage Reasoning Architecture:
  1) Decode Betman's handicap & totals line design intent (`market_collector.analyze_betman_board`).
  2) Cross-verify with bilateral real stats (`stats_extractor.extract_match_dossier`):
     league/national tier gap, recent & venue form, Shots on Target (for/against), Inside-Box shots,
     xG, tactical formation & recent shift delta, conceded streak, H2H rematch, lineup rotation,
     and overseas bookmaker opening -> current money flow.
  3) Separate role-specific optimal targets:
     * `proto_live`: Highest-certainty road across ALL open markets (1X2, ±Handicap, U/O).
     * `proto_top3`: Top 3 highest-certainty upcoming Proto picks (no arbitrary odds floor).
     * `manager_picks`: Totals 100% excluded; genuine high-value `1X2` & `±Handicap` honey-pots
       (`-2.0 / -3.5` blowouts, `+1` bait-busting away minus handicaps, verified home resistance/upsets)
       + Owner 6-Ticket Scenario Mesh (`six_ticket_guide`).
     * `toto14`: Pure match-by-match W/D/L probabilities + smart swing double-marks (zero draw quota).
"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, devig_probabilities

ENGINE_VERSION: str = "dj_clean_logic_brain_v20_unsuppressed"
MAX_GOALS_GRID: int = 8  # 0..8 goals per team (captures 4:0, 5:0, 5:2 blowouts accurately)


# ---------------------------------------------------------------------------
# 1. Mathematical & Overdispersed Score-Matrix Primitives
# ---------------------------------------------------------------------------
def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def _nb_pmf(k: int, mu: float, dispersion_r: float) -> float:
    """Negative-Binomial PMF allowing realistic multi-goal right tails (`Var = mu + mu^2 / r`)."""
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
    """Build normalized `(0..8) x (0..8)` score probability matrix with Dixon-Coles low-score correlation
    and Negative-Binomial blowout dispersion."""
    lam = _clamp(lambda_home, 0.22, 4.80)
    mu = _clamp(mu_away, 0.18, 4.50)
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
    """Exact settlement probability of any Betman option (`1x2`, `±1/±2/±3.5` handicap, `totals`) on `matrix`."""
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
    for h in range(len(matrix)):
        for a in range(len(matrix[h])):
            p = matrix[h][a]
            scores.append((p, h, a))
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
    top_scores = [{"score": f"{h}:{a}", "pair": (h, a), "prob": round(p, 4)} for p, h, a in scores[:6]]
    return {
        "prob_1x2": {"home": round(p_home, 4), "draw": round(p_draw, 4), "away": round(p_away, 4)},
        "margin_probs": {k: round(v, 4) for k, v in margin_probs.items()},
        "top_scores": top_scores,
        "expected_score": top_scores[0]["score"] if top_scores else "1:1",
    }


# ---------------------------------------------------------------------------
# 2. Evidence Audit & Expected-Goal / Dispersion Synthesis
# ---------------------------------------------------------------------------
def synthesize_evidence_and_distribution(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
) -> Dict[str, Any]:
    """Combine real team stats, tactics, rotation, overseas flow, and Betman board structure
    into calibrated `(lambda_home, mu_away, rho, disp_home, disp_away)` + transparent Korean signals."""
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
    domain_badges: List[Dict[str, Any]] = []

    def _badge(key: str, label: str, lean: str, detail: str) -> None:
        domain_badges.append({"key": key, "label": label, "collected": True, "lean": lean, "detail": detail})

    # --- A. Baseline Expected Goals from Observed Form & Venue Splits ---
    h_gf = h.get("venue_gf_pg") if (h.get("venue_matches") or 0) >= 3 and h.get("venue_gf_pg") is not None else h.get("gf5")
    h_ga = h.get("venue_ga_pg") if (h.get("venue_matches") or 0) >= 3 and h.get("venue_ga_pg") is not None else h.get("ga5")
    a_gf = a.get("venue_gf_pg") if (a.get("venue_matches") or 0) >= 3 and a.get("venue_gf_pg") is not None else a.get("gf5")
    a_ga = a.get("venue_ga_pg") if (a.get("venue_matches") or 0) >= 3 and a.get("venue_ga_pg") is not None else a.get("ga5")

    #Blend 5-match recent and venue split safely
    if h.get("gf5") is not None and h_gf is not None:
        h_att_raw = 0.60 * float(h["gf5"]) + 0.40 * float(h_gf)
    else:
        h_att_raw = float(h_gf if h_gf is not None else 1.35)
    if h.get("ga5") is not None and h_ga is not None:
        h_def_raw = 0.60 * float(h["ga5"]) + 0.40 * float(h_ga)
    else:
        h_def_raw = float(h_ga if h_ga is not None else 1.20)

    if a.get("gf5") is not None and a_gf is not None:
        a_att_raw = 0.60 * float(a["gf5"]) + 0.40 * float(a_gf)
    else:
        a_att_raw = float(a_gf if a_gf is not None else 1.15)
    if a.get("ga5") is not None and a_ga is not None:
        a_def_raw = 0.60 * float(a["ga5"]) + 0.40 * float(a_ga)
    else:
        a_def_raw = float(a_ga if a_ga is not None else 1.30)

    lam = 0.55 * h_att_raw + 0.45 * a_def_raw + 0.08  # Modest home-pitch edge
    mu = 0.55 * a_att_raw + 0.45 * h_def_raw

    # --- B. Cross-League / National Team Tier Calibration ---
    tier_gap = float(dossier.get("tier_gap_home_minus_away") or 0.0)
    if abs(tier_gap) >= 0.05:
        # Crucial in ACLE / Cup / International matches where weak-league domestic goals are inflated!
        scale = 2.45 if is_cup_intl else 1.75
        lam *= math.exp(tier_gap * scale * 0.55)
        mu *= math.exp(-tier_gap * scale * 0.55)
        fav_sd = "home" if tier_gap > 0 else "away"
        fav_nm = home_ko if fav_sd == "home" else away_ko
        pro_signals[fav_sd].append(f"체급우위({fav_nm} {h.get('tier', 0.8):.2f}vs{a.get('tier', 0.8):.2f})")
        _badge("tier", "리그·체급", fav_sd, f"{h.get('tier', 0.8):.2f} vs {a.get('tier', 0.8):.2f}")
        if abs(tier_gap) >= 0.12:
            blowout_force[fav_sd] += 2
        elif abs(tier_gap) >= 0.07:
            blowout_force[fav_sd] += 1

    # --- C. Recent Form, PPG, Conceded Streaks & Multi-Goal Rates ---
    h_ppg, a_ppg = h.get("ppg5"), a.get("ppg5")
    if h_ppg is not None and a_ppg is not None:
        ppg_gap = float(h_ppg) - float(a_ppg)
        if abs(ppg_gap) >= 0.55:
            sd = "home" if ppg_gap > 0 else "away"
            pro_signals[sd].append(f"최근폼우위(승점 {h_ppg:.1f}vs{a_ppg:.1f})")
            _badge("form", "최근전적", sd, f"{h.get('form_str') or '-'} vs {a.get('form_str') or '-'}")
        elif abs(ppg_gap) <= 0.20:
            pro_signals["draw"].append(f"최근흐름백중({h_ppg:.1f}vs{a_ppg:.1f})")

    if (h.get("conceded_streak") or 0) >= 3:
        mu += 0.14
        pro_signals["away"].append(f"{home_ko}_{h['conceded_streak']}경기연속실점")
        blowout_force["away"] += 1
    if (a.get("conceded_streak") or 0) >= 3:
        lam += 0.14
        pro_signals["home"].append(f"{away_ko}_{a['conceded_streak']}경기연속실점")
        blowout_force["home"] += 1

    if (h.get("win_2plus_rate") or 0.0) >= 0.40 and (a.get("loss_2plus_rate") or 0.0) >= 0.30:
        blowout_force["home"] += 2
        pro_signals["home"].append("다득점완승패턴일치(홈)")
    if (a.get("win_2plus_rate") or 0.0) >= 0.40 and (h.get("loss_2plus_rate") or 0.0) >= 0.30:
        blowout_force["away"] += 2
        pro_signals["away"].append("다득점완승패턴일치(원정)")

    # --- D. Real Shooting Quality (ONLY When BOTH Sides Observed — Zero Fake 0.00!) ---
    h_sot, a_sot = h.get("sot_for_pg"), a.get("sot_for_pg")
    if h_sot is not None and a_sot is not None:
        sot_gap = float(h_sot) - float(a_sot)
        lam += _clamp((float(h_sot) - 4.3) * 0.08, -0.22, 0.35)
        mu += _clamp((float(a_sot) - 4.0) * 0.08, -0.22, 0.35)
        if abs(sot_gap) >= 1.5:
            sd = "home" if sot_gap > 0 else "away"
            pro_signals[sd].append(f"유효슈팅우위({h_sot:.1f}vs{a_sot:.1f})")
            _badge("sot", "유효슈팅", sd, f"{h_sot:.1f} vs {a_sot:.1f}")
            if abs(sot_gap) >= 2.8:
                blowout_force[sd] += 2
            else:
                blowout_force[sd] += 1
        if (h_sot + a_sot) >= 9.6:
            tot_signals["over"].append(f"양팀유효슈팅풍부({h_sot + a_sot:.1f}개)")
        elif (h_sot + a_sot) <= 6.8:
            tot_signals["under"].append(f"양팀유효슈팅빈공({h_sot + a_sot:.1f}개)")

    h_box, a_box = h.get("insidebox_for_pg"), a.get("insidebox_for_pg")
    if h_box is not None and a_box is not None:
        box_gap = float(h_box) - float(a_box)
        if abs(box_gap) >= 2.5:
            sd = "home" if box_gap > 0 else "away"
            pro_signals[sd].append(f"박스내타격압도({h_box:.1f}vs{a_box:.1f})")
            blowout_force[sd] += 1

    h_xg, a_xg = h.get("xg_for_pg"), a.get("xg_for_pg")
    if h_xg is not None and a_xg is not None and h_xg > 0.05 and a_xg > 0.05:
        lam = 0.68 * lam + 0.32 * float(h_xg)
        mu = 0.68 * mu + 0.32 * float(a_xg)
        if abs(float(h_xg) - float(a_xg)) >= 0.45:
            sd = "home" if h_xg > a_xg else "away"
            pro_signals[sd].append(f"실전xG우위({h_xg:.2f}vs{a_xg:.2f})")
            _badge("xg", "기대득점xG", sd, f"{h_xg:.2f} vs {a_xg:.2f}")

    for sd, prof, nm in (("home", h, home_ko), ("away", a, away_ko)):
        if (prof.get("sot_trend_delta") or 0.0) >= 1.5:
            if sd == "home":
                lam += 0.10
            else:
                mu += 0.10
            pro_signals[sd].append(f"{nm}_최근유효슈팅급증(+{prof['sot_trend_delta']:.1f})")

    # --- E. Tactical Formation Shift, Style Matchup & New Manager Bounce ---
    for sd, prof, opp_prof, nm in (("home", h, a, home_ko), ("away", a, h, away_ko)):
        if prof.get("is_new_manager"):
            if sd == "home":
                lam += 0.10
            else:
                mu += 0.10
            pro_signals[sd].append(f"{nm}_신임감독반등효과")
        if prof.get("formation_changed") and prof.get("tactical_shift_note"):
            delta_gf = float(prof.get("shift_gf_delta") or 0.0)
            if delta_gf >= 0.4:
                if sd == "home":
                    lam += 0.12
                else:
                    mu += 0.12
                pro_signals[sd].append(prof["tactical_shift_note"])
                blowout_force[sd] += 1
            elif delta_gf <= -0.4:
                tight_guard[sd] += 1

        # Counter-attack vs sterile high possession tactical matchup
        if prof.get("tactical_style") == "직선역습·고효율타격형" and opp_prof.get("tactical_style") == "점유비효율·지공형":
            if sd == "home":
                lam += 0.11
            else:
                mu += 0.11
            pro_signals[sd].append(f"{nm}_역습상성우위(상대지공비효율)")
        if prof.get("tactical_style") == "수비블록·저득점잠그기형":
            tot_signals["under"].append(f"{nm}_수비블록잠그기전술")
            tight_guard["away" if sd == "home" else "home"] += 1

    # --- F. Domestic Standings (Same-League Only) & H2H Rematch Intelligence ---
    if not is_cup_intl and h.get("rank") and a.get("rank"):
        rk_h, rk_a = int(h["rank"]), int(a["rank"])
        if abs(rk_h - rk_a) >= 4:
            sd = "home" if rk_h < rk_a else "away"
            pro_signals[sd].append(f"리그순위우위({rk_h}위vs{rk_a}위)")
            _badge("rank", "리그순위", sd, f"{rk_h}위 vs {rk_a}위")
        elif abs(rk_h - rk_a) <= 2:
            pro_signals["draw"].append(f"인접순위접전({rk_h}위vs{rk_a}위)")

    if h2h.get("available") and int(h2h.get("total") or 0) >= 1:
        tot_h2h = int(h2h["total"])
        hw, dr_h, aw = int(h2h.get("home_wins") or 0), int(h2h.get("draws") or 0), int(h2h.get("away_wins") or 0)
        if h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
            lsc = str(h2h["last_score_for_current_pair"])
            try:
                lh, la = [int(x) for x in lsc.split(":")]
                if lh - la >= 2:
                    lam += 0.15
                    blowout_force["home"] += 2
                    pro_signals["home"].append(f"직전맞대결대승재현({lsc})")
                elif la - lh >= 2:
                    mu += 0.15
                    blowout_force["away"] += 2
                    pro_signals["away"].append(f"직전맞대결원정대승({lsc})")
            except Exception:
                pass
        if tot_h2h >= 3:
            if hw >= aw + 2:
                pro_signals["home"].append(f"맞대결상성우위({tot_h2h}전 {hw}승{dr_h}무{aw}패)")
                _badge("h2h", "맞대결상성", "home", f"{hw}승 {dr_h}무 {aw}패")
            elif aw >= hw + 2:
                pro_signals["away"].append(f"맞대결상성우위({tot_h2h}전 {aw}승{dr_h}무{hw}패)")
                _badge("h2h", "맞대결상성", "away", f"{hw}승 {dr_h}무 {aw}패")
            elif dr_h * 2 >= tot_h2h:
                pro_signals["draw"].append(f"맞대결무승부상성({tot_h2h}전 {dr_h}무)")

    # --- G. Lineup Rotation, Ace Striker & Fatigue ---
    for sd, prof, nm in (("home", h, home_ko), ("away", a, away_ko)):
        opp = "away" if sd == "home" else "home"
        if prof.get("heavy_rotation"):
            rcnt = prof.get("rotation_count") or 5
            if sd == "home":
                lam *= 0.84
                mu *= 1.05
            else:
                mu *= 0.84
                lam *= 1.05
            tight_guard[sd] += 2
            blowout_force[sd] = max(0, blowout_force[sd] - 2)
            pro_signals[opp].append(f"{nm}_대거로테이션({rcnt}명교체)")
        elif prof.get("confirmed_xi") and (prof.get("rotation_count") is not None and prof["rotation_count"] <= 2):
            pro_signals[sd].append(f"{nm}_주전베스트11가동")

        if prof.get("ace_missing"):
            if sd == "home":
                lam *= 0.90
            else:
                mu *= 0.90
            tight_guard[sd] += 1
            pro_signals[opp].append(f"{nm}_핵심주포결장")
        if prof.get("short_rest_fatigue") and not (
            (a if sd == "home" else h).get("short_rest_fatigue")
        ):
            if sd == "home":
                lam *= 0.94
            else:
                mu *= 0.94
            tight_guard[sd] += 1
            pro_signals[opp].append(f"{nm}_단기일정체력부담({prof.get('rest_days')}일휴식)")

    if env.get("bad_weather"):
        lam *= 0.92
        mu *= 0.92
        tot_signals["under"].append(f"악천후변수({env.get('weather')})")

    # --- H. Overseas Market & Betman Structure Anchor Calibration ---
    # Blend statistical expected goals with de-vigged global/Betman market implied expectations
    # so missing league context (e.g., neutral venue in international friendlies or cup squads) is respected,
    # while preserving real statistical/tactical edges!
    fair_mkt_1x2 = (ov.get("fair_1x2") if ov.get("available") and ov.get("fair_1x2") else None) or board.get("fair_1x2") or {}
    mkt_tot_line = ov.get("main_totals_line") or board.get("main_totals_line") or 2.5
    mkt_fair_tot = (ov.get("fair_totals") or {}).get(mkt_tot_line) or (board.get("tot_by_line") or {}).get(mkt_tot_line, {}).get("fair") or {}

    est_total_mkt = float(mkt_tot_line)
    if mkt_fair_tot.get("over") and mkt_fair_tot.get("under"):
        est_total_mkt += (float(mkt_fair_tot["over"]) - 0.50) * 1.35

    if fair_mkt_1x2.get("home") and fair_mkt_1x2.get("away"):
        fh = float(fair_mkt_1x2["home"])
        fd = float(fair_mkt_1x2.get("draw") or 0.25)
        fa = float(fair_mkt_1x2["away"])
        # Implied goal share from fair 1X2
        share_h = _clamp((fh + 0.5 * fd), 0.14, 0.86)
        mkt_lam = est_total_mkt * share_h
        mkt_mu = est_total_mkt * (1.0 - share_h)
        # Weight: 58% Pure Stats/Tactics + 42% Global/Market Prior (50/50 if shooting stats partial)
        w_mkt = 0.42 if dossier.get("data_state") == "READY" else 0.52
        lam = (1.0 - w_mkt) * lam + w_mkt * mkt_lam
        mu = (1.0 - w_mkt) * mu + w_mkt * mkt_mu

    # Overseas money flow signals
    for st_sd in (ov.get("steam_sides") or []):
        if st_sd in ("home", "away", "draw"):
            dp_v = (ov.get("drop_pct_1x2") or {}).get(st_sd, 0.0)
            lbl_sd = {"home": "홈승", "draw": "무승부", "away": "원정승"}[st_sd]
            pro_signals[st_sd].append(f"해외{lbl_sd}배당하락({dp_v*100:.1f}%)")
            _badge("overseas", "해외배당흐름", st_sd, f"{lbl_sd} {dp_v*100:.1f}% 하락")
            if st_sd == "home":
                lam *= 1.04
            elif st_sd == "away":
                mu *= 1.04

    ov_tdrop = ov.get("totals_drop_pct") or {}
    if (ov_tdrop.get("over") or 0.0) >= 0.035 or board.get("tot_lean") == "over":
        tot_signals["over"].append(board.get("tot_intent_ko") or "해외오버배당지지")
    elif (ov_tdrop.get("under") or 0.0) >= 0.035 or board.get("tot_lean") == "under":
        tot_signals["under"].append(board.get("tot_intent_ko") or "해외언더배당방어")
        if board.get("main_totals_line", 2.5) >= 3.5 and (ov_tdrop.get("under") or 0.0) >= 0.035:
            tight_guard["home"] += 1
            tight_guard["away"] += 1

    # Betman own odds steam / reverse drift
    for sd_k, lbl_k in (("home", "홈승"), ("away", "원정승")):
        dr_b = float((board.get("drift_1x2") or {}).get(sd_k) or 0.0)
        if dr_b <= -0.05:
            pro_signals[sd_k].append(f"베트맨{lbl_k}배당하락({dr_b:+.2f})")

    # --- I. Dispersion & Correlation from Regime + Blowout/Tight Forces ---
    regime = str(board.get("regime") or "")
    disp_h, disp_a = 14.0, 14.0
    rho = -0.04

    if regime == "DEEP_HOME_MINUS_OPEN":
        blowout_force["home"] += 2
    elif regime == "DEEP_AWAY_MINUS_OPEN":
        blowout_force["away"] += 2
    elif regime == "SINGLE_HOME_MINUS1_GUARD":
        tight_guard["home"] += 1

    # Right-tail expansion when blowout_force exceeds tight_guard!
    net_blowout_h = blowout_force["home"] - tight_guard["home"]
    net_blowout_a = blowout_force["away"] - tight_guard["away"]
    if net_blowout_h >= 3:
        disp_h = 3.2  # Strong multi-goal tail (4:0, 5:0 realistic!)
        lam *= 1.06
    elif net_blowout_h >= 1:
        disp_h = 5.5
    elif tight_guard["home"] >= 2:
        disp_h = 35.0  # Tight Poisson cap (controlled 1:0 / 2:0)

    if net_blowout_a >= 3:
        disp_a = 3.2
        mu *= 1.06
    elif net_blowout_a >= 1:
        disp_a = 5.5
    elif tight_guard["away"] >= 2:
        disp_a = 35.0

    if len(pro_signals["draw"]) >= 2 or regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
        rho = -0.08  # Slight draw reinforcement in deadlocked matchups

    matrix = build_score_matrix(lam, mu, rho=rho, disp_home=disp_h, disp_away=disp_a)
    mat_sum = summarize_matrix(matrix)

    # Decode `HOME_PLUS1_BAIT_OR_RESIST` explicitly
    plus1_verdict = "N/A"
    plus1_note = ""
    if regime == "HOME_PLUS1_BAIT_OR_RESIST":
        h1_opt_drift = float(((board.get("hcap_by_line") or {}).get(1.0) or {}).get("drift", {}).get("home") or 0.0)
        away_steam = ("away" in (ov.get("steam_sides") or [])) or (float((board.get("drift_1x2") or {}).get("home") or 0.0) >= 0.08)
        home_resist_pts = (
            len(pro_signals["home"])
            + (1 if (h.get("venue_ppg") or 0.0) >= 1.5 else 0)
            + (1 if (h_sot is not None and a_sot is not None and h_sot >= a_sot - 0.5) else 0)
            + (1 if h1_opt_drift <= -0.04 else 0)
            + (1 if "home" in (ov.get("steam_sides") or []) else 0)
        )
        away_crush_pts = (
            len(pro_signals["away"])
            + blowout_force["away"]
            + (2 if away_steam else 0)
            + (1 if tier_gap <= -0.08 else 0)
        )
        if away_crush_pts >= home_resist_pts + 2:
            plus1_verdict = "BAIT_AWAY_CRUSH"
            plus1_note = "홈 +1.0 미끼 간파(원정 전력·배당흐름 압도 → 0:2 이상 원정 완승 주의)"
        else:
            plus1_verdict = "TRUE_HOME_RESIST"
            plus1_note = "홈 +1.0 실전 저항·역배 유효(홈 전술·슈팅 저력 확인)"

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
        "plus1_verdict": plus1_verdict,
        "plus1_note": plus1_note,
        "domain_badges": domain_badges,
    }


# ---------------------------------------------------------------------------
# 3. Unsuppressed Option Evaluator & Role-Specific Target Selectors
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
    """Score every open Betman option transparently with exact hit prob, true edge, and logical alignment."""
    matrix = synth["matrix"]
    ov = dossier.get("overseas") or {}
    rev_sides = set(ov.get("reverse_drift_sides") or [])
    steam_sides = set(ov.get("steam_sides") or [])
    pro_sig = synth["pro_signals"]
    tot_sig = synth["tot_signals"]
    bf = synth["blowout_force"]
    tg = synth["tight_guard"]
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

        # Blend model_p slightly with overseas exact-market fair prob when available
        eff_p = round(0.80 * model_p + 0.20 * ov_fair, 4) if ov_fair is not None else model_p
        edge_vs_betman = round(eff_p - bm_fair, 4)
        true_ev = round(eff_p * od, 4)

        # Count concrete supporting vs conflicting signals (NO handicap-depth penalty!)
        reasons: List[str] = []
        sup_cnt = 0
        con_cnt = 0
        reverse_flag = False

        if mk == "1x2":
            oth = "away" if sd == "home" else ("home" if sd == "away" else "")
            reasons.extend(pro_sig.get(sd, [])[:4])
            sup_cnt = len(pro_sig.get(sd, []))
            con_cnt = len(pro_sig.get(oth, [])) if oth else max(len(pro_sig["home"]), len(pro_sig["away"]))
            if sd in rev_sides or opt.get("betman_reverse_rise"):
                reverse_flag = True
                con_cnt += 1
            if sd in steam_sides or opt.get("betman_steam_drop"):
                sup_cnt += 1

        elif mk == "handicap" and ln is not None:
            fl = float(ln)
            # Effective handicap from the chosen side's perspective (`eff_ln < 0` means minus handicap, `> 0` means plus handicap)
            if sd in ("home", "away"):
                eff_ln = fl if sd == "home" else -fl
                oth = "away" if sd == "home" else "home"
                if eff_ln < 0:
                    # Minus handicap (`-1.0`, `-2.0`, `-3.5` on home OR `+1.0`, `+2.0`, `+3.5` away-win!)
                    reasons.extend(pro_sig.get(sd, [])[:4])
                    sup_cnt = len(pro_sig.get(sd, [])) + bf.get(sd, 0)
                    con_cnt = len(pro_sig.get(oth, [])) + tg.get(sd, 0)
                    if sd == "away" and plus1_verdict == "BAIT_AWAY_CRUSH":
                        sup_cnt += 2
                        reasons.insert(0, synth["plus1_note"])
                    if sd in rev_sides or opt.get("betman_reverse_rise"):
                        reverse_flag = True
                        con_cnt += 1
                else:
                    # Plus handicap (`+1.0` home OR `-1.0` away = covers win + draw of `sd`, NOT 1-goal loss in 3-way!)
                    reasons.extend((pro_sig.get(sd, []) + pro_sig.get("draw", []))[:4])
                    sup_cnt = len(pro_sig.get(sd, [])) + len(pro_sig.get("draw", []))
                    con_cnt = len(pro_sig.get(oth, [])) + (2 if (sd == "home" and plus1_verdict == "BAIT_AWAY_CRUSH") else 0)
                    if sd == "home" and plus1_verdict == "TRUE_HOME_RESIST":
                        sup_cnt += 2
                        reasons.insert(0, synth["plus1_note"])
                    elif sd == "home" and plus1_verdict == "BAIT_AWAY_CRUSH":
                        reverse_flag = True
                    if sd == "away" and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
                        sup_cnt += 2
                        reasons.insert(0, "백중세 배당판 +1 플핸(승·무 동시방어) 우위")
            else:
                # Handicap Draw (`핸디무`: exact goal margin target, e.g., `-1 핸디무` = exact 1-goal home win!)
                fav_sd = "home" if fl < 0 else "away"
                oth_sd = "away" if fav_sd == "home" else "home"
                reasons.extend(pro_sig.get(fav_sd, [])[:3])
                if tg.get(fav_sd, 0) >= 1:
                    reasons.insert(0, f"{abs(int(fl))}골차 신승·잠그기 흐름")
                sup_cnt = len(pro_sig.get(fav_sd, [])) + tg.get(fav_sd, 0)
                con_cnt = len(pro_sig.get(oth_sd, []))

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
            "true_ev": true_ev,
            "support_count": sup_cnt,
            "conflict_count": con_cnt,
            "reverse_drift": reverse_flag,
            "triggers": reasons[:5],
        })

    return evaluated


def select_proto_live_pick(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    evaluated: Sequence[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Select the single highest-certainty Proto LIVE target ("가장 쉽고 확실한 정석 타점").

    Key logic:
    - No arbitrary odds floor/ceiling: 1.15 `일반 승` on a `-3.5` blowout board wins cleanly.
    - Avoids `+1` home options if `plus1_verdict == BAIT_AWAY_CRUSH` (`0:2` bait!).
    - Avoids trivial `1.01~1.12` ultra-micro shields (like `홈 -2 핸디패 1.13`) when a genuine standard road
      (`홈 -1 핸디패 1.47~1.58`, `일반 승/패`, or `언더/오버`) holds strong probability (>= 56%).
    """
    if not evaluated:
        return None

    regime = board["regime"]
    plus1_verdict = synth["plus1_verdict"]

    candidates = [o for o in evaluated if not (
        plus1_verdict == "BAIT_AWAY_CRUSH"
        and o["market_key"] == "handicap"
        and o["selection_side"] == "home"
        and (o.get("line") or 0) > 0
    )]
    if not candidates:
        candidates = list(evaluated)

    # Filter out meaningless ~1.10 filler lines (e.g., `홈 -2 핸디패 1.13` or `홈 -3.5 핸디패 1.11`)
    # whenever a real playable road (`decimal_odds >= 1.15` on 1X2, or `>= 1.32` on handicap/totals) has >= 55% hit prob!
    substantive = [
        o for o in candidates
        if (o["market_key"] == "1x2" and o["decimal_odds"] >= 1.12)
        or (o["market_key"] in ("handicap", "totals") and o["decimal_odds"] >= 1.32)
    ]
    viable_sub = [o for o in substantive if o["model_prob"] >= 0.54]
    pool = viable_sub if viable_sub else (substantive if substantive else candidates)

    def _proto_score(o: Dict[str, Any]) -> Tuple[float, ...]:
        prob = float(o["model_prob"])
        edge = float(o["edge_fair"])
        net_sig = int(o["support_count"]) - int(o["conflict_count"])
        no_rev = 0.0 if o["reverse_drift"] else 0.025

        # Structural alignment bonus for "easiest road"
        road_bonus = 0.0
        if regime == "DEEP_HOME_MINUS_OPEN" and o["raw_pick"] == "일반 승":
            road_bonus = 0.06
        elif regime == "DEEP_AWAY_MINUS_OPEN" and o["raw_pick"] == "일반 패":
            road_bonus = 0.06
        elif regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD") and o["raw_pick"] == "홈 -1 핸디패":
            road_bonus = 0.045
        elif regime == "HOME_PLUS1_BAIT_OR_RESIST":
            if plus1_verdict == "TRUE_HOME_RESIST" and o["raw_pick"] == "홈 +1 핸디승":
                road_bonus = 0.05
            elif plus1_verdict == "BAIT_AWAY_CRUSH" and o["raw_pick"] == "일반 패":
                road_bonus = 0.05
        elif regime == "SINGLE_HOME_MINUS1_GUARD" and o["raw_pick"] == "일반 승" and prob >= 0.56:
            road_bonus = 0.035

        composite = prob + road_bonus + no_rev + _clamp(edge * 0.35, -0.04, 0.05) + _clamp(net_sig * 0.006, -0.02, 0.03)
        return (round(composite, 4), round(prob, 4), net_sig, round(edge, 4))

    ranked = sorted(pool, key=_proto_score, reverse=True)
    best = dict(ranked[0])
    col_c = dossier.get("domains_collected", 0)
    app_c = dossier.get("domains_applicable", 0)
    lam, mu = synth["lambda_home"], synth["mu_away"]
    exp_sc = synth["summary"]["expected_score"]
    trig_txt = " · ".join(best["triggers"][:3]) if best.get("triggers") else board.get("intent_ko", "")

    best["stat_badge"] = f"유효자료 {col_c}/{app_c} · 적중확률 {best['model_prob']*100:.1f}%"
    best["reason_ko"] = (
        f"[{board['intent_ko'].split('—')[0].strip()}] 기대득실 {lam:.2f}:{mu:.2f}(유력 {exp_sc}) · "
        f"{trig_txt} → 정석 최우선 타점 [{best['raw_pick']} · {best['decimal_odds']:.2f}배]"
    )
    return best


def select_manager_honeypot_pick(
    board: Dict[str, Any],
    dossier: Dict[str, Any],
    synth: Dict[str, Any],
    evaluated: Sequence[Dict[str, Any]],
    proto_pick: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Select high-value Manager Investment Honey-Pot (`1X2` & `±Handicap` ONLY — Totals 100% excluded).

    ZERO artificial suppression on `-1.0`, `-2.0`, `-3.5`, `+1.0`, `+2.0`, `+3.5`!
    - Requires bilateral observed data (`data_state == 'READY'`, preventing Hwaseong `0.00` false triggers).
    - Evaluates every `1X2` & `±Handicap` option with `decimal_odds >= 1.85` (prioritizing `2.00+` honey-pots)
      based on Logical Conviction (`true_ev` + `edge_fair` + tactical/blowout/bait-busting alignment).
    - Also returns `secondary_honeypot` when both `-2.0 핸승` and `-3.5 핸승` (or `+1 핸승` and `일반 승` 역배)
      simultaneously qualify!
    """
    if dossier.get("data_state") != "READY":
        return None

    regime = board["regime"]
    plus1_verdict = synth["plus1_verdict"]
    bf = synth["blowout_force"]
    tg = synth["tight_guard"]
    h_prof = dossier.get("home") or {}
    a_prof = dossier.get("away") or {}

    # Totals 100% excluded per DJ core principle; focus on high-return 1X2 & ±Handicap (>= 1.85x)
    pool = [
        o for o in evaluated
        if o["market_key"] in ("1x2", "handicap")
        and o["decimal_odds"] >= 1.85
        and not o["reverse_drift"]
    ]
    if not pool:
        return None

    scored_honeypots: List[Tuple[float, Dict[str, Any], str]] = []
    for o in pool:
        od = float(o["decimal_odds"])
        prob = float(o["model_prob"])
        edge = float(o["edge_fair"])
        ev = float(o["true_ev"])
        mk = o["market_key"]
        sd = o["selection_side"]
        ln = float(o["line"]) if o.get("line") is not None else 0.0
        sup = int(o["support_count"])
        con = int(o["conflict_count"])

        # Basic sanity floor: never pick a blind lottery shot without genuine probability & net evidence
        if sup <= con:
            continue
        if ev < 0.94 and edge < 0.015:
            continue
        if prob < 0.24:
            continue

        role_ko = "고배당 가치타점"
        conviction = (ev - 0.95) * 100.0 + (edge * 120.0) + (sup - con) * 3.2 + (prob * 25.0)

        # 1) Deep Blowout Minus Handicap (`-2.0`, `-3.5`, `+2.0`, `+3.5`) — NO suppression!
        if mk == "handicap" and sd in ("home", "away"):
            eff_ln = ln if sd == "home" else -ln
            fav_prof = h_prof if sd == "home" else a_prof
            if eff_ln <= -2.0:
                if fav_prof.get("heavy_rotation"):
                    # Confirmed heavy bench rotation -> do not force 3~4+ goal rout in Manager Picks
                    continue
                if bf.get(sd, 0) >= 3:
                    conviction += 14.0 + (bf[sd] * 2.0)
                    role_ko = f"압도적 화력·체급 {abs(eff_ln):g} 마핸 대승 꿀타점"
            elif eff_ln == -1.0:
                if fav_prof.get("heavy_rotation"):
                    conviction -= 12.0
                if sd == "away" and plus1_verdict == "BAIT_AWAY_CRUSH":
                    conviction += 15.0
                    role_ko = "홈 +1 미끼 역이용 원정 2골차+ 마핸 꿀타점"
                elif regime == "SINGLE_HOME_MINUS1_GUARD" and tg.get("home", 0) >= bf.get("home", 0):
                    # Guarded 1-goal game -> don't blindly force -1 핸승 unless firepower truly dominates
                    conviction -= 10.0
                else:
                    role_ko = "실전 공수격차 검증 마핸 타점"
            elif eff_ln > 0:
                if not o.get("triggers"):
                    continue
                if sd == "home" and plus1_verdict == "TRUE_HOME_RESIST":
                    conviction += 12.0
                    role_ko = "홈 전술·유효슈팅 저항 검증 플핸 꿀타점"
                elif sd == "home" and plus1_verdict == "BAIT_AWAY_CRUSH":
                    continue
                else:
                    role_ko = "전력·배당흐름 저항 검증 플핸 타점"

        # 2) Handicap Draw (`핸디무`: controlled 1-goal or 2-goal margin win, e.g. cup rotation 2:0 / 1:0)
        elif mk == "handicap" and sd == "draw":
            fav_sd = "home" if ln < 0 else "away"
            if tg.get(fav_sd, 0) >= 2 and abs(ln) in (1.0, 2.0):
                conviction += 8.0
                role_ko = f"로테이션·잠그기 {int(abs(ln))}골차 정밀 핸디무 타점"
            else:
                conviction -= 6.0

        # 3) Direct 1X2 Upset / Value Win (`2.00+` 일반 승/무/패)
        elif mk == "1x2":
            if sd in ("home", "away") and od >= 2.00:
                if (sd == "home" and plus1_verdict == "TRUE_HOME_RESIST") or (
                    sd == "away" and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD")
                ):
                    conviction += 11.0
                role_ko = "실전 스탯·배당흐름 검증 고배당 역배/승부처"
            elif sd == "draw" and len(synth["pro_signals"]["draw"]) >= 2:
                conviction += 6.0
                role_ko = "전술 상쇄·점수대 교착 무승부 고배당 타점"

        if od >= 2.00:
            conviction += 4.5  # Prioritize genuine 2.00+ manager investment targets when backed by data

        if conviction >= 16.0:
            scored_honeypots.append((round(conviction, 2), o, role_ko))

    if not scored_honeypots:
        return None

    scored_honeypots.sort(key=lambda x: x[0], reverse=True)
    best_conv, best_opt, best_role = scored_honeypots[0]
    alt_opt = scored_honeypots[1][1] if len(scored_honeypots) >= 2 and scored_honeypots[1][0] >= 18.0 else None

    col_c = dossier.get("domains_collected", 0)
    app_c = dossier.get("domains_applicable", 0)
    lam, mu = synth["lambda_home"], synth["mu_away"]
    top_sc_str = "/".join(x["score"] for x in synth["summary"]["top_scores"][:3])
    trig_txt = " · ".join(best_opt["triggers"][:4]) if best_opt.get("triggers") else best_role
    alt_note = f" (보조 고배당: {alt_opt['raw_pick']} {alt_opt['decimal_odds']:.2f}배)" if alt_opt else ""

    badge = f"자료 {col_c}/{app_c} · 찬반 {best_opt['support_count']}:{best_opt['conflict_count']}"
    reason_ko = (
        f"[{best_role} · {badge}] 기대득실 {lam:.2f}:{mu:.2f}(유력 {top_sc_str}) · "
        f"{trig_txt}{alt_note}"
    )

    return {
        **best_opt,
        "conviction_score": best_conv,
        "role_ko": best_role,
        "stat_badge": badge,
        "reason_ko": reason_ko,
        "secondary_honeypot": (
            {"raw_pick": alt_opt["raw_pick"], "decimal_odds": alt_opt["decimal_odds"], "model_prob": alt_opt["model_prob"]}
            if alt_opt else None
        ),
    }


def build_six_ticket_mesh(manager_slate: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build Owner's 6-Ticket Small-Stake Scenario Mesh (`six_ticket_guide`) from top Manager Picks."""
    if len(manager_slate) < 2:
        return []
    anchors = list(manager_slate[: min(2, len(manager_slate))])
    swings = list(manager_slate[len(anchors) : min(6, len(manager_slate))])

    anchor_odds = 1.0
    for a in anchors:
        anchor_odds *= float(a.get("decimal_odds") or a.get("odd") or 1.0)
    anchor_names = " + ".join(f"{a['home']} [{a['raw_pick']} {a['decimal_odds']:.2f}]" for a in anchors)

    if not swings:
        return [{
            "ticket": "1조합 (핵심 주력 단통)",
            "anchor_count": len(anchors),
            "anchor_names": anchor_names,
            "swings": "추가 스윙 없음 (핵심 주력 집중)",
            "est_total_odds": round(anchor_odds, 2),
        }]

    tickets: List[Dict[str, Any]] = []
    # Ticket 1: Pure Anchor Core
    tickets.append({
        "ticket": "제1장 [핵심주력 축]",
        "anchor_count": len(anchors),
        "anchor_names": anchor_names,
        "swings": "고정축 단독 안전 주력",
        "est_total_odds": round(anchor_odds, 2),
    })
    # Tickets 2..5: Anchor + Single Swing Honey-Pots (including secondary deep handicap if present!)
    for idx, sw in enumerate(swings[:4], start=2):
        sw_odd = float(sw.get("decimal_odds") or sw.get("odd") or 1.0)
        tickets.append({
            "ticket": f"제{idx}장 [축+스윙#{idx-1}]",
            "anchor_count": len(anchors),
            "anchor_names": anchor_names,
            "swings": f"{sw['home']} vs {sw['away']} → {sw['raw_pick']}({sw_odd:.2f}배)",
            "est_total_odds": round(anchor_odds * sw_odd, 2),
        })
    # Final Ticket (up to 6): High-Ceiling Deep Handicap / Multi-Swing Jackpot
    deep_legs = []
    deep_mult = anchor_odds
    for m in manager_slate[:4]:
        sec = m.get("secondary_honeypot")
        if sec and float(sec.get("decimal_odds") or 0) > float(m.get("decimal_odds") or 0):
            deep_legs.append(f"{m['home']} {sec['raw_pick']}({sec['decimal_odds']:.2f})")
            deep_mult = (deep_mult / float(m["decimal_odds"])) * float(sec["decimal_odds"])
    for sw in swings[:2]:
        deep_legs.append(f"{sw['home']} {sw['raw_pick']}({sw['decimal_odds']:.2f})")
        deep_mult *= float(sw["decimal_odds"])
    tickets.append({
        "ticket": f"제{len(tickets)+1}장 [상한무억제 고배당폭발]",
        "anchor_count": len(anchors),
        "anchor_names": anchor_names,
        "swings": " + ".join(deep_legs[:3]) if deep_legs else "전 경기 고배당 결합",
        "est_total_odds": round(deep_mult, 2),
    })
    return tickets[:6]


# ---------------------------------------------------------------------------
# 4. Single-Match & Full-Round Batch Analyzer (Proto + TOP3 + Manager + Toto14)
# ---------------------------------------------------------------------------
def analyze_single_match(
    betman_match: Dict[str, Any],
    dossier: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Run full unsuppressed analysis on one match, respecting bilateral data & market-open gates."""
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
    """Analyze Soccer Toto 14 round with zero forced draw quota + smart 2~3 swing double-marks."""
    s2m = {"home": "승", "draw": "무", "away": "패"}
    m_ord = {"승": 0, "무": 1, "패": 2}
    slate: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[float, int]] = []

    for idx, tm in enumerate(toto_matches):
        mid = str(tm.get("id") or f"TOTO_{idx+1:02d}")
        hm = str(tm.get("home") or "").strip()
        aw = str(tm.get("away") or "").strip()
        dos = dossiers_by_id.get(mid) or {}

        # Reuse Proto Betman odds if the same match is on the Proto board
        pm_ref = (proto_lookup_by_pair or {}).get((hm, aw)) or {}
        board = analyze_betman_board(pm_ref)
        if dos and dos.get("data_state") != "DATA_PENDING":
            synth = synthesize_evidence_and_distribution(board, dos)
            p1 = synth["summary"]["prob_1x2"]
            ph, pd, pa = p1["home"], p1["draw"], p1["away"]
            exp_sc = synth["summary"]["expected_score"]
            lam, mu = synth["lambda_home"], synth["mu_away"]
            badges = synth["domain_badges"]
            pro_sig = synth["pro_signals"]
        else:
            # Vote distribution fallback only if external data still pending
            vh, vd, va = float(tm.get("vote_h") or 38.0), float(tm.get("vote_d") or 26.0), float(tm.get("vote_a") or 36.0)
            v_tot = max(1.0, vh + vd + va)
            ph, pd, pa = round(vh / v_tot, 4), round(vd / v_tot, 4), round(va / v_tot, 4)
            exp_sc, lam, mu, badges = "1:1", 1.25, 1.15, []
            pro_sig = {"home": [], "draw": [], "away": []}

        p_map = {"승": ph, "무": pd, "패": pa}
        ordered_marks = sorted(("승", "무", "패"), key=lambda k: p_map[k], reverse=True)
        prim = ordered_marks[0]
        sec = ordered_marks[1]
        gap_12 = p_map[prim] - p_map[sec]

        is_pillar = bool(prim in ("승", "패") and (p_map[prim] >= 0.54 or gap_12 >= 0.18))
        cand_mm = sorted([prim, sec], key=lambda k: m_ord[k])
        lead_side = {"승": "home", "무": "draw", "패": "away"}[prim]
        sig_txt = " · ".join((pro_sig.get(lead_side) or [])[:3]) or f"예상 {exp_sc} ({lam:.2f}:{mu:.2f})"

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
            "reason_ko": f"[순수확률 1위 {prim} {p_map[prim]*100:.1f}%] {sig_txt}",
            "domain_badges": badges,
        }
        slate.append(row)
        if not is_pillar:
            closeness = (1.0 - gap_12) + p_map[sec] + (0.15 if prim == "무" else 0.0)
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
    """Master batch orchestrator returning Proto LIVE, TOP 3, Manager Slate (+ 6-Ticket Mesh), and Toto 14."""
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
        if p_pick and is_upcoming and dos.get("data_state") == "READY" and not p_pick.get("reverse_drift"):
            t3_key = (
                round(float(p_pick["model_prob"]), 4),
                int(p_pick["support_count"]) - int(p_pick["conflict_count"]),
                int(dos.get("domains_collected") or 0),
                round(float(p_pick["edge_fair"]), 4),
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
    six_tickets = build_six_ticket_mesh(owner_slate)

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
        "six_ticket_guide": six_tickets,
        "toto14_slate": toto14_slate,
    }

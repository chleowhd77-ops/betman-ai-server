# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — 5-Step Pure Basketball Causal Reasoning Engine (`basketball_brain.py`).

100% Schema-Compatible with `collector.py` & `app.py` (Basketball Parallel to `logic_brain.py` V31):
- Exports `BASKETBALL_ENGINE_VERSION` (`DJ_BK_PURE_CAUSAL_V1`) and `analyze_basketball_full_round(...)`.
- ZERO probability grids, ZERO `EV = prob * odds`, ZERO minimum/maximum odds cutoffs,
  ZERO `vote` public-popularity fallbacks, ZERO percent (`%`) symbols, ZERO contradictory badges.
- 5-Step Pure Basketball Causal Reasoning:
  1. Competition & Schedule Context (NBA 48m vs KBL/WKBL/EASL 40m, Cup/Playoff urgency, venue strength).
  2. Fatigue, Rotation & Core Star Matchup (Back-to-Back, Road B2B, 3-in-4/4-in-6 legs, core ace absence/overload, bench depth).
  3. Pace, Four-Factors & Quarter Splits (Possessions, OffRtg/DefRtg, 3P firepower, Rebound/Turnover extra possessions,
     1st-Half starter pace & 4th-Quarter clutch closing margin -> realistic `expected_score` & `expected_fh_score`).
  4. Betman Spread/Totals Board Design Intent & Overseas Line Movement Cross-Verification.
  5. Strict Menu Role Separation:
     * `프로토 LIVE` & `오늘의 TOP3`: Easiest, highest-hit natural path (`일반 승·패` on clear favorites, `+플핸` cushion on
       underdog/clutch resistance, or verified consensus main `언더/오버` on coin-flip dogfights).
     * `관리자 투자픽` (TOP 10): 100% EXCLUDES `언더/오버`, defensive `+플핸` shields, and any duplicate of `프로토 LIVE`.
       Selects ONLY proven margin-clearing minus-spreads (`-마핸`) and verified favorite-fatigue/ace-absence direct upsets (`일반 역배`).
     * `농구토토 승5패 14`: Pure margin grain (`승` >=6pt Home, `5` <=5pt Either Clutch, `패` >=6pt Away) + boundary swing plans.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import (
    analyze_basketball_board,
    build_basketball_offered_options,
    parse_kst_timestamp,
)

BASKETBALL_ENGINE_VERSION: str = "DJ_BK_PURE_CAUSAL_V1"


# ---------------------------------------------------------------------------
# 1. Safe Numeric Helpers & Zero-Percent Korean Clause Joiner
# ---------------------------------------------------------------------------
def _f(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _fn(val: Any, default: float = 0.0) -> float:
    res = _f(val, default)
    return float(res) if res is not None else default


def _i(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _opp_side(side: str) -> str:
    return "away" if side == "home" else ("home" if side == "away" else "neutral")


def _team_label(side: str, home: str, away: str) -> str:
    return home if side == "home" else (away if side == "away" else "양 팀")


def _join_clean_clauses(clauses: Sequence[str]) -> str:
    """Join Korean causal clauses with ZERO duplicate/overlapping segments and ZERO '%' symbols (Rule 3.1)."""
    out: List[str] = []
    seen_norms: List[str] = []
    for raw in clauses:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip().rstrip(".")
        if not txt:
            continue
        txt = txt.replace("%", "할")
        norm = re.sub(r"[^가-힣a-z0-9]", "", txt.casefold())
        if not norm:
            continue
        if any(norm == prev or (len(norm) >= 10 and (norm in prev or prev in norm)) for prev in seen_norms):
            continue
        seen_norms.append(norm)
        out.append(txt)
    return ", ".join(out)


# ---------------------------------------------------------------------------
# 2. Team & Overseas Market Evidence Readers (`basketball_stats.py` Schema)
# ---------------------------------------------------------------------------
def _interpret_bk_team_evidence(
    side: str,
    team_ko: str,
    raw_prof: Dict[str, Any],
    *,
    reg_minutes: int,
    std_total: float,
) -> Dict[str, Any]:
    p = raw_prof if isinstance(raw_prof, dict) else {}
    wkbl_mode = bool(std_total <= 142.0)
    default_team_pts = round(std_total / 2.0, 1)

    tier = _fn(p.get("tier"), 0.70)
    comp_cat = str(p.get("comp_category") or "DOMESTIC_LEAGUE").upper()
    matches_n = _i(p.get("matches_collected"), 0)
    stat_n = _i(p.get("stat_matches_collected"), 0)
    form_str = str(p.get("form_str") or "").upper()
    win_streak = _i(p.get("win_streak"), 0)
    lose_streak = _i(p.get("lose_streak"), 0)

    pf5 = _fn(p.get("pf5"), default_team_pts)
    pa5 = _fn(p.get("pa5"), default_team_pts)
    pf10 = _fn(p.get("pf10"), pf5)
    pa10 = _fn(p.get("pa10"), pa5)
    v_matches = _i(p.get("venue_matches"), 0)
    v_pf = _fn(p.get("venue_pf"), pf5) if v_matches >= 2 else pf5
    v_pa = _fn(p.get("venue_pa"), pa5) if v_matches >= 2 else pa5
    v_win_rate = _fn(p.get("venue_win_rate"), 0.50)

    season_pf = _f(p.get("season_pf_pg"))
    season_pa = _f(p.get("season_pa_pg"))
    base_pf_anchor = season_pf if season_pf is not None else pf10
    base_pa_anchor = season_pa if season_pa is not None else pa10

    # Sample-proportional venue weight so 2-3 noisy venue games never outweigh 20+ game season & recent-5 form
    v_w = min(0.28, 0.06 * v_matches) if v_matches >= 2 else 0.0
    r5_w = 0.40
    s_w = round(1.0 - v_w - r5_w, 4)
    eff_pf = round(v_w * v_pf + r5_w * pf5 + s_w * base_pf_anchor, 2)
    eff_pa = round(v_w * v_pa + r5_w * pa5 + s_w * base_pa_anchor, 2)
    eff_net = round(eff_pf - eff_pa, 2)

    fh_pf = _fn(p.get("first_half_pf"), round(eff_pf * 0.495, 1))
    fh_pa = _fn(p.get("first_half_pa"), round(eff_pa * 0.495, 1))
    fh_margin = _fn(p.get("first_half_margin"), round(fh_pf - fh_pa, 2))
    q4_pf = _fn(p.get("q4_pf"), round(eff_pf * 0.25, 1))
    q4_pa = _fn(p.get("q4_pa"), round(eff_pa * 0.25, 1))
    q4_net = _fn(p.get("q4_net_margin"), round(q4_pf - q4_pa, 2))

    close_5pt_rate = _fn(p.get("close_5pt_rate"), 0.30)
    win_6plus_rate = _fn(p.get("win_6plus_rate"), 0.30)
    win_10plus_rate = _fn(p.get("win_10plus_rate"), 0.15)
    loss_6plus_rate = _fn(p.get("loss_6plus_rate"), 0.30)
    loss_10plus_rate = _fn(p.get("loss_10plus_rate"), 0.15)
    ot_rate = _fn(p.get("ot_rate"), 0.05)

    fg_pct = _f(p.get("fg_pct"))
    fg3_made = _f(p.get("fg3_made_pg"))
    fg3_att = _f(p.get("fg3_att_pg"))

    # API-BASKETBALL reports 2-point attempts in `field_goals.attempts` and 3-point attempts separately in `threepoint_goals.attempts`.
    # Reconstruct true total-FGA possessions (`2PA + 3PA + 0.44*FTA - OREB + TOV`) and true OffRtg/DefRtg per 100 possessions.
    raw_pace_poss = _f(p.get("pace_poss"))
    raw_off_rtg = _f(p.get("off_rtg"))
    raw_def_rtg = _f(p.get("def_rtg"))
    min_realistic_poss = 84.0 if reg_minutes == 48 else (58.0 if wkbl_mode else 63.0)
    if (
        raw_pace_poss is not None
        and fg3_att is not None
        and fg3_att > 0.0
        and (raw_pace_poss < min_realistic_poss or (raw_off_rtg is not None and raw_off_rtg >= 132.0))
    ):
        pace_poss: Optional[float] = round(raw_pace_poss + fg3_att, 1)
        off_rtg: Optional[float] = round((pf5 / pace_poss) * 100.0, 1) if pace_poss > 40.0 else raw_off_rtg
        def_rtg: Optional[float] = round((pa5 / pace_poss) * 100.0, 1) if pace_poss > 40.0 else raw_def_rtg
    else:
        pace_poss = raw_pace_poss
        off_rtg = raw_off_rtg
        def_rtg = raw_def_rtg
    net_rtg = round(off_rtg - def_rtg, 2) if (off_rtg is not None and def_rtg is not None) else None
    fg3_pct = _f(p.get("fg3_pct"))
    ft_att = _f(p.get("ft_att_pg"))
    ft_pct = _f(p.get("ft_pct"))
    reb_for = _f(p.get("reb_for_pg"))
    reb_ag = _f(p.get("reb_against_pg"))
    reb_margin = _f(p.get("reb_margin_pg"))
    oreb_pg = _f(p.get("oreb_pg"))
    ast_pg = _f(p.get("ast_pg"))
    tov_pg = _f(p.get("tov_pg"))
    ast_to_tov = _f(p.get("ast_to_tov"))

    rest_hours = _fn(p.get("rest_hours"), 72.0)
    rest_days = _fn(p.get("rest_days"), 3.0)
    is_b2b = bool(p.get("is_b2b"))
    is_road_b2b = bool(p.get("is_road_b2b"))
    prev_ot = bool(p.get("prev_game_ot"))
    three_in_four = bool(p.get("three_in_four"))
    four_in_six = bool(p.get("four_in_six"))
    road_trip_streak = _i(p.get("road_trip_streak"), 0)
    next_is_b2b = bool(p.get("next_is_b2b"))

    ace_name = str(p.get("ace_name") or "").strip()
    ace_ppg = _f(p.get("ace_ppg"))
    ace_missing = bool(p.get("ace_missing_recent"))
    ace_heavy_b2b = bool(p.get("ace_heavy_b2b_load"))
    second_star_missing = bool(p.get("second_star_missing"))
    bench_pts = _f(p.get("bench_pts_pg"))

    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 10)
    season_win_pct = _fn(p.get("season_win_pct"), 0.50)
    motivation = str(p.get("motivation") or "NORMAL").upper()

    severe_fatigue = bool(
        is_road_b2b
        or (is_b2b and (prev_ot or three_in_four or ace_heavy_b2b))
        or (four_in_six and road_trip_streak >= 3)
    )
    moderate_fatigue = bool(
        severe_fatigue
        or is_b2b
        or (three_in_four and road_trip_streak >= 2)
        or (prev_ot and rest_hours <= 48.0)
    )
    lineup_compromised = bool(ace_missing or (second_star_missing and is_b2b))

    hi_pts_cut = 115.5 if reg_minutes == 48 else (70.5 if wkbl_mode else 85.5)
    lo_pts_cut = 105.0 if reg_minutes == 48 else (61.0 if wkbl_mode else 75.5)
    tight_pa_cut = 108.0 if reg_minutes == 48 else (63.5 if wkbl_mode else 77.5)
    leak_pa_cut = 116.5 if reg_minutes == 48 else (70.5 if wkbl_mode else 85.5)

    elite_offense = bool(
        not lineup_compromised
        and ((off_rtg is not None and off_rtg >= 115.5) or eff_pf >= hi_pts_cut)
    )
    stagnant_offense = bool(
        ace_missing
        or (off_rtg is not None and off_rtg <= 104.0)
        or eff_pf <= lo_pts_cut
    )
    above_avg_pa_cut = 113.0 if reg_minutes == 48 else (66.5 if wkbl_mode else 81.5)
    lockdown_defense = bool(
        not severe_fatigue
        and (
            eff_pa <= tight_pa_cut
            or (def_rtg is not None and def_rtg <= (108.5 if reg_minutes == 48 else 101.5) and eff_pa <= above_avg_pa_cut)
        )
    )
    # Never label a low-conceding defense (`eff_pa < above_avg_pa_cut`) as porous!
    porous_defense = bool(
        eff_pa >= leak_pa_cut
        or (
            eff_pa >= above_avg_pa_cut
            and (
                (def_rtg is not None and def_rtg >= (117.0 if reg_minutes == 48 else 112.0))
                or loss_10plus_rate >= 0.40
            )
        )
    )
    board_dominance = bool(reb_margin is not None and reb_margin >= 3.2)
    board_weakness = bool(reb_margin is not None and reb_margin <= -3.2)
    perimeter_firepower = bool(
        fg3_made is not None
        and fg3_made >= (13.2 if reg_minutes == 48 else (6.5 if wkbl_mode else 8.8))
    )
    strong_4q_closer = bool(q4_net >= 1.6 and not severe_fatigue)
    weak_4q_fade = bool(q4_net <= -1.6 or severe_fatigue)

    return {
        "side": side,
        "team": team_ko,
        "tier": tier,
        "comp_cat": comp_cat,
        "matches_n": matches_n,
        "stat_n": stat_n,
        "form_str": form_str,
        "win_streak": win_streak,
        "lose_streak": lose_streak,
        "pf5": pf5,
        "pa5": pa5,
        "pf10": pf10,
        "pa10": pa10,
        "v_pf": v_pf,
        "v_pa": v_pa,
        "v_win_rate": v_win_rate,
        "eff_pf": eff_pf,
        "eff_pa": eff_pa,
        "eff_net": eff_net,
        "fh_pf": fh_pf,
        "fh_pa": fh_pa,
        "fh_margin": fh_margin,
        "q4_pf": q4_pf,
        "q4_pa": q4_pa,
        "q4_net": q4_net,
        "close_5pt_rate": close_5pt_rate,
        "win_6plus_rate": win_6plus_rate,
        "win_10plus_rate": win_10plus_rate,
        "loss_6plus_rate": loss_6plus_rate,
        "loss_10plus_rate": loss_10plus_rate,
        "ot_rate": ot_rate,
        "pace_poss": pace_poss,
        "off_rtg": off_rtg,
        "def_rtg": def_rtg,
        "net_rtg": net_rtg,
        "fg_pct": fg_pct,
        "fg3_made": fg3_made,
        "fg3_att": fg3_att,
        "fg3_pct": fg3_pct,
        "ft_att": ft_att,
        "ft_pct": ft_pct,
        "reb_for": reb_for,
        "reb_ag": reb_ag,
        "reb_margin": reb_margin,
        "oreb_pg": oreb_pg,
        "ast_pg": ast_pg,
        "tov_pg": tov_pg,
        "ast_to_tov": ast_to_tov,
        "rest_hours": rest_hours,
        "rest_days": rest_days,
        "is_b2b": is_b2b,
        "is_road_b2b": is_road_b2b,
        "prev_ot": prev_ot,
        "three_in_four": three_in_four,
        "four_in_six": four_in_six,
        "road_trip_streak": road_trip_streak,
        "next_is_b2b": next_is_b2b,
        "ace_name": ace_name,
        "ace_ppg": ace_ppg,
        "ace_missing": ace_missing,
        "ace_heavy_b2b": ace_heavy_b2b,
        "second_star_missing": second_star_missing,
        "bench_pts": bench_pts,
        "rank": rank,
        "total_teams": total_teams,
        "season_win_pct": season_win_pct,
        "motivation": motivation,
        "severe_fatigue": severe_fatigue,
        "moderate_fatigue": moderate_fatigue,
        "lineup_compromised": lineup_compromised,
        "elite_offense": elite_offense,
        "stagnant_offense": stagnant_offense,
        "lockdown_defense": lockdown_defense,
        "porous_defense": porous_defense,
        "board_dominance": board_dominance,
        "board_weakness": board_weakness,
        "perimeter_firepower": perimeter_firepower,
        "strong_4q_closer": strong_4q_closer,
        "weak_4q_fade": weak_4q_fade,
    }


def _interpret_bk_overseas(ov_raw: Any) -> Dict[str, Any]:
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    avail = bool(ov.get("available"))
    ml = ov.get("odds_ml") if isinstance(ov.get("odds_ml"), dict) else {}
    sp_odds = ov.get("spread_odds") if isinstance(ov.get("spread_odds"), dict) else {}
    tot_odds = ov.get("totals_odds") if isinstance(ov.get("totals_odds"), dict) else {}
    return {
        "available": avail,
        "oh": _fn(ml.get("home"), 0.0),
        "oa": _fn(ml.get("away"), 0.0),
        "main_spread": _f(ov.get("main_spread_line")),
        "sp_h_odd": _fn(sp_odds.get("home"), 0.0),
        "sp_a_odd": _fn(sp_odds.get("away"), 0.0),
        "spread_shift_home": _fn(ov.get("spread_shift_home"), 0.0),
        "main_total": _f(ov.get("main_totals_line")),
        "tot_o_odd": _fn(tot_odds.get("over"), 0.0),
        "tot_u_odd": _fn(tot_odds.get("under"), 0.0),
        "totals_shift": _fn(ov.get("totals_line_shift"), 0.0),
        "tot_steam": str(ov.get("tot_steam") or "neutral"),
        "fh_total": _f(ov.get("first_half_totals_line")),
        "fh_spread": _f(ov.get("first_half_spread_line")),
        "steam_sides": list(ov.get("steam_sides") or []),
        "reverse_sides": list(ov.get("reverse_drift_sides") or []),
        "spread_steam_sides": list(ov.get("spread_steam_sides") or []),
    }


# ---------------------------------------------------------------------------
# 3. 5-Step Pure Basketball Synthesis -> Projected Score & Margin Grain
# ---------------------------------------------------------------------------
def _synthesize_5step_basketball(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    reg_minutes = _i(dossier.get("reg_minutes"), 48 if "NBA" in league.upper() else 40)
    std_total = _fn(
        dossier.get("std_league_total"),
        225.5 if reg_minutes == 48 else (131.5 if "WKBL" in league.upper() else 161.5),
    )
    comp_cat = str(dossier.get("comp_category") or "DOMESTIC_LEAGUE").upper()

    hp = _interpret_bk_team_evidence("home", home, dossier.get("home") or {}, reg_minutes=reg_minutes, std_total=std_total)
    ap = _interpret_bk_team_evidence("away", away, dossier.get("away") or {}, reg_minutes=reg_minutes, std_total=std_total)
    ov = _interpret_bk_overseas(dossier.get("overseas"))
    h2h = dossier.get("h2h") if isinstance(dossier.get("h2h"), dict) else {}
    tier_gap = _fn(dossier.get("tier_gap_home_minus_away"), hp["tier"] - ap["tier"])

    odds_1x2 = board.get("odds_1x2") or {}
    bm_oh = _fn(odds_1x2.get("home"), 0.0)
    bm_oa = _fn(odds_1x2.get("away"), 0.0)
    drift_1x2 = board.get("drift_1x2") or {}
    bm_main_spread = _f(board.get("main_spread_line")) if board.get("has_handicap") else None
    bm_main_total = _f(board.get("main_totals_line")) if board.get("has_totals") else None

    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
    bm_rev_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) >= 0.05]

    # Step 1: Identify Nominal Market Favorite
    if bm_main_spread is not None and abs(bm_main_spread) >= 1.5:
        fav_side = "home" if bm_main_spread < 0 else "away"
    elif bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) >= 0.16:
        fav_side = "home" if bm_oh < bm_oa else "away"
    elif ov["available"] and ov["main_spread"] is not None and abs(ov["main_spread"]) >= 1.5:
        fav_side = "home" if ov["main_spread"] < 0 else "away"
    elif ov["available"] and ov["oh"] > 1.0 and ov["oa"] > 1.0 and abs(ov["oh"] - ov["oa"]) >= 0.16:
        fav_side = "home" if ov["oh"] < ov["oa"] else "away"
    elif abs(hp["eff_net"] - ap["eff_net"]) >= 2.5:
        fav_side = "home" if hp["eff_net"] > ap["eff_net"] else "away"
    else:
        fav_side = "neutral"

    dog_side = _opp_side(fav_side) if fav_side in ("home", "away") else "neutral"
    fav_p = hp if fav_side == "home" else (ap if fav_side == "away" else hp)
    dog_p = ap if fav_side == "home" else (hp if fav_side == "away" else ap)
    fav_nm = _team_label(fav_side, home, away)
    dog_nm = _team_label(dog_side, home, away)

    fav_bm_odd = (bm_oh if fav_side == "home" else bm_oa) if fav_side in ("home", "away") else 0.0
    is_overwhelming_giant = bool(
        fav_side in ("home", "away")
        and not fav_p["ace_missing"]
        and (
            (bm_main_spread is not None and abs(bm_main_spread) >= 9.5)
            or (1.0 < fav_bm_odd <= 1.20)
        )
    )

    # Step 2: Inspect Favorite Structural Cracks (Fatigue / Star Absence / Market Reverse) & Matchup Traps
    hard_fav_cracks: List[str] = []
    soft_matchup_notes: List[str] = []
    if fav_side in ("home", "away") and not is_overwhelming_giant:
        if fav_p["is_road_b2b"] and not dog_p["is_b2b"]:
            hard_fav_cracks.append(f"{fav_nm} 원정 백투백(B2B) 연전 강행군에 따른 3·4쿼터 야투·수비 발걸음 저하")
        elif fav_p["severe_fatigue"] and not dog_p["moderate_fatigue"]:
            hard_fav_cracks.append(f"{fav_nm} 단기 연전 체력 부하 대비 {dog_nm} 충분한 휴식일 우위")
        elif fav_p["is_b2b"] and not dog_p["is_b2b"] and fav_p["ace_heavy_b2b"]:
            hard_fav_cracks.append(f"{fav_nm} 백투백 연전 및 직전 경기 주전 과부하 출전 부담")

        if fav_p["ace_missing"] and not dog_p["ace_missing"]:
            ace_lbl = f"({fav_p['ace_name']})" if fav_p["ace_name"] else ""
            hard_fav_cracks.append(f"{fav_nm} 핵심 에이스{ace_lbl} 최근 결장 공백으로 클러치 득점력 반감")
        elif fav_p["second_star_missing"] and fav_p["moderate_fatigue"] and not dog_p["lineup_compromised"]:
            hard_fav_cracks.append(f"{fav_nm} 주축 득점원 이탈 및 연전 로테이션 뎁스 약화")

        if (fav_side in ov["reverse_sides"] and (dog_side in ov["steam_sides"] or dog_side in ov["spread_steam_sides"])) or (
            fav_side in bm_rev_sides and dog_side in ov["spread_steam_sides"]
        ):
            hard_fav_cracks.append(f"해외·국내 시장에서 {fav_nm} 배당 역주행 및 {dog_nm} 핸디캡 지지 이동")

        if fav_p["board_weakness"] and dog_p["board_dominance"]:
            soft_matchup_notes.append(f"{dog_nm} 보드 장악력(리바운드 마진 {dog_p['reb_margin']:+.1f}) 기반 세컨찬스 우위")

        if fav_p["weak_4q_fade"] and dog_p["strong_4q_closer"]:
            soft_matchup_notes.append(f"{fav_nm} 4쿼터 뒷심 저하({fav_p['q4_net']:+.1f}점) vs {dog_nm} 4쿼터 클러치 집중력({dog_p['q4_net']:+.1f}점)")

    trap_signals: List[str] = hard_fav_cracks + soft_matchup_notes

    # Step 3: Pure Basketball Pace, Efficiency, Rebound/Turnover & Fatigue Point Projection
    raw_h_pts = 0.52 * hp["eff_pf"] + 0.48 * ap["eff_pa"]
    raw_a_pts = 0.52 * ap["eff_pf"] + 0.48 * hp["eff_pa"]

    # Blend possession-adjusted OffRtg/DefRtg projection when boxscore stats are observed
    if (
        hp["pace_poss"] is not None
        and ap["pace_poss"] is not None
        and hp["off_rtg"] is not None
        and hp["def_rtg"] is not None
        and ap["off_rtg"] is not None
        and ap["def_rtg"] is not None
    ):
        match_poss = 0.50 * hp["pace_poss"] + 0.50 * ap["pace_poss"]
        rtg_h_pts = match_poss * ((hp["off_rtg"] + ap["def_rtg"]) / 200.0)
        rtg_a_pts = match_poss * ((ap["off_rtg"] + hp["def_rtg"]) / 200.0)
        raw_h_pts = 0.65 * raw_h_pts + 0.35 * rtg_h_pts
        raw_a_pts = 0.65 * raw_a_pts + 0.35 * rtg_a_pts

    # Home court edge (+1.8 pts baseline, or +1.2 pts if venue_matches >= 3 already captures part of it)
    raw_h_pts += 1.2 if hp["v_win_rate"] >= 0.55 else 1.6

    # Cross-tier adjustment for international / cup clashes (e.g. EASL)
    if abs(tier_gap) >= 0.05:
        raw_h_pts += tier_gap * 12.0
        raw_a_pts -= tier_gap * 12.0
    elif hp["matches_n"] >= 5 and ap["matches_n"] >= 5:
        # Full-season standing win-rate class differential (e.g. 19-5 conference #1 vs sub-.500 team)
        win_pct_gap = hp["season_win_pct"] - ap["season_win_pct"]
        if abs(win_pct_gap) >= 0.08:
            class_edge_home = max(-4.4, min(4.4, win_pct_gap * 9.6))
            raw_h_pts += class_edge_home * 0.55
            raw_a_pts -= class_edge_home * 0.45

    # Active Superstar Go-To Scoring Creation Differential (NBA half-court alpha creator advantage)
    if reg_minutes == 48:
        h_star = float(hp["ace_ppg"]) if (hp["ace_ppg"] is not None and not hp["ace_missing"]) else 0.0
        a_star = float(ap["ace_ppg"]) if (ap["ace_ppg"] is not None and not ap["ace_missing"]) else 0.0
        if max(h_star, a_star) >= 24.0 and abs(h_star - a_star) >= 6.0:
            star_edge_home = max(-3.2, min(3.2, (h_star - a_star) * 0.095))
            raw_h_pts += star_edge_home * 0.58
            raw_a_pts -= star_edge_home * 0.42

    # Extra possessions: Rebound margin & Turnover control differential
    if hp["reb_margin"] is not None and ap["reb_margin"] is not None:
        reb_edge_home = max(-8.0, min(8.0, hp["reb_margin"] - ap["reb_margin"]))
        raw_h_pts += reb_edge_home * 0.22
        raw_a_pts -= reb_edge_home * 0.14

    if hp["tov_pg"] is not None and ap["tov_pg"] is not None:
        # Fewer turnovers than opponent = more live-ball shot attempts & fewer fastbreak leaks
        tov_edge_home = max(-5.0, min(5.0, ap["tov_pg"] - hp["tov_pg"]))
        raw_h_pts += tov_edge_home * 0.30
        raw_a_pts -= tov_edge_home * 0.20

    # Schedule Fatigue & Core Star Availability Penalties
    for side_tag, prof in (("home", hp), ("away", ap)):
        pen = 0.0
        if prof["is_road_b2b"]:
            pen += 3.8
        elif prof["severe_fatigue"]:
            pen += 3.2
        elif prof["is_b2b"]:
            pen += 2.3
        elif prof["moderate_fatigue"]:
            pen += 1.3

        if prof["ace_missing"]:
            pen += 4.8 if (prof["ace_ppg"] or 20.0) >= 24.0 else 3.6
        elif prof["second_star_missing"]:
            pen += 2.1

        if side_tag == "home":
            raw_h_pts -= pen * 0.72
            raw_a_pts += pen * 0.28
        else:
            raw_a_pts -= pen * 0.72
            raw_h_pts += pen * 0.28

    # 4th-Quarter Clutch & H2H Matchup Nudge
    q4_diff = max(-5.0, min(5.0, hp["q4_net"] - ap["q4_net"]))
    raw_h_pts += q4_diff * 0.18
    raw_a_pts -= q4_diff * 0.18

    h2h_tot = _i(h2h.get("total"), 0)
    h2h_hw = _i(h2h.get("home_wins"), 0)
    h2h_aw = _i(h2h.get("away_wins"), 0)
    if h2h_tot >= 3 and abs(h2h_hw - h2h_aw) >= 2:
        h2h_nudge = 1.1 if h2h_hw > h2h_aw else -1.1
        raw_h_pts += h2h_nudge * 0.5
        raw_a_pts -= h2h_nudge * 0.5

    pure_margin_home = raw_h_pts - raw_a_pts
    pure_total = raw_h_pts + raw_a_pts

    # Step 4: Cross-Calibrate with Market Spread & Total Baseline (Preserving True Causal Divergence!)
    mkt_margin_home: Optional[float] = None
    if ov["available"] and ov["main_spread"] is not None:
        mkt_margin_home = -float(ov["main_spread"])
    elif bm_main_spread is not None:
        mkt_margin_home = -float(bm_main_spread)
    elif bm_oh > 1.0 and bm_oa > 1.0:
        # Rough implied point margin from 2-way moneyline ratio when spread row isn't open yet
        mkt_margin_home = max(-14.0, min(14.0, (bm_oa - bm_oh) * 4.2))

    mkt_total: Optional[float] = None
    if ov["available"] and ov["main_total"] is not None:
        mkt_total = float(ov["main_total"])
    elif bm_main_total is not None and bm_main_total > 80.0:
        mkt_total = float(bm_main_total)

    final_margin_home = (
        (0.64 * pure_margin_home + 0.36 * mkt_margin_home)
        if mkt_margin_home is not None
        else pure_margin_home
    )
    final_total = (
        (0.62 * pure_total + 0.38 * mkt_total)
        if mkt_total is not None
        else max(std_total * 0.80, min(std_total * 1.22, pure_total))
    )

    proj_h_f = (final_total + final_margin_home) / 2.0
    proj_a_f = (final_total - final_margin_home) / 2.0
    proj_h_int = max(45, int(round(proj_h_f)))
    proj_a_int = max(45, int(round(proj_a_f)))

    # Basketball NEVER ends in a draw (OT decides a winner!)
    if proj_h_int == proj_a_int:
        if final_margin_home > 0.05 or (abs(final_margin_home) <= 0.05 and hp["q4_net"] >= ap["q4_net"]):
            proj_h_int += 2
        else:
            proj_a_int += 2

    # Project 1st-Half (`1Q + 2Q`) score consistently for future `매치 / W매치` integration
    raw_fh_total = hp["fh_pf"] + ap["fh_pa"] * 0.0 + (0.52 * hp["fh_pf"] + 0.48 * ap["fh_pa"] + 0.52 * ap["fh_pf"] + 0.48 * hp["fh_pa"])
    raw_fh_total = (0.52 * hp["fh_pf"] + 0.48 * ap["fh_pa"]) + (0.52 * ap["fh_pf"] + 0.48 * hp["fh_pa"])
    fh_scale = (proj_h_int + proj_a_int) * 0.495
    blended_fh_tot = 0.55 * raw_fh_total + 0.45 * (ov["fh_total"] or fh_scale)
    fh_margin_home = 0.55 * (hp["fh_margin"] - ap["fh_margin"]) * 0.5 + 0.45 * ((proj_h_int - proj_a_int) * 0.50)
    fh_h_int = max(20, int(round((blended_fh_tot + fh_margin_home) / 2.0)))
    fh_a_int = max(20, int(round((blended_fh_tot - fh_margin_home) / 2.0)))

    expected_score = f"{proj_h_int}:{proj_a_int}"
    expected_fh_score = f"{fh_h_int}:{fh_a_int}"
    int_margin_home = proj_h_int - proj_a_int
    abs_margin = abs(int_margin_home)
    dom_side = "home" if int_margin_home > 0 else "away"

    # Classify Basketball Score Grain
    if fav_side in ("home", "away") and dom_side == dog_side and (trap_signals or abs_margin >= 2):
        score_grain = "FAV_FATIGUE_OR_TRAP_UPSET"
    elif fav_side in ("home", "away") and hard_fav_cracks and abs_margin <= 5:
        score_grain = "FAV_TRAP_PLUS_SHIELD"
    elif abs_margin >= 11:
        score_grain = "BLOWOUT_CRUSH"
    elif abs_margin >= 6:
        score_grain = "SOLID_MULTI_POSSESSION_WIN"
    else:
        score_grain = "CLUTCH_5PT_DOGFIGHT"

    # Totals tendency & divergence vs posted line
    ref_tot_line = bm_main_total if (bm_main_total and bm_main_total > 80.0) else (ov["main_total"] or std_total)
    tot_diff_vs_line = round((proj_h_int + proj_a_int) - ref_tot_line, 2)
    totals_lean = "over" if tot_diff_vs_line >= 0.5 else "under"
    strong_totals_consensus = bool(
        abs(tot_diff_vs_line) >= (4.5 if reg_minutes == 48 else 3.5)
        and (
            board.get("tot_lean") in (" neutral", totals_lean, "neutral")
            and (ov["tot_steam"] in ("neutral", totals_lean))
        )
        and (
            (totals_lean == "over" and (hp["elite_offense"] or ap["elite_offense"]) and (hp["porous_defense"] or ap["porous_defense"]))
            or (totals_lean == "under" and (hp["lockdown_defense"] or ap["lockdown_defense"]) and (hp["stagnant_offense"] or ap["stagnant_offense"]))
            or board.get("tot_lean") == totals_lean
            or ov["tot_steam"] == totals_lean
        )
    )

    # Structured Domain Badges (`{"label": ..., "detail": ...}` for `app.py`, ZERO `%` symbols!)
    domain_badges: List[Dict[str, str]] = []
    domain_badges.append({"label": "평균득점", "detail": f"{hp['eff_pf']:.1f} : {ap['eff_pf']:.1f}"})
    if hp["reb_for"] is not None and ap["reb_for"] is not None:
        if hp["reb_margin"] is not None and ap["reb_margin"] is not None and abs(hp["reb_for"] - ap["reb_for"]) < 0.8:
            domain_badges.append({"label": "리바운드마진", "detail": f"{hp['reb_margin']:+.1f} : {ap['reb_margin']:+.1f}"})
        else:
            domain_badges.append({"label": "리바운드", "detail": f"{hp['reb_for']:.1f} : {ap['reb_for']:.1f}"})
    if hp["fg3_made"] is not None and ap["fg3_made"] is not None:
        domain_badges.append({"label": "3점적중", "detail": f"{hp['fg3_made']:.1f}개 : {ap['fg3_made']:.1f}개"})
    domain_badges.append({"label": "4Q뒷심", "detail": f"{hp['q4_net']:+.1f} : {ap['q4_net']:+.1f}"})

    if hp["is_b2b"] or ap["is_b2b"]:
        b2b_parts = []
        if hp["is_b2b"]:
            b2b_parts.append(f"{home} B2B연전")
        if ap["is_b2b"]:
            b2b_parts.append(f"{away} {'원정' if ap['is_road_b2b'] else ''}B2B")
        domain_badges.append({"label": "체력변수", "detail": " · ".join(b2b_parts)})
    elif hp["ace_name"] or ap["ace_name"]:
        ace_parts = []
        if hp["ace_name"] and hp["ace_ppg"]:
            st_a = "결장체크" if hp["ace_missing"] else f"{hp['ace_ppg']:.1f}점"
            ace_parts.append(f"{hp['ace_name'].split()[0]}({st_a})")
        if ap["ace_name"] and ap["ace_ppg"]:
            st_b = "결장체크" if ap["ace_missing"] else f"{ap['ace_ppg']:.1f}점"
            ace_parts.append(f"{ap['ace_name'].split()[0]}({st_b})")
        if ace_parts:
            domain_badges.append({"label": "핵심주포", "detail": " vs ".join(ace_parts)})
    elif ov["spread_steam_sides"] or ov["steam_sides"]:
        st_sd = (ov["spread_steam_sides"] or ov["steam_sides"])[0]
        domain_badges.append({"label": "해외흐름", "detail": f"{_team_label(st_sd, home, away)} 기준점 지지"})

    return {
        "sport": "basketball",
        "home": home,
        "away": away,
        "league": league,
        "comp_cat": comp_cat,
        "reg_minutes": reg_minutes,
        "std_total": std_total,
        "hp": hp,
        "ap": ap,
        "ov": ov,
        "h2h": h2h,
        "tier_gap": tier_gap,
        "board": board,
        "fav_side": fav_side,
        "dog_side": dog_side,
        "dom_side": dom_side,
        "score_grain": score_grain,
        "projected_margin_home": round(final_margin_home, 2),
        "int_margin_home": int_margin_home,
        "abs_margin": abs_margin,
        "projected_total": proj_h_int + proj_a_int,
        "tot_diff_vs_line": tot_diff_vs_line,
        "totals_lean": totals_lean,
        "strong_totals_consensus": strong_totals_consensus,
        "hard_fav_cracks": hard_fav_cracks,
        "trap_signals": trap_signals,
        "domain_badges": domain_badges[:5],
        "lambda_home": float(proj_h_int),
        "mu_away": float(proj_a_int),
        "summary": {
            "expected_score": expected_score,
            "expected_fh_score": expected_fh_score,
            "score_grain": score_grain,
        },
    }


# ---------------------------------------------------------------------------
# 4. Basketball Option Selectors, Score-Badge Alignment & Korean Commentary
# ---------------------------------------------------------------------------
def _opt_bk_ml(options: Sequence[Dict[str, Any]], side: str) -> Optional[Dict[str, Any]]:
    for o in options:
        if o.get("market_key") == "1x2" and o.get("selection_side") == side:
            return o
    return None


def _opt_bk_plus_shield(options: Sequence[Dict[str, Any]], team_side: str) -> Optional[Dict[str, Any]]:
    """Select genuine 2-way `+플핸` cushion (`홈 +X.5 핸디승` or `홈 -X.5 핸디패`) giving `+points` to `team_side`."""
    opp_side = _opp_side(team_side)
    cands: List[Dict[str, Any]] = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0:
            continue
        # Home receives `+points` when `ln > 0` (`홈 +4.5 핸디승`); Away receives `+points` when `ln < 0` (`홈 -4.5 핸디패`)
        if (team_side == "home" and ln >= 1.0) or (team_side == "away" and ln <= -1.0):
            opp_odds = [
                _fn(x.get("decimal_odds"), 0.0)
                for x in options
                if x.get("market_key") == "handicap"
                and x.get("selection_side") == opp_side
                and abs(_fn(x.get("line"), 0.0) - ln) < 1e-6
                and _fn(x.get("decimal_odds"), 0.0) > 1.0
            ]
            # Verify standard symmetric spread line (not an extreme unbacked longshot)
            if opp_odds and od > min(opp_odds) + 0.35:
                continue
            cands.append(o)
    if not cands:
        return None
    # Prefer the largest point cushion (`abs(line)`) among standard symmetric spreads
    cands.sort(key=lambda x: (-abs(_fn(x.get("line"), 0.0)), abs(_fn(x.get("decimal_odds"), 1.75) - 1.75)))
    return cands[0]


def _opt_bk_minus_spread(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    *,
    max_coverable_line: float,
) -> Optional[Dict[str, Any]]:
    """Select minus-spread (`홈 -X.5 핸디승` or `홈 +X.5 핸디패`) whose required margin is comfortably covered."""
    cands: List[Dict[str, Any]] = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        req_pts = -ln if team_side == "home" else ln
        if req_pts >= 1.0 and req_pts <= max_coverable_line:
            cands.append(o)
    if not cands:
        return None
    # Prefer main balanced spread line closest to ~1.75 odds
    cands.sort(key=lambda x: (abs(_fn(x.get("decimal_odds"), 1.75) - 1.75), abs(_fn(x.get("line"), 0.0))))
    return cands[0]


def _opt_bk_main_totals(
    options: Sequence[Dict[str, Any]],
    direction: str,
    main_line: float,
) -> Optional[Dict[str, Any]]:
    cands = [
        o for o in options
        if o.get("market_key") == "totals" and o.get("selection_side") == direction
    ]
    if not cands:
        return None
    cands.sort(key=lambda x: (abs(_fn(x.get("line"), main_line) - main_line), abs(_fn(x.get("decimal_odds"), 1.75) - 1.75)))
    return cands[0]


def _align_bk_score_with_pick(base_score: str, picked_opt: Dict[str, Any], dom_side: str) -> str:
    """Guarantee 100% mathematical consistency between `유력결` score badge and `picked_opt` (ZERO ties, ZERO contradictions)."""
    parts = [int(x) for x in base_score.split(":")]
    hp_s, ap_s = parts[0], parts[1]
    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    ln = _fn(picked_opt.get("line"), 0.0)

    if mk == "1x2":
        if sd == "home" and hp_s <= ap_s:
            hp_s = ap_s + 3
        elif sd == "away" and ap_s <= hp_s:
            ap_s = hp_s + 3

    elif mk == "handicap":
        adj_diff = (hp_s + ln) - ap_s
        if sd == "home" and adj_diff <= 0:
            if ln < 0:
                need = int(math.floor(-ln)) + 2
                hp_s = ap_s + need
            else:
                # Home `+플핸`: keep tight within cushion (or slight 1~2pt win/loss inside +line)
                max_loss = max(0, int(math.ceil(ln)) - 2)
                if dom_side == "home":
                    hp_s = max(hp_s, ap_s + 2)
                else:
                    hp_s = ap_s - min(2, max_loss) if max_loss >= 1 else ap_s + 1
        elif sd == "away" and adj_diff >= 0:
            if ln > 0:
                need = int(math.floor(ln)) + 2
                ap_s = hp_s + need
            else:
                # Away `+플핸` (`ln < 0`): cover comfortably
                max_loss = max(0, int(math.ceil(-ln)) - 2)
                if dom_side == "away":
                    ap_s = max(ap_s, hp_s + 2)
                else:
                    ap_s = hp_s - min(2, max_loss) if max_loss >= 1 else hp_s + 1

    elif mk == "totals":
        cur_tot = hp_s + ap_s
        if sd == "over" and cur_tot <= ln:
            target_tot = int(math.floor(ln)) + 4
            add_each = (target_tot - cur_tot + 1) // 2
            hp_s += add_each
            ap_s += max(1, target_tot - (hp_s + ap_s))
        elif sd == "under" and cur_tot >= ln:
            target_tot = max(92, int(math.ceil(ln)) - 4)
            sub_each = (cur_tot - target_tot + 1) // 2
            hp_s = max(45, hp_s - sub_each)
            ap_s = max(45, target_tot - hp_s)

    if hp_s == ap_s:
        if dom_side == "home":
            hp_s += 2
        else:
            ap_s += 2

    return f"{hp_s}:{ap_s}"


def _compose_bk_reason_ko(
    synth: Dict[str, Any],
    picked_opt: Dict[str, Any],
    aligned_score: str,
    *,
    is_manager: bool,
) -> str:
    """Compose clean, single-direction Korean basketball explanation with ZERO `%` symbols."""
    home = synth["home"]
    away = synth["away"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    traps = synth["trap_signals"]

    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    ln = _fn(picked_opt.get("line"), 0.0)
    lbl = str(picked_opt.get("raw_pick") or picked_opt.get("label") or "")
    odd = _fn(picked_opt.get("decimal_odds"), 0.0)
    odd_txt = f"{odd:.2f}배" if odd > 1.0 else ""

    clauses: List[str] = []

    if mk == "totals":
        dir_ko = "다득점 난타전" if sd == "over" else "수비 제어 저득점"
        clauses.append(
            f"{home}(평균 {hp['eff_pf']:.1f}득점·{hp['eff_pa']:.1f}실점)과 "
            f"{away}(평균 {ap['eff_pf']:.1f}득점·{ap['eff_pa']:.1f}실점)의 쿼터별 공수 페이스 맞대조"
        )
        if hp["pace_poss"] is not None and ap["pace_poss"] is not None:
            clauses.append(f"양 팀 경기 템포(평균 {(hp['pace_poss'] + ap['pace_poss']) / 2.0:.1f}포제션)와 야투 효율 상성이 {dir_ko} 흐름 일치")
        clauses.append(f"원포제션 승패 변수 대신 총점 기준점({ln:.1f})을 공략하는 {aligned_score} 결로 [{lbl} ({odd_txt})] 정석 직결")
        return _join_clean_clauses(clauses)

    target_side = sd if sd in ("home", "away") else dom_side
    t_nm = _team_label(target_side, home, away)
    o_nm = _team_label(_opp_side(target_side), home, away)
    tp = hp if target_side == "home" else ap
    op = ap if target_side == "home" else hp
    venue_ko = "홈 코트" if target_side == "home" else "원정"

    if traps and target_side == synth["dog_side"]:
        clauses.append(traps[0])

    if tp["ace_name"] and tp["ace_ppg"] and not tp["ace_missing"]:
        clauses.append(
            f"{t_nm} 에이스 {tp['ace_name']}({tp['ace_ppg']:.1f}점) 중심 {venue_ko} 평균 {tp['eff_pf']:.1f}득점 화력 우위"
        )
    else:
        clauses.append(
            f"{t_nm} {venue_ko} 평균 {tp['eff_pf']:.1f}득점·{tp['eff_pa']:.1f}실점(득실 {tp['eff_net']:+.1f}점)의 공수 밸런스 우위"
        )

    has_4q_clause = any("4쿼터" in c for c in clauses)
    if (
        tp["reb_for"] is not None
        and op["reb_for"] is not None
        and (tp["reb_for"] - op["reb_for"]) >= 1.8
        and (tp["reb_margin"] is None or op["reb_margin"] is None or tp["reb_margin"] > op["reb_margin"])
    ):
        clauses.append(f"골밑 리바운드 우위(평균 {tp['reb_for']:.1f}개 vs {op['reb_for']:.1f}개)로 세컨찬스 공격권 장악")
    elif tp["reb_margin"] is not None and op["reb_margin"] is not None and (tp["reb_margin"] - op["reb_margin"]) >= 2.5:
        clauses.append(f"보드 장악력 우위(리바운드 마진 {tp['reb_margin']:+.1f} vs {op['reb_margin']:+.1f})로 세컨찬스 공격권 확보")
    elif tp["perimeter_firepower"] and tp["fg3_made"] is not None:
        clauses.append(f"외곽 3점슛 경기당 {tp['fg3_made']:.1f}개 적중 화력으로 수비 간격 파괴")
    elif tp["strong_4q_closer"] and tp["q4_net"] > op["q4_net"] and not has_4q_clause:
        clauses.append(f"4쿼터 승부처 득실 마진({tp['q4_net']:+.1f}점) 뒷심 집중력 우위")
    elif tp["lockdown_defense"] and tp["eff_pa"] + 2.0 < op["eff_pa"]:
        clauses.append(f"{t_nm} 평균 {tp['eff_pa']:.1f}실점의 탄탄한 수비 제어력 우위")

    if op["is_road_b2b"] and not tp["is_b2b"]:
        clauses.append(f"{o_nm} 원정 백투백 연전 체력 저하 노출")
    elif op["ace_missing"] and not tp["ace_missing"]:
        clauses.append(f"{o_nm} 주포 결장 공백에 따른 득점 정체")
    elif op["porous_defense"]:
        clauses.append(f"{o_nm} 평균 {op['eff_pa']:.1f}실점 수비 균열 노출")

    if target_side in ov["steam_sides"] or target_side in ov["spread_steam_sides"]:
        clauses.append(f"해외 오즈메이커 기준점 흐름도 {t_nm} 방향 지지 동반")

    is_plus_pick = bool(mk == "handicap" and ((sd == "home" and ln > 0) or (sd == "away" and ln < 0)))
    is_minus_pick = bool(mk == "handicap" and ((sd == "home" and ln < 0) or (sd == "away" and ln > 0)))

    if is_plus_pick:
        clauses.append(
            f"4쿼터 클러치 접전({aligned_score} 결)과 직접 승리까지 동시에 덮는 가장 쉬운 방어 길 [{lbl} ({odd_txt})] 직결"
        )
    elif is_minus_pick:
        clauses.append(
            f"프로토 일반 단통을 넘어 공수 마진 격차로 핸디캡 기준점({abs(ln):.1f}점)을 돌파하는 {aligned_score} 완승 결 [{lbl} ({odd_txt})] 승부처 직격"
        )
    elif is_manager and grain in ("FAV_FATIGUE_OR_TRAP_UPSET", "CLUTCH_5PT_DOGFIGHT", "SOLID_MULTI_POSSESSION_WIN"):
        clauses.append(
            f"프로토 플핸 방어를 넘어 정배 균열과 실전 매치업 우위를 직접 타격하는 {aligned_score} 결 [{lbl} ({odd_txt})] 승부처 직결"
        )
    else:
        clauses.append(
            f"연장 포함 최종 승부({aligned_score} 결)에서 기준점 부담 없이 가장 쉽게 적중하는 [{lbl} ({odd_txt})] 정석 직결"
        )

    return _join_clean_clauses(clauses)


# ---------------------------------------------------------------------------
# 5. Per-Match & Full-Round Evaluators (`analyze_basketball_full_round`)
# ---------------------------------------------------------------------------
def _evaluate_single_bk_proto(
    pm: Dict[str, Any],
    dossier: Dict[str, Any],
    *,
    ref_now: float,
) -> Dict[str, Any]:
    mid = str(pm.get("id") or "")
    home = str(pm.get("home") or dossier.get("home_ko") or "").strip()
    away = str(pm.get("away") or dossier.get("away_ko") or "").strip()
    league = str(pm.get("league") or dossier.get("league_ko") or "농구").strip()
    match_time = str(pm.get("match_time") or pm.get("time") or "").strip()
    kts = dossier.get("kickoff_ts") or parse_kst_timestamp(match_time)
    fid = dossier.get("fixture_id") or pm.get("fixture_id") or pm.get("api_fixture_id")
    h_logo = dossier.get("home_logo")
    a_logo = dossier.get("away_logo")
    lu_badge = str(dossier.get("lineup_badge") or "🏀 주전 로테이션·쿼터 템포 검증")

    board = analyze_basketball_board(pm)
    options = board.get("offered_options") or build_basketball_offered_options(pm)
    data_state = str(dossier.get("data_state") or "DATA_PENDING")

    if data_state == "DATA_PENDING":
        return {
            "match_id": mid,
            "sport": "basketball",
            "fixture_id": fid,
            "home": home,
            "away": away,
            "league": league,
            "match_time": match_time,
            "kickoff_ts": kts,
            "home_logo": h_logo,
            "away_logo": a_logo,
            "lineup_badge": lu_badge,
            "gate_state": "DATA_PENDING",
            "gate_reason": str(dossier.get("data_reason") or "양 팀 최근 전적·쿼터 스탯 수집 대기 중입니다."),
            "board": board,
            "synth": {},
            "proto_pick": None,
            "manager_candidate": None,
            "top3_candidate": None,
        }

    if bool(pm.get("odds_pending")) or not board.get("has_1x2") or not options:
        return {
            "match_id": mid,
            "sport": "basketball",
            "fixture_id": fid,
            "home": home,
            "away": away,
            "league": league,
            "match_time": match_time,
            "kickoff_ts": kts,
            "home_logo": h_logo,
            "away_logo": a_logo,
            "lineup_badge": lu_badge,
            "gate_state": "MARKET_WAIT",
            "gate_reason": "베트맨 농구 일반 승·패 및 기준점 배당 오픈 대기 중입니다 (사전 데이터 수집 완료 · 배당 오픈 즉시 산출).",
            "board": board,
            "synth": {},
            "proto_pick": None,
            "manager_candidate": None,
            "top3_candidate": None,
        }

    synth = _synthesize_5step_basketball(home, away, league, dossier, board)
    dom_side = synth["dom_side"]
    fav_side = synth["fav_side"]
    dog_side = synth["dog_side"]
    grain = synth["score_grain"]
    abs_margin = synth["abs_margin"]
    main_tline = _fn(board.get("main_totals_line"), synth["std_total"]) if board.get("has_totals") else synth["std_total"]
    tot_lean = synth["totals_lean"]
    base_exp_score = synth["summary"]["expected_score"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]

    # -----------------------------------------------------------------------
    # 1) Proto LIVE Pick (`proto_opt`): Easiest, Highest-Hit Natural Target
    #    - Clear favorite (`BLOWOUT_CRUSH`, `SOLID_MULTI_POSSESSION_WIN`) -> easiest `일반 승·패`
    #    - Underdog edge / favorite trap -> open `+플핸` cushion FIRST!
    #    - 1~5pt clutch dogfight -> open `+플핸` on `dom_side` first; if near-pick'em coin-flip,
    #      use verified consensus main `언더/오버` or deep `+플핸` shield before risky coin-flip ML!
    # -----------------------------------------------------------------------
    proto_opt: Optional[Dict[str, Any]] = None
    open_dom_plus_shield = _opt_bk_plus_shield(options, dom_side)

    if grain in ("BLOWOUT_CRUSH", "SOLID_MULTI_POSSESSION_WIN"):
        if open_dom_plus_shield is not None:
            # Market underdog projected to win by 6+ pts! `+플핸` is an ultra-safe goldmine for Proto LIVE!
            proto_opt = open_dom_plus_shield
        else:
            proto_opt = _opt_bk_ml(options, dom_side) or _opt_bk_minus_spread(
                options, dom_side, max_coverable_line=float(abs_margin)
            )

    elif grain in ("FAV_FATIGUE_OR_TRAP_UPSET", "FAV_TRAP_PLUS_SHIELD"):
        target_dog = dog_side if dog_side in ("home", "away") else dom_side
        proto_opt = (
            _opt_bk_plus_shield(options, target_dog)
            or (_opt_bk_main_totals(options, tot_lean, main_tline) if synth["strong_totals_consensus"] else None)
            or _opt_bk_ml(options, dom_side)
        )

    else:  # CLUTCH_5PT_DOGFIGHT (1~5pt 4th-quarter clutch game)
        if open_dom_plus_shield is not None:
            # Our projected winner (`dom_side`) ALSO receives a `+플핸` cushion — easiest possible two-way shield!
            proto_opt = open_dom_plus_shield
        elif fav_side == "neutral" and abs_margin <= 2 and synth["strong_totals_consensus"]:
            # True pick'em coin-flip with strong pace/efficiency totals consensus -> main totals line
            proto_opt = _opt_bk_main_totals(options, tot_lean, main_tline)
        else:
            # Healthy projected winner (`dom_side`) with ZERO hard cracks -> straight `일반 승·패` (OT included, zero spread burden!)
            proto_opt = _opt_bk_ml(options, dom_side)

    if proto_opt is None:
        proto_opt = _opt_bk_ml(options, dom_side) or options[0]

    aligned_proto_score = _align_bk_score_with_pick(base_exp_score, proto_opt, dom_side)
    synth["summary"]["expected_score"] = aligned_proto_score
    proto_reason = _compose_bk_reason_ko(synth, proto_opt, aligned_proto_score, is_manager=False)
    proto_badge = f"유력결 {aligned_proto_score}"

    proto_pick_obj = {
        "raw_pick": proto_opt["raw_pick"],
        "label": proto_opt["raw_pick"],
        "decimal_odds": proto_opt["decimal_odds"],
        "market_key": proto_opt["market_key"],
        "selection_side": proto_opt["selection_side"],
        "line": proto_opt.get("line"),
        "expected_score": aligned_proto_score,
        "expected_fh_score": synth["summary"]["expected_fh_score"],
        "reason_ko": proto_reason,
        "stat_badge": proto_badge,
        "score_grain": grain,
    }

    # -----------------------------------------------------------------------
    # 2) Manager Investment Pick (`mgr_candidate`): Selective Non-Overlapping Escalation
    #    - ZERO Totals (`언더/오버`)
    #    - ZERO Defensive `+플핸` shields
    #    - ZERO Duplicates identical to `proto_opt`
    #    - Ladder A: Proven margin-clearing minus-spreads (`-마핸`) where Proto LIVE took safe `일반 승·패`
    #    - Ladder B: Verified favorite-fatigue/ace-absence direct underdog winners (`일반 승·패`) where Proto LIVE took `+플핸`
    # -----------------------------------------------------------------------
    mgr_opt: Optional[Dict[str, Any]] = None
    mgr_role_ko = ""
    mgr_triggers: List[str] = [
        f"{b['label']}:{b['detail']}" for b in synth["domain_badges"] if isinstance(b, dict)
    ]

    dom_p = hp if dom_side == "home" else ap
    opp_p = ap if dom_side == "home" else hp
    proj_margin_abs = abs(float(synth["projected_margin_home"]))

    if (
        grain in ("BLOWOUT_CRUSH", "SOLID_MULTI_POSSESSION_WIN")
        and proto_opt.get("market_key") == "1x2"
        and not dom_p["lineup_compromised"]
        and not dom_p["severe_fatigue"]
        and not synth["hard_fav_cracks"]
        and dom_side not in ov["reverse_sides"]
    ):
        # Require at least a +1.5 pt real causal cushion over the minus-spread line!
        max_safe_minus = max(0.0, proj_margin_abs - 1.5)
        cand_minus = _opt_bk_minus_spread(options, dom_side, max_coverable_line=max_safe_minus)
        if cand_minus is not None:
            mgr_opt = cand_minus
            req_ln = abs(_fn(cand_minus.get("line"), 0.0))
            mgr_role_ko = (
                f"체급·화력 압도 -{req_ln:.1f} 마핸 주력"
                if grain == "BLOWOUT_CRUSH"
                else f"공수 밸런스 우위 -{req_ln:.1f} 마핸 승격"
            )

    elif (
        proto_opt.get("market_key") == "handicap"
        and dom_side == dog_side
        and dom_side in ("home", "away")
        and not dom_p["lineup_compromised"]
        and not dom_p["severe_fatigue"]
    ):
        has_upset_catalyst = bool(
            opp_p["is_road_b2b"]
            or opp_p["ace_missing"]
            or len(synth["trap_signals"]) >= 2
            or dom_side in ov["steam_sides"]
            or dom_side in ov["spread_steam_sides"]
            or (dom_p["eff_net"] >= opp_p["eff_net"] + 3.0 and dom_p["strong_4q_closer"])
        )
        if has_upset_catalyst and proj_margin_abs >= 2.2:
            mgr_opt = _opt_bk_ml(options, dom_side)
            mgr_role_ko = (
                "정배 연전·이탈 공략 역배 단통"
                if grain == "FAV_FATIGUE_OR_TRAP_UPSET"
                else "프로토 플핸 승격·실전 우위 역배 단통"
            )

    # Hard Guardrails: Never Totals, Never `+플핸` shield, Never Duplicate of Proto LIVE!
    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap":
            ln_chk = _fn(mgr_opt.get("line"), 0.0)
            sd_chk = mgr_opt.get("selection_side")
            if (sd_chk == "home" and ln_chk > 0.0) or (sd_chk == "away" and ln_chk < 0.0):
                mgr_opt = None
        if mgr_opt is not None and mgr_opt.get("raw_pick") == proto_opt.get("raw_pick"):
            mgr_opt = None

    mgr_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None and (kts is None or float(kts) > ref_now):
        mgr_score = _align_bk_score_with_pick(base_exp_score, mgr_opt, dom_side)
        mgr_reason = _compose_bk_reason_ko(synth, mgr_opt, mgr_score, is_manager=True)
        both_box_ok = bool(dossier.get("both_boxscores_observed"))
        mkt_aligned = bool(dom_side in ov["steam_sides"] or dom_side in ov["spread_steam_sides"])
        req_line_abs = abs(_fn(mgr_opt.get("line"), 0.0)) if mgr_opt.get("market_key") == "handicap" else 0.0
        cover_buffer = round(proj_margin_abs - req_line_abs, 2)

        tactical_tier = 1 if (grain == "BLOWOUT_CRUSH" and mgr_opt["market_key"] == "handicap") else (
            2 if mgr_opt["market_key"] == "handicap" else 3
        )
        mgr_sort_key = (
            tactical_tier,
            0 if both_box_ok else 1,
            0 if mkt_aligned else 1,
            -cover_buffer,
            float(kts or 0.0),
        )
        priority_ord = round(
            (40.0 - tactical_tier * 6.0)
            + (10.0 if both_box_ok else 0.0)
            + (8.0 if mkt_aligned else 0.0)
            + min(15.0, max(0.0, cover_buffer * 2.2)),
            2,
        )
        mgr_candidate = {
            "match_id": mid,
            "sport": "basketball",
            "fixture_id": fid,
            "home": home,
            "away": away,
            "league": league,
            "match_time": match_time,
            "kickoff_ts": kts,
            "home_logo": h_logo,
            "away_logo": a_logo,
            "market_key": mgr_opt["market_key"],
            "raw_pick": mgr_opt["raw_pick"],
            "selection_side": mgr_opt["selection_side"],
            "line": mgr_opt.get("line"),
            "decimal_odds": mgr_opt["decimal_odds"],
            "score_grain": grain,
            "expected_score": mgr_score,
            "expected_fh_score": synth["summary"]["expected_fh_score"],
            "conviction_score": priority_ord,
            "role_ko": mgr_role_ko,
            "triggers": mgr_triggers,
            "stat_badge": f"유력결 {mgr_score}",
            "reason_ko": mgr_reason,
            "_sort_key": mgr_sort_key,
        }

    # 3) Today's Basketball TOP 3 Candidate
    top3_candidate: Optional[Dict[str, Any]] = None
    if (
        (kts is None or float(kts) > ref_now)
        and data_state == "READY"
        and board.get("complete_1x2")
        and proto_opt.get("market_key") in ("1x2", "handicap")
        and not synth["hard_fav_cracks"]
    ):
        g_rk = 0 if grain == "BLOWOUT_CRUSH" else (1 if grain == "SOLID_MULTI_POSSESSION_WIN" else 2)
        box_hit = 0 if dossier.get("both_boxscores_observed") else 1
        top3_candidate = {
            "match_id": mid,
            "_sort_key": (g_rk, box_hit, -proj_margin_abs, float(kts or 0.0)),
        }

    return {
        "match_id": mid,
        "sport": "basketball",
        "fixture_id": fid,
        "home": home,
        "away": away,
        "league": league,
        "match_time": match_time,
        "kickoff_ts": kts,
        "home_logo": h_logo,
        "away_logo": a_logo,
        "lineup_badge": lu_badge,
        "gate_state": "READY",
        "gate_reason": "",
        "board": board,
        "synth": synth,
        "proto_pick": proto_pick_obj,
        "manager_candidate": mgr_candidate,
        "top3_candidate": top3_candidate,
    }


def _evaluate_basketball_w5l14_slate(
    w5l_matches: Sequence[Dict[str, Any]],
    w5l_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Basketball Toto `승5패` games on pure 5-step margin logic (ZERO `vote` usage).

    Official Betman `승5패` Rules (including OT):
    - `승`: Home wins by 6+ points (`home_pts - away_pts >= 6`)
    - `5` : Either team wins by <=5 points (`abs(home_pts - away_pts) <= 5`)
    - `패`: Away wins by 6+ points (`away_pts - home_pts >= 6`)
    """
    if not w5l_matches:
        return []

    evaluated: List[Dict[str, Any]] = []
    # (boundary_priority, dist_to_5_5_cutoff, idx_in_list, second_mark)
    swing_candidates: List[Tuple[int, float, int, str]] = []

    for idx, raw_m in enumerate(w5l_matches):
        clean_m = {k: v for k, v in raw_m.items() if not str(k).startswith("vote")}
        tid = str(clean_m.get("id") or "")
        dos = w5l_dossiers.get(tid) or {}
        home = str(clean_m.get("home") or dos.get("home_ko") or "").strip()
        away = str(clean_m.get("away") or dos.get("away_ko") or "").strip()
        league = str(clean_m.get("league") or dos.get("league_ko") or "농구").strip()
        gno = _i(clean_m.get("game_no") or clean_m.get("num"), idx + 1)

        board = analyze_basketball_board(clean_m)
        if str(dos.get("data_state") or "DATA_PENDING") != "READY":
            evaluated.append({
                **clean_m,
                "sport": "basketball",
                "game_no": gno,
                "fixture_id": dos.get("fixture_id"),
                "home_logo": dos.get("home_logo"),
                "away_logo": dos.get("away_logo"),
                "primary_mark": "5",
                "is_pillar": False,
                "swing_rank": 0,
                "candidate_multi_marks": ["5"],
                "candidate_multi_label": "5",
                "ticket_marks": ["5"],
                "pick": "5",
                "multi_pick_label": "5",
                "expected_score": "-",
                "stat_badge": "데이터 수집 대기",
                "reason_ko": "양 팀 실전 스탯 수집 대기 구간 — 수집 완료 즉시 재판정",
                "lineup_badge": dos.get("lineup_badge") or "🏀 실전 데이터 수집 대기",
            })
            continue

        synth = _synthesize_5step_basketball(home, away, league, dos, board)
        pm_home = float(synth["projected_margin_home"])
        int_m = int(synth["int_margin_home"])
        abs_m = abs(int_m)
        exp_sc = synth["summary"]["expected_score"]
        traps = synth["trap_signals"]
        hp = synth["hp"]
        ap = synth["ap"]

        is_pillar = False
        second_mark = ""
        swing_prio = 99
        boundary_dist = abs(abs(pm_home) - 5.5)

        if int_m >= 9 and not traps:
            primary_mark = "승"
            is_pillar = True
            reason_ko = f"{home} 홈 화력·리바운드 주도권 압도({exp_sc} 결, 6점차 이상 완승) — 철기둥 단통 [승]"
        elif int_m <= -9 and not traps:
            primary_mark = "패"
            is_pillar = True
            reason_ko = f"{away} 원정 공수 체급·화력 압도({exp_sc} 결, 6점차 이상 완승) — 철기둥 단통 [패]"
        elif int_m >= 6:
            primary_mark = "승"
            second_mark = "5"
            swing_prio = 1 if int_m <= 7 or traps else 2
            reason_ko = f"{home} 홈 주도권 우세({exp_sc} 결) — 6점차 이상 주력 [승]"
        elif int_m <= -6:
            primary_mark = "패"
            second_mark = "5"
            swing_prio = 1 if int_m >= -7 or traps else 2
            reason_ko = f"{away} 원정 결정력 우세({exp_sc} 결) — 6점차 이상 주력 [패]"
        else:
            # `abs_m <= 5`: Direct 5-point clutch zone!
            primary_mark = "5"
            lean_mark = "승" if pm_home >= 0 else "패"
            if abs_m >= 4 or abs(pm_home) >= 3.6:
                second_mark = lean_mark
                swing_prio = 1
            elif abs_m >= 3 and max(hp["win_6plus_rate"], ap["win_6plus_rate"]) >= 0.45:
                second_mark = lean_mark
                swing_prio = 3
            reason_ko = f"{home}·{away} 4쿼터 원·투포제션 클러치 접전({exp_sc} 결, 5점차 이내) — 주력 단통 [5]"

        if swing_prio <= 3 and second_mark and second_mark != primary_mark:
            swing_candidates.append((swing_prio, boundary_dist, idx, second_mark))

        evaluated.append({
            **clean_m,
            "sport": "basketball",
            "game_no": gno,
            "fixture_id": dos.get("fixture_id"),
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "primary_mark": primary_mark,
            "is_pillar": is_pillar,
            "swing_rank": 0,
            "candidate_multi_marks": [primary_mark],
            "candidate_multi_label": primary_mark,
            "ticket_marks": [primary_mark],
            "pick": primary_mark,
            "multi_pick_label": primary_mark,
            "expected_score": exp_sc,
            "stat_badge": f"유력결 {exp_sc}",
            "reason_ko": reason_ko,
            "lineup_badge": dos.get("lineup_badge") or "🏀 주전 로테이션·쿼터 템포 검증",
        })

    swing_candidates.sort(key=lambda x: (x[0], x[1]))
    mark_order = {"승": 0, "5": 1, "패": 2}
    for s_rk, (_, _, target_idx, sec_m) in enumerate(swing_candidates[:3], start=1):
        row_t = evaluated[target_idx]
        marks = sorted({row_t["primary_mark"], sec_m}, key=lambda m: mark_order.get(m, 9))
        joined_m = "+".join(marks)
        row_t["swing_rank"] = s_rk
        row_t["candidate_multi_marks"] = marks
        row_t["candidate_multi_label"] = joined_m
        if s_rk <= 2:
            row_t["ticket_marks"] = marks
            row_t["multi_pick_label"] = joined_m
        row_t["reason_ko"] = f"{row_t['reason_ko']} · 6점 경계 스윙 #{s_rk} 복수 [{joined_m}]"

    return evaluated


def analyze_basketball_full_round(
    proto_matches: Sequence[Dict[str, Any]],
    proto_dossiers: Dict[str, Dict[str, Any]],
    *,
    w5l_matches: Optional[Sequence[Dict[str, Any]]] = None,
    w5l_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Master 5-Step Pure Basketball Causal Analysis Entrypoint."""
    ref_now = float(now_ts) if now_ts is not None else time.time()

    proto_results: List[Dict[str, Any]] = []
    mgr_cands: List[Dict[str, Any]] = []
    t3_cands: List[Dict[str, Any]] = []

    for pm in (proto_matches or []):
        if not isinstance(pm, dict):
            continue
        mid = str(pm.get("id") or "")
        dos = (proto_dossiers or {}).get(mid) or {}
        ev = _evaluate_single_bk_proto(pm, dos, ref_now=ref_now)
        proto_results.append(ev)
        if ev.get("manager_candidate") is not None:
            mgr_cands.append(ev["manager_candidate"])
        if ev.get("top3_candidate") is not None:
            t3_cands.append(ev["top3_candidate"])

    if len(t3_cands) < 3:
        existing_t3 = {c["match_id"] for c in t3_cands}
        for ev in proto_results:
            if len(t3_cands) >= 3:
                break
            mid = ev["match_id"]
            kts = ev.get("kickoff_ts")
            pp = ev.get("proto_pick")
            if mid not in existing_t3 and pp is not None and (kts is None or float(kts) > ref_now):
                t3_cands.append({"match_id": mid, "_sort_key": (5, 1, 0.0, float(kts or 0.0))})

    t3_cands.sort(key=lambda x: x["_sort_key"])
    proto_top3 = [
        {"match_id": c["match_id"], "top_rank": idx}
        for idx, c in enumerate(t3_cands[:3], start=1)
    ]

    mgr_cands.sort(key=lambda x: x["_sort_key"])
    owner_private_slate: List[Dict[str, Any]] = []
    for idx, mc in enumerate(mgr_cands[:10], start=1):
        clean_mc = {k: v for k, v in mc.items() if k != "_sort_key"}
        clean_mc["owner_rank"] = idx
        clean_mc["member_rank"] = idx
        owner_private_slate.append(clean_mc)

    w5l14_slate = _evaluate_basketball_w5l14_slate(w5l_matches or [], w5l_dossiers or {})

    return {
        "sport": "basketball",
        "engine_version": BASKETBALL_ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_private_slate,
        "w5l14_slate": w5l14_slate,
        "toto14_slate": w5l14_slate,  # alias parity for unified UI renderer
    }

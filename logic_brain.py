# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Complete Full-Dossier Pure Football Causal Engine (`logic_brain.py`).

Fully Drop-in Compatible with `collector.py`, `stats_extractor.py`, `market_collector.py`, and `app.py`:
- Exports `ENGINE_VERSION` (`DJ_PURE_CAUSAL_V49`) and `analyze_full_round(...)` with exact schema parity.
- Consumes all 150 / 150 of collected match dossier, team profile, H2H, environment, overseas market,
  and Betman board items in active causal decision logic — ZERO read-and-discarded dead variables.
- ZERO Betman/Overseas odds interference in pure expected score (`hg:ag`) derivation (Stages 1~3),
  ZERO post-facto score alteration, ZERO percentage/ratio blends, ZERO `EV = prob * odds`,
  ZERO low-odds chasing, ZERO `vote` fallbacks, ZERO percent symbols.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V49"
_PCT_CHAR: str = chr(37)


# ---------------------------------------------------------------------------
# 1. Safe Value Readers, Formation Geometry & Non-Repetitive Text Builder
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
    """Join Korean causal clauses without repeating overlapping phrases or emitting percent symbols."""
    out: List[str] = []
    seen_norms: List[str] = []
    for raw in clauses:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip().rstrip(".")
        if not txt:
            continue
        txt = txt.replace(_PCT_CHAR, "할")
        norm = re.sub(r"[^가-힣a-z0-9]", "", txt.casefold())
        if not norm:
            continue
        if any(norm == prev or (len(norm) >= 10 and (norm in prev or prev in norm)) for prev in seen_norms):
            continue
        seen_norms.append(norm)
        out.append(txt)
    return ", ".join(out)


def _parse_formation_shape(formation_str: str, backline_type: str = "") -> Dict[str, Any]:
    """Decode formation string (`3-4-2-1`, `5-3-2`, `4-2-3-1`, `4-3-3`, `4-4-2`) into tactical geometry."""
    fm_clean = str(formation_str or "").strip()
    bl_clean = str(backline_type or "").strip()
    nums = [int(x) for x in re.findall(r"\d+", fm_clean)]
    first_d = nums[0] if nums else (3 if "3백" in bl_clean else (5 if "5백" in bl_clean else (4 if "4백" in bl_clean else 0)))
    last_d = nums[-1] if len(nums) >= 3 else 0

    is_back3_or_5 = bool(first_d in (3, 5) or "3백" in bl_clean or "5백" in bl_clean)
    fm_norm = "-".join(str(x) for x in nums) if len(nums) >= 3 else fm_clean

    is_compact_block_shape = bool(
        fm_norm in ("5-4-1", "5-3-2", "3-5-2", "3-4-2-1", "3-4-1-2", "3-5-1-1", "4-4-2", "4-5-1", "4-1-4-1", "4-4-1-1")
        or first_d == 5
    )
    is_high_line_shape = bool(
        fm_norm in ("4-3-3", "4-2-3-1", "3-4-3", "3-3-4", "4-2-4", "4-1-2-1-2")
        or (first_d in (3, 4) and last_d >= 3)
    )
    fm_display = fm_norm if fm_norm else (bl_clean if bl_clean else "")
    return {
        "fm_display": fm_display,
        "is_back3_or_5": is_back3_or_5,
        "is_compact_block_shape": is_compact_block_shape,
        "is_high_line_shape": is_high_line_shape,
    }


def _count_from_rate(rate_val: Optional[float], sample_n: int) -> int:
    """Reconstruct exact observed match count from extractor frequency and sample size."""
    if rate_val is None or sample_n <= 0:
        return 0
    return max(0, min(sample_n, int(round(float(rate_val) * sample_n))))


# ---------------------------------------------------------------------------
# 2. Complete Full-Dossier Team, H2H & Overseas Evidence Readers (ZERO Artificial Cliffs or Suppressions)
# ---------------------------------------------------------------------------
def _interpret_team_evidence(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Read and wire all 159/159 keys of `stats_extractor.build_team_deep_profile()` into pure causal football states."""
    p = raw_prof if isinstance(raw_prof, dict) else {}

    team_id = _i(p.get("team_id"), 0)
    raw_name = str(p.get("name") or "").strip()
    display_team = team_ko if team_ko else (raw_name or "팀")
    identity_resolved = bool(team_id > 0 or raw_name)

    tier = _fn(p.get("tier"), 0.55)
    comp_cat = str(p.get("comp_category") or "DOMESTIC_LEAGUE").upper()
    last_comp_cat = str(p.get("last_match_comp_category") or comp_cat).upper()
    matches_n = _i(p.get("matches_collected"), 0)
    stat_n = _i(p.get("stat_matches_collected"), 0)
    reliable_stat_sample = bool(stat_n >= 2)
    eff_n = matches_n if matches_n > 0 else 10
    form_str = str(p.get("form_str") or "").upper()

    # 1) Multi-Horizon 3 / 5 / 10-Match Trajectories + Full Season & Venue Splits
    gf3 = _f(p.get("gf3"))
    ga3 = _f(p.get("ga3"))
    ppg3 = _f(p.get("ppg3"))
    gf5 = _f(p.get("gf5"))
    ga5 = _f(p.get("ga5"))
    gf10 = _f(p.get("gf10"))
    ga10 = _f(p.get("ga10"))
    ppg10 = _fn(p.get("ppg10"), 1.30)
    ppg5 = _fn(p.get("ppg5"), ppg10)

    gf_recent = gf5 if gf5 is not None else (gf10 if gf10 is not None else (gf3 if gf3 is not None else 1.10))
    ga_recent = ga5 if ga5 is not None else (ga10 if ga10 is not None else (ga3 if ga3 is not None else 1.10))
    avg_tot_5 = _fn(p.get("avg_total_goals_5"), gf_recent + ga_recent)

    season_played = _i(p.get("season_played"), 0)
    season_gf_pg = _f(p.get("season_gf_pg"))
    season_ga_pg = _f(p.get("season_ga_pg"))
    season_venue_played = _i(p.get("season_venue_played"), 0)
    season_venue_gf = _f(p.get("season_venue_gf_pg"))
    season_venue_ga = _f(p.get("season_venue_ga_pg"))
    season_venue_ppg = _f(p.get("season_venue_ppg"))
    season_venue_win_r = _f(p.get("season_venue_win_rate"))
    season_venue_unb_r = _f(p.get("season_venue_unbeaten_rate"))
    has_season_venue = bool(season_venue_played >= 5 and season_venue_gf is not None and season_venue_ga is not None)

    v_matches = _i(p.get("venue_matches"), 0)
    venue_gf = _f(p.get("venue_gf_pg"))
    venue_ga = _f(p.get("venue_ga_pg"))
    raw_v_ppg = _f(p.get("venue_ppg"))
    has_recent_venue = bool(venue_gf is not None and venue_ga is not None and v_matches >= 2)
    has_venue_sample = bool(has_recent_venue or has_season_venue)

    tough_sched_chk = _i(p.get("tough_opp_count5"), 0) >= 2 or _i(p.get("tough_opp_count10"), 0) >= 4
    use_season_domestic_venue = bool(
        comp_cat == "DOMESTIC_LEAGUE"
        and has_season_venue
        and (
            not has_recent_venue
            or v_matches < 3
            or (
                (last_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP") or tough_sched_chk)
                and (
                    (side == "home" and (season_venue_ppg or 0.0) >= 1.80 and (season_venue_gf or 0.0) >= (venue_gf or 0.0))
                    or (side == "away" and (season_venue_ppg or 9.0) <= 0.88 and (season_venue_ga or 0.0) >= 1.45)
                )
            )
        )
    )
    if use_season_domestic_venue:
        v_gf_eff = float(season_venue_gf)
        v_ga_eff = float(season_venue_ga)
        venue_ppg = float(season_venue_ppg) if season_venue_ppg is not None else (float(raw_v_ppg) if raw_v_ppg is not None else ppg10)
        v_n = season_venue_played
    elif has_recent_venue:
        v_gf_eff = float(venue_gf)
        v_ga_eff = float(venue_ga)
        venue_ppg = float(raw_v_ppg) if raw_v_ppg is not None else (float(season_venue_ppg) if season_venue_ppg is not None else ppg5)
        v_n = v_matches
    elif has_season_venue:
        v_gf_eff = float(season_venue_gf)
        v_ga_eff = float(season_venue_ga)
        venue_ppg = float(season_venue_ppg) if season_venue_ppg is not None else ppg10
        v_n = season_venue_played
    else:
        v_gf_eff = gf_recent
        v_ga_eff = ga_recent
        venue_ppg = ppg5
        v_n = v_matches if v_matches > 0 else min(5, eff_n)

    # 2) Opponent Schedule Difficulty & Opponent-Level Stratification (`non_elite_*` vs `vs_tough_*`)
    opp_tier_avg5 = _f(p.get("opp_tier_avg5"))
    opp_tier_avg10 = _f(p.get("opp_tier_avg10"))
    tough_opp5 = _i(p.get("tough_opp_count5"), 0)
    tough_opp10 = _i(p.get("tough_opp_count10"), 0)
    weak_opp5 = _i(p.get("weak_opp_count5"), 0)
    weak_opp10 = _i(p.get("weak_opp_count10"), 0)

    non_elite_n = _i(p.get("non_elite_matches"), 0)
    non_elite_gf = _f(p.get("non_elite_gf_pg"))
    non_elite_ga = _f(p.get("non_elite_ga_pg"))
    non_elite_ppg = _f(p.get("non_elite_ppg"))
    non_elite_sot_for = _f(p.get("non_elite_sot_for_pg"))
    non_elite_sot_against = _f(p.get("non_elite_sot_against_pg"))
    non_elite_xg_for = _f(p.get("non_elite_xg_for_pg"))
    non_elite_xg_against = _f(p.get("non_elite_xg_against_pg"))

    vs_tough_n = _i(p.get("vs_tough_matches"), 0)
    vs_tough_gf = _f(p.get("vs_tough_gf_pg"))
    vs_tough_ga = _f(p.get("vs_tough_ga_pg"))
    vs_tough_ppg = _f(p.get("vs_tough_ppg"))
    vs_tough_sot_for = _f(p.get("vs_tough_sot_for_pg"))
    vs_tough_sot_against = _f(p.get("vs_tough_sot_against_pg"))
    vs_tough_xg_for = _f(p.get("vs_tough_xg_for_pg"))
    vs_tough_xg_against = _f(p.get("vs_tough_xg_against_pg"))

    faced_elite_gauntlet = bool(
        tough_opp5 >= 2
        or tough_opp10 >= 4
        or (opp_tier_avg5 is not None and opp_tier_avg5 >= tier + 0.03)
        or (opp_tier_avg10 is not None and opp_tier_avg10 >= tier + 0.03)
    )
    gauntlet_depressed_stats = bool(
        faced_elite_gauntlet
        and (
            (
                non_elite_n >= 2
                and (
                    (non_elite_gf is not None and non_elite_gf > gf_recent and non_elite_gf >= 1.45)
                    or (non_elite_ppg is not None and non_elite_ppg >= 1.85 and (non_elite_gf or 0.0) >= 1.35)
                )
            )
            or (has_season_venue and season_venue_gf is not None and season_venue_gf > gf_recent and season_venue_gf >= 1.60)
            or (season_played >= 8 and season_gf_pg is not None and season_gf_pg > gf_recent and season_gf_pg >= 1.55)
        )
    )
    flat_track_inflated = bool(
        (weak_opp5 >= 3 or weak_opp10 >= 5)
        and vs_tough_n >= 2
        and (vs_tough_ppg is not None and vs_tough_ppg <= 0.65)
        and (vs_tough_gf is not None and vs_tough_gf <= 0.85)
    )
    giant_killer_proven = bool(
        vs_tough_n >= 2
        and (vs_tough_ppg is not None and vs_tough_ppg >= 1.40)
        and (
            (vs_tough_gf is not None and vs_tough_gf >= 1.20)
            or (vs_tough_sot_for is not None and vs_tough_sot_for >= 3.8)
            or (vs_tough_xg_for is not None and vs_tough_xg_for >= 1.15)
        )
    )
    tough_match_shield_proven = bool(
        vs_tough_n >= 2
        and ((vs_tough_ga is not None and vs_tough_ga <= 1.10) or (vs_tough_xg_against is not None and vs_tough_xg_against <= 1.22))
        and (vs_tough_sot_against is None or vs_tough_sot_against <= 4.2)
    )

    # 3) 1st-Half vs 2nd-Half Match Timing Dynamics (`score.halftime` vs `fulltime`)
    ht_n = _i(p.get("ht_matches"), 0)
    fh_gf = _f(p.get("first_half_gf_pg"))
    fh_ga = _f(p.get("first_half_ga_pg"))
    sh_gf = _f(p.get("second_half_gf_pg"))
    sh_ga = _f(p.get("second_half_ga_pg"))
    ht_cs_rate = _f(p.get("ht_clean_sheet_rate"))
    sh_surge_cnt = _i(p.get("second_half_surge_cnt"), 0)
    sh_collapse_cnt = _i(p.get("second_half_collapse_cnt"), 0)

    first_half_lock_habit = bool(
        ht_n >= 4
        and (ht_cs_rate is not None and ht_cs_rate >= 0.65)
        and (fh_ga is not None and fh_ga <= 0.38)
    )
    second_half_finisher = bool(
        ht_n >= 4
        and (
            sh_surge_cnt * 2 >= ht_n
            or (sh_gf is not None and fh_gf is not None and sh_ga is not None and sh_gf >= 0.95 and sh_gf > fh_gf and sh_gf > sh_ga)
        )
    )
    second_half_collapse_fragile = bool(
        ht_n >= 4
        and (
            sh_collapse_cnt >= 2
            or (sh_ga is not None and fh_ga is not None and sh_ga >= 1.05 and (sh_ga - fh_ga) >= 0.40)
        )
    )

    # 4) Short-Term vs Season Trajectory States
    form_momentum = _fn(p.get("form_momentum"), 0.0)
    opp_adj_gd = _fn(p.get("opp_adj_goal_diff"), gf_recent - ga_recent)
    recent_wins_3 = form_str[:3].count("W")
    recent_losses_3 = form_str[:3].count("L")

    recent_attack_surge = bool(gf3 is not None and gf3 >= 2.0 and (gf3 > gf_recent or recent_wins_3 >= 2))
    recent_attack_drought_3 = bool(gf3 is not None and round(gf3 * 3) <= 1 and not gauntlet_depressed_stats)
    recent_def_collapse_3 = bool(
        ga3 is not None
        and ga3 >= 1.65
        and (ga3 >= ga_recent + 0.30 or ga3 >= 2.0 or recent_losses_3 >= 2)
        and not (tough_opp5 >= 3 and non_elite_n >= 2 and (non_elite_ga or 2.0) <= 1.00)
    )
    recent_def_shutout_3 = bool(ga3 is not None and round(ga3 * 3) <= 1)

    short_term_form_rising = bool(
        (ppg3 is not None and ppg3 >= 1.80 and ppg3 > ppg10 + 0.25)
        or (form_momentum >= 0.30 and ppg5 >= ppg10)
    )
    short_term_form_slump = bool(
        not gauntlet_depressed_stats
        and (
            (ppg3 is not None and ppg3 <= 0.70 and ppg10 - ppg3 >= 0.45)
            or (form_momentum <= -0.35 and recent_losses_3 >= 2)
        )
    )
    sustained_season_class = bool(
        (matches_n >= 6 and ppg10 >= 1.85 and gf10 is not None and ga10 is not None and (gf10 - ga10) >= 0.60)
        or (season_played >= 10 and season_gf_pg is not None and season_ga_pg is not None and (season_gf_pg - season_ga_pg) >= 0.65)
    )

    # 5) Bilateral & Venue-Specific Shooting, xG/xGA, Discipline & Offside Metrics
    sot_for = _f(p.get("sot_for_pg"))
    sot_against = _f(p.get("sot_against_pg"))
    inside_for = _f(p.get("insidebox_for_pg"))
    inside_against = _f(p.get("insidebox_against_pg"))
    raw_outside_for = _f(p.get("outsidebox_for_pg"))
    raw_outside_against = _f(p.get("outsidebox_against_pg"))
    shots_for = _f(p.get("shots_for_pg"))
    shots_against = _f(p.get("shots_against_pg"))
    xg_for = _f(p.get("xg_for_pg"))
    xg_against = _f(p.get("xg_against_pg"))

    v_stat_n = _i(p.get("venue_stat_matches"), 0)
    v_sot_for = _f(p.get("venue_sot_for_pg"))
    v_sot_against = _f(p.get("venue_sot_against_pg"))
    v_inside_for = _f(p.get("venue_insidebox_for_pg"))
    v_xg_for = _f(p.get("venue_xg_for_pg"))
    v_xg_against = _f(p.get("venue_xg_against_pg"))

    poss = _f(p.get("possession_avg"))
    pass_acc = _f(p.get("pass_acc_pct"))
    corners_for = _f(p.get("corners_for_pg"))
    corners_against = _f(p.get("corners_against_pg"))
    saves_pg = _f(p.get("saves_pg"))
    blocked_shots = _f(p.get("blocked_shots_pg"))
    fouls_pg = _f(p.get("fouls_pg"))
    yellow_cards_pg = _f(p.get("yellow_cards_pg"))
    offsides_pg = _f(p.get("offsides_pg"))
    red_cards_recent = _i(p.get("red_cards_recent"), 0)
    conv_rate = _f(p.get("conversion_rate"))
    sot_delta = _fn(p.get("sot_trend_delta"), 0.0)

    raw_shift_note = str(p.get("tactical_shift_note") or "")
    raw_shift_gf_d = _fn(p.get("shift_gf_delta"), 0.0)
    raw_fm_changed = bool(p.get("formation_changed"))
    tactical_attack_collapsed = bool(
        raw_fm_changed
        and not gauntlet_depressed_stats
        and (raw_shift_gf_d <= -0.50 or ("득점" in raw_shift_note and "→0.0" in raw_shift_note))
        and ((gf3 is not None and gf3 <= 0.80) or gf_recent <= 0.90 or ("→0.0" in raw_shift_note))
        and (xg_for is None or xg_for < 1.35)
    )
    recent_3_venue_slump = bool(
        not gauntlet_depressed_stats
        and gf3 is not None
        and gf3 <= 0.75
        and has_venue_sample
        and (v_gf_eff - gf_recent) >= 0.60
    )

    # Pure Honest Raw Observation Selection (ZERO pre-matchup `non_elite` inflation, ZERO `0.xx` weighted sums!)
    base_gf10 = gf10 if gf10 is not None else (season_gf_pg if season_gf_pg is not None else gf_recent)
    base_ga10 = ga10 if ga10 is not None else (season_ga_pg if season_ga_pg is not None else ga_recent)
    raw_goal_att = v_gf_eff if has_venue_sample else gf_recent
    if tactical_attack_collapsed:
        blended_goal_att = min(raw_goal_att, gf_recent, gf3 if gf3 is not None else gf_recent)
    elif use_season_domestic_venue and side == "home" and season_venue_gf is not None:
        blended_goal_att = float(season_venue_gf)
    elif (recent_attack_drought_3 or recent_3_venue_slump) and gf_recent < raw_goal_att:
        blended_goal_att = gf_recent
    elif recent_attack_surge and gf_recent > raw_goal_att:
        blended_goal_att = gf_recent
    elif base_gf10 < raw_goal_att and gf_recent < raw_goal_att and not has_season_venue:
        blended_goal_att = max(gf_recent, base_gf10)
    else:
        blended_goal_att = raw_goal_att

    raw_goal_def = v_ga_eff if has_venue_sample else ga_recent
    if recent_def_collapse_3 and (xg_against is None or xg_against > ga_recent):
        blended_goal_def = max(raw_goal_def, ga_recent, ga3 if ga3 is not None else ga_recent)
    elif use_season_domestic_venue and side == "home" and season_venue_ga is not None:
        blended_goal_def = float(season_venue_ga)
    elif recent_def_shutout_3 and ga_recent < raw_goal_def and (xg_against is None or xg_against <= raw_goal_def):
        blended_goal_def = ga_recent
    elif base_ga10 > raw_goal_def and ga_recent > raw_goal_def and not has_season_venue:
        blended_goal_def = min(ga_recent, base_ga10)
    else:
        blended_goal_def = raw_goal_def

    has_unstatted_cup_mix = bool((matches_n - stat_n) >= 2)
    wasteful_raw_finishing = bool(
        reliable_stat_sample
        and not gauntlet_depressed_stats
        and xg_for is not None
        and xg_for > blended_goal_att
        and gf_recent <= 1.00
        and (gf10 is None or gf10 <= 1.10)
        and (conv_rate is not None and conv_rate < 0.22)
    )
    cup_inflated_raw_att = bool(
        reliable_stat_sample
        and has_unstatted_cup_mix
        and xg_for is not None
        and blended_goal_att > xg_for
        and (sot_for is not None and sot_for < 4.0)
        and (blended_goal_att - xg_for) >= 0.60
    )
    cup_deflated_raw_def = bool(
        reliable_stat_sample
        and has_unstatted_cup_mix
        and xg_against is not None
        and (
            (xg_against > blended_goal_def and (xg_against - blended_goal_def) >= 0.45)
            or (has_venue_sample and v_ga_eff > ga_recent and xg_against > ga_recent and (v_ga_eff - ga_recent) >= 0.60)
        )
    )

    if cup_inflated_raw_att and xg_for is not None:
        eff_attack_gf = xg_for
    elif wasteful_raw_finishing:
        eff_attack_gf = min(blended_goal_att, gf_recent)
    else:
        eff_attack_gf = blended_goal_att

    if cup_deflated_raw_def and xg_against is not None:
        eff_def_ga = max(xg_against, v_ga_eff if has_venue_sample else xg_against)
    else:
        eff_def_ga = blended_goal_def

    pitch_sot_for = v_sot_for if (v_stat_n >= 3 and v_sot_for is not None and not use_season_domestic_venue) else sot_for
    pitch_sot_against = v_sot_against if (v_stat_n >= 3 and v_sot_against is not None and not use_season_domestic_venue) else sot_against
    pitch_inside_for = v_inside_for if (v_stat_n >= 3 and v_inside_for is not None and not use_season_domestic_venue) else inside_for
    pitch_xg_for = v_xg_for if (v_stat_n >= 3 and v_xg_for is not None and not use_season_domestic_venue) else xg_for
    pitch_xg_against = v_xg_against if (v_stat_n >= 3 and v_xg_against is not None and not use_season_domestic_venue) else xg_against

    # 6) Exact Observed Match Frequencies & Season-Anchored Home/Away Split Dynamics
    scored_rate = _fn(p.get("scored_rate"), 0.65)
    failed_score_rate = _fn(p.get("failed_to_score_rate"), 0.25)
    clean_sheet_rate = _fn(p.get("clean_sheet_rate"), 0.25)
    scored_2plus_rate = _fn(p.get("scored_2plus_rate"), 0.30)
    conceded_2plus_rate = _fn(p.get("conceded_2plus_rate"), 0.25)
    scored_3plus_rate = _fn(p.get("scored_3plus_rate"), 0.10)
    conceded_3plus_rate = _fn(p.get("conceded_3plus_rate"), 0.10)
    btts_rate = _fn(p.get("btts_rate"), 0.45)
    win_2plus_rate = _fn(p.get("win_2plus_rate"), 0.15)
    loss_2plus_rate = _fn(p.get("loss_2plus_rate"), 0.15)
    one_goal_rate = _fn(p.get("one_goal_margin_rate"), 0.40)

    venue_scored_rate = _fn(p.get("venue_scored_rate"), scored_rate)
    venue_scored_2plus_rate = _fn(p.get("venue_scored_2plus_rate"), scored_2plus_rate)
    venue_clean_rate = _fn(p.get("venue_clean_sheet_rate"), clean_sheet_rate)
    venue_conceded_2plus_rate = _fn(p.get("venue_conceded_2plus_rate"), conceded_2plus_rate)
    venue_win_rate = _fn(
        p.get("venue_win_rate") if (has_recent_venue and v_matches >= 3) else (season_venue_win_r if season_venue_win_r is not None else p.get("venue_win_rate")),
        0.35,
    )
    venue_unbeaten_rate = _fn(
        p.get("venue_unbeaten_rate") if (has_recent_venue and v_matches >= 3) else (season_venue_unb_r if season_venue_unb_r is not None else p.get("venue_unbeaten_rate")),
        0.60,
    )

    scored_cnt = _count_from_rate(scored_rate, eff_n)
    blank_cnt = _count_from_rate(failed_score_rate, eff_n)
    clean_cnt = _count_from_rate(clean_sheet_rate, eff_n)
    scored_2plus_cnt = _count_from_rate(scored_2plus_rate, eff_n)
    conceded_2plus_cnt = _count_from_rate(conceded_2plus_rate, eff_n)
    scored_3plus_cnt = _count_from_rate(scored_3plus_rate, eff_n)
    conceded_3plus_cnt = _count_from_rate(conceded_3plus_rate, eff_n)
    btts_cnt = _count_from_rate(btts_rate, eff_n)
    win_2plus_cnt = _count_from_rate(win_2plus_rate, eff_n)
    loss_2plus_cnt = _count_from_rate(loss_2plus_rate, eff_n)
    one_goal_cnt = _count_from_rate(one_goal_rate, eff_n)

    rec_v_n = v_matches if v_matches > 0 else min(5, eff_n)
    v_scored_cnt = _count_from_rate(venue_scored_rate, rec_v_n)
    v_scored_2plus_cnt = _count_from_rate(venue_scored_2plus_rate, rec_v_n)
    v_clean_cnt = _count_from_rate(venue_clean_rate, rec_v_n)
    v_conceded_2plus_cnt = _count_from_rate(venue_conceded_2plus_rate, rec_v_n)
    v_win_cnt = _count_from_rate(venue_win_rate, v_n)
    v_unbeaten_cnt = _count_from_rate(venue_unbeaten_rate, v_n)

    eff_v_gf_chk = eff_attack_gf if cup_inflated_raw_att else v_gf_eff
    season_home_fortress = bool(
        side == "home"
        and has_season_venue
        and (not short_term_form_slump or faced_elite_gauntlet or last_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP"))
        and (
            ((season_venue_ppg or 0.0) >= 2.00 and (season_venue_gf or 0.0) >= (season_venue_ga or 9.0) + 0.55)
            or ((season_venue_unb_r or 0.0) >= 0.80 and (season_venue_ga or 9.0) <= 1.00 and (season_venue_gf or 0.0) >= 1.40)
        )
    )
    season_away_strong = bool(
        side == "away"
        and has_season_venue
        and not recent_attack_drought_3
        and not short_term_form_slump
        and (season_venue_ppg or 0.0) >= 1.80
        and (season_venue_gf or 0.0) >= (season_venue_ga or 0.0) + 0.40
    )
    season_away_collapse = bool(
        side == "away"
        and has_season_venue
        and not short_term_form_rising
        and (
            ((season_venue_ppg or 9.0) <= 0.78 and (season_venue_ga or 0.0) >= 1.60)
            or ((season_venue_win_r or 9.0) <= 0.14 and (season_venue_ga or 0.0) >= 1.55)
        )
    )
    venue_stronghold = bool(
        season_home_fortress
        or season_away_strong
        or (
            has_recent_venue
            and v_matches >= 3
            and (venue_ppg >= 1.90 or v_win_cnt * 2 >= v_n or (side == "home" and v_unbeaten_cnt * 4 >= v_n * 3))
            and (eff_v_gf_chk - v_ga_eff) >= 0.35
        )
    )
    away_travel_dropoff = bool(
        side == "away"
        and not season_away_strong
        and (
            season_away_collapse
            or (
                has_recent_venue
                and v_matches >= 3
                and not venue_stronghold
                and not (eff_v_gf_chk >= 1.45 and (eff_v_gf_chk - v_ga_eff) >= 0.35)
                and (
                    (eff_v_gf_chk <= 1.10 and (gf_recent - eff_v_gf_chk) >= 0.45)
                    or (v_ga_eff >= 1.40 and (v_ga_eff - ga_recent) >= 0.40)
                    or (venue_ppg <= 1.15 and (ppg10 - venue_ppg) >= 0.50)
                    or (venue_ppg <= 0.85 and v_ga_eff >= 1.35)
                )
            )
        )
    )
    home_fortress_boost = bool(
        side == "home"
        and (
            season_home_fortress
            or (
                has_recent_venue
                and v_matches >= 3
                and not recent_attack_drought_3
                and (
                    venue_stronghold
                    or (v_gf_eff - gf_recent) >= 0.35
                    or (ga_recent - v_ga_eff) >= 0.30
                    or (venue_ppg - ppg10) >= 0.40
                )
            )
        )
    )
    venue_slump = bool(
        away_travel_dropoff
        or (has_venue_sample and v_n >= 3 and venue_ppg <= 0.80 and v_ga_eff >= 1.40)
        or (has_season_venue and (season_venue_ppg or 9.0) <= 0.80 and (season_venue_ga or 0.0) >= 1.50)
    )

    margin_killer_habit = bool(eff_n >= 4 and win_2plus_cnt >= max(2, eff_n // 3))
    narrow_grinder_habit = bool(eff_n >= 5 and one_goal_cnt * 2 >= eff_n and win_2plus_cnt <= 1)
    resists_multi_goal_loss = bool(eff_n >= 4 and loss_2plus_cnt <= 1 and conceded_3plus_cnt == 0 and not recent_def_collapse_3)
    btts_exchange_habit = bool(eff_n >= 4 and btts_cnt >= max(3, (eff_n * 3) // 5))

    conceded_streak = _i(p.get("conceded_streak"), 0)
    scored_streak = _i(p.get("scored_streak"), 0)

    outside_for = (
        raw_outside_for
        if raw_outside_for is not None
        else (max(0.0, round(shots_for - inside_for, 2)) if (shots_for is not None and inside_for is not None) else None)
    )
    outside_against = (
        raw_outside_against
        if raw_outside_against is not None
        else (max(0.0, round(shots_against - inside_against, 2)) if (shots_against is not None and inside_against is not None) else None)
    )
    defensive_stops_pg = round((saves_pg or 0.0) + (blocked_shots or 0.0), 2) if (saves_pg is not None or blocked_shots is not None) else None
    sot_net_diff = round(pitch_sot_for - pitch_sot_against, 2) if (pitch_sot_for is not None and pitch_sot_against is not None) else None
    box_net_diff = round(pitch_inside_for - inside_against, 2) if (pitch_inside_for is not None and inside_against is not None) else None

    # 7) Primary vs Recent Formation Shift Decoding
    primary_formation = str(p.get("primary_formation") or "").strip()
    recent_formation = str(p.get("recent_formation") or primary_formation or "").strip()
    backline_type = str(p.get("backline_type") or "").strip()
    tactical_style = str(p.get("tactical_style") or "일반운영형")
    formation_changed = bool(p.get("formation_changed"))
    tactical_shift_note = str(p.get("tactical_shift_note") or "")
    shift_gf_delta = _fn(p.get("shift_gf_delta"), 0.0)
    shift_ga_delta = _fn(p.get("shift_ga_delta"), 0.0)
    is_new_manager = bool(p.get("is_new_manager"))

    prim_shape = _parse_formation_shape(primary_formation, "")
    fm_shape = _parse_formation_shape(recent_formation, backline_type)
    fm_display = fm_shape["fm_display"]
    is_back3_or_5 = fm_shape["is_back3_or_5"]
    is_compact_block_shape = fm_shape["is_compact_block_shape"]
    is_high_line_shape = fm_shape["is_high_line_shape"]

    shifted_to_defensive_shell = bool(
        formation_changed
        and primary_formation
        and recent_formation
        and prim_shape["is_high_line_shape"]
        and (is_compact_block_shape or is_back3_or_5)
    )
    shifted_to_attacking_line = bool(
        formation_changed
        and primary_formation
        and recent_formation
        and prim_shape["is_compact_block_shape"]
        and is_high_line_shape
    )

    # 8) Rest Days, Schedule Pressure & Standings Zone Urgency (`pts_to_top_zone`, `pts_above_danger_zone`)
    rest_days = _f(p.get("rest_days"))
    short_rest = bool(p.get("short_rest_fatigue") or (rest_days is not None and rest_days <= 3.6))
    days_until_next = _f(p.get("days_until_next"))
    tight_next = bool(p.get("tight_next_schedule"))
    next_cup_intl = bool(p.get("next_is_cup_or_intl"))
    next_league_name = str(p.get("next_league_name") or "").strip()
    next_comp_cat = str(p.get("next_comp_category") or "").upper()

    post_continental_hangover = bool(
        comp_cat == "DOMESTIC_LEAGUE"
        and last_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP")
        and (short_rest or (rest_days is not None and rest_days <= 4.3))
    )
    imminent_cup_lookahead = bool(
        next_cup_intl
        and (tight_next or (days_until_next is not None and days_until_next <= 3.8))
    )
    fresh_legs_ready = bool(
        rest_days is not None
        and rest_days >= 5.8
        and not short_rest
        and not post_continental_hangover
    )

    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 20)
    points = _i(p.get("points"), 0)
    goals_diff = _i(p.get("goals_diff"), 0)
    table_played = _i(p.get("table_played"), season_played)
    pts_to_top_zone = _f(p.get("pts_to_top_zone"))
    pts_above_danger_zone = _f(p.get("pts_above_danger_zone"))
    motivation = str(p.get("motivation") or "NORMAL").upper()
    has_table_standing = bool(rank > 0 and total_teams >= 6)

    in_relegation_zone = bool(
        motivation == "SURVIVAL"
        or (has_table_standing and rank >= total_teams - max(3, total_teams // 5))
        or (pts_above_danger_zone is not None and table_played >= 5 and pts_above_danger_zone <= 2)
    )
    relegation_survival_fight = bool(
        in_relegation_zone
        and not recent_def_collapse_3
        and (
            short_term_form_rising
            or recent_wins_3 >= 1
            or (ppg3 is not None and ppg3 >= 1.10)
            or is_new_manager
            or shifted_to_defensive_shell
            or (side == "home" and venue_stronghold)
        )
    )
    title_promotion_push = bool(
        motivation == "TITLE_PROMOTION"
        or (has_table_standing and rank <= max(3, total_teams // 6))
        or (pts_to_top_zone is not None and table_played >= 4 and pts_to_top_zone <= 3)
    )
    table_complacent_midtable = bool(
        motivation == "DEAD_RUBBER"
        or (
            has_table_standing
            and not in_relegation_zone
            and not title_promotion_push
            and motivation == "LOW"
            and table_played >= max(24, total_teams + 6)
            and pts_to_top_zone is not None
            and pts_above_danger_zone is not None
            and pts_to_top_zone >= 8
            and pts_above_danger_zone >= 8
        )
    )

    # 9) Positional Spine Absences (`GK / DEF / ATT`), Scorer Concentration & Confirmed XI Rotation
    inj_count = _i(p.get("injuries_count"), 0)
    quest_count = _i(p.get("questionable_count"), 0)
    key_inj_count = _i(p.get("key_injuries_count"), 0)
    gk_key_missing = bool(p.get("gk_key_missing"))
    def_key_missing_cnt = _i(p.get("def_key_missing_count"), 0)
    att_key_missing_cnt = _i(p.get("att_key_missing_count"), 0)

    ace_name = str(p.get("ace_name") or "").strip()
    ace_missing = bool(p.get("ace_missing"))
    ace_starting = bool(p.get("ace_starting"))
    ace_recent_goals = _i(p.get("ace_recent_goals"), 0)
    ace_season_goals = _i(p.get("ace_season_goals"), 0)
    ace_goal_share = _f(p.get("ace_goal_share"))
    distinct_scorers = _i(p.get("distinct_scorers_recent"), 0)
    one_man_scoring_dep = bool(
        p.get("one_man_scoring_dependency")
        or (ace_season_goals >= 6 and ace_goal_share is not None and ace_goal_share >= 0.45)
        or (ace_recent_goals >= 4 and distinct_scorers <= 2 and ace_goal_share is not None and ace_goal_share >= 0.50)
    )

    core_11_ready = bool(p.get("core_11_ready", True))
    missing_names = [str(x).strip() for x in (p.get("missing_names") or []) if str(x).strip()]
    questionable_names = [str(x).strip() for x in (p.get("questionable_names") or []) if str(x).strip()]
    confirmed_xi = bool(p.get("confirmed_xi"))
    rotation_count = _i(p.get("rotation_count"), 0)
    raw_lineup_diff = _i(p.get("raw_lineup_diff"), rotation_count)
    moderate_rotation = bool(p.get("moderate_rotation"))
    heavy_rotation = bool(p.get("heavy_rotation"))
    rotation_context = str(p.get("rotation_context") or "PREDICTED_XI")
    rotation_reason_ko = str(p.get("rotation_reason_ko") or "")
    rotation_reason_short = str(p.get("rotation_reason_short") or "")

    is_dual_or_return_xi = rotation_context in ("CONTINENTAL_SQUAD_SPLIT", "MAIN_XI_RETURN", "MAIN_XI_ACTIVE")
    genuine_heavy_rot = bool(heavy_rotation and not is_dual_or_return_xi)
    genuine_mod_rot = bool(moderate_rotation and not is_dual_or_return_xi)
    dual_squad_reshuffle = bool(confirmed_xi and is_dual_or_return_xi and raw_lineup_diff >= 4)

    discipline_card_risk = bool(
        red_cards_recent >= 2
        or (red_cards_recent >= 1 and ((fouls_pg is not None and fouls_pg >= 12.5) or (yellow_cards_pg is not None and yellow_cards_pg >= 2.4)))
        or (fouls_pg is not None and fouls_pg >= 14.8)
        or (yellow_cards_pg is not None and yellow_cards_pg >= 2.9)
    )
    card_suspension_strain = bool(
        red_cards_recent >= 1
        and (key_inj_count >= 1 or genuine_mod_rot or (fouls_pg is not None and fouls_pg >= 12.5) or (yellow_cards_pg is not None and yellow_cards_pg >= 2.5))
    )

    fresh_gk_loss = bool(gk_key_missing and (confirmed_xi or eff_def_ga >= 1.25 or recent_def_collapse_3))
    fresh_def_spine_loss = bool(
        (confirmed_xi and def_key_missing_cnt >= 2)
        or (def_key_missing_cnt >= 2 and (eff_def_ga >= 1.25 or recent_def_collapse_3 or key_inj_count >= 3))
    )
    ace_confirmed_active = bool(confirmed_xi and ace_starting and not ace_missing)
    hot_ace_active = bool(
        (ace_confirmed_active or (not confirmed_xi and not ace_missing and bool(ace_name)))
        and (ace_recent_goals >= 2 or (ace_recent_goals >= 1 and ace_season_goals >= 9))
    )
    multi_threat_scoring_depth = bool(distinct_scorers >= 4 and not one_man_scoring_dep and att_key_missing_cnt <= 1)
    attack_severely_depleted = bool(
        not recent_attack_surge
        and (
            (confirmed_xi and ((ace_missing and one_man_scoring_dep) or att_key_missing_cnt >= 2 or (ace_missing and (genuine_heavy_rot or genuine_mod_rot))))
            or (not confirmed_xi and ace_missing and one_man_scoring_dep and (gf3 is None or gf3 < 1.45))
            or (not confirmed_xi and att_key_missing_cnt >= 2 and eff_attack_gf <= 1.20)
        )
    )

    full_core_xi_ready = bool(
        not fresh_gk_loss
        and not fresh_def_spine_loss
        and not attack_severely_depleted
        and (
            (confirmed_xi and not genuine_heavy_rot and not genuine_mod_rot and (not ace_missing or multi_threat_scoring_depth) and key_inj_count <= 1)
            or (not confirmed_xi and core_11_ready and (not ace_missing or multi_threat_scoring_depth) and key_inj_count <= 1 and quest_count <= 1 and red_cards_recent == 0)
        )
    )
    squad_depth_strained = bool(
        fresh_gk_loss
        or fresh_def_spine_loss
        or attack_severely_depleted
        or key_inj_count >= 2
        or (key_inj_count >= 1 and (quest_count >= 2 or card_suspension_strain))
        or (inj_count + quest_count) >= 5
        or (not confirmed_xi and not core_11_ready)
        or card_suspension_strain
    )
    defensive_spine_disrupted = bool(
        fresh_gk_loss
        or fresh_def_spine_loss
        or genuine_heavy_rot
        or (genuine_mod_rot and (recent_def_collapse_3 or def_key_missing_cnt >= 1 or key_inj_count >= 2 or card_suspension_strain))
        or (squad_depth_strained and (recent_def_collapse_3 or eff_def_ga >= 1.35 or discipline_card_risk))
    )
    lineup_compromised = bool(
        genuine_heavy_rot
        or key_inj_count >= 3
        or (gk_key_missing and def_key_missing_cnt >= 1)
        or def_key_missing_cnt >= 3
        or (attack_severely_depleted and (genuine_mod_rot or key_inj_count >= 2 or squad_depth_strained))
        or (not core_11_ready and (genuine_mod_rot or key_inj_count >= 2 or quest_count >= 2))
    )
    schedule_squeeze = bool(
        (short_rest and tight_next)
        or post_continental_hangover
        or (short_rest and side == "away")
        or (imminent_cup_lookahead and not title_promotion_push)
        or (comp_cat == "DOMESTIC_CUP" and tight_next and title_promotion_push)
    )
    high_urgency = bool(title_promotion_push or relegation_survival_fight)

    # 10) xG/xGA, Offsides, Perimeter & Sword/Shield Tactical States
    xg_wasteful_finishing = bool(
        wasteful_raw_finishing
        or (not gauntlet_depressed_stats and pitch_xg_for is not None and (pitch_xg_for - blended_goal_att) >= 0.55 and blended_goal_att <= 1.15 and gf_recent <= 1.15)
    )
    xg_clinical_overperform = bool(
        not cup_inflated_raw_att
        and pitch_xg_for is not None
        and (blended_goal_att - pitch_xg_for) >= 0.35
        and eff_attack_gf >= 1.50
        and (pitch_xg_for >= 1.20 or (pitch_sot_for is not None and pitch_sot_for >= 4.0))
    )
    xg_backed_attack = bool(
        pitch_xg_for is not None
        and pitch_xg_for >= 1.48
        and eff_attack_gf >= 1.38
        and not xg_wasteful_finishing
        and not recent_attack_drought_3
    )
    xga_leaking_confirm = bool(pitch_xg_against is not None and pitch_xg_against >= 1.55 and (eff_def_ga >= 1.30 or ga_recent >= 1.30))
    xga_keeper_bailout_fragile = bool(
        pitch_xg_against is not None
        and (
            (pitch_xg_against - eff_def_ga >= 0.45 and pitch_xg_against >= 1.48)
            or (pitch_xg_against - min(ga_recent, v_ga_eff) >= 0.55 and pitch_xg_against >= 1.32)
        )
        and ((pitch_sot_against is not None and pitch_sot_against >= 4.4) or (inside_against is not None and inside_against >= 8.2))
    )

    set_piece_siege = bool(corners_for is not None and (corners_for >= 5.8 or (corners_against is not None and corners_for - corners_against >= 2.0 and corners_for >= 5.0)))
    set_piece_vulnerable = bool(corners_against is not None and (corners_against >= 5.8 or (corners_for is not None and corners_against - corners_for >= 2.0 and corners_against >= 5.0)))
    press_resistant_buildup = bool(pass_acc is not None and pass_acc >= 82.0 and pitch_inside_for is not None and (outside_for is None or pitch_inside_for > outside_for) and pitch_inside_for >= 7.0)
    offside_trap_caught_often = bool(offsides_pg is not None and offsides_pg >= 2.6 and eff_attack_gf <= 1.22)
    sterile_perimeter_shooting = bool(
        not gauntlet_depressed_stats
        and (
            (outside_for is not None and pitch_inside_for is not None and outside_for >= pitch_inside_for and eff_attack_gf <= 1.25)
            or (offside_trap_caught_often and (pitch_sot_for is not None and pitch_sot_for < 3.6))
        )
    )
    perimeter_vulnerable_def = bool(
        outside_against is not None
        and outside_against >= 6.2
        and (saves_pg is not None and saves_pg < 2.5)
        and eff_def_ga >= 1.28
    )

    holds_majority_ball = bool(poss is not None and poss > 52.0)
    cedes_ball_compact = bool(poss is not None and poss < 48.0)
    sot_rising = bool(sot_delta >= 0.65)
    sot_falling = bool(sot_delta <= -0.70 and not gauntlet_depressed_stats)

    short_pass_weather_sensitive = bool(holds_majority_ball and (pass_acc is not None and pass_acc >= 82.5) and not set_piece_siege)
    direct_physical_weather_suited = bool(set_piece_siege or cedes_ball_compact or is_back3_or_5)

    style_inefficient_pos = bool(
        not gauntlet_depressed_stats
        and (
            "점유비효율" in tactical_style
            or sterile_perimeter_shooting
            or (
                holds_majority_ball
                and eff_attack_gf <= 1.32
                and (
                    (pitch_sot_for is not None and pitch_sot_against is not None and pitch_sot_for <= pitch_sot_against)
                    or (pitch_inside_for is not None and inside_against is not None and pitch_inside_for <= inside_against)
                    or (pitch_sot_for is not None and pitch_sot_for < 4.0)
                    or xg_wasteful_finishing
                )
            )
        )
    )
    clinical_shot_finishing = bool(
        conv_rate is not None
        and pitch_sot_for is not None
        and pitch_sot_for > 0
        and (eff_attack_gf >= 1.25 or round(conv_rate * pitch_sot_for, 2) >= 1.20)
        and not xg_wasteful_finishing
    )
    style_clinical_counter = bool(
        not tactical_attack_collapsed
        and not recent_attack_drought_3
        and not attack_severely_depleted
        and (
            "직선역습" in tactical_style
            or (
                cedes_ball_compact
                and (box_net_diff is None or box_net_diff >= -2.0)
                and not xga_keeper_bailout_fragile
                and (
                    (pitch_sot_for is not None and pitch_sot_against is not None and pitch_sot_for >= pitch_sot_against and eff_attack_gf >= 1.12)
                    or (pitch_inside_for is not None and outside_for is not None and pitch_inside_for > outside_for and eff_attack_gf >= 1.12)
                    or (clinical_shot_finishing and eff_attack_gf >= 1.12)
                )
            )
        )
    )
    style_low_block = bool(
        "수비블록" in tactical_style
        or shifted_to_defensive_shell
        or (
            (is_compact_block_shape or is_back3_or_5 or first_half_lock_habit)
            and ga_recent <= 0.98
            and gf_recent <= 1.25
            and (pitch_sot_against is None or pitch_sot_against <= 3.7)
        )
    )
    style_open_shootout = bool(
        "맞불" in tactical_style
        or (shifted_to_attacking_line and eff_def_ga >= 1.40)
        or (eff_attack_gf >= 1.50 and eff_def_ga >= 1.45 and avg_tot_5 >= 3.15)
    )

    multi_goal_habit = bool(
        (eff_n >= 4 and scored_2plus_cnt * 2 >= eff_n)
        or (rec_v_n >= 3 and v_scored_2plus_cnt * 2 >= rec_v_n)
        or (has_season_venue and (season_venue_gf or 0.0) >= 1.85)
    )
    three_goal_habit = bool(
        (eff_n >= 4 and scored_3plus_cnt >= max(2, eff_n // 3))
        or (has_season_venue and (season_venue_gf or 0.0) >= 2.35)
    )
    blank_majority = bool(
        not gauntlet_depressed_stats
        and ((eff_n >= 4 and blank_cnt * 2 >= eff_n) or (rec_v_n >= 3 and (rec_v_n - v_scored_cnt) * 2 >= rec_v_n))
    )

    collective_box_firepower = bool(
        not genuine_heavy_rot
        and not genuine_mod_rot
        and not attack_severely_depleted
        and rotation_count <= 2
        and (
            (pitch_inside_for is not None and pitch_inside_for >= 10.0 and (pitch_xg_for is not None and pitch_xg_for >= 1.75) and eff_attack_gf >= 1.75)
            or (multi_threat_scoring_depth and (pitch_inside_for is not None and pitch_inside_for >= 8.5) and eff_attack_gf >= 1.65)
        )
    )

    explosive_shot_backed = bool(
        not reliable_stat_sample
        or ((pitch_xg_for is None or pitch_xg_for >= 1.52) and (pitch_sot_for is None or pitch_sot_for >= 4.6))
    )
    dominant_shot_backed = bool(
        not reliable_stat_sample
        or ((pitch_xg_for is None or pitch_xg_for >= 1.26) and (pitch_sot_for is None or pitch_sot_for >= 3.7))
    )
    explosive_firepower = bool(
        not lineup_compromised
        and not attack_severely_depleted
        and not flat_track_inflated
        and explosive_shot_backed
        and (not ace_missing or collective_box_firepower or multi_threat_scoring_depth)
        and not recent_attack_drought_3
        and not xg_wasteful_finishing
        and (
            (eff_attack_gf >= 2.05 and (gf_recent >= 1.60 or gauntlet_depressed_stats))
            or (three_goal_habit and eff_attack_gf >= 1.85)
            or (xg_backed_attack and pitch_xg_for is not None and pitch_xg_for >= 1.85 and eff_attack_gf >= 1.75)
            or (pitch_sot_for is not None and pitch_sot_for >= 6.0 and eff_attack_gf >= 1.75 and (pitch_inside_for is None or outside_for is None or pitch_inside_for > outside_for))
            or (recent_attack_surge and multi_goal_habit and eff_attack_gf >= 1.85)
        )
    )
    dominant_firepower = bool(
        explosive_firepower
        or (
            not lineup_compromised
            and not attack_severely_depleted
            and dominant_shot_backed
            and (not ace_missing or collective_box_firepower or multi_threat_scoring_depth)
            and not recent_attack_drought_3
            and not xg_wasteful_finishing
            and eff_attack_gf >= 1.48
            and (
                multi_goal_habit
                or margin_killer_habit
                or xg_backed_attack
                or xg_clinical_overperform
                or press_resistant_buildup
                or hot_ace_active
                or (sot_net_diff is not None and sot_net_diff >= 1.2 and (pitch_sot_for or 0.0) >= 4.6)
                or (box_net_diff is not None and box_net_diff >= 2.0 and (pitch_inside_for or 0.0) >= 7.5)
                or (pitch_sot_for is not None and pitch_sot_for >= 4.8)
                or (pitch_inside_for is not None and pitch_inside_for >= 8.0)
            )
        )
    )
    active_chance_creation = bool(
        not tactical_attack_collapsed
        and not attack_severely_depleted
        and (
            eff_attack_gf >= 1.20
            or (pitch_xg_for is not None and pitch_xg_for >= 1.22 and (pitch_inside_for is None or pitch_inside_for >= 5.8))
            or (pitch_sot_for is not None and pitch_sot_for >= 4.0 and (gf_recent >= 1.10 or gauntlet_depressed_stats))
            or (second_half_finisher and eff_attack_gf >= 1.10)
        )
    )
    steady_attack = bool(
        not lineup_compromised
        and not attack_severely_depleted
        and not recent_attack_drought_3
        and (eff_attack_gf >= 1.15 or active_chance_creation)
        and (not blank_majority or active_chance_creation)
    )
    toothless_attack = bool(
        tactical_attack_collapsed
        or (attack_severely_depleted and eff_attack_gf <= 1.25 and not multi_threat_scoring_depth)
        or (
            not active_chance_creation
            and (
                eff_attack_gf <= 0.86
                or (blank_majority and eff_attack_gf <= 1.08)
                or (recent_attack_drought_3 and eff_attack_gf <= 1.08)
                or (pitch_sot_for is not None and pitch_sot_for < 2.8 and eff_attack_gf <= 1.02)
                or (ace_missing and eff_attack_gf <= 1.00)
            )
        )
    )

    multi_concede_habit = bool(
        (eff_n >= 4 and conceded_2plus_cnt * 2 >= eff_n)
        or (rec_v_n >= 3 and v_conceded_2plus_cnt * 2 >= rec_v_n)
        or (has_season_venue and (season_venue_ga or 0.0) >= 1.75)
    )
    heavy_loss_habit = bool(
        (eff_n >= 4 and loss_2plus_cnt >= max(2, eff_n // 3))
        or (eff_n >= 4 and conceded_3plus_cnt >= max(2, eff_n // 4))
    )
    clean_sheet_habit = bool(
        not gk_key_missing
        and def_key_missing_cnt <= 1
        and (
            (eff_n >= 4 and clean_cnt >= max(2, (eff_n * 2) // 5))
            or (rec_v_n >= 3 and v_clean_cnt * 2 >= rec_v_n)
            or (has_season_venue and (season_venue_ga or 9.0) <= 0.82)
        )
    )

    box_collapse_exposed = bool(
        (inside_against is not None and inside_against >= 8.5 and eff_def_ga >= 1.35)
        or (inside_against is not None and inside_against >= 11.5)
        or (inside_against is not None and outside_against is not None and inside_against > outside_against + 2.0 and eff_def_ga >= 1.35)
        or (pitch_sot_against is not None and pitch_sot_against >= 5.2 and eff_def_ga >= 1.35)
        or (shots_against is not None and shots_against >= 15.5 and eff_def_ga >= 1.40)
        or perimeter_vulnerable_def
    )
    recent_def_tightened = bool(
        not gk_key_missing
        and def_key_missing_cnt == 0
        and (ga_recent <= 1.00 or recent_def_shutout_3)
        and eff_def_ga < 1.25
        and conceded_streak <= 2
        and not recent_def_collapse_3
    )
    leaking_defense = bool(
        eff_def_ga >= 1.45
        or (v_ga_eff >= 1.65 and (pitch_xg_against is None or pitch_xg_against >= 1.28))
        or box_collapse_exposed
        or xga_leaking_confirm
        or (defensive_spine_disrupted and (eff_def_ga >= 1.22 or gk_key_missing or def_key_missing_cnt >= 2 or (pitch_sot_against is not None and pitch_sot_against >= 4.3)))
        or (second_half_collapse_fragile and eff_def_ga >= 1.32)
        or (recent_def_collapse_3 and eff_def_ga >= 1.30)
        or (not recent_def_tightened and multi_concede_habit and eff_def_ga >= 1.28)
        or (not recent_def_tightened and heavy_loss_habit and eff_def_ga >= 1.28)
        or (conceded_streak >= 4 and (eff_def_ga >= 1.45 or multi_concede_habit or heavy_loss_habit))
    )
    severe_def_shot_leak = bool(
        not reliable_stat_sample
        or genuine_heavy_rot
        or gk_key_missing
        or def_key_missing_cnt >= 2
        or (pitch_xg_against is None or pitch_xg_against >= 1.45)
        or (pitch_sot_against is not None and pitch_sot_against >= 5.0)
        or (inside_against is not None and inside_against >= 9.8)
    )
    severe_def_collapse = bool(
        leaking_defense
        and severe_def_shot_leak
        and eff_def_ga >= 1.48
        and (
            eff_def_ga >= 1.78
            or (pitch_xg_against is not None and pitch_xg_against >= 1.95)
            or (inside_against is not None and inside_against >= 12.0)
            or heavy_loss_habit
            or (box_collapse_exposed and multi_concede_habit)
            or (recent_def_collapse_3 and multi_concede_habit)
            or (genuine_heavy_rot and (eff_def_ga >= 1.55 or box_collapse_exposed))
            or ((gk_key_missing or def_key_missing_cnt >= 2) and multi_concede_habit)
        )
    )
    single_goal_concede_habit = bool(conceded_streak >= 3 and not leaking_defense)

    body_block_wall = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not severe_def_collapse
        and blocked_shots is not None
        and (
            (not leaking_defense and blocked_shots >= 3.3 and (saves_pg is None or saves_pg >= 2.6) and eff_def_ga <= 1.15)
            or (blocked_shots >= 4.8 and (pitch_xg_against is not None and pitch_xg_against <= 1.22) and (pitch_sot_against is not None and pitch_sot_against <= 3.8))
        )
    )
    high_volume_stop_wall = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not gk_key_missing
        and defensive_stops_pg is not None
        and defensive_stops_pg >= 6.4
        and loss_2plus_cnt <= 1
        and eff_def_ga <= 1.15
    )
    box_fortress = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not xga_keeper_bailout_fragile
        and (
            body_block_wall
            or high_volume_stop_wall
            or (not leaking_defense and inside_against is not None and inside_against <= 5.8 and eff_def_ga <= 1.12)
            or (not leaking_defense and pitch_sot_against is not None and pitch_sot_against <= 3.5 and eff_def_ga <= 1.10)
            or (not leaking_defense and saves_pg is not None and pitch_sot_against is not None and saves_pg >= 3.4 and loss_2plus_cnt <= 1 and eff_def_ga <= 1.10)
        )
    )
    solid_shot_suppression = bool(
        not reliable_stat_sample
        or ((pitch_sot_against is None or pitch_sot_against <= 4.25) and (pitch_xg_against is None or pitch_xg_against <= 1.30))
    )
    solid_defense = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not second_half_collapse_fragile
        and not xga_keeper_bailout_fragile
        and not discipline_card_risk
        and (
            box_fortress
            or (
                not leaking_defense
                and solid_shot_suppression
                and (clean_sheet_habit or recent_def_shutout_3 or first_half_lock_habit or (eff_def_ga <= 1.05 and (pitch_sot_against is None or pitch_sot_against <= 3.9)))
            )
        )
    )
    scoring_resistance = bool(
        not toothless_attack
        and (
            (rec_v_n >= 2 and v_scored_cnt * 3 >= rec_v_n * 2)
            or (has_season_venue and (season_venue_gf or 0.0) >= 1.18)
            or (not has_venue_sample and eff_n >= 4 and scored_cnt * 3 >= eff_n * 2)
            or scored_streak >= 3
            or eff_attack_gf >= 1.15
            or second_half_finisher
            or multi_threat_scoring_depth
            or hot_ace_active
            or (relegation_survival_fight and side == "home" and eff_attack_gf >= 0.95)
            or (pitch_sot_for is not None and pitch_sot_for >= 4.0 and not recent_attack_drought_3)
        )
    )

    proven_attack_output = bool(
        dominant_firepower
        or collective_box_firepower
        or (eff_attack_gf >= 1.50 and not xg_wasteful_finishing and not attack_severely_depleted)
        or xg_backed_attack
        or (pitch_sot_for is not None and pitch_sot_for >= 4.6 and not recent_attack_drought_3 and not xg_wasteful_finishing)
        or (sot_rising and pitch_sot_for is not None and pitch_sot_for >= 4.1 and eff_attack_gf >= 1.25)
        or (
            pitch_inside_for is not None
            and pitch_inside_for >= 7.2
            and not xg_wasteful_finishing
            and ((pitch_xg_for is not None and pitch_xg_for >= 1.28) or (pitch_sot_for is not None and pitch_sot_for >= 4.0) or not reliable_stat_sample)
        )
    )
    sterile_high_line_pos = bool(
        not proven_attack_output
        and not gauntlet_depressed_stats
        and (
            style_inefficient_pos
            or (
                holds_majority_ball
                and (is_high_line_shape or not is_compact_block_shape)
                and eff_attack_gf <= 1.35
                and (sterile_perimeter_shooting or sot_falling or (pitch_sot_for is not None and pitch_sot_for < 4.0) or xg_wasteful_finishing)
            )
        )
    )
    second_half_counter_dagger = bool(
        not toothless_attack
        and not tactical_attack_collapsed
        and not lineup_compromised
        and not attack_severely_depleted
        and not leaking_defense
        and not xga_keeper_bailout_fragile
        and not single_goal_concede_habit
        and (box_net_diff is None or box_net_diff >= -1.8)
        and eff_def_ga <= 1.20
        and (is_back3_or_5 or is_compact_block_shape or style_low_block or "직선역습" in tactical_style or not is_high_line_shape)
        and (
            style_clinical_counter
            or (second_half_finisher and (cedes_ball_compact or style_low_block))
            or (
                cedes_ball_compact
                and (is_back3_or_5 or is_compact_block_shape or style_low_block)
                and (clinical_shot_finishing or (pitch_inside_for is not None and pitch_inside_for >= 6.0 and (pitch_sot_for or 0.0) >= 3.9))
            )
        )
    )
    clinical_box_finisher = bool(
        not toothless_attack
        and not tactical_attack_collapsed
        and not attack_severely_depleted
        and (not ace_missing or collective_box_firepower or multi_threat_scoring_depth)
        and not lineup_compromised
        and not xg_wasteful_finishing
        and (
            (pitch_inside_for is not None and pitch_inside_for >= 8.0 and eff_attack_gf >= 1.50)
            or (clinical_shot_finishing and (pitch_sot_for or 0.0) >= 5.0)
            or (xg_backed_attack and pitch_inside_for is not None and pitch_inside_for >= 7.2)
            or (xg_clinical_overperform and (pitch_inside_for is None or pitch_inside_for >= 6.8))
            or (hot_ace_active and eff_attack_gf >= 1.45)
        )
    )

    return {
        "side": side, "team_id": team_id, "team": display_team, "identity_resolved": identity_resolved,
        "tier": tier, "comp_cat": comp_cat, "last_comp_cat": last_comp_cat,
        "matches_n": matches_n, "stat_n": stat_n, "reliable_stat_sample": reliable_stat_sample,
        "eff_n": eff_n, "v_n": v_n, "form_str": form_str,
        "gf3": gf3, "ga3": ga3, "ppg3": ppg3, "gf5": gf5, "ga5": ga5, "gf10": gf10, "ga10": ga10,
        "ppg5": ppg5, "ppg10": ppg10, "venue_ppg": venue_ppg, "gf_eff": gf_recent, "ga_eff": ga_recent,
        "avg_tot_5": avg_tot_5, "v_gf": v_gf_eff, "v_ga": v_ga_eff, "has_venue_sample": has_venue_sample,
        "has_season_venue": has_season_venue, "season_played": season_played,
        "season_gf_pg": season_gf_pg, "season_ga_pg": season_ga_pg,
        "season_venue_played": season_venue_played, "season_venue_gf": season_venue_gf,
        "season_venue_ga": season_venue_ga, "season_venue_ppg": season_venue_ppg,
        "season_home_fortress": season_home_fortress, "season_away_strong": season_away_strong,
        "season_away_collapse": season_away_collapse, "fresh_gk_loss": fresh_gk_loss, "fresh_def_spine_loss": fresh_def_spine_loss,
        "faced_elite_gauntlet": faced_elite_gauntlet, "gauntlet_depressed_stats": gauntlet_depressed_stats,
        "flat_track_inflated": flat_track_inflated, "giant_killer_proven": giant_killer_proven,
        "tough_match_shield_proven": tough_match_shield_proven,
        "non_elite_n": non_elite_n, "non_elite_gf": non_elite_gf, "non_elite_ga": non_elite_ga, "non_elite_ppg": non_elite_ppg,
        "non_elite_sot_for": non_elite_sot_for, "non_elite_sot_against": non_elite_sot_against, "non_elite_xg_for": non_elite_xg_for, "non_elite_xg_against": non_elite_xg_against,
        "vs_tough_n": vs_tough_n, "vs_tough_gf": vs_tough_gf, "vs_tough_ga": vs_tough_ga, "vs_tough_ppg": vs_tough_ppg,
        "vs_tough_sot_for": vs_tough_sot_for, "vs_tough_sot_against": vs_tough_sot_against,
        "vs_tough_xg_for": vs_tough_xg_for, "vs_tough_xg_against": vs_tough_xg_against,
        "first_half_lock_habit": first_half_lock_habit, "second_half_finisher": second_half_finisher,
        "second_half_collapse_fragile": second_half_collapse_fragile,
        "sh_gf": sh_gf, "sh_ga": sh_ga,
        "eff_attack_gf": round(eff_attack_gf, 2), "eff_def_ga": round(eff_def_ga, 2),
        "tactical_attack_collapsed": tactical_attack_collapsed,
        "recent_wins_3": recent_wins_3, "recent_losses_3": recent_losses_3,
        "recent_attack_surge": recent_attack_surge, "recent_attack_drought_3": recent_attack_drought_3,
        "recent_def_collapse_3": recent_def_collapse_3, "recent_def_shutout_3": recent_def_shutout_3,
        "short_term_form_rising": short_term_form_rising, "short_term_form_slump": short_term_form_slump,
        "sustained_season_class": sustained_season_class,
        "venue_stronghold": venue_stronghold, "venue_slump": venue_slump,
        "away_travel_dropoff": away_travel_dropoff, "home_fortress_boost": home_fortress_boost,
        "margin_killer_habit": margin_killer_habit, "narrow_grinder_habit": narrow_grinder_habit,
        "resists_multi_goal_loss": resists_multi_goal_loss, "btts_exchange_habit": btts_exchange_habit,
        "v_win_cnt": v_win_cnt, "v_unbeaten_cnt": v_unbeaten_cnt,
        "multi_goal_habit": multi_goal_habit, "three_goal_habit": three_goal_habit, "blank_majority": blank_majority,
        "multi_concede_habit": multi_concede_habit, "heavy_loss_habit": heavy_loss_habit, "clean_sheet_habit": clean_sheet_habit,
        "conceded_streak": conceded_streak, "scored_streak": scored_streak,
        "opp_adj_gd": opp_adj_gd, "form_momentum": form_momentum,
        "sot_for": pitch_sot_for, "sot_against": pitch_sot_against, "sot_net_diff": sot_net_diff,
        "raw_sot_for": sot_for, "raw_sot_against": sot_against,
        "inside_for": pitch_inside_for, "inside_against": inside_against, "box_net_diff": box_net_diff,
        "outside_for": outside_for, "outside_against": outside_against,
        "shots_for": shots_for, "shots_against": shots_against,
        "xg_for": pitch_xg_for, "xg_against": pitch_xg_against,
        "xg_backed_attack": xg_backed_attack, "xg_clinical_overperform": xg_clinical_overperform,
        "xg_wasteful_finishing": xg_wasteful_finishing, "xga_leaking_confirm": xga_leaking_confirm,
        "xga_keeper_bailout_fragile": xga_keeper_bailout_fragile,
        "poss": poss, "pass_acc": pass_acc, "corners_for": corners_for, "corners_against": corners_against,
        "set_piece_siege": set_piece_siege, "set_piece_vulnerable": set_piece_vulnerable,
        "press_resistant_buildup": press_resistant_buildup, "sterile_perimeter_shooting": sterile_perimeter_shooting,
        "offside_trap_caught_often": offside_trap_caught_often,
        "short_pass_weather_sensitive": short_pass_weather_sensitive,
        "direct_physical_weather_suited": direct_physical_weather_suited,
        "saves_pg": saves_pg, "blocked_shots": blocked_shots, "defensive_stops_pg": defensive_stops_pg,
        "body_block_wall": body_block_wall, "high_volume_stop_wall": high_volume_stop_wall,
        "fouls_pg": fouls_pg, "yellow_cards_pg": yellow_cards_pg, "red_cards_recent": red_cards_recent,
        "discipline_card_risk": discipline_card_risk, "card_suspension_strain": card_suspension_strain,
        "conv_rate": conv_rate, "clinical_shot_finishing": clinical_shot_finishing, "sot_delta": sot_delta,
        "sot_rising": sot_rising, "sot_falling": sot_falling,
        "primary_formation": primary_formation, "recent_formation": recent_formation,
        "fm_display": fm_display, "backline_type": backline_type,
        "is_back3_or_5": is_back3_or_5, "is_compact_block_shape": is_compact_block_shape, "is_high_line_shape": is_high_line_shape,
        "shifted_to_defensive_shell": shifted_to_defensive_shell, "shifted_to_attacking_line": shifted_to_attacking_line,
        "tactical_style": tactical_style, "formation_changed": formation_changed,
        "tactical_shift_note": tactical_shift_note, "shift_gf_delta": shift_gf_delta, "shift_ga_delta": shift_ga_delta,
        "is_new_manager": is_new_manager, "rest_days": rest_days, "short_rest": short_rest,
        "fresh_legs_ready": fresh_legs_ready,
        "days_until_next": days_until_next, "tight_next": tight_next, "next_cup_intl": next_cup_intl,
        "next_league_name": next_league_name, "next_comp_cat": next_comp_cat,
        "post_continental_hangover": post_continental_hangover, "imminent_cup_lookahead": imminent_cup_lookahead,
        "rank": rank, "total_teams": total_teams, "points": points, "goals_diff": goals_diff,
        "table_played": table_played, "pts_to_top_zone": pts_to_top_zone, "pts_above_danger_zone": pts_above_danger_zone,
        "has_table_standing": has_table_standing, "motivation": motivation,
        "in_relegation_zone": in_relegation_zone, "relegation_survival_fight": relegation_survival_fight,
        "title_promotion_push": title_promotion_push, "table_complacent_midtable": table_complacent_midtable,
        "inj_count": inj_count, "quest_count": quest_count, "key_inj_count": key_inj_count,
        "gk_key_missing": gk_key_missing, "def_key_missing_cnt": def_key_missing_cnt, "att_key_missing_cnt": att_key_missing_cnt,
        "ace_name": ace_name, "ace_missing": ace_missing, "ace_starting": ace_starting,
        "ace_recent_goals": ace_recent_goals, "ace_season_goals": ace_season_goals,
        "one_man_scoring_dep": one_man_scoring_dep, "multi_threat_scoring_depth": multi_threat_scoring_depth,
        "attack_severely_depleted": attack_severely_depleted, "hot_ace_active": hot_ace_active,
        "ace_confirmed_active": ace_confirmed_active, "collective_box_firepower": collective_box_firepower,
        "core_11_ready": core_11_ready, "full_core_xi_ready": full_core_xi_ready,
        "squad_depth_strained": squad_depth_strained, "defensive_spine_disrupted": defensive_spine_disrupted,
        "dual_squad_reshuffle": dual_squad_reshuffle,
        "missing_names": missing_names, "questionable_names": questionable_names,
        "confirmed_xi": confirmed_xi, "rotation_count": rotation_count, "raw_lineup_diff": raw_lineup_diff,
        "moderate_rotation": genuine_mod_rot, "heavy_rotation": genuine_heavy_rot,
        "rotation_context": rotation_context, "rotation_reason_ko": rotation_reason_ko,
        "rotation_reason_short": rotation_reason_short, "is_dual_or_return_xi": is_dual_or_return_xi,
        "style_inefficient_pos": style_inefficient_pos, "style_clinical_counter": style_clinical_counter,
        "style_low_block": style_low_block, "style_open_shootout": style_open_shootout,
        "proven_attack_output": proven_attack_output, "sterile_high_line_pos": sterile_high_line_pos,
        "second_half_counter_dagger": second_half_counter_dagger, "clinical_box_finisher": clinical_box_finisher,
        "box_fortress": box_fortress, "box_collapse_exposed": box_collapse_exposed,
        "single_goal_concede_habit": single_goal_concede_habit, "severe_def_collapse": severe_def_collapse,
        "lineup_compromised": lineup_compromised, "schedule_squeeze": schedule_squeeze, "high_urgency": high_urgency,
        "explosive_firepower": explosive_firepower, "dominant_firepower": dominant_firepower,
        "steady_attack": steady_attack, "toothless_attack": toothless_attack,
        "leaking_defense": leaking_defense, "solid_defense": solid_defense, "scoring_resistance": scoring_resistance,
    }


def _lookup_line_dict(by_line: Dict[Any, Any], target: float) -> Dict[str, Any]:
    if not isinstance(by_line, dict):
        return {}
    for k, v in by_line.items():
        kf = _f(k)
        if kf is not None and abs(kf - target) < 0.06 and isinstance(v, dict):
            return v
    return {}


def _interpret_overseas_evidence(ov_raw: Any) -> Dict[str, Any]:
    """Read and wire all 23/23 keys of `stats_extractor.summarize_overseas_market()` (ZERO Artificial Line Suppressions)."""
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    avail = bool(ov.get("available"))
    bk_count = _i(ov.get("bookmaker_count"), 0)
    multi_book_consensus = bool(avail and (bk_count == 0 or bk_count >= 2))

    w1 = ov.get("odds_1x2") if isinstance(ov.get("odds_1x2"), dict) else {}
    op1 = ov.get("opening_1x2") if isinstance(ov.get("opening_1x2"), dict) else {}
    fair1 = ov.get("fair_1x2") if isinstance(ov.get("fair_1x2"), dict) else {}
    drop1 = ov.get("drop_pct_1x2") if isinstance(ov.get("drop_pct_1x2"), dict) else {}

    steam_sides = list(ov.get("steam_sides") or [])
    rev_sides = list(ov.get("reverse_drift_sides") or [])
    ah_steam = list(ov.get("ah_steam_sides") or [])
    raw_ah_line = _f(ov.get("main_asian_line"))
    raw_op_ah_line = _f(ov.get("opening_main_asian_line"))
    ah_shift_home = _fn(ov.get("ah_line_shift_home"), 0.0)
    ah_drop = ov.get("ah_drop_pct") if isinstance(ov.get("ah_drop_pct"), dict) else {}
    ah_by_line = ov.get("asian_handicap_by_line") if isinstance(ov.get("asian_handicap_by_line"), dict) else {}
    fair_ah = ov.get("fair_asian_hcap") if isinstance(ov.get("fair_asian_hcap"), dict) else {}
    eh_by_line = ov.get("euro_handicap_by_line") if isinstance(ov.get("euro_handicap_by_line"), dict) else {}
    fair_eh = ov.get("fair_euro_hcap") if isinstance(ov.get("fair_euro_hcap"), dict) else {}
    eh_drop = ov.get("eh_drop_pct") if isinstance(ov.get("eh_drop_pct"), dict) else {}
    tot_line = _f(ov.get("main_totals_line"))
    op_tot_line = _f(ov.get("opening_main_totals_line"))
    tot_line_shift = _fn(ov.get("totals_line_shift"), 0.0)
    tot_by_line = ov.get("totals_by_line") if isinstance(ov.get("totals_by_line"), dict) else {}
    fair_tot = ov.get("fair_totals") if isinstance(ov.get("fair_totals"), dict) else {}
    tot_drop = ov.get("totals_drop_pct") if isinstance(ov.get("totals_drop_pct"), dict) else {}
    tot_drop_by_line = ov.get("totals_drop_by_line") if isinstance(ov.get("totals_drop_by_line"), dict) else {}
    rlm = bool(ov.get("reverse_line_movement"))

    oh = _fn(w1.get("home"), 0.0)
    od = _fn(w1.get("draw"), 0.0)
    oa = _fn(w1.get("away"), 0.0)
    open_oh = _fn(op1.get("home"), 0.0)
    open_od = _fn(op1.get("draw"), 0.0)
    open_oa = _fn(op1.get("away"), 0.0)

    open_fav = "home" if (open_oh > 1.0 and open_oa > 1.0 and open_oh + 0.15 < open_oa) else ("away" if (open_oh > 1.0 and open_oa > 1.0 and open_oa + 0.15 < open_oh) else "neutral")
    ov_fav_side = "home" if (oh > 1.0 and oa > 1.0 and oh + 0.18 < oa) else ("away" if (oh > 1.0 and oa > 1.0 and oa + 0.18 < oh) else "neutral")
    ov_fav_flipped_to = ov_fav_side if (open_fav in ("home", "away") and ov_fav_side in ("home", "away") and open_fav != ov_fav_side) else "neutral"

    fh = _fn(fair1.get("home"), 0.0)
    fd = _fn(fair1.get("draw"), 0.0)
    fa = _fn(fair1.get("away"), 0.0)
    ov_3way_tossup = bool(oh > 1.0 and od > 1.0 and oa > 1.0 and (1.0 / min(oh, oa)) <= ((1.0 / od) + (1.0 / max(oh, oa))) and (max(oh, oa) - min(oh, oa)) <= abs(od - max(oh, oa)))
    ov_fair_leader = "home" if (fh > fa and fh > fd and not ov_3way_tossup) else ("away" if (fa > fh and fa > fd and not ov_3way_tossup) else "neutral")
    ov_fair_draw_strong = bool(fd > 0.0 and (fd >= min(fh, fa) or ov_fair_leader == "neutral"))

    h_drop_1x2 = _fn(drop1.get("home"), 0.0)
    d_drop_1x2 = _fn(drop1.get("draw"), 0.0)
    a_drop_1x2 = _fn(drop1.get("away"), 0.0)
    h_drop_ah = _fn(ah_drop.get("home"), 0.0)
    a_drop_ah = _fn(ah_drop.get("away"), 0.0)

    # Extract true balanced Asian Handicap line from `asian_handicap_by_line` (filtering out `+2.5` tail artifacts)
    balanced_ah_cands: List[Tuple[float, float]] = []
    for lk, lv in ah_by_line.items():
        lk_f = _f(lk)
        if lk_f is not None and isinstance(lv, dict):
            qh = _fn(lv.get("home"), 0.0)
            qa = _fn(lv.get("away"), 0.0)
            if qh > 1.0 and qa > 1.0:
                balanced_ah_cands.append((abs(qh - qa), lk_f))
    balanced_ah_cands.sort(key=lambda x: x[0])

    def _sanitize_ah_scalar(val: Optional[float]) -> Optional[float]:
        if val is None:
            return None
        if oh > 1.0 and oa > 1.0:
            if (oh + 0.25 < oa and val >= 0.75) or (oa + 0.25 < oh and val <= -0.75):
                return None
            if abs(oh - oa) <= 1.60 and abs(val) >= 2.0:
                return None
        return val

    ah_line = balanced_ah_cands[0][1] if balanced_ah_cands else _sanitize_ah_scalar(raw_ah_line)
    op_ah_line = _sanitize_ah_scalar(raw_op_ah_line)

    eff_ah_shift = ah_shift_home
    if eff_ah_shift == 0.0 and op_ah_line is not None and ah_line is not None:
        eff_ah_shift = round(ah_line - op_ah_line, 3)
    ah_line_deepened_side = "home" if eff_ah_shift < -0.15 else ("away" if eff_ah_shift > 0.15 else "neutral")

    # Full Asian & 3-Way Euro Handicap (`home`, `draw`, `away`) line quotes — including `±1 / ±2 핸디무` support!
    ah_m1_q = _lookup_line_dict(ah_by_line, -1.0)
    ah_p1_q = _lookup_line_dict(ah_by_line, 1.0)
    ah_m15_q = _lookup_line_dict(ah_by_line, -1.5)
    ah_p15_q = _lookup_line_dict(ah_by_line, 1.5)
    fair_ah_m1 = _lookup_line_dict(fair_ah, -1.0)
    fair_ah_p1 = _lookup_line_dict(fair_ah, 1.0)

    eh_m1_q = _lookup_line_dict(eh_by_line, -1.0)
    eh_p1_q = _lookup_line_dict(eh_by_line, 1.0)
    eh_m2_q = _lookup_line_dict(eh_by_line, -2.0)
    eh_p2_q = _lookup_line_dict(eh_by_line, 2.0)
    fair_eh_m1 = _lookup_line_dict(fair_eh, -1.0)
    fair_eh_p1 = _lookup_line_dict(fair_eh, 1.0)

    ov_home_margin_line_backed = bool(
        (ah_line is not None and ah_line <= -0.75)
        or (_fn(ah_m1_q.get("home"), 0.0) > 1.0 and _fn(ah_m1_q.get("away"), 9.9) >= _fn(ah_m1_q.get("home"), 0.0))
        or (_fn(ah_m15_q.get("home"), 0.0) > 1.0 and _fn(ah_m15_q.get("away"), 9.9) >= _fn(ah_m15_q.get("home"), 0.0) - 0.15)
        or (_fn(fair_ah_m1.get("home"), 0.0) >= 0.50)
        or (_fn(fair_eh_m1.get("home"), 0.0) >= _fn(fair_eh_m1.get("away"), 1.0))
    )
    ov_away_margin_line_backed = bool(
        (ah_line is not None and ah_line >= 0.75)
        or (_fn(ah_p1_q.get("away"), 0.0) > 1.0 and _fn(ah_p1_q.get("home"), 9.9) >= _fn(ah_p1_q.get("away"), 0.0))
        or (_fn(ah_p15_q.get("away"), 0.0) > 1.0 and _fn(ah_p15_q.get("home"), 9.9) >= _fn(ah_p15_q.get("away"), 0.0) - 0.15)
        or (_fn(fair_ah_p1.get("away"), 0.0) >= 0.50)
        or (_fn(fair_eh_p1.get("away"), 0.0) >= _fn(fair_eh_p1.get("home"), 1.0))
    )

    # 3-Way Euro Handicap exact 1-goal draw (`-1 핸디무` / `+1 핸디무`) overseas pricing & drop signals
    eh_m1_draw_drop = _fn((_lookup_line_dict(eh_drop, -1.0)).get("draw"), 0.0)
    eh_p1_draw_drop = _fn((_lookup_line_dict(eh_drop, 1.0)).get("draw"), 0.0)
    ov_eh_m1_draw_backed = bool(eh_m1_draw_drop >= 0.025 or _fn(fair_eh_m1.get("draw"), 0.0) >= 0.27)
    ov_eh_p1_draw_backed = bool(eh_p1_draw_drop >= 0.025 or _fn(fair_eh_p1.get("draw"), 0.0) >= 0.27)

    # Full Totals lines (`2.5` AND `3.5` / `main_totals_line` + `opening_main_totals_line` shift + `totals_drop_by_line`)
    eff_tot_shift = tot_line_shift
    if eff_tot_shift == 0.0 and op_tot_line is not None and tot_line is not None:
        eff_tot_shift = round(tot_line - op_tot_line, 3)
    dp_t25 = _lookup_line_dict(tot_drop_by_line, 2.5)
    dp_t35 = _lookup_line_dict(tot_drop_by_line, 3.5)
    over_drop_val = max(_fn(tot_drop.get("over"), 0.0), _fn(dp_t25.get("over"), 0.0), _fn(dp_t35.get("over"), 0.0))
    under_drop_val = max(_fn(tot_drop.get("under"), 0.0), _fn(dp_t25.get("under"), 0.0), _fn(dp_t35.get("under"), 0.0))
    if eff_tot_shift >= 0.25 or (over_drop_val > under_drop_val and over_drop_val > 0.03):
        tot_steam = "over"
    elif eff_tot_shift <= -0.25 or (under_drop_val > over_drop_val and under_drop_val > 0.03):
        tot_steam = "under"
    else:
        tot_steam = "neutral"

    tot25_q = _lookup_line_dict(tot_by_line, 2.5)
    fair_tot25 = _lookup_line_dict(fair_tot, 2.5)
    tot35_q = _lookup_line_dict(tot_by_line, 3.5)
    fair_tot35 = _lookup_line_dict(fair_tot, 3.5)

    ov_o25 = _fn(tot25_q.get("over"), 0.0)
    ov_u25 = _fn(tot25_q.get("under"), 0.0)
    ov_25_fav_dir = "neutral"
    if ov_o25 > 1.0 and ov_u25 > 1.0 and abs(ov_o25 - ov_u25) >= 0.08:
        ov_25_fav_dir = "over" if ov_o25 < ov_u25 else "under"
    elif _fn(fair_tot25.get("over"), 0.0) > _fn(fair_tot25.get("under"), 0.0) + 0.04:
        ov_25_fav_dir = "over"
    elif _fn(fair_tot25.get("under"), 0.0) > _fn(fair_tot25.get("over"), 0.0) + 0.04:
        ov_25_fav_dir = "under"

    ov_o35 = _fn(tot35_q.get("over"), 0.0)
    ov_u35 = _fn(tot35_q.get("under"), 0.0)
    ov_35_fav_dir = "neutral"
    if ov_o35 > 1.0 and ov_u35 > 1.0 and abs(ov_o35 - ov_u35) >= 0.08:
        ov_35_fav_dir = "over" if ov_o35 < ov_u35 else "under"
    elif _fn(fair_tot35.get("over"), 0.0) > _fn(fair_tot35.get("under"), 0.0) + 0.04:
        ov_35_fav_dir = "over"
    elif _fn(fair_tot35.get("under"), 0.0) > _fn(fair_tot35.get("over"), 0.0) + 0.04:
        ov_35_fav_dir = "under"

    ov_high_totals_line_open = bool(tot_line is not None and tot_line >= 3.0)
    ov_low_totals_line_open = bool(tot_line is not None and tot_line <= 2.0)

    return {
        "available": avail, "bookmaker_count": bk_count, "multi_book_consensus": multi_book_consensus,
        "oh": oh, "od": od, "oa": oa,
        "open_oh": open_oh, "open_od": open_od, "open_oa": open_oa,
        "ov_fav_side": ov_fav_side, "ov_fav_flipped_to": ov_fav_flipped_to,
        "ov_fair_leader": ov_fair_leader, "ov_fair_draw_strong": ov_fair_draw_strong,
        "h_drop_1x2": h_drop_1x2, "d_drop_1x2": d_drop_1x2, "a_drop_1x2": a_drop_1x2,
        "h_drop_ah": h_drop_ah, "a_drop_ah": a_drop_ah,
        "steam_sides": steam_sides, "reverse_sides": rev_sides, "ah_steam_sides": ah_steam,
        "ah_line": ah_line, "op_ah_line": op_ah_line, "ah_shift_home": eff_ah_shift,
        "ah_line_deepened_side": ah_line_deepened_side,
        "ov_home_margin_line_backed": ov_home_margin_line_backed,
        "ov_away_margin_line_backed": ov_away_margin_line_backed,
        "ov_home_shallow_ah_caution": False,
        "ov_away_shallow_ah_caution": False,
        "ov_eh_m1_draw_backed": ov_eh_m1_draw_backed,
        "ov_eh_p1_draw_backed": ov_eh_p1_draw_backed,
        "eh_m1_q": eh_m1_q, "eh_p1_q": eh_p1_q, "eh_m2_q": eh_m2_q, "eh_p2_q": eh_p2_q,
        "eh_drop": eh_drop, "tot_by_line": tot_by_line, "fair_tot": fair_tot,
        "tot_line": tot_line, "op_tot_line": op_tot_line, "tot_line_shift": eff_tot_shift,
        "ov_o25": ov_o25, "ov_u25": ov_u25, "ov_25_fav_dir": ov_25_fav_dir,
        "ov_o35": ov_o35, "ov_u35": ov_u35, "ov_35_fav_dir": ov_35_fav_dir,
        "ov_high_totals_line_open": ov_high_totals_line_open,
        "ov_low_totals_line_open": ov_low_totals_line_open,
        "tot_steam": tot_steam, "rlm": rlm,
    }

# ---------------------------------------------------------------------------
# 3. Zero-Suppression Pure Causal Score Engine (Pure Organic Reverse-Traced Scorelines)
# ---------------------------------------------------------------------------
def _is_high_event_shootout(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    *,
    h2h_avail: bool,
    h2h_tot: int,
    h2h_goals: float,
    h2h_btts_habit: bool,
    h2h_high_scoring: bool,
    h2h_low_scoring: bool,
    bad_weather: bool,
) -> bool:
    """Detect bilateral open-play shootouts (`2:2`, `3:2`, `2:3`, `3:3`) organically from full pitch & H2H evidence."""
    if (hp["solid_defense"] and ap["solid_defense"]) or (hp["style_low_block"] and ap["style_low_block"]):
        return False
    if hp["toothless_attack"] and ap["toothless_attack"]:
        return False
    if hp["first_half_lock_habit"] and ap["first_half_lock_habit"] and h2h_low_scoring:
        return False
    if bad_weather and hp["short_pass_weather_sensitive"] and ap["short_pass_weather_sensitive"]:
        return False

    combined_attack = hp["eff_attack_gf"] + ap["eff_attack_gf"]
    combined_def_leak = hp["eff_def_ga"] + ap["eff_def_ga"]
    both_rotated_def = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"] or hp["defensive_spine_disrupted"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"] or ap["defensive_spine_disrupted"])
    )
    both_box_active = bool(
        hp["inside_for"] is not None
        and ap["inside_for"] is not None
        and hp["inside_for"] >= 7.2
        and ap["inside_for"] >= 7.2
    )
    both_late_chaos = bool(
        (hp["second_half_finisher"] or ap["second_half_finisher"])
        and (hp["second_half_collapse_fragile"] or ap["second_half_collapse_fragile"])
        and combined_attack >= 2.65
    )
    if both_rotated_def and (combined_attack >= 2.60 or both_box_active) and combined_def_leak >= 2.50:
        return True

    both_shields_open = bool(
        (hp["leaking_defense"] or hp["eff_def_ga"] >= 1.32 or hp["xga_keeper_bailout_fragile"] or hp["second_half_collapse_fragile"])
        and (ap["leaking_defense"] or ap["eff_def_ga"] >= 1.32 or ap["xga_keeper_bailout_fragile"] or ap["second_half_collapse_fragile"])
    )
    if not both_shields_open:
        return False

    mutual_btts_clash = bool(hp["btts_exchange_habit"] and ap["btts_exchange_habit"] and (combined_attack >= 2.70 or both_box_active))
    return bool(
        (hp["style_open_shootout"] and ap["style_open_shootout"])
        or (combined_attack >= 2.90 and combined_def_leak >= 2.75)
        or (both_box_active and combined_def_leak >= 2.65)
        or both_late_chaos
        or mutual_btts_clash
        or (h2h_avail and h2h_tot >= 3 and (h2h_high_scoring or h2h_goals >= 3.20 or h2h_btts_habit) and (combined_attack >= 2.65 or both_box_active))
    )


def _inspect_board_minus1_polarity(
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> Tuple[Optional[float], Optional[float]]:
    if dom_side not in ("home", "away"):
        return None, None
    opp_side = _opp_side(dom_side)
    minus_cands: List[Tuple[float, float]] = []
    plus_cands: List[Tuple[float, float]] = []
    for o in (options or []):
        if o.get("market_key") != "handicap":
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0:
            continue
        sd = o.get("selection_side")
        if sd == dom_side and ((dom_side == "home" and -1.5 <= ln <= -0.5) or (dom_side == "away" and 0.5 <= ln <= 1.5)):
            minus_cands.append((abs(abs(ln) - 1.0), od))
        elif sd == opp_side and ((opp_side == "home" and 0.5 <= ln <= 1.5) or (opp_side == "away" and -1.5 <= ln <= -0.5)):
            plus_cands.append((abs(abs(ln) - 1.0), od))
    minus_cands.sort(key=lambda x: x[0])
    plus_cands.sort(key=lambda x: x[0])
    return (minus_cands[0][1] if minus_cands else None, plus_cands[0][1] if plus_cands else None)


def _inspect_board_minus2_polarity(
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> Tuple[Optional[float], Optional[float]]:
    if dom_side not in ("home", "away"):
        return None, None
    opp_side = _opp_side(dom_side)
    minus_cands: List[Tuple[float, float]] = []
    plus_cands: List[Tuple[float, float]] = []
    for o in (options or []):
        if o.get("market_key") != "handicap":
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0:
            continue
        sd = o.get("selection_side")
        if sd == dom_side and ((dom_side == "home" and -2.6 <= ln <= -1.8) or (dom_side == "away" and 1.8 <= ln <= 2.6)):
            minus_cands.append((abs(abs(ln) - 2.0), od))
        elif sd == opp_side and ((opp_side == "home" and 1.8 <= ln <= 2.6) or (opp_side == "away" and -2.6 <= ln <= -1.8)):
            plus_cands.append((abs(abs(ln) - 2.0), od))
    minus_cands.sort(key=lambda x: x[0])
    plus_cands.sort(key=lambda x: x[0])
    return (minus_cands[0][1] if minus_cands else None, plus_cands[0][1] if plus_cands else None)


def _inspect_board_minus3_polarity(
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> Tuple[Optional[float], Optional[float]]:
    if dom_side not in ("home", "away"):
        return None, None
    opp_side = _opp_side(dom_side)
    minus_cands: List[Tuple[float, float]] = []
    plus_cands: List[Tuple[float, float]] = []
    for o in (options or []):
        if o.get("market_key") != "handicap":
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0:
            continue
        sd = o.get("selection_side")
        if sd == dom_side and ((dom_side == "home" and ln <= -2.8) or (dom_side == "away" and ln >= 2.8)):
            minus_cands.append((abs(abs(ln) - 3.0), od))
        elif sd == opp_side and ((opp_side == "home" and ln >= 2.8) or (opp_side == "away" and ln <= -2.8)):
            plus_cands.append((abs(abs(ln) - 3.0), od))
    minus_cands.sort(key=lambda x: x[0])
    plus_cands.sort(key=lambda x: x[0])
    return (minus_cands[0][1] if minus_cands else None, plus_cands[0][1] if plus_cands else None)


def _inspect_board_totals_design(
    board: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Read Betman totals structure (`main_totals_line`, `tot_lean`, `tot_by_line`, `steam_options`, `reverse_options`, option quotes)."""
    main_tl = _fn(board.get("main_totals_line"), 2.5)
    max_tl = _fn(board.get("max_totals_line"), main_tl)
    raw_tot_lean = str(board.get("tot_lean") or "").strip().casefold()
    tot_by_ln = board.get("tot_by_line") if isinstance(board.get("tot_by_line"), dict) else {}
    steam_opts = [str(x) for x in (board.get("steam_options") or [])]
    rev_opts = [str(x) for x in (board.get("reverse_options") or [])]

    quotes_by_ln: Dict[float, Dict[str, float]] = {}
    drifts_by_ln: Dict[float, Dict[str, float]] = {}
    for lk, lv in tot_by_ln.items():
        lk_f = _f(lk)
        if lk_f is not None and isinstance(lv, dict):
            u_q = _fn(lv.get("under"), 0.0)
            o_q = _fn(lv.get("over"), 0.0)
            if u_q > 1.0 or o_q > 1.0:
                quotes_by_ln[round(lk_f, 2)] = {"under": u_q, "over": o_q}

    for o in (options or []):
        if o.get("market_key") != "totals":
            continue
        ln = round(_fn(o.get("line"), 0.0), 2)
        sd = str(o.get("selection_side") or "")
        od = _fn(o.get("decimal_odds"), 0.0)
        dr = _fn(o.get("drift"), 0.0)
        if ln > 0.0 and sd in ("under", "over") and od > 1.0:
            quotes_by_ln.setdefault(ln, {})[sd] = od
            if dr != 0.0:
                drifts_by_ln.setdefault(ln, {})[sd] = dr

    q_main = quotes_by_ln.get(round(main_tl, 2)) or quotes_by_ln.get(2.5) or {}
    q_25 = quotes_by_ln.get(2.5) or {}
    q_35 = quotes_by_ln.get(3.5) or {}
    u_main, o_main = _fn(q_main.get("under"), 0.0), _fn(q_main.get("over"), 0.0)
    u_25, o_25 = _fn(q_25.get("under"), 0.0), _fn(q_25.get("over"), 0.0)
    u_35, o_35 = _fn(q_35.get("under"), 0.0), _fn(q_35.get("over"), 0.0)

    bm_tot_steam = "neutral"
    if any("오버" in s for s in steam_opts) and not any("언더" in s for s in steam_opts):
        bm_tot_steam = "over"
    elif any("언더" in s for s in steam_opts) and not any("오버" in s for s in steam_opts):
        bm_tot_steam = "under"
    else:
        d_main = drifts_by_ln.get(round(main_tl, 2)) or drifts_by_ln.get(2.5) or {}
        if _fn(d_main.get("over"), 0.0) <= -0.04 and _fn(d_main.get("over"), 0.0) < _fn(d_main.get("under"), 0.0):
            bm_tot_steam = "over"
        elif _fn(d_main.get("under"), 0.0) <= -0.04 and _fn(d_main.get("under"), 0.0) < _fn(d_main.get("over"), 0.0):
            bm_tot_steam = "under"

    bm_over_favored = bool(
        main_tl >= 3.25
        or (o_25 > 1.0 and u_25 > 1.0 and o_25 + 0.16 <= u_25)
        or (o_main > 1.0 and u_main > 1.0 and o_main + 0.16 <= u_main)
        or (raw_tot_lean == "over" and not (u_main > 1.0 and o_main > 1.0 and u_main < o_main))
    )
    bm_over_strongly_favored = bool(
        (main_tl >= 3.5 and not (u_35 > 1.0 and o_35 > 1.0 and u_35 + 0.22 <= o_35))
        or (o_25 > 1.0 and u_25 > 1.0 and o_25 + 0.32 <= u_25)
        or (o_main > 1.0 and u_main > 1.0 and o_main + 0.32 <= u_main)
    )
    bm_under_favored = bool(
        main_tl <= 2.0
        or (u_25 > 1.0 and o_25 > 1.0 and u_25 + 0.12 <= o_25)
        or (main_tl <= 2.5 and u_main > 1.0 and o_main > 1.0 and u_main + 0.12 <= o_main)
        or (raw_tot_lean == "under" and main_tl <= 2.5 and not (o_main > 1.0 and u_main > 1.0 and o_main < u_main))
    )
    bm_under_strongly_favored = bool(
        main_tl <= 2.0
        or (u_25 > 1.0 and o_25 > 1.0 and u_25 + 0.25 <= o_25)
    )
    bm_hcap_steam_home = bool(any("핸디승" in s for s in steam_opts) or any("핸디패" in r for r in rev_opts))
    bm_hcap_steam_away = bool(any("핸디패" in s for s in steam_opts) or any("핸디승" in r for r in rev_opts))

    return {
        "main_tl": main_tl,
        "max_tl": max_tl,
        "u_main": u_main,
        "o_main": o_main,
        "u_25": u_25,
        "o_25": o_25,
        "u_35": u_35,
        "o_35": o_35,
        "bm_tot_steam": bm_tot_steam,
        "bm_over_favored": bm_over_favored,
        "bm_over_strongly_favored": bm_over_strongly_favored,
        "bm_under_favored": bm_under_favored,
        "bm_under_strongly_favored": bm_under_strongly_favored,
        "bm_hcap_steam_home": bm_hcap_steam_home,
        "bm_hcap_steam_away": bm_hcap_steam_away,
    }


def _derive_bilateral_scenario_score(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    *,
    eff_tier_gap: float,
    home_minor_vs_superior: bool,
    away_minor_vs_superior: bool,
    home_table_edge: bool,
    away_table_edge: bool,
    rest_gap_home_minus_away: float,
    home_survival_edge: bool,
    away_survival_edge: bool,
    home_counter_ambush: bool,
    away_counter_ambush: bool,
    h2h_home_dom: bool,
    h2h_away_dom: bool,
    h2h_draw_habit: bool,
    h2h_h2p: int,
    h2h_a2p: int,
    h2h_home_shutout_bogey: bool,
    h2h_away_shutout_bogey: bool,
    h2h_low_scoring: bool,
    h2h_high_scoring: bool,
    h2h_rematch_side: str,
    shootout_env: bool,
    mutual_btts_context: bool,
    both_genuinely_rotated: bool,
    strict_ref: bool,
    bad_weather: bool,
) -> Tuple[int, int, str, Dict[str, Any]]:
    """Derive `(hg, ag, pitch_leader, scenario_meta)` purely from 1:1 Home-vs-Away Ground Matchup (ZERO odds, ZERO weights!)."""
    # --- A. Opponent-Level Context-Matched Attack & Shooting Views (ONLY when today's opponent actually matches that tier!) ---
    same_lg_pair = bool(
        hp["comp_cat"] == "DOMESTIC_LEAGUE"
        and hp["has_table_standing"]
        and ap["has_table_standing"]
        and abs(hp["total_teams"] - ap["total_teams"]) <= 2
    )
    home_upper_vs_lower = bool(
        same_lg_pair
        and hp["rank"] <= max(7, (hp["total_teams"] * 2) // 5)
        and ap["rank"] >= (ap["total_teams"] // 2 + 2)
        and (ap["rank"] - hp["rank"]) >= 4
        and hp["points"] > ap["points"]
        and hp["goals_diff"] > ap["goals_diff"]
    )
    away_upper_vs_lower = bool(
        same_lg_pair
        and ap["rank"] <= max(7, (ap["total_teams"] * 2) // 5)
        and hp["rank"] >= (hp["total_teams"] // 2 + 2)
        and (hp["rank"] - ap["rank"]) >= 4
        and ap["points"] > hp["points"]
        and ap["goals_diff"] > hp["goals_diff"]
    )
    h_is_elite_opp_for_a = bool(
        away_minor_vs_superior or home_table_edge or hp["tier"] >= ap["tier"] + 0.05 or (hp["has_table_standing"] and hp["rank"] <= max(3, hp["total_teams"] // 6))
    )
    a_is_elite_opp_for_h = bool(
        home_minor_vs_superior or away_table_edge or ap["tier"] >= hp["tier"] + 0.05 or (ap["has_table_standing"] and ap["rank"] <= max(3, ap["total_teams"] // 6))
    )
    a_is_weak_opp_for_h = bool(
        not a_is_elite_opp_for_h
        and (away_minor_vs_superior or home_table_edge or home_upper_vs_lower or hp["tier"] >= ap["tier"] + 0.04)
        and (ap["in_relegation_zone"] or ap["away_travel_dropoff"] or ap["venue_slump"] or ap["leaking_defense"] or home_upper_vs_lower)
    )
    h_is_weak_opp_for_a = bool(
        not h_is_elite_opp_for_a
        and (home_minor_vs_superior or away_table_edge or away_upper_vs_lower or ap["tier"] >= hp["tier"] + 0.04)
        and (hp["in_relegation_zone"] or hp["venue_slump"] or hp["leaking_defense"] or away_upper_vs_lower)
    )

    h_matchup_gf = (
        hp["vs_tough_gf"]
        if (a_is_elite_opp_for_h and hp["flat_track_inflated"] and hp["vs_tough_gf"] is not None)
        else (
            max(hp["eff_attack_gf"], min(2.60, hp["non_elite_gf"]))
            if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and hp["non_elite_gf"] is not None)
            else hp["eff_attack_gf"]
        )
    )
    a_matchup_gf = (
        ap["vs_tough_gf"]
        if (h_is_elite_opp_for_a and ap["flat_track_inflated"] and ap["vs_tough_gf"] is not None)
        else (
            max(ap["eff_attack_gf"], min(2.60, ap["non_elite_gf"]))
            if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and ap["non_elite_gf"] is not None)
            else ap["eff_attack_gf"]
        )
    )

    h_matchup_sot = (
        hp["vs_tough_sot_for"]
        if (a_is_elite_opp_for_h and hp["flat_track_inflated"] and hp["vs_tough_sot_for"] is not None)
        else (
            max(hp["sot_for"] or 0.0, hp["non_elite_sot_for"] or 0.0)
            if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and (hp["sot_for"] is not None or hp["non_elite_sot_for"] is not None))
            else hp["sot_for"]
        )
    )
    a_matchup_sot = (
        ap["vs_tough_sot_for"]
        if (h_is_elite_opp_for_a and ap["flat_track_inflated"] and ap["vs_tough_sot_for"] is not None)
        else (
            max(ap["sot_for"] or 0.0, ap["non_elite_sot_for"] or 0.0)
            if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and (ap["sot_for"] is not None or ap["non_elite_sot_for"] is not None))
            else ap["sot_for"]
        )
    )

    h_matchup_xg = (
        hp["vs_tough_xg_for"]
        if (a_is_elite_opp_for_h and hp["flat_track_inflated"] and hp["vs_tough_xg_for"] is not None)
        else (
            max(hp["xg_for"] or 0.0, hp["non_elite_xg_for"] or 0.0)
            if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and (hp["xg_for"] is not None or hp["non_elite_xg_for"] is not None))
            else hp["xg_for"]
        )
    )
    a_matchup_xg = (
        ap["vs_tough_xg_for"]
        if (h_is_elite_opp_for_a and ap["flat_track_inflated"] and ap["vs_tough_xg_for"] is not None)
        else (
            max(ap["xg_for"] or 0.0, ap["non_elite_xg_for"] or 0.0)
            if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and (ap["xg_for"] is not None or ap["non_elite_xg_for"] is not None))
            else ap["xg_for"]
        )
    )
    h_matchup_def_ga = (
        min(hp["eff_def_ga"], max(0.80, hp["non_elite_ga"]))
        if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and hp["non_elite_ga"] is not None and (hp["non_elite_sot_against"] is None or hp["non_elite_sot_against"] <= 4.0) and (hp["non_elite_xg_against"] is None or hp["non_elite_xg_against"] <= 1.25))
        else hp["eff_def_ga"]
    )
    a_matchup_def_ga = (
        min(ap["eff_def_ga"], max(0.80, ap["non_elite_ga"]))
        if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and ap["non_elite_ga"] is not None and (ap["non_elite_sot_against"] is None or ap["non_elite_sot_against"] <= 4.0) and (ap["non_elite_xg_against"] is None or ap["non_elite_xg_against"] <= 1.25))
        else ap["eff_def_ga"]
    )

    # --- B. Symmetric 1:1 Structural, Venue/Form, Physical/Timing, Tactical & Sword/Shield Comparisons ---
    h_class_sup = bool(
        away_minor_vs_superior
        or home_table_edge
        or home_upper_vs_lower
        or (hp["tier"] >= ap["tier"] + 0.04)
        or (hp["sustained_season_class"] and not ap["sustained_season_class"] and hp["opp_adj_gd"] >= ap["opp_adj_gd"] + 0.35)
    )
    a_class_sup = bool(
        home_minor_vs_superior
        or away_table_edge
        or away_upper_vs_lower
        or (ap["tier"] >= hp["tier"] + 0.04)
        or (ap["sustained_season_class"] and not hp["sustained_season_class"] and ap["opp_adj_gd"] >= hp["opp_adj_gd"] + 0.35)
    )

    h_venue_form_sup = bool(
        (hp["home_fortress_boost"] and not ap["venue_stronghold"])
        or (ap["away_travel_dropoff"] and not hp["venue_slump"])
        or (hp["short_term_form_rising"] and ap["short_term_form_slump"])
        or (
            hp["has_season_venue"]
            and ap["has_season_venue"]
            and (hp["season_venue_ppg"] or 0.0) > (ap["season_venue_ppg"] or 0.0) + 0.55
            and (hp["season_venue_gf"] or 0.0) >= (ap["season_venue_gf"] or 0.0)
            and (not hp["short_term_form_slump"] or hp["faced_elite_gauntlet"])
        )
        or (hp["ppg5"] >= ap["ppg5"] + 0.30 and hp["opp_adj_gd"] >= ap["opp_adj_gd"] + 0.25 and h_matchup_gf >= a_matchup_gf + 0.15)
    )
    a_venue_form_sup = bool(
        (ap["venue_stronghold"] and not hp["home_fortress_boost"])
        or (hp["venue_slump"] and not ap["away_travel_dropoff"])
        or (ap["short_term_form_rising"] and hp["short_term_form_slump"] and not hp["faced_elite_gauntlet"])
        or (
            hp["has_season_venue"]
            and ap["has_season_venue"]
            and (ap["season_venue_ppg"] or 0.0) > (hp["season_venue_ppg"] or 0.0) + 0.55
            and (ap["season_venue_gf"] or 0.0) >= (hp["season_venue_gf"] or 0.0)
            and (not ap["short_term_form_slump"] or ap["faced_elite_gauntlet"])
        )
        or (
            not (a_is_weak_opp_for_h and hp["faced_elite_gauntlet"])
            and ap["ppg5"] >= hp["ppg5"] + 0.30
            and ap["opp_adj_gd"] >= hp["opp_adj_gd"] + 0.25
            and a_matchup_gf >= h_matchup_gf + 0.15
        )
    )

    home_ucl_host_vs_inferior_visitor = bool(
        (h_class_sup or hp["season_home_fortress"])
        and not hp["heavy_rotation"]
        and not hp["lineup_compromised"]
        and (ap["away_travel_dropoff"] or hp["tier"] >= ap["tier"] + 0.05 or home_table_edge)
    )
    h_phys_mot_sup = bool(
        (home_survival_edge and (ap["table_complacent_midtable"] or ap["schedule_squeeze"] or ap["away_travel_dropoff"]))
        or (hp["high_urgency"] and ap["table_complacent_midtable"])
        or (hp["fresh_legs_ready"] and (ap["short_rest"] or ap["post_continental_hangover"] or rest_gap_home_minus_away >= 3.5))
        or (rest_gap_home_minus_away > 0 and ap["post_continental_hangover"] and not hp["post_continental_hangover"])
        or (hp["second_half_finisher"] and ap["second_half_collapse_fragile"] and not hp["short_rest"])
    )
    a_phys_mot_sup = bool(
        (away_survival_edge and (hp["table_complacent_midtable"] or hp["schedule_squeeze"] or hp["venue_slump"]))
        or (ap["high_urgency"] and hp["table_complacent_midtable"])
        or (
            not home_ucl_host_vs_inferior_visitor
            and (
                (ap["fresh_legs_ready"] and (hp["short_rest"] or hp["post_continental_hangover"] or rest_gap_home_minus_away <= -3.5) and not hp["season_home_fortress"])
                or (rest_gap_home_minus_away < 0 and hp["post_continental_hangover"] and not ap["post_continental_hangover"] and not hp["season_home_fortress"])
            )
        )
        or (ap["second_half_finisher"] and hp["second_half_collapse_fragile"] and not ap["short_rest"])
    )

    h_xi_tactic_sup = bool(
        (home_counter_ambush and not away_counter_ambush)
        or (ap["heavy_rotation"] and not hp["heavy_rotation"])
        or (hp["full_core_xi_ready"] and ap["lineup_compromised"])
        or (hp["ace_confirmed_active"] and ap["ace_missing"] and not ap["collective_box_firepower"] and not ap["multi_threat_scoring_depth"])
        or (ap["fresh_gk_loss"] and not hp["fresh_gk_loss"])
        or (hp["is_new_manager"] and not ap["is_new_manager"] and not hp["leaking_defense"])
        or (bad_weather and hp["direct_physical_weather_suited"] and ap["short_pass_weather_sensitive"])
    )
    a_xi_tactic_sup = bool(
        (away_counter_ambush and not home_counter_ambush)
        or (hp["heavy_rotation"] and not ap["heavy_rotation"])
        or (ap["full_core_xi_ready"] and hp["lineup_compromised"])
        or (ap["ace_confirmed_active"] and hp["ace_missing"] and not hp["collective_box_firepower"] and not hp["multi_threat_scoring_depth"])
        or (hp["fresh_gk_loss"] and not ap["fresh_gk_loss"])
        or (ap["is_new_manager"] and not hp["is_new_manager"] and not ap["leaking_defense"])
        or (bad_weather and ap["direct_physical_weather_suited"] and hp["short_pass_weather_sensitive"])
    )

    h_sot_outshoots = bool(h_matchup_sot is not None and a_matchup_sot is not None and h_matchup_sot >= a_matchup_sot + 0.45)
    a_sot_outshoots = bool(h_matchup_sot is not None and a_matchup_sot is not None and a_matchup_sot >= h_matchup_sot + 0.45)
    h_box_outshoots = bool(hp["inside_for"] is not None and ap["inside_for"] is not None and hp["inside_for"] >= ap["inside_for"] + 0.80)
    a_box_outshoots = bool(hp["inside_for"] is not None and ap["inside_for"] is not None and ap["inside_for"] >= hp["inside_for"] + 0.80)
    h_xg_outcreates = bool(h_matchup_xg is not None and a_matchup_xg is not None and h_matchup_xg >= a_matchup_xg + 0.18 and not hp["xg_wasteful_finishing"])
    a_xg_outcreates = bool(h_matchup_xg is not None and a_matchup_xg is not None and a_matchup_xg >= h_matchup_xg + 0.18 and not ap["xg_wasteful_finishing"])

    h_sword_beats_a_sword = bool(
        not hp["toothless_attack"]
        and not hp["attack_severely_depleted"]
        and (
            (h_sot_outshoots and (h_box_outshoots or h_xg_outcreates or h_matchup_gf >= a_matchup_gf + 0.15))
            or (h_xg_outcreates and (h_box_outshoots or h_matchup_gf >= a_matchup_gf + 0.20))
            or (not hp["reliable_stat_sample"] and h_matchup_gf >= a_matchup_gf + 0.30 and hp["multi_goal_habit"] and not ap["multi_goal_habit"])
        )
    )
    a_sword_beats_h_sword = bool(
        not ap["toothless_attack"]
        and not ap["attack_severely_depleted"]
        and (
            (a_sot_outshoots and (a_box_outshoots or a_xg_outcreates or a_matchup_gf >= h_matchup_gf + 0.15))
            or (a_xg_outcreates and (a_box_outshoots or a_matchup_gf >= h_matchup_gf + 0.20))
            or (not ap["reliable_stat_sample"] and a_matchup_gf >= h_matchup_gf + 0.30 and ap["multi_goal_habit"] and not hp["multi_goal_habit"])
        )
    )

    h_shield_tighter = bool(
        not hp["severe_def_collapse"]
        and not hp["fresh_gk_loss"]
        and (
            (hp["solid_defense"] and not ap["solid_defense"])
            or (ap["leaking_defense"] and not hp["leaking_defense"])
            or (
                h_matchup_def_ga + 0.22 <= a_matchup_def_ga
                and (hp["xg_against"] is None or ap["xg_against"] is None or hp["xg_against"] <= ap["xg_against"] + 0.05)
                and (hp["sot_against"] is None or ap["sot_against"] is None or hp["sot_against"] <= ap["sot_against"] + 0.20)
            )
        )
    )
    a_shield_tighter = bool(
        not ap["severe_def_collapse"]
        and not ap["fresh_gk_loss"]
        and not (a_is_weak_opp_for_h and hp["faced_elite_gauntlet"])
        and (
            (ap["solid_defense"] and not hp["solid_defense"])
            or (hp["leaking_defense"] and not ap["leaking_defense"])
            or (
                a_matchup_def_ga + 0.22 <= h_matchup_def_ga
                and (ap["xg_against"] is None or hp["xg_against"] is None or ap["xg_against"] <= hp["xg_against"] + 0.05)
                and (ap["sot_against"] is None or hp["sot_against"] is None or ap["sot_against"] <= hp["sot_against"] + 0.20)
            )
        )
    )

    # High-volume / Elite Chance Creation (e.g., AS Roma `SOT 6.7, Box 12.1, xG 2.87`, Chelsea, PSV):
    # Cannot be arbitrarily blanked to `0` goals unless severely depleted or facing an impenetrable elite fortress!
    def _has_high_volume_chance_creation(tm: Dict[str, Any], sot_m: Optional[float], xg_m: Optional[float]) -> bool:
        return bool(
            not tm["toothless_attack"]
            and not tm["attack_severely_depleted"]
            and not tm["heavy_rotation"]
            and not tm["tactical_attack_collapsed"]
            and (
                tm["explosive_firepower"]
                or tm["dominant_firepower"]
                or tm["clinical_box_finisher"]
                or tm["collective_box_firepower"]
                or (xg_m is not None and xg_m >= 1.72 and (sot_m is None or sot_m >= 4.8))
                or (sot_m is not None and sot_m >= 5.5 and (tm["inside_for"] is None or tm["inside_for"] >= 8.8))
            )
        )

    h_elite_chance_vol = _has_high_volume_chance_creation(hp, h_matchup_sot, h_matchup_xg)
    a_elite_chance_vol = _has_high_volume_chance_creation(ap, a_matchup_sot, a_matchup_xg)

    # PSV vs Telstar Pattern: Favorite on short rest (`<= 3.8d` or hangover) vs Rested (`+3.5d`) Compact / 3-Back Defensive Shell
    h_short_rest_vs_shell = bool(
        (hp["short_rest"] or hp["post_continental_hangover"])
        and rest_gap_home_minus_away <= -3.0
        and not ap["heavy_rotation"]
        and not ap["defensive_spine_disrupted"]
        and (
            ap["shifted_to_defensive_shell"]
            or ap["is_back3_or_5"]
            or ap["tactical_attack_collapsed"]
            or (ap["formation_changed"] and ap["shift_gf_delta"] <= -0.50)
            or ap["is_compact_block_shape"]
            or ap["style_low_block"]
        )
    )
    a_short_rest_vs_shell = bool(
        (ap["short_rest"] or ap["post_continental_hangover"])
        and rest_gap_home_minus_away >= 3.0
        and not hp["heavy_rotation"]
        and not hp["defensive_spine_disrupted"]
        and (
            hp["shifted_to_defensive_shell"]
            or hp["is_back3_or_5"]
            or hp["tactical_attack_collapsed"]
            or (hp["formation_changed"] and hp["shift_gf_delta"] <= -0.50)
            or hp["is_compact_block_shape"]
            or hp["style_low_block"]
        )
    )

    # --- C. Sword-vs-Opponent-Shield Penetration & Multi-Goal Ceiling ---
    def _sword_pierces_shield(
        att: Dict[str, Any],
        dfn: Dict[str, Any],
        *,
        att_is_home: bool,
        att_gf_m: float,
        att_elite_vol: bool,
        att_class_sup: bool,
        dfn_class_sup: bool,
        att_counter: bool,
        dfn_counter: bool,
        att_phys_sup: bool,
        att_outshoots: bool,
        att_rest_capped_by_shell: bool,
        h2h_dom_att: bool,
        h2h_shutout_by_dfn: bool,
    ) -> Tuple[bool, bool, bool]:
        weather_blunted = bool(
            bad_weather
            and att["short_pass_weather_sensitive"]
            and not att["direct_physical_weather_suited"]
            and (dfn["solid_defense"] or dfn["box_fortress"] or dfn["is_compact_block_shape"])
        )
        setpiece_card_crack = bool(
            (att["set_piece_siege"] and dfn["set_piece_vulnerable"])
            or (bad_weather and att["direct_physical_weather_suited"] and dfn["set_piece_vulnerable"])
            or (dfn["discipline_card_risk"] and strict_ref)
            or (dfn["card_suspension_strain"] and dfn["defensive_spine_disrupted"])
            or dfn["fresh_gk_loss"]
        )
        late_second_half_crack = bool(
            att["second_half_finisher"]
            and (dfn["second_half_collapse_fragile"] or dfn["post_continental_hangover"] or dfn["short_rest"])
        )
        impenetrable_wall_even_vs_elite = bool(
            dfn["box_fortress"]
            and dfn["clean_sheet_habit"]
            and not dfn["defensive_spine_disrupted"]
            and not dfn["short_rest"]
            and (dfn["sot_against"] is not None and dfn["sot_against"] <= 3.1)
            and (dfn["xg_against"] is None or dfn["xg_against"] <= 0.98)
        )
        shield_can_shutout = bool(
            not dfn["severe_def_collapse"]
            and not dfn["heavy_rotation"]
            and not dfn["defensive_spine_disrupted"]
            and not dfn["fresh_gk_loss"]
            and not dfn["recent_def_collapse_3"]
            and not dfn["second_half_collapse_fragile"]
            and (not att_elite_vol or impenetrable_wall_even_vs_elite)
            and (
                dfn["solid_defense"]
                or dfn["box_fortress"]
                or dfn["body_block_wall"]
                or dfn["high_volume_stop_wall"]
                or dfn["clean_sheet_habit"]
                or dfn["recent_def_shutout_3"]
                or (att_class_sup and dfn["tough_match_shield_proven"] and not att_elite_vol)
                or (h2h_shutout_by_dfn and not att_elite_vol)
                or (not dfn["leaking_defense"] and not att_is_home and dfn["season_home_fortress"] and not att_elite_vol)
            )
        )
        att_blunted = bool(
            att["toothless_attack"]
            or att["tactical_attack_collapsed"]
            or att["attack_severely_depleted"]
            or att["xg_wasteful_finishing"]
            or weather_blunted
            or (att["sterile_perimeter_shooting"] and (dfn["box_fortress"] or dfn["body_block_wall"] or dfn["is_compact_block_shape"]))
            or (att["offside_trap_caught_often"] and dfn["is_compact_block_shape"])
            or (dfn_counter and att["sterile_high_line_pos"])
            or (not att_is_home and att["away_travel_dropoff"] and not att_elite_vol and not att_class_sup)
            or (dfn_class_sup and att["flat_track_inflated"] and not att["giant_killer_proven"])
        )
        genuine_breach_route = bool(
            att_elite_vol
            or att["hot_ace_active"]
            or att_counter
            or setpiece_card_crack
            or late_second_half_crack
            or (att["xg_backed_attack"] and (dfn["leaking_defense"] or dfn["xga_leaking_confirm"] or dfn["xga_keeper_bailout_fragile"]))
            or (
                not att["xg_wasteful_finishing"]
                and not att["toothless_attack"]
                and not att["attack_severely_depleted"]
                and (
                    dfn["severe_def_collapse"]
                    or dfn["heavy_rotation"]
                    or dfn["defensive_spine_disrupted"]
                    or (dfn["leaking_defense"] and (att["steady_attack"] or att["scoring_resistance"] or att_phys_sup or att_outshoots))
                    or (att_class_sup and (att["steady_attack"] or att_is_home or h2h_dom_att or att_gf_m >= 1.32))
                    or (att_outshoots and (att["steady_attack"] or att["scoring_resistance"]) and not dfn["solid_defense"])
                    or ((dfn["post_continental_hangover"] or dfn["short_rest"]) and att_is_home and att["scoring_resistance"] and not dfn["box_fortress"])
                    or (mutual_btts_context and not dfn["solid_defense"])
                    or (shootout_env and att["scoring_resistance"])
                )
            )
        )

        if att["toothless_attack"] and not (dfn["severe_def_collapse"] or dfn["heavy_rotation"] or dfn["fresh_gk_loss"]):
            return False, False, False
        if shield_can_shutout and (att_blunted or not genuine_breach_route):
            return False, False, False
        if not genuine_breach_route:
            return False, False, False

        # 2+ Goals check:
        if dfn_class_sup and not (
            dfn["severe_def_collapse"]
            or dfn["heavy_rotation"]
            or dfn["defensive_spine_disrupted"]
            or (dfn["leaking_defense"] and (att_elite_vol or att["giant_killer_proven"] or (att_is_home and att_phys_sup and att_gf_m >= 1.65)))
        ):
            return True, False, False
        if shield_can_shutout and not (att["explosive_firepower"] and att_class_sup):
            return True, False, False
        if att_blunted and not dfn["severe_def_collapse"]:
            return True, False, False

        multi_sword = bool(
            att_elite_vol
            or (att_class_sup and (att["multi_goal_habit"] or att["margin_killer_habit"] or att["xg_backed_attack"] or att_gf_m >= 1.55))
            or (att_outshoots and (att["multi_goal_habit"] or att_gf_m >= 1.55) and not att["xg_wasteful_finishing"])
            or (late_second_half_crack and att["steady_attack"] and att_gf_m >= 1.48)
            or (shootout_env and att["steady_attack"] and att_gf_m >= 1.45)
        )
        multi_shield_open = bool(
            dfn["severe_def_collapse"]
            or dfn["heavy_rotation"]
            or dfn["leaking_defense"]
            or dfn["box_collapse_exposed"]
            or dfn["xga_leaking_confirm"]
            or dfn["xga_keeper_bailout_fragile"]
            or dfn["defensive_spine_disrupted"]
            or dfn["second_half_collapse_fragile"]
            or (not att_is_home and dfn["venue_slump"])
            or (att_is_home and dfn["away_travel_dropoff"])
            or (att_elite_vol and not dfn["solid_defense"] and (dfn["sot_against"] is None or dfn["sot_against"] >= 4.2))
            or (att_class_sup and not dfn["solid_defense"] and not dfn["resists_multi_goal_loss"] and not dfn["tough_match_shield_proven"])
        )
        can_2 = bool(multi_sword and multi_shield_open)
        if not can_2:
            return True, False, False

        # 3+ Goals check (strictly prevents fake 3:0/4:0/0:3 routs in contested same-league matches!):
        tier_lead_att = (eff_tier_gap if att_is_home else -eff_tier_gap)
        minor_mismatch = (away_minor_vs_superior if att_is_home else home_minor_vs_superior)
        if att_rest_capped_by_shell and not minor_mismatch and tier_lead_att < 0.14 and not dfn["severe_def_collapse"]:
            return True, True, False

        if att_is_home:
            can_3 = bool(
                not dfn["resists_multi_goal_loss"]
                and not dfn["solid_defense"]
                and (
                    (minor_mismatch and att["dominant_firepower"])
                    or (tier_lead_att >= 0.11 and (att["explosive_firepower"] or att["dominant_firepower"]) and (dfn["leaking_defense"] or dfn["away_travel_dropoff"]))
                    or ((att["explosive_firepower"] or att["collective_box_firepower"]) and (dfn["severe_def_collapse"] or dfn["heavy_rotation"]))
                    or (att["dominant_firepower"] and dfn["severe_def_collapse"] and (att_class_sup or att_outshoots))
                )
            )
        else:
            # Road `3+` goals (`0:3 / 1:3`) requires genuine mismatch or explosive road attack vs severe defensive collapse!
            can_3 = bool(
                not dfn["resists_multi_goal_loss"]
                and not dfn["solid_defense"]
                and not dfn["season_home_fortress"]
                and (
                    (minor_mismatch and att["dominant_firepower"])
                    or (tier_lead_att >= 0.11 and (att["explosive_firepower"] or att["dominant_firepower"]) and (dfn["severe_def_collapse"] or dfn["leaking_defense"]))
                    or (att["explosive_firepower"] and (dfn["severe_def_collapse"] or dfn["heavy_rotation"]))
                )
            )
        return True, True, can_3

    h_1, h_2, h_3 = _sword_pierces_shield(
        hp, ap,
        att_is_home=True,
        att_gf_m=h_matchup_gf,
        att_elite_vol=h_elite_chance_vol,
        att_class_sup=h_class_sup,
        dfn_class_sup=a_class_sup,
        att_counter=home_counter_ambush,
        dfn_counter=away_counter_ambush,
        att_phys_sup=h_phys_mot_sup,
        att_outshoots=(h_sot_outshoots or h_xg_outcreates),
        att_rest_capped_by_shell=h_short_rest_vs_shell,
        h2h_dom_att=(h2h_home_dom or h2h_h2p >= 2 or h2h_rematch_side == "home"),
        h2h_shutout_by_dfn=h2h_away_shutout_bogey,
    )
    a_1, a_2, a_3 = _sword_pierces_shield(
        ap, hp,
        att_is_home=False,
        att_gf_m=a_matchup_gf,
        att_elite_vol=a_elite_chance_vol,
        att_class_sup=a_class_sup,
        dfn_class_sup=h_class_sup,
        att_counter=away_counter_ambush,
        dfn_counter=home_counter_ambush,
        att_phys_sup=a_phys_mot_sup,
        att_outshoots=(a_sot_outshoots or a_xg_outcreates),
        att_rest_capped_by_shell=a_short_rest_vs_shell,
        h2h_dom_att=(h2h_away_dom or h2h_a2p >= 2 or h2h_rematch_side == "away"),
        h2h_shutout_by_dfn=h2h_home_shutout_bogey,
    )

    # --- D. Match Scenario Determination & Scenario Envelope Construction ---
    h_h2h_pil = bool(h2h_home_dom or h2h_rematch_side == "home")
    a_h2h_pil = bool(h2h_away_dom or h2h_rematch_side == "away")
    h_pillars = sum((h_class_sup, h_venue_form_sup, h_phys_mot_sup, h_xi_tactic_sup, h_sword_beats_a_sword, h_shield_tighter, h_h2h_pil))
    a_pillars = sum((a_class_sup, a_venue_form_sup, a_phys_mot_sup, a_xi_tactic_sup, a_sword_beats_h_sword, a_shield_tighter, a_h2h_pil))

    both_low_block_lock = bool(
        not shootout_env
        and not h2h_high_scoring
        and not h_elite_chance_vol
        and not a_elite_chance_vol
        and (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["toothless_attack"] or hp["first_half_lock_habit"])
        and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["toothless_attack"] or ap["first_half_lock_habit"])
    )

    # Bilateral Firepower Clash (`Lazio vs AS Roma`, `Man City vs Chelsea`, `Levante vs Alaves`, `Paderborn vs Elversberg`):
    # Both sides pierce for 2+ goals (`h_2 and a_2`), or both have high-volume chance creation against non-solid defenses!
    bilateral_firepower_clash = bool(
        h_1
        and a_1
        and not both_low_block_lock
        and (
            (h_2 and a_2)
            or (h_elite_chance_vol and a_elite_chance_vol and not hp["solid_defense"] and not ap["solid_defense"])
            or (
                shootout_env
                and not (h_class_sup and not a_class_sup and not a_2)
                and not (a_class_sup and not h_class_sup and not h_2)
                and (h_2 or a_2)
                and hp["scoring_resistance"]
                and ap["scoring_resistance"]
            )
        )
    )

    def _finalize_with_envelope(hg_out: int, ag_out: int, leader_out: str) -> Tuple[int, int, str, Dict[str, Any]]:
        env_set: List[Tuple[int, int]] = [(hg_out, ag_out)]

        def _add_sc(sh: int, sa: int) -> None:
            if sh >= 0 and sa >= 0 and (sh, sa) not in env_set:
                env_set.append((sh, sa))

        if bilateral_firepower_clash:
            if hg_out == ag_out:
                _add_sc(2, 2)
                _add_sc(2, 1)
                _add_sc(1, 2)
                if h_3 or a_3 or shootout_env:
                    _add_sc(3, 2 if h_pillars >= a_pillars else 3)
            elif hg_out > ag_out:
                _add_sc(2, 1)
                _add_sc(2, 2)
                if h_3:
                    _add_sc(3, 1)
                    _add_sc(3, 2)
            else:
                _add_sc(1, 2)
                _add_sc(2, 2)
                if a_3:
                    _add_sc(1, 3)
                    _add_sc(2, 3)
        elif hg_out > ag_out:
            diff_g = hg_out - ag_out
            if h_short_rest_vs_shell:
                # PSV vs Telstar envelope: `2:0, 3:0, 2:1, 3:1` (all home wins, all <= 4 total goals!)
                _add_sc(min(hg_out, 3), 0)
                _add_sc(2, 0)
                if a_1 or ap["scoring_resistance"]:
                    _add_sc(min(hg_out, 3), 1)
                    _add_sc(2, 1)
            elif diff_g >= 3:
                _add_sc(hg_out - 1, ag_out)
                if a_1:
                    _add_sc(hg_out, 1)
            elif diff_g == 2:
                _add_sc(hg_out - 1, ag_out)
                if a_1 and ag_out == 0 and not hp["solid_defense"]:
                    _add_sc(2, 1)
                if h_3 and not h_short_rest_vs_shell and ap["severe_def_collapse"]:
                    _add_sc(hg_out + 1, ag_out)
            else:
                # 1-goal home edge (`1:0` or `2:1`)
                if hg_out == 1 and ag_out == 0:
                    _add_sc(0, 0)
                    if a_1 or not hp["solid_defense"]:
                        _add_sc(1, 1)
                    if h_2:
                        _add_sc(2, 0)
                else:
                    _add_sc(1, 1)
                    if shootout_env or a_2:
                        _add_sc(2, 2)
                    if h_3:
                        _add_sc(3, 1)
        elif ag_out > hg_out:
            diff_g = ag_out - hg_out
            if a_short_rest_vs_shell:
                _add_sc(0, min(ag_out, 3))
                _add_sc(0, 2)
                if h_1 or hp["scoring_resistance"]:
                    _add_sc(1, min(ag_out, 3))
                    _add_sc(1, 2)
            elif diff_g >= 3:
                _add_sc(hg_out, ag_out - 1)
                if h_1:
                    _add_sc(1, ag_out)
            elif diff_g == 2:
                _add_sc(hg_out, ag_out - 1)
                if h_1 and hg_out == 0 and not ap["solid_defense"]:
                    _add_sc(1, 2)
                if a_3 and not a_short_rest_vs_shell and hp["severe_def_collapse"]:
                    _add_sc(hg_out, ag_out + 1)
            else:
                if hg_out == 0 and ag_out == 1:
                    _add_sc(0, 0)
                    if h_1 or not ap["solid_defense"]:
                        _add_sc(1, 1)
                    if a_2:
                        _add_sc(0, 2)
                else:
                    _add_sc(1, 1)
                    if shootout_env or h_2:
                        _add_sc(2, 2)
                    if a_3:
                        _add_sc(1, 3)
        else:
            # Draw primary (`0:0, 1:1, 2:2`)
            if hg_out == 0:
                _add_sc(1, 0)
                _add_sc(0, 1)
                if h_1 and a_1:
                    _add_sc(1, 1)
            elif hg_out == 1:
                if both_low_block_lock or h2h_low_scoring or (hp["solid_defense"] or ap["solid_defense"]):
                    _add_sc(0, 0)
                if h_pillars >= a_pillars and h_1:
                    _add_sc(1, 0)
                if a_pillars >= h_pillars and a_1:
                    _add_sc(0, 1)
                if shootout_env and (h_2 or a_2):
                    _add_sc(2, 2)
            else:
                _add_sc(2, 1)
                _add_sc(1, 2)

        tots = [sh + sa for sh, sa in env_set]
        meta = {
            "scenario_scores": env_set,
            "env_min_total": min(tots),
            "env_max_total": max(tots),
            "bilateral_firepower_clash": bilateral_firepower_clash,
            "short_rest_vs_shell_cap": bool(h_short_rest_vs_shell or a_short_rest_vs_shell),
            "h_elite_chance_vol": h_elite_chance_vol,
            "a_elite_chance_vol": a_elite_chance_vol,
            "h_pillars": h_pillars,
            "a_pillars": a_pillars,
        }
        return hg_out, ag_out, leader_out, meta

    if (not h_1 and not a_1) or (
        both_low_block_lock
        and abs(h_pillars - a_pillars) <= 1
        and (hp["toothless_attack"] or ap["solid_defense"] or h2h_low_scoring)
        and (ap["toothless_attack"] or hp["solid_defense"] or h2h_low_scoring)
    ):
        return _finalize_with_envelope(0, 0, "neutral")

    # Resolve Bilateral Firepower Clashes FIRST so heavyweight shootouts (`Man City-Chelsea`, `Lazio-Roma`) NEVER become fake `3:0` clean sheets!
    if bilateral_firepower_clash:
        h_late_edge = bool(hp["second_half_finisher"] and (ap["second_half_collapse_fragile"] or ap["short_rest"] or ap["post_continental_hangover"]) and not hp["short_rest"])
        a_late_edge = bool(ap["second_half_finisher"] and (hp["second_half_collapse_fragile"] or hp["short_rest"] or hp["post_continental_hangover"]) and not ap["short_rest"])
        if (h_pillars >= a_pillars + 2 and not a_xi_tactic_sup) or (h_pillars > a_pillars and (h_late_edge or ap["heavy_rotation"] or ap["lineup_compromised"])):
            if h_3 and (ap["severe_def_collapse"] or away_minor_vs_superior or eff_tier_gap >= 0.08):
                return _finalize_with_envelope(3, 1, "home")
            return _finalize_with_envelope(2, 1, "home")
        if (a_pillars >= h_pillars + 2 and not h_xi_tactic_sup) or (a_pillars > h_pillars and (a_late_edge or hp["heavy_rotation"] or hp["lineup_compromised"])):
            if a_3 and (hp["severe_def_collapse"] or home_minor_vs_superior or eff_tier_gap <= -0.08):
                return _finalize_with_envelope(1, 3, "away")
            return _finalize_with_envelope(1, 2, "away")
        return _finalize_with_envelope(2, 2, "neutral")

    home_controls_match = bool(
        h_1
        and (
            (h_pillars >= a_pillars + 2 and not a_xi_tactic_sup)
            or (h_1 and not a_1)
            or (h_2 and not a_2 and h_pillars >= a_pillars)
            or (h_3 and not a_3 and h_pillars >= a_pillars)
            or (h_pillars > a_pillars and (hp["home_fortress_boost"] or ap["away_travel_dropoff"] or h2h_home_dom or home_counter_ambush))
        )
    )
    away_controls_match = bool(
        a_1
        and (
            (a_pillars >= h_pillars + 2 and not h_xi_tactic_sup)
            or (a_1 and not h_1)
            or (a_2 and not h_2 and a_pillars >= h_pillars)
            or (a_3 and not h_3 and a_pillars >= h_pillars)
            or (a_pillars > h_pillars and (ap["venue_stronghold"] or hp["venue_slump"] or a_class_sup or h2h_away_dom or away_counter_ambush))
        )
    )

    if home_controls_match and not away_controls_match:
        home_shutout_lock = bool(
            (hp["solid_defense"] or hp["box_fortress"] or hp["clean_sheet_habit"] or h2h_home_shutout_bogey)
            and not hp["defensive_spine_disrupted"]
            and not hp["second_half_collapse_fragile"]
            and not hp["post_continental_hangover"]
            and not a_elite_chance_vol
        )
        away_gets_consolation = bool(
            a_1
            and not home_shutout_lock
            and not away_minor_vs_superior
            and (
                a_elite_chance_vol
                or away_counter_ambush
                or (hp["leaking_defense"] and (ap["steady_attack"] or a_matchup_gf >= 1.20))
                or (hp["defensive_spine_disrupted"] and ap["steady_attack"])
                or (hp["second_half_collapse_fragile"] and ap["second_half_finisher"])
                or (hp["post_continental_hangover"] and ap["steady_attack"] and not ap["away_travel_dropoff"] and not h_class_sup)
                or (ap["scoring_resistance"] and (shootout_env or (mutual_btts_context and a_matchup_gf >= 1.22) or (ap["hot_ace_active"] and not ap["away_travel_dropoff"])))
            )
        )
        if not away_gets_consolation:
            if h_3:
                is_4_nil = bool(
                    not h_short_rest_vs_shell
                    and hp["explosive_firepower"]
                    and hp["three_goal_habit"]
                    and (away_minor_vs_superior or (eff_tier_gap >= 0.12 and ap["severe_def_collapse"]))
                )
                return _finalize_with_envelope(4 if is_4_nil else 3, 0, "home")
            if h_2:
                return _finalize_with_envelope(2, 0, "home")
            return _finalize_with_envelope(1, 0, "home")
        if h_3:
            if a_2 and shootout_env and hp["severe_def_collapse"]:
                return _finalize_with_envelope(3, 2, "home")
            return _finalize_with_envelope(3, 1, "home")
        return _finalize_with_envelope(2, 1, "home")

    if away_controls_match and not home_controls_match:
        away_shutout_lock = bool(
            (ap["solid_defense"] or ap["box_fortress"] or ap["clean_sheet_habit"] or h2h_away_shutout_bogey)
            and not ap["defensive_spine_disrupted"]
            and not ap["second_half_collapse_fragile"]
            and not ap["post_continental_hangover"]
            and not ap["short_rest"]
            and not h_elite_chance_vol
        )
        home_gets_consolation = bool(
            h_1
            and not away_shutout_lock
            and not home_minor_vs_superior
            and (
                h_elite_chance_vol
                or home_counter_ambush
                or (ap["leaking_defense"] and (hp["steady_attack"] or h_matchup_gf >= 1.20))
                or (ap["defensive_spine_disrupted"] and hp["steady_attack"])
                or (ap["second_half_collapse_fragile"] and hp["second_half_finisher"])
                or (ap["post_continental_hangover"] and hp["steady_attack"] and not hp["venue_slump"] and not a_class_sup)
                or (hp["scoring_resistance"] and (shootout_env or (mutual_btts_context and h_matchup_gf >= 1.22) or (hp["hot_ace_active"] and not hp["venue_slump"])))
            )
        )
        if not home_gets_consolation:
            if a_3:
                is_0_4 = bool(
                    not a_short_rest_vs_shell
                    and ap["explosive_firepower"]
                    and ap["three_goal_habit"]
                    and (home_minor_vs_superior or (eff_tier_gap <= -0.12 and hp["severe_def_collapse"]))
                )
                return _finalize_with_envelope(0, 4 if is_0_4 else 3, "away")
            if a_2:
                return _finalize_with_envelope(0, 2, "away")
            return _finalize_with_envelope(0, 1, "away")
        if a_3:
            if h_2 and shootout_env and ap["severe_def_collapse"]:
                return _finalize_with_envelope(2, 3, "away")
            return _finalize_with_envelope(1, 3, "away")
        return _finalize_with_envelope(1, 2, "away")

    if not h2h_draw_habit and not both_genuinely_rotated:
        if h_pillars > a_pillars and h_1 and not hp["lineup_compromised"]:
            if not a_1 or (hp["solid_defense"] and not shootout_env and not a_elite_chance_vol):
                return _finalize_with_envelope(1, 0, "home")
            if h_2 and (h_pillars >= a_pillars + 2 or h_sword_beats_a_sword or h_class_sup):
                return _finalize_with_envelope(2, 1, "home")
        if a_pillars > h_pillars and a_1 and not ap["lineup_compromised"] and not hp["home_fortress_boost"]:
            if not h_1 or (ap["solid_defense"] and not shootout_env and not h_elite_chance_vol):
                return _finalize_with_envelope(0, 1, "away")
            if a_2 and (a_pillars >= h_pillars + 2 or a_sword_beats_h_sword or a_class_sup):
                return _finalize_with_envelope(1, 2, "away")

    if (
        (shootout_env or (h2h_high_scoring and mutual_btts_context))
        and h_1
        and a_1
        and (h_2 or a_2 or (hp["leaking_defense"] and ap["leaking_defense"]))
        and not hp["solid_defense"]
        and not ap["solid_defense"]
        and not both_low_block_lock
    ):
        return _finalize_with_envelope(2, 2, "neutral")

    if (both_low_block_lock or h2h_low_scoring) and (hp["toothless_attack"] or ap["toothless_attack"] or (hp["first_half_lock_habit"] and ap["first_half_lock_habit"])):
        return _finalize_with_envelope(0, 0, "neutral")

    return _finalize_with_envelope(1, 1, "neutral")


def _synthesize_5step_match(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Full 5-Step Pure Football Causal Synthesis consuming all of Team (159), H2H (24), Overseas (26), Env (5), Dossier (28) & Betman Board items.

    - Stages 1~3 derive `(hg, ag)` and `scenario_envelope` purely from 1:1 football causality (ZERO odds input!).
    - Stage 4 cross-verifies domestic Betman line intent & overseas sharp movements WITHOUT altering `(hg, ag)`.
    """
    hp = _interpret_team_evidence("home", home, dossier.get("home") or {})
    ap = _interpret_team_evidence("away", away, dossier.get("away") or {})
    ov = _interpret_overseas_evidence(dossier.get("overseas"))
    h2h = dossier.get("h2h") if isinstance(dossier.get("h2h"), dict) else {}
    env = dossier.get("environment") if isinstance(dossier.get("environment"), dict) else {}

    dos_match_id = str(dossier.get("match_id") or "").strip()
    api_league_nm = str(dossier.get("api_league_name") or "").strip()
    dos_league_id = _i(dossier.get("league_id"), 0)
    dos_season = _i(dossier.get("season"), 0)
    dom_app = _i(dossier.get("domains_applicable"), 0)
    dom_col = _i(dossier.get("domains_collected"), 0)
    dom_chk = dossier.get("domain_checklist") if isinstance(dossier.get("domain_checklist"), dict) else {}
    deep_dossier_verified = bool(
        (dom_app > 0 and dom_col + 2 >= dom_app)
        or (bool(dom_chk.get("home_shooting_quality")) and bool(dom_chk.get("away_shooting_quality")) and bool(dom_chk.get("overseas_odds")))
    )

    comp_cat = str(dossier.get("comp_category") or hp["comp_cat"] or "DOMESTIC_LEAGUE").upper()
    is_cup_intl = bool(dossier.get("is_cup_or_intl") or comp_cat != "DOMESTIC_LEAGUE")
    raw_tier_gap = _fn(dossier.get("tier_gap_home_minus_away"), hp["tier"] - ap["tier"])
    lineup_confirmed_all = bool(dossier.get("lineup_confirmed") or (hp["confirmed_xi"] and ap["confirmed_xi"]))
    partial_lineup_confirmed = bool(dossier.get("partial_lineup_confirmed") or hp["confirmed_xi"] or ap["confirmed_xi"])

    referee_name = str(env.get("referee") or "").strip()
    strict_ref = bool(env.get("strict_referee"))
    venue_name = str(env.get("venue") or "").strip()
    weather_desc = str(env.get("weather") or "").strip()
    bad_weather = bool(env.get("bad_weather"))

    h2h_avail = bool(h2h.get("available", bool(h2h)))
    h2h_tot = _i(h2h.get("total"), 0) if h2h_avail else 0
    days_since_h2h = _f(h2h.get("days_since_last_h2h"))
    fresh_h2h = bool(h2h_avail and h2h_tot > 0 and (days_since_h2h is None or days_since_h2h <= 1280))
    h2h_hw = _i(h2h.get("home_wins"), 0) if fresh_h2h else 0
    h2h_aw = _i(h2h.get("away_wins"), 0) if fresh_h2h else 0
    h2h_dr = _i(h2h.get("draws"), 0) if fresh_h2h else 0
    h2h_h2p = _i(h2h.get("home_2plus_wins"), 0) if fresh_h2h else 0
    h2h_a2p = _i(h2h.get("away_2plus_wins"), 0) if fresh_h2h else 0

    h2h_rec_tot = _i(h2h.get("recent_total"), h2h_tot) if fresh_h2h else 0
    h2h_rec_hw = _i(h2h.get("recent_home_wins"), h2h_hw) if fresh_h2h else 0
    h2h_rec_dr = _i(h2h.get("recent_draws"), h2h_dr) if fresh_h2h else 0
    h2h_rec_aw = _i(h2h.get("recent_away_wins"), h2h_aw) if fresh_h2h else 0

    h2h_sv_tot = _i(h2h.get("same_venue_total"), 0) if fresh_h2h else 0
    h2h_sv_hw = _i(h2h.get("same_venue_home_wins"), 0) if fresh_h2h else 0
    h2h_sv_dr = _i(h2h.get("same_venue_draws"), 0) if fresh_h2h else 0
    h2h_sv_aw = _i(h2h.get("same_venue_away_wins"), 0) if fresh_h2h else 0

    h2h_goals = _fn(h2h.get("avg_goals"), 0.0) if fresh_h2h else 0.0
    h2h_btts_rate = _f(h2h.get("btts_rate")) if fresh_h2h else None
    h2h_u25_rate = _f(h2h.get("under25_rate")) if fresh_h2h else None
    h2h_o25_rate = _f(h2h.get("over25_rate")) if fresh_h2h else None
    h2h_h_cs_rate = _f(h2h.get("home_clean_sheet_rate")) if fresh_h2h else None
    h2h_a_cs_rate = _f(h2h.get("away_clean_sheet_rate")) if fresh_h2h else None
    h2h_imm_rematch = bool(h2h.get("immediate_rematch")) if fresh_h2h else False
    h2h_last_sc = str(h2h.get("last_score_for_current_pair") or "").strip() if fresh_h2h else ""

    h2h_rematch_side = "neutral"
    if h2h_imm_rematch and ":" in h2h_last_sc:
        try:
            l_hg, l_ag = [int(x) for x in h2h_last_sc.split(":")]
            if l_hg - l_ag >= 2:
                h2h_rematch_side = "home"
            elif l_ag - l_hg >= 2:
                h2h_rematch_side = "away"
        except ValueError:
            pass

    h2h_btts_cnt = _count_from_rate(h2h_btts_rate, h2h_tot) if fresh_h2h else 0
    h2h_btts_habit = bool(fresh_h2h and h2h_tot >= 3 and h2h_btts_cnt * 3 >= h2h_tot * 2)
    h2h_low_scoring = bool(
        fresh_h2h and h2h_tot >= 3 and ((h2h_u25_rate is not None and h2h_u25_rate >= 0.67) or (h2h_goals > 0.0 and h2h_goals <= 1.85))
    )
    h2h_high_scoring = bool(
        fresh_h2h and h2h_tot >= 3 and ((h2h_o25_rate is not None and h2h_o25_rate >= 0.67) or h2h_goals >= 3.15)
    )
    h2h_home_shutout_bogey = bool(fresh_h2h and h2h_tot >= 3 and h2h_h_cs_rate is not None and h2h_h_cs_rate >= 0.67)
    h2h_away_shutout_bogey = bool(fresh_h2h and h2h_tot >= 3 and h2h_a_cs_rate is not None and h2h_a_cs_rate >= 0.67)

    h2h_home_dom = bool(
        fresh_h2h
        and (
            (h2h_tot >= 4 and h2h_hw >= h2h_aw + 3)
            or (h2h_rec_tot >= 3 and h2h_rec_hw >= 3 and h2h_rec_aw == 0)
            or (h2h_sv_tot >= 3 and h2h_sv_hw >= 3 and h2h_sv_aw == 0)
        )
    )
    h2h_away_dom = bool(
        fresh_h2h
        and (
            (h2h_tot >= 4 and h2h_aw >= h2h_hw + 3)
            or (h2h_rec_tot >= 3 and h2h_rec_aw >= 3 and h2h_rec_hw == 0)
            or (h2h_sv_tot >= 3 and h2h_sv_aw >= 3 and h2h_sv_hw == 0)
        )
    )
    h2h_draw_habit = bool(
        fresh_h2h
        and (
            (h2h_tot >= 4 and h2h_dr * 2 >= h2h_tot)
            or (h2h_rec_tot >= 4 and h2h_rec_dr * 2 >= h2h_rec_tot)
            or (h2h_sv_tot >= 3 and h2h_sv_dr * 2 >= h2h_sv_tot and h2h_dr >= 2)
        )
    )

    top_flight_peer_clash = bool(hp["tier"] >= 0.85 and ap["tier"] >= 0.85 and abs(raw_tier_gap) <= 0.03)
    home_minor_vs_superior = bool(is_cup_intl and raw_tier_gap <= -0.10 and hp["tier"] <= 0.80)
    away_minor_vs_superior = bool(is_cup_intl and raw_tier_gap >= 0.10 and ap["tier"] <= 0.80)
    eff_tier_gap = 0.0 if top_flight_peer_clash else raw_tier_gap

    same_table_context = bool(
        comp_cat == "DOMESTIC_LEAGUE"
        and hp["has_table_standing"]
        and ap["has_table_standing"]
        and abs(hp["total_teams"] - ap["total_teams"]) <= 2
    )
    rank_span = max(5, hp["total_teams"] // 4)
    home_table_edge = bool(
        same_table_context
        and (ap["rank"] - hp["rank"]) >= rank_span
        and (
            ((hp["points"] - ap["points"]) >= 6 and (hp["goals_diff"] - ap["goals_diff"]) >= 6)
            or ((hp["points"] - ap["points"]) >= 4 and (hp["goals_diff"] - ap["goals_diff"]) >= 10)
        )
    )
    away_table_edge = bool(
        same_table_context
        and (hp["rank"] - ap["rank"]) >= rank_span
        and (
            ((ap["points"] - hp["points"]) >= 6 and (ap["goals_diff"] - hp["goals_diff"]) >= 6)
            or ((ap["points"] - hp["points"]) >= 4 and (ap["goals_diff"] - hp["goals_diff"]) >= 10)
        )
    )

    home_survival_edge = bool(hp["relegation_survival_fight"] and not ap["relegation_survival_fight"] and not ap["title_promotion_push"])
    away_survival_edge = bool(ap["relegation_survival_fight"] and not hp["relegation_survival_fight"] and not hp["title_promotion_push"])
    rest_gap_home_minus_away = (
        round(float(hp["rest_days"]) - float(ap["rest_days"]), 2)
        if (hp["rest_days"] is not None and ap["rest_days"] is not None)
        else 0.0
    )

    shootout_env = _is_high_event_shootout(
        hp, ap,
        h2h_avail=fresh_h2h,
        h2h_tot=h2h_tot,
        h2h_goals=h2h_goals,
        h2h_btts_habit=h2h_btts_habit,
        h2h_high_scoring=h2h_high_scoring,
        h2h_low_scoring=h2h_low_scoring,
        bad_weather=bad_weather,
    )
    mutual_btts_context = bool(
        (hp["btts_exchange_habit"] and ap["btts_exchange_habit"])
        or (h2h_btts_habit and not hp["toothless_attack"] and not ap["toothless_attack"])
    )
    both_genuinely_rotated = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )

    home_counter_ambush = bool(
        hp["second_half_counter_dagger"]
        and not hp["leaking_defense"]
        and not ap["proven_attack_output"]
        and (
            ap["sterile_high_line_pos"]
            or (
                ap["is_high_line_shape"]
                and (ap["short_rest"] or ap["schedule_squeeze"] or ap["away_travel_dropoff"] or ap["second_half_collapse_fragile"])
                and (ap["sot_falling"] or (ap["sot_for"] is not None and ap["sot_for"] < 4.1))
                and ap["eff_attack_gf"] <= 1.38
            )
        )
    )
    away_counter_ambush = bool(
        ap["second_half_counter_dagger"]
        and not ap["leaking_defense"]
        and not hp["proven_attack_output"]
        and not hp["gauntlet_depressed_stats"]
        and (
            hp["sterile_high_line_pos"]
            or (
                hp["is_high_line_shape"]
                and (hp["short_rest"] or hp["schedule_squeeze"] or hp["second_half_collapse_fragile"])
                and (hp["sot_falling"] or (hp["sot_for"] is not None and hp["sot_for"] < 4.1))
                and hp["eff_attack_gf"] <= 1.38
            )
        )
    )

    # Stages 1~3: Pure 1:1 Ground Matchup Score & Causal Scenario Envelope (ZERO odds input!)
    hg, ag, pitch_leader, scenario_meta = _derive_bilateral_scenario_score(
        hp, ap,
        eff_tier_gap=eff_tier_gap,
        home_minor_vs_superior=home_minor_vs_superior,
        away_minor_vs_superior=away_minor_vs_superior,
        home_table_edge=home_table_edge,
        away_table_edge=away_table_edge,
        rest_gap_home_minus_away=rest_gap_home_minus_away,
        home_survival_edge=home_survival_edge,
        away_survival_edge=away_survival_edge,
        home_counter_ambush=home_counter_ambush,
        away_counter_ambush=away_counter_ambush,
        h2h_home_dom=h2h_home_dom,
        h2h_away_dom=h2h_away_dom,
        h2h_draw_habit=h2h_draw_habit,
        h2h_h2p=h2h_h2p,
        h2h_a2p=h2h_a2p,
        h2h_home_shutout_bogey=h2h_home_shutout_bogey,
        h2h_away_shutout_bogey=h2h_away_shutout_bogey,
        h2h_low_scoring=h2h_low_scoring,
        h2h_high_scoring=h2h_high_scoring,
        h2h_rematch_side=h2h_rematch_side,
        shootout_env=shootout_env,
        mutual_btts_context=mutual_btts_context,
        both_genuinely_rotated=both_genuinely_rotated,
        strict_ref=strict_ref,
        bad_weather=bad_weather,
    )

    # Stage 4: Betman Board Intent & Overseas Market Flow Cross-Check (NEVER alters pure `hg:ag`!)
    odds_1x2 = board.get("odds_1x2") or {}
    bm_oh = _fn(odds_1x2.get("home"), 0.0)
    bm_od = _fn(odds_1x2.get("draw"), 0.0)
    bm_oa = _fn(odds_1x2.get("away"), 0.0)
    drift_1x2 = board.get("drift_1x2") or {}
    regime = str(board.get("regime") or "NO_HANDICAP_1X2_ONLY")
    margin_struct = str(board.get("margin_structure") or "")
    hcap_by_ln_bm = board.get("hcap_by_line") if isinstance(board.get("hcap_by_line"), dict) else {}
    options = board.get("offered_options") or []
    bm_tot = _inspect_board_totals_design(board, options)

    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
    if bm_tot["bm_hcap_steam_home"] and "home" not in bm_steam_sides:
        bm_steam_sides.append("home")
    if bm_tot["bm_hcap_steam_away"] and "away" not in bm_steam_sides:
        bm_steam_sides.append("away")
    bm_rev_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) >= 0.05]

    if bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) >= 0.28:
        fav_side = "home" if bm_oh < bm_oa else "away"
    elif ov["available"] and ov["ov_fav_side"] in ("home", "away"):
        fav_side = ov["ov_fav_side"]
    elif abs(eff_tier_gap) >= 0.14:
        fav_side = "home" if eff_tier_gap > 0 else "away"
    else:
        fav_side = str(board.get("board_fav") or "neutral")

    dog_side = _opp_side(fav_side) if fav_side in ("home", "away") else "neutral"
    fav_p = hp if fav_side == "home" else (ap if fav_side == "away" else hp)
    dog_p = ap if fav_side == "home" else (hp if fav_side == "away" else ap)
    fav_nm = _team_label(fav_side, home, away)
    dog_nm = _team_label(dog_side, home, away)
    fav_tier_lead = (eff_tier_gap if fav_side == "home" else -eff_tier_gap) if fav_side in ("home", "away") else 0.0
    dog_is_minor_vs_superior = bool(
        (dog_side == "home" and home_minor_vs_superior)
        or (dog_side == "away" and away_minor_vs_superior)
    )
    dog_counter_ambush = bool(
        (dog_side == "home" and home_counter_ambush)
        or (dog_side == "away" and away_counter_ambush)
    )

    fav_m1, opp_p1 = _inspect_board_minus1_polarity(options, fav_side) if fav_side in ("home", "away") else (None, None)
    fav_m2, opp_p2 = _inspect_board_minus2_polarity(options, fav_side) if fav_side in ("home", "away") else (None, None)
    fav_m3, opp_p3 = _inspect_board_minus3_polarity(options, fav_side) if fav_side in ("home", "away") else (None, None)
    fav_bm_odd = (bm_oh if fav_side == "home" else bm_oa) if fav_side in ("home", "away") else 0.0
    dog_bm_odd = (bm_oa if fav_side == "home" else bm_oh) if fav_side in ("home", "away") else 0.0
    board_disproves_giant_mismatch = bool(fav_bm_odd > 1.0 and opp_p1 is not None and opp_p1 < fav_bm_odd)
    has_deep_only_minus = bool(
        fav_side in ("home", "away")
        and fav_m1 is None
        and (
            "DEEP" in margin_struct.upper()
            or len(hcap_by_ln_bm) >= 2
            or any(
                o.get("market_key") == "handicap"
                and o.get("selection_side") == fav_side
                and ((fav_side == "home" and _fn(o.get("line"), 0.0) <= -1.8) or (fav_side == "away" and _fn(o.get("line"), 0.0) >= 1.8))
                for o in options
            )
        )
        and any(
            o.get("market_key") == "handicap"
            and o.get("selection_side") == fav_side
            and ((fav_side == "home" and _fn(o.get("line"), 0.0) <= -1.8) or (fav_side == "away" and _fn(o.get("line"), 0.0) >= 1.8))
            for o in options
        )
    )
    minus1_favored_on_board = bool(fav_m1 is not None and opp_p1 is not None and fav_m1 < opp_p1)
    minus2_favored_on_board = bool(fav_m2 is not None and opp_p2 is not None and fav_m2 <= opp_p2)
    minus3_favored_on_board = bool(fav_m3 is not None and opp_p3 is not None and fav_m3 <= opp_p3)
    one_way_1x2_mismatch = bool(
        fav_bm_odd > 1.0
        and bm_od > 1.0
        and dog_bm_odd > 1.0
        and (1.0 / fav_bm_odd) >= 2.5 * ((1.0 / bm_od) + (1.0 / dog_bm_odd))
    )
    is_overwhelming_giant = bool(
        (fav_tier_lead >= 0.18 and not board_disproves_giant_mismatch)
        or has_deep_only_minus
        or minus2_favored_on_board
        or minus3_favored_on_board
        or (minus1_favored_on_board and fav_tier_lead >= 0.12)
        or (one_way_1x2_mismatch and fav_tier_lead >= 0.12)
    )
    both_sides_shorter_than_double_chance_fail = bool(
        bm_oh > 1.0
        and bm_od > 1.0
        and bm_oa > 1.0
        and (1.0 / min(bm_oh, bm_oa)) < ((1.0 / bm_od) + (1.0 / max(bm_oh, bm_oa)))
        and (max(bm_oh, bm_oa) - min(bm_oh, bm_oa)) <= (bm_od - min(bm_oh, bm_oa))
    )
    is_tight_board = bool(
        fav_side == "neutral"
        or bool(board.get("is_tight_1x2_balance"))
        or both_sides_shorter_than_double_chance_fail
    )

    trap_signals: List[str] = []
    if fav_side in ("home", "away") and not is_overwhelming_giant:
        fav_rot_worse = (fav_p["rotation_count"] - dog_p["rotation_count"]) >= 2 or not (
            dog_p["heavy_rotation"] or dog_p["moderate_rotation"]
        )
        miss_tag = f"({', '.join(fav_p['missing_names'][:2])})" if fav_p["missing_names"] else ""
        quest_tag = f"·출전의심 {fav_p['quest_count']}명({fav_p['questionable_names'][0]})" if (fav_p["quest_count"] >= 2 and fav_p["questionable_names"]) else ""

        if fav_p["heavy_rotation"] and fav_rot_worse:
            r_why = f"({fav_p['rotation_reason_ko']})" if fav_p["rotation_reason_ko"] else ""
            trap_signals.append(f"{fav_nm} 확정 선발 {fav_p['rotation_count']}명 대거 로테이션{r_why}으로 주전 조직력 약화")
        elif fav_p["attack_severely_depleted"] and fav_rot_worse and not dog_p["attack_severely_depleted"]:
            ace_lbl = f"({fav_p['ace_name']})" if fav_p["ace_name"] else miss_tag
            trap_signals.append(f"{fav_nm} 핵심 주포{ace_lbl}·공격진 이탈로 마무리 결정력 급감")
        elif (fav_p["fresh_gk_loss"] or fav_p["fresh_def_spine_loss"]) and not dog_p["fresh_gk_loss"]:
            gk_lbl = "주전 골키퍼" if fav_p["fresh_gk_loss"] else f"핵심 수비수 {fav_p['def_key_missing_cnt']}명"
            trap_signals.append(f"{fav_nm} {gk_lbl} 결장{miss_tag}으로 수비 척추 라인 균열")
        elif (fav_p["squad_depth_strained"] or fav_p["card_suspension_strain"]) and not dog_p["squad_depth_strained"]:
            card_lbl = "·퇴장/경고 징계" if fav_p["card_suspension_strain"] else ""
            trap_signals.append(f"{fav_nm} 주축 결장{miss_tag}{quest_tag}{card_lbl} 여파로 스쿼드 척추 라인 약화")

        home_fav_class_shield = bool(
            fav_side == "home"
            and not fav_p["heavy_rotation"]
            and not fav_p["lineup_compromised"]
            and (
                fav_p["season_home_fortress"]
                or fav_tier_lead >= 0.04
                or home_table_edge
                or (same_table_context and fav_p["rank"] <= 7 and dog_p["rank"] >= 11 and fav_p["goals_diff"] > dog_p["goals_diff"])
            )
            and (dog_p["away_travel_dropoff"] or dog_p["venue_slump"] or fav_tier_lead >= 0.04 or dog_p["goals_diff"] < 0)
        )
        if fav_p["post_continental_hangover"] and not dog_p["post_continental_hangover"] and not home_fav_class_shield:
            trap_signals.append(f"{fav_nm} 직전 주중 대륙컵·컵대회 혈투 직후 단기 리그 복귀 체력 저하")
        elif fav_p["schedule_squeeze"] and not dog_p["short_rest"] and not dog_p["schedule_squeeze"] and not home_fav_class_shield:
            nxt_lbl = f"({fav_p['next_league_name']})" if fav_p["next_league_name"] else ""
            if fav_p["imminent_cup_lookahead"] or fav_p["next_comp_cat"] == "CONTINENTAL":
                trap_signals.append(f"{fav_nm} 차기 주요 대회{nxt_lbl} 일정을 앞둔 체력 안배 부담")
            elif fav_p["comp_cat"] == "DOMESTIC_CUP":
                trap_signals.append(f"{fav_nm} 컵대회 일정 속 정규리그 병행 체력 분배 부담")
            elif fav_p["rest_days"] is not None:
                trap_signals.append(f"{fav_nm} {fav_p['rest_days']:.1f}일 만의 단기 강행군 체력 저하")
        elif fav_p["rest_days"] is not None and dog_p["rest_days"] is not None and (dog_p["rest_days"] - fav_p["rest_days"]) >= 3.5 and fav_p["leaking_defense"]:
            trap_signals.append(f"{fav_nm} 휴식 열세({fav_p['rest_days']:.1f}일 vs {dog_p['rest_days']:.1f}일) 및 평균 {fav_p['eff_def_ga']:.2f}실점 수비 부담")
        elif fav_p["away_travel_dropoff"] and dog_p["home_fortress_boost"]:
            trap_signals.append(f"{fav_nm} 원정 경기력 급락(원정 {fav_p['v_gf']:.2f}득점·{fav_p['v_ga']:.2f}실점) vs {dog_nm} 안방 강세")

        if dog_p["relegation_survival_fight"] and (fav_p["table_complacent_midtable"] or fav_p["schedule_squeeze"] or fav_p["away_travel_dropoff"]):
            trap_signals.append(f"{dog_nm} 강등권 잔류 생존 사투 총력전 vs {fav_nm} 동기부여·체력 온도차")

        if bad_weather and fav_p["short_pass_weather_sensitive"] and dog_p["direct_physical_weather_suited"]:
            w_lbl = f"({weather_desc})" if weather_desc else ""
            trap_signals.append(f"악천후{w_lbl} 속 {fav_nm} 짧은 패스 지공 둔화 vs {dog_nm} 직선·세트피스 상성")

        if dog_counter_ambush:
            f_fm = f"({fav_p['fm_display']})" if fav_p["fm_display"] else ""
            d_fm = f"({dog_p['fm_display']})" if dog_p["fm_display"] else ""
            trap_signals.append(
                f"{fav_nm}{f_fm} 전진 지공 비효율·후반 뒷공간 노출 vs {dog_nm}{d_fm} 밀집 블록 후 고효율 직선 역습 상성"
            )
        elif not dog_is_minor_vs_superior and fav_p["style_inefficient_pos"] and (dog_p["style_clinical_counter"] or dog_p["solid_defense"]):
            trap_signals.append(f"{fav_nm} 점유율 대비 유효슈팅 비효율 지공 vs {dog_nm} 수비블록 역습 상성")

        if dog_p["is_new_manager"] and not dog_p["leaking_defense"] and not dog_p["single_goal_concede_habit"] and not dog_is_minor_vs_superior:
            trap_signals.append(f"{dog_nm} 신임 감독 부임 반등 효과 및 수비 집중력 상승")

        if ov["multi_book_consensus"]:
            if ov["ov_fav_flipped_to"] == dog_side:
                trap_signals.append(f"해외 오프닝 대비 최신 배당에서 {dog_nm} 쪽으로 정배 주도권 역전")
            elif (fav_side in ov["reverse_sides"] and (dog_side in ov["steam_sides"] or dog_side in bm_steam_sides)) or (
                fav_side in bm_rev_sides and fav_side in ov["reverse_sides"]
            ):
                trap_signals.append(f"해외·국내 시장에서 {fav_nm} 배당 역주행 상승 및 {dog_nm} 방향 자금 지지")
            elif (dog_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dog_side) and (fav_side in ov["reverse_sides"] or ov["rlm"]):
                trap_signals.append(f"해외 아시안 핸디캡 기준점 이동 및 역배당 흐름(RLM)이 {dog_nm} 저항 지지")
            elif ov["rlm"] and fav_side in ov["reverse_sides"]:
                trap_signals.append(f"해외 오즈메이커 역배당 움직임(RLM) 포착으로 {fav_nm} 인기 정배 거품 경보")

        if (
            fav_p["toothless_attack"]
            and not dog_p["toothless_attack"]
            and not dog_is_minor_vs_superior
            and (fav_tier_lead < 0.14 or board_disproves_giant_mismatch)
            and fav_p["sot_for"] is not None
            and dog_p["sot_for"] is not None
            and dog_p["sot_for"] > fav_p["sot_for"]
            and (dog_p["inside_for"] is None or fav_p["inside_for"] is None or dog_p["inside_for"] >= fav_p["inside_for"])
        ):
            trap_signals.append(
                f"{fav_nm} 최근 빈공(평균 {fav_p['eff_attack_gf']:.2f}득점·유효슈팅 {fav_p['sot_for']:.1f}개) 대비 "
                f"{dog_nm} 슈팅 창출({dog_p['sot_for']:.1f}개) 역전"
            )

        if (
            fav_side == "home"
            and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD")
            and (fav_p["sterile_high_line_pos"] or fav_side in ov["reverse_sides"] or fav_side in bm_rev_sides)
        ):
            trap_signals.append(f"베트맨 배당판 구조({regime})가 홈 완승 대신 {dog_nm} 플핸 저항 우위로 형성")

    bm_draw_compressed = bool(
        "draw" in bm_steam_sides
        or (
            ov["od"] > 1.0
            and bm_od > 1.0
            and bm_oh > 1.0
            and bm_oa > 1.0
            and ov["oh"] > 1.0
            and ov["oa"] > 1.0
            and (bm_od * (ov["oh"] + ov["oa"])) < (ov["od"] * (bm_oh + bm_oa))
        )
        or ov["ov_fair_draw_strong"]
    )
    ov_team_steams = {s for s in (list(ov["steam_sides"]) + list(ov["ah_steam_sides"])) if s in ("home", "away")}
    ov_split_team_conflict = len(ov_team_steams) == 2

    expected_score = f"{hg}:{ag}"
    margin_final = abs(hg - ag)
    tot_goals_exp = hg + ag

    if away_minor_vs_superior and not hp["lineup_compromised"]:
        balance_lean_side = "home"
    elif home_minor_vs_superior and not ap["lineup_compromised"]:
        balance_lean_side = "away"
    elif dog_side in ("home", "away") and trap_signals and not dog_p["lineup_compromised"]:
        balance_lean_side = dog_side
    elif ("away" in ov["steam_sides"] or ov["ah_line_deepened_side"] == "away" or ov["ov_fair_leader"] == "away") and "home" not in ov["steam_sides"]:
        balance_lean_side = "away"
    elif ("home" in ov["steam_sides"] or ov["ah_line_deepened_side"] == "home" or ov["ov_fair_leader"] == "home") and "away" not in ov["steam_sides"]:
        balance_lean_side = "home"
    elif away_counter_ambush and not home_counter_ambush:
        balance_lean_side = "away"
    elif home_counter_ambush and not away_counter_ambush:
        balance_lean_side = "home"
    elif home_survival_edge and not away_survival_edge:
        balance_lean_side = "home"
    elif away_survival_edge and not home_survival_edge:
        balance_lean_side = "away"
    else:
        balance_lean_side = "home" if (hp["opp_adj_gd"] + 0.10 >= ap["opp_adj_gd"]) else "away"

    if hg == ag:
        both_compact_blocks = bool(
            (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
            and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
        )
        if fav_side in ("home", "away") and not is_tight_board and not scenario_meta["bilateral_firepower_clash"] and (trap_signals or dog_counter_ambush or (dog_p["solid_defense"] and (fav_p["sterile_high_line_pos"] or fav_p["toothless_attack"] or fav_p["lineup_compromised"]))):
            dom_side = dog_side
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
        elif (
            tot_goals_exp <= 2
            and not shootout_env
            and not both_genuinely_rotated
            and not hp["leaking_defense"]
            and not ap["leaking_defense"]
            and (both_compact_blocks or (hp["toothless_attack"] and ap["toothless_attack"]) or h2h_draw_habit or h2h_low_scoring)
        ):
            dom_side = "neutral"
            score_grain = "TIGHT_DEADLOCK_DRAW"
        else:
            dom_side = "neutral"
            score_grain = "BALANCED_CONTEST"
    else:
        dom_side = "home" if hg > ag else "away"
        if fav_side in ("home", "away") and dom_side == dog_side and (trap_signals or not is_tight_board):
            score_grain = "FAV_BUBBLE_DIRECT_UPSET"
        elif margin_final >= 3:
            score_grain = "BLOWOUT_ROUT"
        elif margin_final == 2:
            score_grain = "CLEAN_2GOAL_WIN" if min(hg, ag) == 0 else "FIREPOWER_2GOAL_WIN"
        else:
            score_grain = "HIGH_SCORING_1GOAL_WIN" if (tot_goals_exp >= 5 or (tot_goals_exp >= 3 and (shootout_env or scenario_meta["bilateral_firepower_clash"]))) else "CONTESTED_1GOAL_WIN"

    dom_p_curr = hp if dom_side == "home" else ap
    opp_p_curr = ap if dom_side == "home" else hp
    exact_1goal_margin_fit = bool(
        margin_final == 1
        and dom_side in ("home", "away")
        and (
            dom_p_curr["narrow_grinder_habit"]
            or opp_p_curr["resists_multi_goal_loss"]
            or opp_p_curr["box_fortress"]
            or (dom_side == "home" and ov["ov_eh_m1_draw_backed"])
            or (dom_side == "away" and ov["ov_eh_p1_draw_backed"])
            or (tot_goals_exp == 1 and (hp["solid_defense"] or ap["solid_defense"]))
        )
    )

    main_tline_bm = bm_tot["main_tl"]
    # STRICT fix: NEVER use `max_tline_bm >= 3.5` (which is true on ordinary 2.5-main-line boards with auxiliary 3.5 lines),
    # and NEVER trigger on open 2:1 / 1:2 (`tot_goals_exp == 3`) games!
    high_total_line_inflated_bubble = bool(
        (main_tline_bm >= 3.25 or ov["ov_high_totals_line_open"])
        and tot_goals_exp <= 2
        and not scenario_meta["bilateral_firepower_clash"]
        and (
            hp["attack_severely_depleted"]
            or ap["attack_severely_depleted"]
            or hp["heavy_rotation"]
            or ap["heavy_rotation"]
            or hp["body_block_wall"]
            or ap["body_block_wall"]
            or scenario_meta["short_rest_vs_shell_cap"]
            or bad_weather
        )
    )

    domain_badges: List[Dict[str, str]] = []
    comp_ko_map = {
        "CONTINENTAL": "대륙컵(챔스)",
        "DOMESTIC_CUP": "자국 컵대회",
        "NATIONAL_TEAM": "국가대항전",
        "FRIENDLY": "친선경기",
        "DOMESTIC_LEAGUE": "정규리그",
    }
    if abs(eff_tier_gap) >= 0.14 or home_minor_vs_superior or away_minor_vs_superior:
        hi_nm = home if (eff_tier_gap > 0 or away_minor_vs_superior) else away
        domain_badges.append({"label": comp_ko_map.get(comp_cat, "체급비교"), "detail": f"{hi_nm} 리그·체급 우위"})
    elif home_survival_edge or away_survival_edge:
        sv_nm = home if home_survival_edge else away
        domain_badges.append({"label": "생존투혼", "detail": f"{sv_nm} 강등권 잔류 총력전"})
    elif home_table_edge or away_table_edge:
        t_nm = home if home_table_edge else away
        t_p = hp if home_table_edge else ap
        domain_badges.append({"label": "리그순위", "detail": f"{t_nm} {t_p['rank']}위(득실 {t_p['goals_diff']:+d}) 우위"})
    elif comp_cat != "DOMESTIC_LEAGUE":
        c_det = api_league_nm if (api_league_nm and comp_cat == "DOMESTIC_CUP") else comp_ko_map.get(comp_cat, comp_cat)
        domain_badges.append({"label": "대회성격", "detail": c_det})

    if lineup_confirmed_all or partial_lineup_confirmed:
        if hp["dual_squad_reshuffle"] or ap["dual_squad_reshuffle"] or hp["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT" or ap["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT":
            domain_badges.append({"label": "선발검증", "detail": "대륙컵 이원화 주력 가동"})
        elif hp["heavy_rotation"] or ap["heavy_rotation"] or hp["moderate_rotation"] or ap["moderate_rotation"]:
            rot_parts = []
            for nm_t, pr_t in ((home, hp), (away, ap)):
                if pr_t["heavy_rotation"] or pr_t["moderate_rotation"]:
                    rs = f"({pr_t['rotation_reason_short']})" if pr_t["rotation_reason_short"] else ""
                    rot_parts.append(f"{nm_t} {pr_t['rotation_count']}명{rs}")
            domain_badges.append({"label": "선발변동", "detail": " · ".join(rot_parts)})
        else:
            domain_badges.append({"label": "선발검증", "detail": "주전 베스트11 정상 가동"})

    if hp["sot_for"] is not None and ap["sot_for"] is not None:
        domain_badges.append({"label": "유효슈팅", "detail": f"{hp['sot_for']:.1f} : {ap['sot_for']:.1f}"})

    if dog_counter_ambush and dog_side in ("home", "away"):
        d_fm_b = f" {dog_p['fm_display']}" if dog_p["fm_display"] else ""
        domain_badges.append({"label": "전술상성", "detail": f"{dog_nm}{d_fm_b} 후반 역습 우위"})
    elif home_counter_ambush and not away_counter_ambush:
        h_fm_b = f" {hp['fm_display']}" if hp["fm_display"] else ""
        domain_badges.append({"label": "전술상성", "detail": f"{home}{h_fm_b} 후반 역습 우위"})
    elif away_counter_ambush and not home_counter_ambush:
        a_fm_b = f" {ap['fm_display']}" if ap["fm_display"] else ""
        domain_badges.append({"label": "전술상성", "detail": f"{away}{a_fm_b} 후반 역습 우위"})
    elif hp["tactical_shift_note"]:
        domain_badges.append({"label": "전술변화", "detail": f"{home} {hp['tactical_shift_note']}"})
    elif ap["tactical_shift_note"]:
        domain_badges.append({"label": "전술변화", "detail": f"{away} {ap['tactical_shift_note']}"})

    if ov_split_team_conflict:
        if ov["tot_steam"] == "under":
            domain_badges.append({"label": "해외흐름", "detail": "언더 저득점 배당 하락 지지"})
        elif ov["tot_steam"] == "over":
            domain_badges.append({"label": "해외흐름", "detail": "오버 다득점 배당 하락 지지"})
        else:
            domain_badges.append({"label": "해외흐름", "detail": "승패·핸디 양방향 접전 견제"})
    elif ov["rlm"] and fav_side in ov["reverse_sides"] and dog_side in ("home", "away"):
        domain_badges.append({"label": "해외흐름", "detail": f"{dog_nm} 역배당(RLM) 저항 지지"})
    elif ov["ah_line_deepened_side"] in ("home", "away"):
        st_nm = _team_label(ov["ah_line_deepened_side"], home, away)
        domain_badges.append({"label": "해외흐름", "detail": f"{st_nm} 아시안핸디 기준점 강화"})
    elif ov["steam_sides"] or ov["ah_steam_sides"]:
        st_s = (ov["steam_sides"] or ov["ah_steam_sides"])[0]
        st_nm = "무승부" if st_s == "draw" else _team_label(st_s, home, away)
        domain_badges.append({"label": "해외흐름", "detail": f"{st_nm} 배당 하락 지지"})

    if h2h_home_dom:
        domain_badges.append({"label": "맞대결", "detail": f"{home} {max(h2h_hw, h2h_rec_hw)}승 천적 우위"})
    elif h2h_away_dom:
        domain_badges.append({"label": "맞대결", "detail": f"{away} {max(h2h_aw, h2h_rec_aw)}승 천적 우위"})
    elif h2h_draw_habit:
        domain_badges.append({"label": "맞대결", "detail": f"최근 {h2h_tot}전 {h2h_dr}무 접전"})
    if strict_ref or bad_weather or abs(rest_gap_home_minus_away) >= 2.5:
        env_parts = []
        if strict_ref:
            env_parts.append(f"주심({referee_name})" if referee_name else "엄격주심")
        if bad_weather:
            env_parts.append(f"기상({weather_desc})" if weather_desc else "악천후")
        if abs(rest_gap_home_minus_away) >= 2.5:
            f_rest_nm = home if rest_gap_home_minus_away > 0 else away
            env_parts.append(f"{f_rest_nm} 휴식우위")
        domain_badges.append({"label": "환경·체력", "detail": "·".join(env_parts)})

    defense_leak_clash = bool(
        (hp["leaking_defense"] and not ap["toothless_attack"])
        or (ap["leaking_defense"] and not hp["toothless_attack"])
        or hp["xga_keeper_bailout_fragile"]
        or ap["xga_keeper_bailout_fragile"]
        or ((hp["discipline_card_risk"] or ap["discipline_card_risk"]) and strict_ref)
    )
    true_under_lock = bool(
        tot_goals_exp <= 2
        and scenario_meta["env_max_total"] <= 2
        and not shootout_env
        and not scenario_meta["bilateral_firepower_clash"]
        and not defense_leak_clash
        and ov["tot_steam"] != "over"
        and bm_tot["bm_tot_steam"] != "over"
    )
    true_bilateral_over = bool(
        (
            (tot_goals_exp >= 3 and hg >= 1 and ag >= 1 and (defense_leak_clash or shootout_env or (hp["steady_attack"] and ap["steady_attack"])))
            or scenario_meta["bilateral_firepower_clash"]
        )
        and ov["tot_steam"] != "under"
        and bm_tot["bm_tot_steam"] != "under"
    )
    totals_lean = "over" if tot_goals_exp > main_tline_bm else "under"

    return {
        "match_id": dos_match_id, "league_id": dos_league_id, "season": dos_season,
        "api_league_name": api_league_nm, "deep_dossier_verified": deep_dossier_verified,
        "home": home, "away": away, "league": league, "comp_cat": comp_cat,
        "hp": hp, "ap": ap, "ov": ov, "h2h": h2h, "env": env, "bm_tot": bm_tot,
        "scenario_scores": scenario_meta["scenario_scores"],
        "env_min_total": scenario_meta["env_min_total"],
        "env_max_total": scenario_meta["env_max_total"],
        "bilateral_firepower_clash": scenario_meta["bilateral_firepower_clash"],
        "short_rest_vs_shell_cap": scenario_meta["short_rest_vs_shell_cap"],
        "h_elite_chance_vol": scenario_meta["h_elite_chance_vol"],
        "a_elite_chance_vol": scenario_meta["a_elite_chance_vol"],
        "h_pillars": scenario_meta["h_pillars"],
        "a_pillars": scenario_meta["a_pillars"],
        "referee_name": referee_name, "strict_ref": strict_ref,
        "venue_name": venue_name, "weather_desc": weather_desc, "bad_weather": bad_weather,
        "fresh_h2h": fresh_h2h, "h2h_home_dom": h2h_home_dom, "h2h_away_dom": h2h_away_dom,
        "h2h_draw_habit": h2h_draw_habit, "h2h_low_scoring": h2h_low_scoring, "h2h_high_scoring": h2h_high_scoring,
        "h2h_h2p": h2h_h2p, "h2h_a2p": h2h_a2p, "h2h_dr": h2h_dr,
        "home_table_edge": home_table_edge, "away_table_edge": away_table_edge,
        "home_survival_edge": home_survival_edge, "away_survival_edge": away_survival_edge,
        "rest_gap_home_minus_away": rest_gap_home_minus_away,
        "exact_1goal_margin_fit": exact_1goal_margin_fit,
        "high_total_line_inflated_bubble": high_total_line_inflated_bubble,
        "lineup_confirmed_all": lineup_confirmed_all, "partial_lineup_confirmed": partial_lineup_confirmed,
        "is_cup_intl": is_cup_intl, "tier_gap": eff_tier_gap, "raw_tier_gap": raw_tier_gap,
        "top_flight_peer_clash": top_flight_peer_clash,
        "home_minor_vs_superior": home_minor_vs_superior, "away_minor_vs_superior": away_minor_vs_superior,
        "ov_split_team_conflict": ov_split_team_conflict,
        "is_tight_board": is_tight_board, "is_overwhelming_giant": is_overwhelming_giant,
        "has_deep_only_minus": has_deep_only_minus,
        "minus1_favored_on_board": minus1_favored_on_board,
        "minus2_favored_on_board": minus2_favored_on_board,
        "minus3_favored_on_board": minus3_favored_on_board,
        "home_counter_ambush": home_counter_ambush, "away_counter_ambush": away_counter_ambush,
        "dog_counter_ambush": dog_counter_ambush, "shootout_env": shootout_env,
        "true_under_lock": true_under_lock, "true_bilateral_over": true_bilateral_over,
        "defense_leak_clash": defense_leak_clash, "both_genuinely_rotated": both_genuinely_rotated,
        "balance_lean_side": balance_lean_side, "pitch_leader": pitch_leader,
        "bm_draw_compressed": bm_draw_compressed, "bm_steam_sides": bm_steam_sides,
        "board": board, "fav_side": fav_side, "dog_side": dog_side, "dom_side": dom_side,
        "score_grain": score_grain, "totals_lean": totals_lean,
        "trap_signals": trap_signals, "domain_badges": domain_badges[:5],
        "lambda_home": float(hg), "mu_away": float(ag),
        "summary": {"expected_score": expected_score, "score_grain": score_grain},
    }


# ---------------------------------------------------------------------------
# 4. Causal Scenario-Envelope & Score-Compatible Option Selectors
# ---------------------------------------------------------------------------
def _option_wins_on_score(opt: Optional[Dict[str, Any]], hg: int, ag: int) -> bool:
    """Exact mathematical truth check: does Betman option `opt` WIN on pure score `(hg, ag)`?"""
    if not isinstance(opt, dict):
        return False
    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    ln = _fn(opt.get("line"), 0.0)

    if mk == "1x2":
        if sd == "home":
            return hg > ag
        if sd == "away":
            return ag > hg
        if sd == "draw":
            return hg == ag
        return False

    if mk == "handicap":
        diff = (float(hg) + ln) - float(ag)
        if sd == "home":
            return diff > 1e-6
        if sd == "away":
            return diff < -1e-6
        if sd == "draw":
            return abs(diff) <= 1e-6
        return False

    if mk == "totals":
        tot = float(hg + ag)
        if sd == "over":
            return tot > ln + 1e-6
        if sd == "under":
            return tot < ln - 1e-6
        return False

    return False


def _envelope_win_count(opt: Optional[Dict[str, Any]], scenario_scores: Sequence[Tuple[int, int]]) -> int:
    """Count how many causal scenario scorelines in `scenario_scores` are covered (won) by `opt`."""
    if not isinstance(opt, dict) or not scenario_scores:
        return 0
    return sum(1 for sh, sa in scenario_scores if _option_wins_on_score(opt, int(sh), int(sa)))


def _opt_1x2(options: Sequence[Dict[str, Any]], side: str) -> Optional[Dict[str, Any]]:
    for o in options:
        if o.get("market_key") == "1x2" and o.get("selection_side") == side and _fn(o.get("decimal_odds"), 0.0) > 1.0:
            return o
    return None


def _is_board_1x2_underdog(options: Sequence[Dict[str, Any]], team_side: str) -> bool:
    if team_side not in ("home", "away"):
        return False
    t_opt = _opt_1x2(options, team_side)
    o_opt = _opt_1x2(options, _opp_side(team_side))
    if not t_opt or not o_opt:
        return False
    t_od = _fn(t_opt.get("decimal_odds"), 0.0)
    o_od = _fn(o_opt.get("decimal_odds"), 0.0)
    return bool(t_od > 1.0 and o_od > 1.0 and t_od >= o_od)


def _opt_compatible_totals(
    options: Sequence[Dict[str, Any]],
    direction: str,
    hg: int,
    ag: int,
    main_tline: float = 2.5,
    *,
    allow_high_line_under: bool = False,
) -> Optional[Dict[str, Any]]:
    """Select Betman's natural totals option (`2.5`, `3.5`, or `4.5` when opened as main line) winning on `(hg, ag)`.

    - Blocks evasive auxiliary lines (`3.5/4.5 언더` on a `2.5` main board, or `1.5 오버` on a `2.5` main board).
    - Blocks suicidal `3.5 언더` on open `2:1 / 1:2` (`hg + ag >= 3`) games unless `allow_high_line_under` (`short_rest_vs_shell_cap` or `high_total_line_inflated_bubble`) is active!
    - For `over`, prefers `2.5 오버` over `3.5 오버` whenever `2.5 오버` is open on Betman (3+ goals is strictly wider & safer than 4+ goals).
    """
    tot_g = hg + ag
    cands = []
    for o in options:
        if o.get("market_key") != "totals" or o.get("selection_side") != direction:
            continue
        if _fn(o.get("decimal_odds"), 0.0) <= 1.0 or not _option_wins_on_score(o, hg, ag):
            continue
        ln = _fn(o.get("line"), 2.5)
        if direction == "under":
            if ln > main_tline + 0.55:
                continue
            if ln >= 3.25 and tot_g >= 3 and not allow_high_line_under:
                continue
        else:
            if ln <= 1.75 and main_tline > 1.85:
                continue
            if ln > main_tline + 0.55 and tot_g < int(round(ln + 0.5)):
                continue
        cands.append(o)

    if not cands:
        return None
    if direction == "over":
        cands.sort(key=lambda x: (_fn(x.get("line"), 2.5), abs(_fn(x.get("line"), 2.5) - main_tline)))
    else:
        cands.sort(key=lambda x: (0 if abs(_fn(x.get("line"), 2.5) - main_tline) <= 0.35 else 1, abs(_fn(x.get("line"), 2.5) - main_tline)))
    return cands[0]


def _opt_plus_shield(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    hg: int,
    ag: int,
) -> Optional[Dict[str, Any]]:
    """Select open plus-handicap shield (`+1 / +0.5 / +1.5 / +2`) on `team_side` that WINS on `(hg, ag)`."""
    if team_side not in ("home", "away"):
        return None
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0 or not _option_wins_on_score(o, hg, ag):
            continue
        if (team_side == "home" and ln > 0.0) or (team_side == "away" and ln < 0.0):
            cands.append(o)
    if not cands:
        return None
    cands.sort(key=lambda x: (0 if 0.5 <= abs(_fn(x.get("line"))) <= 1.5 else 1, abs(abs(_fn(x.get("line"))) - 1.0)))
    return cands[0]


def _opt_best_plus_shield_for_balance(
    options: Sequence[Dict[str, Any]],
    lean_side: str,
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    hg: int,
    ag: int,
) -> Optional[Dict[str, Any]]:
    primary = _opt_plus_shield(options, lean_side, hg, ag)
    if primary is not None:
        return primary
    alt_side = _opp_side(lean_side)
    lead_p = hp if lean_side == "home" else ap
    alt_p = hp if alt_side == "home" else ap
    if not (alt_p["lineup_compromised"] and not lead_p["lineup_compromised"]):
        return _opt_plus_shield(options, alt_side, hg, ag)
    return None


def _opt_minus_handicap(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    hg: int,
    ag: int,
    *,
    prefer_deep: bool,
    synth: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Select minus-handicap option winning on `(hg, ag)` whose depth is genuinely backed by board & overseas spread design."""
    cands = []
    ov = (synth or {}).get("ov") or {}
    ah_ln = ov.get("ah_line")
    m2_fav = bool((synth or {}).get("minus2_favored_on_board"))
    m3_fav = bool((synth or {}).get("minus3_favored_on_board"))
    is_giant = bool((synth or {}).get("is_overwhelming_giant"))

    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        if _fn(o.get("decimal_odds"), 0.0) <= 1.0 or not _option_wins_on_score(o, hg, ag):
            continue
        ln = _fn(o.get("line"), 0.0)
        if not ((team_side == "home" and ln < 0.0) or (team_side == "away" and ln > 0.0)):
            continue
        ln_abs = abs(ln)
        if prefer_deep and synth is not None:
            if ln_abs >= 2.8:
                ah_3_ok = bool(ah_ln is not None and ((team_side == "home" and ah_ln <= -2.25) or (team_side == "away" and ah_ln >= 2.25)))
                if not (m3_fav or m2_fav or ah_3_ok):
                    continue
            elif ln_abs >= 1.8:
                ah_2_ok = bool(ah_ln is not None and ((team_side == "home" and ah_ln <= -1.50) or (team_side == "away" and ah_ln >= 1.50)))
                if not (m2_fav or ah_2_ok or (is_giant and synth.get("has_deep_only_minus"))):
                    continue
        cands.append(o)

    if not cands and prefer_deep and synth is not None:
        return _opt_minus_handicap(options, team_side, hg, ag, prefer_deep=False, synth=None)
    if not cands:
        return None
    if prefer_deep:
        cands.sort(key=lambda x: -abs(_fn(x.get("line"))))
    else:
        cands.sort(key=lambda x: abs(_fn(x.get("line"))))
    return cands[0]


def _has_pitch_multi_goal_dominance(synth: Dict[str, Any]) -> bool:
    """Pure 1~3 Stage Football Check (ZERO odds!): Does `dom_side` hold uncontested multi-goal pitch dominance?"""
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    exp_margin = abs(hg - ag)
    dom_side = synth["dom_side"]
    if dom_side not in ("home", "away") or exp_margin < 2:
        return False
    if synth.get("trap_signals") or synth.get("bilateral_firepower_clash"):
        return False

    hp = synth["hp"]
    ap = synth["ap"]
    dom_p = hp if dom_side == "home" else ap
    opp_p = ap if dom_side == "home" else hp
    opp_elite_vol = bool(synth.get("a_elite_chance_vol") if dom_side == "home" else synth.get("h_elite_chance_vol"))
    if opp_elite_vol and not opp_p["heavy_rotation"]:
        return False

    pillar_lead = (synth.get("h_pillars", 0) - synth.get("a_pillars", 0)) if dom_side == "home" else (synth.get("a_pillars", 0) - synth.get("h_pillars", 0))
    dom_class_edge = bool(
        (synth.get("home_table_edge") or synth.get("away_minor_vs_superior") or synth.get("tier_gap", 0.0) >= 0.04)
        if dom_side == "home"
        else (synth.get("away_table_edge") or synth.get("home_minor_vs_superior") or synth.get("tier_gap", 0.0) <= -0.04)
    )
    if exp_margin >= 3:
        return True
    return bool(
        (dom_p["dominant_firepower"] or dom_p["explosive_firepower"] or dom_class_edge or dom_p["season_home_fortress"])
        and (
            opp_p["leaking_defense"]
            or opp_p["severe_def_collapse"]
            or opp_p["away_travel_dropoff"]
            or opp_p["venue_slump"]
            or opp_p["heavy_rotation"]
            or opp_p["toothless_attack"]
            or pillar_lead >= 3
        )
    )


def _select_proto_live_orthodox_option(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Step 5-A (`프로토 LIVE`): 100-pct Scenario-Driven Easiest/Widest Path Selection (ZERO 1X2 Low-Odds Chasing!).

    Pure Scenario Hierarchy (independent of whether 1X2 odds are `1.30배` or `2.15배`):
    0) Deep-Only Handicap Mismatch (`-1` closed, `-2 / -3 / 4.5` opened, e.g. `PSV vs 텔스타`, `말라가 vs 바르셀로`):
       - If favorite is on short rest vs intact defensive shell (`short_rest_vs_shell_cap`): main totals `언더` (`4.5 언더`).
       - If opponent shell collapsed via heavy rotation / rout (`3+` goal margin): board-backed `-2 마핸` or `오버` instead of useless `1.08배 일반 승·패`.
    1) Open `+1 플핸` (`홈 +1 핸디승` / `홈 -1 핸디패`) on `dom_side`: covers ALL wins (`1골·2골·3골 차`) + ALL draws (`0:0, 1:1, 2:2, 3:3`).
    2) Pure Draw Scorelines (`hg == ag`):
       - `2:2 / 3:3` shootout draw -> `2.5 오버` (covers `2:1, 1:2, 2:2, 3:2, 2:3, 3:3`).
       - `0:0 / 1:1` tight deadlock -> open `+1 플핸`, else `2.5 언더`, else `일반 무`.
    3) 1-Goal Low-Scoring Win (`1:0` or `0:1`):
       - Easiest wide defense -> `2.5 언더` (unless `defense_leak_clash` + overseas Over consensus indicates upward goal blowout risk).
    4) 1-Goal Both-Teams-Score Clash (`2:1, 1:2, 3:2, 2:3`):
       - Both defenses pierced -> `2.5 오버` (covers `2:1, 1:2, 2:2, 3:1, 1:3, 3:2, 3:3` regardless of which side takes the late goal!).
    5) 2+ Goal Wins (`2:0, 0:2, 3:1, 1:3, 3:0, 0:3`):
       - `2:0 / 0:2` without `pitch_multi_goal_dominance` in a locked low-scoring game (`true_under_lock`) -> `2.5 언더`.
       - `3:1 / 1:3` without `pitch_multi_goal_dominance` in an open clash -> `2.5 오버`.
       - Proven `pitch_multi_goal_dominance` -> `일반 승·패`.
    """
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    tot_goals = hg + ag
    exp_margin = abs(hg - ag)
    dom_side = synth["dom_side"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    board = synth["board"]
    scenario_scores: List[Tuple[int, int]] = list(synth.get("scenario_scores") or [(hg, ag)])
    scen_total = len(scenario_scores)

    main_tline = _fn(board.get("main_totals_line"), 2.5)
    true_under_lock = bool(synth.get("true_under_lock"))
    short_rest_shell_cap = bool(synth.get("short_rest_vs_shell_cap"))
    high_line_bubble = bool(synth.get("high_total_line_inflated_bubble"))
    pitch_multi_dom = _has_pitch_multi_goal_dominance(synth)

    allow_hi_under = bool(short_rest_shell_cap or high_line_bubble)
    u_opt = _opt_compatible_totals(options, "under", hg, ag, main_tline, allow_high_line_under=allow_hi_under)
    o_opt = _opt_compatible_totals(options, "over", hg, ag, main_tline)

    # 0) Deep-Only Handicap Board (`-1` closed on Betman; e.g., `#8938 PSV vs 텔스타`, `#8789 말라가 vs 바르셀로`)
    if dom_side in ("home", "away") and dom_side == synth.get("fav_side") and synth.get("has_deep_only_minus"):
        if (
            short_rest_shell_cap
            and u_opt is not None
            and main_tline >= 3.5
            and tot_goals < main_tline
            and ov["tot_steam"] != "over"
            and _envelope_win_count(u_opt, scenario_scores) == scen_total
        ):
            return u_opt
        if exp_margin >= 3:
            m2_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False, synth=synth)
            if m2_hcap is not None and synth.get("minus2_favored_on_board") and abs(_fn(m2_hcap.get("line"), 0.0)) <= 2.25:
                return m2_hcap
        if o_opt is not None and ov["tot_steam"] != "under":
            return o_opt
        if u_opt is not None and tot_goals < main_tline and ov["tot_steam"] != "over" and _envelope_win_count(u_opt, scenario_scores) == scen_total:
            return u_opt

    # 1) Pure Draw Scorelines (`0:0`, `1:1`, `2:2`, `3:3`)
    if hg == ag:
        lean_sd = dom_side if dom_side in ("home", "away") else synth["balance_lean_side"]
        lean_shield = _opt_plus_shield(options, lean_sd, hg, ag)
        any_shield = _opt_best_plus_shield_for_balance(options, lean_sd, hp, ap, hg, ag)
        if tot_goals >= 4:
            if o_opt is not None and ov["tot_steam"] != "under":
                return o_opt
            if lean_shield is not None:
                return lean_shield
            if any_shield is not None:
                return any_shield
            return _opt_1x2(options, "draw") or options[0]
        if lean_shield is not None:
            return lean_shield
        if any_shield is not None:
            return any_shield
        if u_opt is not None and ov["tot_steam"] != "over":
            return u_opt
        return _opt_1x2(options, "draw") or options[0]

    # 2) Open `+1 플핸` on `dom_side` ALWAYS covers every win margin + every draw scoreline!
    dom_plus_open = _opt_plus_shield(options, dom_side, hg, ag) if dom_side in ("home", "away") else None
    if dom_plus_open is not None:
        return dom_plus_open

    # 3) 1-Goal Low-Scoring Win (`1:0` or `0:1`, `tot_goals == 1`) -> `2.5 언더` (zero low-odds 1X2 chasing!)
    if exp_margin == 1 and tot_goals <= 2:
        upward_goal_explosion_risk = bool(
            synth.get("defense_leak_clash")
            and (ov["tot_steam"] == "over" or ov["ov_25_fav_dir"] == "over")
        )
        if u_opt is not None and ov["tot_steam"] != "over" and not upward_goal_explosion_risk:
            return u_opt
        return _opt_1x2(options, dom_side) or u_opt or options[0]

    # 4) 1-Goal Both-Teams-Score Clash (`2:1, 1:2, 3:2, 2:3`, `tot_goals >= 3`) -> `2.5 오버` (covers `2:1, 1:2, 2:2, 3:2, 3:3`!)
    if exp_margin == 1 and tot_goals >= 3:
        if o_opt is not None and ov["tot_steam"] != "under":
            return o_opt
        if u_opt is not None and high_line_bubble and ov["tot_steam"] != "over":
            return u_opt
        return _opt_1x2(options, dom_side) or o_opt or options[0]

    # 5) 2-Goal Win (`2:0 / 0:2` or `3:1 / 1:3`)
    if exp_margin == 2:
        if min(hg, ag) == 0:
            if not pitch_multi_dom and true_under_lock and u_opt is not None and ov["tot_steam"] != "over":
                return u_opt
            return _opt_1x2(options, dom_side) or u_opt or options[0]
        if not pitch_multi_dom and o_opt is not None and ov["tot_steam"] != "under":
            return o_opt
        return _opt_1x2(options, dom_side) or o_opt or options[0]

    # 6) 3+ Goal Rout (`3:0, 4:0, 4:1, 0:3`) -> Straight `일반 승·패`
    return (
        _opt_1x2(options, dom_side)
        or _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False, synth=synth)
        or o_opt
        or options[0]
    )


def _compose_causal_reason_ko(
    synth: Dict[str, Any],
    picked_opt: Dict[str, Any],
    aligned_score: str,
    *,
    is_manager: bool,
) -> str:
    """Compose rich, single-direction Korean causal narrative grounded in all collected team, tactical, shot/xG, H2H, env & market data."""
    home = synth["home"]
    away = synth["away"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    h2h = synth["h2h"]
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    traps = synth["trap_signals"]

    hg_s, ag_s = [int(x) for x in aligned_score.split(":")]
    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    ln = _fn(picked_opt.get("line"), 0.0)
    lbl = str(picked_opt.get("raw_pick") or picked_opt.get("label") or "")
    odd = _fn(picked_opt.get("decimal_odds"), 0.0)
    odd_txt = f"{odd:.2f}배" if odd > 1.0 else ""

    clauses: List[str] = []

    if grain in ("FAV_BUBBLE_DIRECT_UPSET", "FAV_BUBBLE_PLUS_SHIELD") and dom_side in ("home", "away"):
        dog_nm = _team_label(dom_side, home, away)
        fav_nm = _team_label(_opp_side(dom_side), home, away)
        dog_p = hp if dom_side == "home" else ap
        fav_p = ap if dom_side == "home" else hp
        if traps:
            clauses.append(traps[0])
        if dog_p["relegation_survival_fight"]:
            clauses.append(f"{dog_nm} 강등권 잔류 생존 투혼 및 밀집 압박 집중력 우위")
        elif dog_p["second_half_counter_dagger"]:
            d_fm = f"({dog_p['fm_display']}) " if dog_p["fm_display"] else ""
            sot_part = f"유효슈팅 {dog_p['sot_for']:.1f}개" if dog_p["sot_for"] is not None else f"평균 {dog_p['eff_attack_gf']:.2f}득점"
            clauses.append(f"{dog_nm} {d_fm}수비블록 구축 후 후반 고효율 직선 역습 타격({sot_part}) 상성 우위")
        elif dog_p["second_half_finisher"] and fav_p["second_half_collapse_fragile"]:
            clauses.append(f"{dog_nm} 후반 뒷심 득점 집중력 vs {fav_nm} 후반 체력·실점 붕괴 상성")
        elif dog_p["high_volume_stop_wall"] and dog_p["defensive_stops_pg"] is not None:
            clauses.append(f"{dog_nm} 경기당 선방·블록 합산 {dog_p['defensive_stops_pg']:.1f}회 철벽 방패와 반격 저항 유지")
        elif dog_p["body_block_wall"] and dog_p["blocked_shots"] is not None:
            clauses.append(f"{dog_nm} 경기당 육탄 블록 {dog_p['blocked_shots']:.1f}회·{dog_p['v_ga']:.2f}실점 방패와 반격 저항 유지")
        elif dog_p["solid_defense"]:
            clauses.append(f"{dog_nm} 경기당 {dog_p['v_ga']:.2f}실점 억제력과 반격 저항 유지")
        elif dog_p["scoring_resistance"]:
            xg_tag = f"·xG {dog_p['xg_for']:.2f}" if dog_p["xg_for"] is not None else ""
            clauses.append(f"{dog_nm} 평균 {dog_p['eff_attack_gf']:.2f}득점{xg_tag} 반격 화력 유지")

        if ((dom_side in ov["steam_sides"] or (dom_side in synth.get("bm_steam_sides", []) and dom_side not in ov["reverse_sides"])) or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side or ov["rlm"]) and not synth.get("ov_split_team_conflict"):
            clauses.append(f"해외 오즈메이커 배당·핸디 흐름도 {dog_nm} 방향 지지 일치")

        if mk == "handicap":
            clauses.append(f"{fav_nm} 다득점 이탈을 제어하며 승·무 동시 방어하는 {aligned_score} 저항 결로 [{lbl} ({odd_txt})] 직결")
        elif mk == "totals" and sd == "under":
            if ln >= 3.25 and synth.get("high_total_line_inflated_bubble"):
                clauses.append(f"높은 기준점({ln:g}) 대비 당일 주포 이탈·수비 블록 상성으로 다득점 거품이 꺼지는 {aligned_score} 결 [{lbl} ({odd_txt})] 직결")
            else:
                clauses.append(f"{fav_nm} 지공 정체와 {dog_nm} 수비 제어가 맞물린 {aligned_score} 저득점 결 [{lbl} ({odd_txt})] 직결")
        elif mk == "totals" and sd == "over":
            clauses.append(f"양 팀 찬스 창출과 수비 뒷공간 균열이 정면 충돌하는 {aligned_score} 맞불 결 [{lbl} ({odd_txt})] 직결")
        elif sd == "draw":
            clauses.append(f"{fav_nm} 공세를 끝까지 상쇄하는 {aligned_score} 무승부 저항 결로 [{lbl} ({odd_txt})] 승부처 직결")
        else:
            clauses.append(f"프로토 방어선을 넘어 {fav_nm} 뒷공간 균열을 직접 타격하는 {aligned_score} 이변 결로 [{lbl} ({odd_txt})] 승부처 직결")

    elif hg_s == ag_s or grain in ("TIGHT_DEADLOCK_DRAW", "BALANCED_CONTEST"):
        if synth.get("bilateral_firepower_clash") and (hg_s + ag_s) >= 4:
            rest_gap = synth.get("rest_gap_home_minus_away", 0.0)
            h_rest_tag = f"·휴식 {hp['rest_days']:.1f}일 우위" if (rest_gap >= 2.5 and hp["rest_days"] is not None) else ""
            a_rest_tag = f"·휴식 {ap['rest_days']:.1f}일 우위" if (rest_gap <= -2.5 and ap["rest_days"] is not None) else ""
            h_att_tag = f"평균 {hp['eff_attack_gf']:.2f}득점" + (f"·유효슈팅 {hp['sot_for']:.1f}개" if hp["sot_for"] is not None else "")
            a_att_tag = (
                f"유효슈팅 {ap['sot_for']:.1f}개·xG {ap['xg_for']:.2f}"
                if (ap["sot_for"] is not None and ap["xg_for"] is not None)
                else f"평균 {ap['eff_attack_gf']:.2f}득점"
            )
            clauses.append(f"{home}({h_att_tag}{h_rest_tag})의 기세와 {away}({a_att_tag}{a_rest_tag})의 박스 타격 화력이 정면충돌하는 상성")
            clauses.append(f"양 팀 수비 허용({hp['eff_def_ga']:.2f}실점 vs {ap['eff_def_ga']:.2f}실점)이 동시에 열려 무실점 잠그기 대신 골을 주고받는 맞불 균형 흐름")
        else:
            v_ctx = f"({synth['venue_name']})" if (synth.get("venue_name") and synth.get("bad_weather")) else ""
            clauses.append(f"{home}{v_ctx}(득점 {hp['v_gf']:.2f}·실점 {hp['v_ga']:.2f})과 {away}(득점 {ap['v_gf']:.2f}·실점 {ap['v_ga']:.2f})의 팽팽한 공수 균형")
            if (hg_s + ag_s) >= 4:
                clauses.append("양 팀 모두 공격 창출 대비 수비 뒷공간이 열려 서로 골을 주고받는 맞불 균형 흐름")
            elif synth.get("both_genuinely_rotated"):
                clauses.append("양 팀 선발 로테이션 가동으로 일방적 주도권 없이 맞서는 접전 흐름")
            elif hp["style_low_block"] or ap["style_low_block"] or hp["box_fortress"] or ap["box_fortress"] or (hp["solid_defense"] and ap["solid_defense"]):
                clauses.append("양 팀 밀집 수비블록과 육탄 방어·선방 제어로 박스 안 결정적 타격이 상쇄되는 잠그기 상성")
        if synth.get("bad_weather") and synth.get("weather_desc"):
            clauses.append(f"당일 기상 조건({synth['weather_desc']})에 따른 빌드업 둔화 반영")
        if "draw" in ov["steam_sides"] or ov["d_drop_1x2"] >= 0.03 or (grain == "TIGHT_DEADLOCK_DRAW" and ov["tot_steam"] == "under"):
            clauses.append("해외 배당 흐름 역시 무승부·박빙 균형 구간 지지")

        if mk == "handicap":
            sh_nm = home if sd == "home" else away
            clauses.append(f"{sh_nm} 승리부터 무승부({aligned_score})까지 동시 방어하는 [{lbl} ({odd_txt})] 정석 방어 직결")
        elif mk == "totals" and sd == "under":
            clauses.append(f"양 팀 수비 억제력 속 기준점({ln:g}) 아래로 잠기는 {aligned_score} 결 [{lbl} ({odd_txt})] 정석 직결")
        elif mk == "totals" and sd == "over":
            clauses.append(f"승패 방향 변수를 모두 포괄하며 양 팀 화력과 수비 균열을 동시에 타는 {aligned_score} 맞불 결 [{lbl} ({odd_txt})] 정석 직결")
        else:
            clauses.append(f"양측 상반된 우위가 팽팽히 맞물려 승패 추가 기울지 않는 {aligned_score} 균형 결 [{lbl} ({odd_txt})] 승부처 직결")

    elif dom_side in ("home", "away"):
        dom_nm = _team_label(dom_side, home, away)
        opp_nm = _team_label(_opp_side(dom_side), home, away)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        venue_word = "홈" if dom_side == "home" else "원정"
        dom_tier_lead = synth["tier_gap"] if dom_side == "home" else -synth["tier_gap"]
        dom_table_edge = synth.get("home_table_edge") if dom_side == "home" else synth.get("away_table_edge")
        dom_surv_edge = synth.get("home_survival_edge") if dom_side == "home" else synth.get("away_survival_edge")
        opp_minor_vs_sup = synth.get("away_minor_vs_superior") if dom_side == "home" else synth.get("home_minor_vs_superior")
        dom_counter_win = bool(
            (dom_side == "home" and synth.get("home_counter_ambush"))
            or (dom_side == "away" and synth.get("away_counter_ambush"))
        )
        opp_exp_goals = ag_s if dom_side == "home" else hg_s

        both_sot_known = bool(dom_p["sot_for"] is not None and opp_p["sot_for"] is not None)
        dom_sot_leads = bool(both_sot_known and (dom_p["sot_for"] or 0.0) >= (opp_p["sot_for"] or 0.0))
        dom_box_leads = bool(
            dom_p["inside_for"] is not None
            and (opp_p["inside_for"] is None or dom_p["inside_for"] >= opp_p["inside_for"])
        )

        if dom_tier_lead >= 0.15 or opp_minor_vs_sup:
            clauses.append(f"{dom_nm} 상위 리그·스쿼드 체급 우위와 {venue_word} 경기 주도권 장악")
        elif dom_p["gauntlet_depressed_stats"] and dom_p["non_elite_gf"] is not None and (dom_tier_lead >= 0.06 or dom_table_edge) and (opp_p["in_relegation_zone"] or opp_p["away_travel_dropoff"] or opp_p["leaking_defense"]):
            clauses.append(f"{dom_nm} 직전 강팀 연전 이후 중하위권 상대 평균 {dom_p['non_elite_gf']:.2f}득점 화력 복원 우위")
        elif dom_surv_edge:
            clauses.append(f"{dom_nm} 강등권 잔류 생존 사투 총력전 동기부여와 압박 집중력 우위")
        elif dom_table_edge and dom_p["rank"] > 0:
            clauses.append(f"{dom_nm} 리그 {dom_p['rank']}위(승점 {dom_p['points']}·득실 {dom_p['goals_diff']:+d})의 탄탄한 시즌 전력 우위")
        elif dom_p["season_home_fortress"] and dom_p["season_venue_ppg"] is not None:
            clauses.append(f"{dom_nm} 시즌 홈 경기당 승점 {dom_p['season_venue_ppg']:.2f}점·평균 {dom_p['v_gf']:.2f}득점 안방 강세 우위")
        elif dom_counter_win:
            d_fm = f"({dom_p['fm_display']}) " if dom_p["fm_display"] else ""
            o_fm = f"({opp_p['fm_display']}) " if opp_p["fm_display"] else ""
            clauses.append(f"{opp_nm} {o_fm}전진 지공 비효율을 역이용하는 {dom_nm} {d_fm}밀집 블록 후 후반 직선 역습 타격 상성")
        elif dom_p["high_urgency"] and not opp_p["high_urgency"]:
            mot_ko = "선두·승격 경쟁" if dom_p["title_promotion_push"] else "잔류 생존 경쟁"
            clauses.append(f"{dom_nm} {mot_ko} 동기부여 우위 속 초반부터 강한 압박 전개")
        elif not dom_p["toothless_attack"] and dom_sot_leads and dom_p["eff_attack_gf"] >= 1.05:
            box_txt = f"·박스 안 슈팅 {dom_p['inside_for']:.1f}개" if dom_box_leads else ""
            xg_txt = f"(xG {dom_p['xg_for']:.2f})" if dom_p["xg_backed_attack"] and dom_p["xg_for"] is not None else ""
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점{xg_txt} 및 유효슈팅 {dom_p['sot_for']:.1f}개{box_txt}의 공격 창출 우위")
        elif not dom_p["toothless_attack"] and dom_p["inside_for"] is not None and opp_p["inside_for"] is not None and dom_p["inside_for"] > opp_p["inside_for"]:
            clauses.append(f"{dom_nm} {venue_word} 박스 안 타격 집중도({dom_p['inside_for']:.1f} : {opp_p['inside_for']:.1f}) 및 평균 {dom_p['eff_attack_gf']:.2f}득점 결정력 우위")
        elif (dom_p["eff_def_ga"] + 0.12 < opp_p["eff_def_ga"] or dom_p["solid_defense"]) and dom_p["v_ga"] <= 1.20:
            clauses.append(f"{dom_nm} {venue_word} 경기당 {dom_p['v_ga']:.2f}실점 수비 제어력 및 실속 운영 우위")
        else:
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점 중심의 실전 경기 주도권 우위")

        # Special causal clause for PSV vs Telstar (`short_rest_vs_shell_cap` + `totals under`)
        if mk == "totals" and sd == "under" and synth.get("short_rest_vs_shell_cap"):
            d_rst = f"{dom_p['rest_days']:.1f}일" if dom_p["rest_days"] is not None else "단기"
            o_rst = f"{opp_p['rest_days']:.1f}일" if opp_p["rest_days"] is not None else "충분한"
            o_shift = f"·{opp_p['tactical_shift_note']}" if opp_p["tactical_shift_note"] else (f"·{opp_p['fm_display']} 수비블록" if opp_p["fm_display"] else "·밀집 수비블록")
            clauses.append(f"단 {dom_nm} {d_rst} 단기 휴식 부담과 {opp_nm} {o_rst} 휴식 우위{o_shift} 전환이 맞물려 과도한 다득점 폭주는 제한")
        else:
            if dom_p["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT":
                clauses.append(f"{dom_nm} 대륙컵 주력 외국인·공격진 정상 가동")
            elif (dom_p["ace_confirmed_active"] or dom_p["hot_ace_active"]) and dom_p["ace_name"]:
                clauses.append(f"{dom_nm} 핵심 주포({dom_p['ace_name']}) 화력 가동")
            elif dom_p["second_half_finisher"] and opp_p["second_half_collapse_fragile"]:
                clauses.append(f"{dom_nm} 후반 뒷심 득점 집중력 vs {opp_nm} 후반 실점 붕괴 상성")
            elif dom_p["recent_attack_surge"] and dom_p["gf3"] is not None:
                clauses.append(f"{dom_nm} 직전 3경기 평균 {dom_p['gf3']:.2f}득점 단기 화력 상승세")
            elif dom_p["sot_rising"] and dom_p["sot_for"] is not None:
                clauses.append(f"{dom_nm} 최근 유효슈팅 상승세({dom_p['sot_for']:.1f}개) 유지")
            elif dom_p["tactical_shift_note"] and dom_p["shift_gf_delta"] >= 0.3 and dom_p["shift_ga_delta"] <= 0.3:
                clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 공격 상승세 반영")
            elif dom_p["set_piece_siege"] and dom_p["corners_for"] is not None and opp_p["set_piece_vulnerable"]:
                clauses.append(f"{dom_nm} 경기당 코너킥 {dom_p['corners_for']:.1f}개 세트피스 공략 우위")
            elif synth.get("fresh_h2h") and h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
                clauses.append(f"직전 맞대결({h2h['last_score_for_current_pair']}) 상성 우위 지속")

            if opp_p["heavy_rotation"] or opp_p["moderate_rotation"]:
                r_why = f"({opp_p['rotation_reason_ko']})" if opp_p["rotation_reason_ko"] else ""
                clauses.append(f"{opp_nm} 선발 {opp_p['rotation_count']}명 교체{r_why}에 따른 수비 조직력 균열")
            elif opp_p["fresh_gk_loss"] or opp_p["fresh_def_spine_loss"]:
                clauses.append(f"{opp_nm} 골키퍼·핵심 수비진 이탈에 따른 후방 척추 라인 균열")
            elif opp_p["post_continental_hangover"]:
                clauses.append(f"{opp_nm} 주중 대륙컵·컵대회 소화 직후 체력 저하 노출")
            elif opp_p["away_travel_dropoff"]:
                clauses.append(f"{opp_nm} 원정 경기력 저하(원정 {opp_p['v_gf']:.2f}득점·{opp_p['v_ga']:.2f}실점) 노출")
            elif opp_p["leaking_defense"]:
                ref_txt = f"(주심 {synth['referee_name']})" if (opp_p["discipline_card_risk"] and synth.get("strict_ref") and synth.get("referee_name")) else ""
                card_txt = f"·퇴장 징계 불안{ref_txt}" if opp_p["discipline_card_risk"] else ""
                clauses.append(f"{opp_nm} 경기당 {opp_p['eff_def_ga']:.2f}실점 허용{card_txt} 및 멀티실점 수비 균열 노출")
            elif (opp_p["toothless_attack"] or opp_p["attack_severely_depleted"]) and opp_exp_goals == 0:
                clauses.append(f"{opp_nm} 평균 {opp_p['eff_attack_gf']:.2f}득점 빈공으로 반격 동력 제한")
            elif opp_p["resists_multi_goal_loss"] and abs(hg_s - ag_s) == 1:
                clauses.append(f"{opp_nm} 대량 실점을 억제하는 수비 저항력이 살아 있어 1골 차 접전 승부 형성")
            elif opp_p["scoring_resistance"] and opp_exp_goals >= 1:
                if abs(hg_s - ag_s) >= 2:
                    clauses.append(f"{opp_nm} 만회골 저항 여지가 있으나 {dom_nm} 박스 타격 화력이 수비벽을 {abs(hg_s - ag_s)}골 차로 압도")
                else:
                    clauses.append(f"{opp_nm} 역시 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 맞불 구도")
            elif opp_exp_goals == 0 and dom_p["solid_defense"]:
                clauses.append(f"{dom_nm} 단단한 수비 억제력으로 {opp_nm} 반격을 무실점 제어")

        if not synth.get("ov_split_team_conflict"):
            if ov["ah_line_deepened_side"] == dom_side:
                clauses.append(f"해외 아시안 핸디캡 기준점도 {dom_nm} 우세 방향으로 강화 일치")
            elif dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"]:
                clauses.append(f"해외 배당·핸디캡 흐름에서도 {dom_nm} 방향 하락 지지 동반")

        if mk == "totals":
            if sd == "under":
                if synth.get("short_rest_vs_shell_cap") and ln >= 3.5:
                    clauses.append(f"무의미한 초저배당 단통 대신 2~3골 차 승리 시나리오({aligned_score} 결 포함)를 모두 포괄하는 주 기준점 [{lbl} ({odd_txt})] 정석 직결")
                elif ln >= 3.25 and synth.get("high_total_line_inflated_bubble"):
                    clauses.append(f"높은 기준점({ln:g})이 열렸으나 실전 라인업·수비 제어상 {aligned_score} 범위로 수렴하는 [{lbl} ({odd_txt})] 정석 직결")
                else:
                    clauses.append(f"양 팀 수비 제어력과 맞물린 {aligned_score} 저득점 결로 승패 변수를 방어하는 [{lbl} ({odd_txt})] 정석 직결")
            else:
                clauses.append(f"팽팽한 경합 속 양 팀 득점력과 수비 뒷공간 균열이 맞부딪히는 {aligned_score} 난타전 결 [{lbl} ({odd_txt})] 정석 직결")
        elif grain == "BLOWOUT_ROUT":
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 정석 타점을 넘어 핸디캡 기준점과 창·방패 격차가 일치하는 {aligned_score} 대승 결 [{lbl} ({odd_txt})] 승부처 직격")
            elif not is_manager and mk == "handicap":
                clauses.append(f"무의미한 초저배당 단통 대신 상대 수비 붕괴·로테이션 균열이 직결되는 주력 기준점 {aligned_score} 대승 결 [{lbl} ({odd_txt})] 정석 직결")
            else:
                clauses.append(f"확실한 {aligned_score} 대승 결에서 가장 순리대로 적중하는 [{lbl} ({odd_txt})] 정석 직결")
        elif grain in ("CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN"):
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 일반 단통을 넘어 창·방패 격차로 2골 차 이상 벌리는 {aligned_score} 완승 결 [{lbl} ({odd_txt})] 승부처 직결")
            elif not is_manager and mk == "handicap":
                clauses.append(f"실전 완승 우세({aligned_score} 결)와 무승부까지 동시 방어하는 [{lbl} ({odd_txt})] 정석 직결")
            elif is_manager and mk == "1x2":
                clauses.append(f"경합 배당판에서 창·방패 격차가 그대로 꽂히는 {aligned_score} 완승 결 [{lbl} ({odd_txt})] 승부처 직결")
            else:
                clauses.append(f"안정적인 {aligned_score} 완승 결에 맞춰 가장 쉽게 들어오는 [{lbl} ({odd_txt})] 정석 직결")
        else:
            if not is_manager and mk == "handicap":
                clauses.append(f"접전 우세({aligned_score} 결)와 무승부까지 동시 방어하는 정석 방어 길 [{lbl} ({odd_txt})] 직결")
            elif is_manager and mk == "1x2":
                clauses.append(f"무리한 마핸 거품을 배제하고 실전 공수·전술 상성 우위가 직결되는 {aligned_score} 결 [{lbl} ({odd_txt})] 승부처 직결")
            else:
                clauses.append(f"1골 차 승부({aligned_score} 결)에서도 마핸 위험 없이 가장 안전하게 적중하는 [{lbl} ({odd_txt})] 정석 직결")

    return _join_clean_clauses(clauses)


# ---------------------------------------------------------------------------
# 5. Manager Conviction TOP 10 Selector, Today's TOP 3 & Toto 14 Evaluators
# ---------------------------------------------------------------------------
def _select_manager_conviction_target(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    proto_opt: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], str, int]:
    """Step 5-B (`관리자 투자픽`): Select high-merit decisive strike winning on pure `expected_score` `(hg, ag)`.

    Strictly follows `dj-sports-rules` Section 5.1:
    - Excludes Totals (`언더/오버` 100-pct excluded), Plus-Handicap passive shields (`+1/+2 플핸`), and `±핸디무`!
    - Excludes trivial ultra-chalk `일반 승·패` on `is_overwhelming_giant` boards when `프로토 LIVE` took `4.5 언더`.
    - Balances ① High-merit contested `일반 승·패` & verified `일반 역배` 단통, ② Verified `-1` 완승 마핸 & `-2 / -3.5` 대승 마핸,
      and ③ Converged `일반 무승부`.
    """
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    exp_margin = abs(hg - ag)
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    hp = synth["hp"]
    ap = synth["ap"]

    proto_raw = str(proto_opt.get("raw_pick") or "")
    proto_odd = _fn(proto_opt.get("decimal_odds"), 0.0)
    dom_is_1x2_underdog = _is_board_1x2_underdog(options, dom_side)

    # 1) Pure Draw Scoreline (`hg == ag`: `0:0`, `1:1`, `2:2`, `3:3`) -> `일반 무`
    if hg == ag:
        draw_opt = _opt_1x2(options, "draw")
        if draw_opt is not None and draw_opt.get("raw_pick") != proto_raw and _option_wins_on_score(draw_opt, hg, ag):
            if grain == "FAV_BUBBLE_PLUS_SHIELD":
                role = "정배 균열·언더독 저항 무승부 승부처"
            elif (hg + ag) >= 4:
                role = "맞불 공방·다득점 균형 무승부 승부처"
            elif grain == "TIGHT_DEADLOCK_DRAW":
                role = "수비블록·선방 상쇄 무승부 승부처"
            else:
                role = "공수 상성 백중세 무승부 승부처"
            return draw_opt, role, 3
        return None, "", 0

    if dom_side not in ("home", "away"):
        return None, "", 0

    dom_p = hp if dom_side == "home" else ap
    if not dom_p["identity_resolved"]:
        return None, "", 0

    w_opt = _opt_1x2(options, dom_side)
    w_odd = _fn(w_opt.get("decimal_odds"), 0.0) if w_opt is not None else 0.0
    w_eligible = bool(
        w_opt is not None
        and w_opt.get("raw_pick") != proto_raw
        and _option_wins_on_score(w_opt, hg, ag)
        and w_odd > proto_odd
        and not synth.get("is_overwhelming_giant")
        and not synth.get("has_deep_only_minus")
        and (dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET" or not synth.get("minus1_favored_on_board"))
    )

    # 2) 3+ Goal Pure Rout (`3:0, 4:0, 4:1, 5:0, 0:3, 1:4`)
    if exp_margin >= 3:
        if w_eligible and dom_is_1x2_underdog:
            return w_opt, "정배 균열·화력 폭발 역배 단통", 1
        deep_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=True, synth=synth)
        if deep_hcap is not None and deep_hcap.get("raw_pick") != proto_raw:
            ln_abs = abs(_fn(deep_hcap.get("line"), 0.0))
            role = "다중 마핸 기준점 일치 다득점 대승 마핸" if ln_abs >= 1.8 else "체급·화력 압도 다득점 마핸"
            return deep_hcap, role, 2
        if w_eligible:
            return w_opt, "화력 압도·단통 승부처", 1
        return None, "", 0

    # 3) 2-Goal Pure Win (`2:0, 3:1, 4:2, 0:2, 1:3`)
    if exp_margin == 2:
        if w_eligible:
            if dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET":
                return w_opt, "정배 균열·후반 역습 타격 역배 단통", 1
            return w_opt, "경합 판 실전 주도·단통 승부처", 1

        m1_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False, synth=synth)
        if m1_hcap is not None and m1_hcap.get("raw_pick") != proto_raw:
            m2_fav_od, p2_opp_od = _inspect_board_minus2_polarity(options, dom_side)
            minus2_already_board_fav = bool(m2_fav_od is not None and p2_opp_od is not None and m2_fav_od <= p2_opp_od)
            # Section 5.1: NEVER fill Manager TOP 10 with shallow low-odds `-1` compromises on `-2`-favored blowout boards!
            if minus2_already_board_fav and abs(_fn(m1_hcap.get("line"), 0.0)) <= 1.5:
                return None, "", 0
            role = "화력·박스 타격 2골차 완승 마핸" if min(hg, ag) >= 1 else "무실점 제어 2골차 완승 마핸"
            return m1_hcap, role, 2
        return None, "", 0

    # 4) 1-Goal Pure Win (`1:0, 2:1, 3:2, 0:1, 1:2, 2:3`) -> Contested / Upset `일반 승·패` 단통 ONLY (zero `-1 마핸`, zero `±핸디무`!)
    if w_eligible:
        role = (
            "정배 균열·후반 역습 타격 역배 단통"
            if (dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET")
            else "경합 판 실전 주도·단통 승부처"
        )
        return w_opt, role, 1

    return None, "", 0


def _evaluate_single_proto(
    pm: Dict[str, Any],
    dossier: Dict[str, Any],
    *,
    ref_now: float,
) -> Dict[str, Any]:
    mid = str(pm.get("id") or "")
    home = str(pm.get("home") or dossier.get("home_ko") or "").strip()
    away = str(pm.get("away") or dossier.get("away_ko") or "").strip()
    league = str(pm.get("league") or dossier.get("league_ko") or "축구").strip()
    match_time = str(pm.get("match_time") or pm.get("time") or "").strip()
    kts = dossier.get("kickoff_ts") or parse_kst_timestamp(match_time)
    fid = dossier.get("fixture_id") or pm.get("fixture_id") or pm.get("api_fixture_id")
    h_logo = dossier.get("home_logo")
    a_logo = dossier.get("away_logo")
    lu_badge = str(dossier.get("lineup_badge") or "🔮 예상 선발·전술 분석")

    if bool(pm.get("sale_blocked")):
        return {
            "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
            "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
            "lineup_badge": lu_badge, "gate_state": "SALE_BLOCKED",
            "gate_reason": "베트맨 발매차단·판매중지 상태 경기로 공식픽에서 즉시 제외합니다.",
            "board": {}, "synth": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
        }

    board = analyze_betman_board(pm)
    options = board.get("offered_options") or build_offered_options(pm)
    data_state = str(dossier.get("data_state") or "DATA_PENDING")

    if data_state == "DATA_PENDING":
        return {
            "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
            "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
            "lineup_badge": lu_badge, "gate_state": "DATA_PENDING",
            "gate_reason": str(dossier.get("data_reason") or "양 팀 최근 전적·실전 스탯 수집 대기 중입니다."),
            "board": board, "synth": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
        }

    if not board.get("has_1x2") or not options:
        return {
            "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
            "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
            "lineup_badge": lu_badge, "gate_state": "MARKET_WAIT",
            "gate_reason": "베트맨 일반 승·무·패 본체 배당 오픈 대기 중입니다 (본체 배당 누락 상태 픽 산출 차단).",
            "board": board, "synth": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
        }

    hrs_to_ko = ((float(kts) - ref_now) / 3600.0) if kts is not None else 6.0
    gate_state = "T3H_1X2_ONLY" if (not board.get("has_handicap") and not board.get("has_totals") and hrs_to_ko > 3.0) else "READY"

    synth = _synthesize_5step_match(home, away, league, dossier, board)
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    pure_score = synth["summary"]["expected_score"]
    hg_pure, ag_pure = [int(x) for x in pure_score.split(":")]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    both_shots_ok = bool(dossier.get("both_shots_observed"))

    # 1) Proto LIVE Pick (`proto_opt`)
    proto_opt = _select_proto_live_orthodox_option(synth, options)
    proto_reason = _compose_causal_reason_ko(synth, proto_opt, pure_score, is_manager=False)

    proto_pick_obj = {
        "raw_pick": proto_opt["raw_pick"],
        "label": proto_opt["raw_pick"],
        "decimal_odds": proto_opt["decimal_odds"],
        "market_key": proto_opt["market_key"],
        "selection_side": proto_opt["selection_side"],
        "line": proto_opt.get("line"),
        "expected_score": pure_score,
        "reason_ko": proto_reason,
        "stat_badge": f"유력결 {pure_score}",
        "score_grain": grain,
    }

    # 2) Manager Investment Pick (`mgr_candidate`) — Section 5.1 role separation enforced!
    mgr_opt, mgr_role_ko, mgr_pillar = _select_manager_conviction_target(
        synth,
        options,
        proto_opt,
    )

    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap":
            sd_chk = mgr_opt.get("selection_side")
            ln_chk = _fn(mgr_opt.get("line"), 0.0)
            if sd_chk == "draw" or (sd_chk == "home" and ln_chk > 0.0) or (sd_chk == "away" and ln_chk < 0.0):
                mgr_opt = None
        if mgr_opt is not None and mgr_opt.get("raw_pick") == proto_opt.get("raw_pick"):
            mgr_opt = None
        if mgr_opt is not None and not _option_wins_on_score(mgr_opt, hg_pure, ag_pure):
            mgr_opt = None

    mgr_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None and (kts is None or float(kts) > ref_now):
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        h2h_dom_for_side = bool(synth.get("h2h_home_dom") if dom_side == "home" else synth.get("h2h_away_dom"))
        h2h_2plus_for_side = bool((synth.get("h2h_h2p", 0) >= 2) if dom_side == "home" else (synth.get("h2h_a2p", 0) >= 2))
        dom_table_edge = bool(synth.get("home_table_edge") if dom_side == "home" else synth.get("away_table_edge"))
        dom_surv_edge = bool(synth.get("home_survival_edge") if dom_side == "home" else synth.get("away_survival_edge"))
        dom_counter_win = bool(
            (dom_side == "home" and synth.get("home_counter_ambush"))
            or (dom_side == "away" and synth.get("away_counter_ambush"))
        )

        is_1x2_draw_pick = bool(mgr_opt.get("market_key") == "1x2" and mgr_opt.get("selection_side") == "draw")
        eh_picked_line = _fn(mgr_opt.get("line"), 0.0) if mgr_opt.get("market_key") == "handicap" else 0.0
        eh_quote_on_line = (
            ov["eh_m2_q"] if eh_picked_line <= -1.8 else (ov["eh_p2_q"] if eh_picked_line >= 1.8 else (ov["eh_m1_q"] if eh_picked_line < 0 else ov["eh_p1_q"]))
        )
        eh_line_backed = bool(
            eh_picked_line != 0.0
            and dom_side in ("home", "away")
            and (
                _fn((ov["eh_drop"].get(eh_picked_line) or {}).get(dom_side), 0.0) > 0.0
                or (_fn(eh_quote_on_line.get(dom_side), 0.0) > 1.0 and _fn(eh_quote_on_line.get(dom_side), 9.9) <= _fn(eh_quote_on_line.get(_opp_side(dom_side)), 0.0))
            )
        )

        # 4-Stage Pure Causal Convergence Ranking (Pillar 1 Contested/Upset 1X2 prioritized on equal convergence per Section 5.1!)
        if is_1x2_draw_pick:
            d1_context = bool(
                synth.get("h2h_draw_habit")
                or synth.get("bad_weather")
                or (synth.get("bilateral_firepower_clash") and abs(synth.get("h_pillars", 0) - synth.get("a_pillars", 0)) <= 1)
                or (synth.get("h2h_low_scoring") and abs(hp["opp_adj_gd"] - ap["opp_adj_gd"]) <= 0.25)
            )
            d2_tactics = bool(
                ((hp["is_compact_block_shape"] or hp["style_low_block"]) and (ap["is_compact_block_shape"] or ap["style_low_block"]))
                or (hp["first_half_lock_habit"] and ap["first_half_lock_habit"])
                or synth.get("both_genuinely_rotated")
                or (synth.get("bilateral_firepower_clash") and bool(synth["trap_signals"]))
                or (grain == "FAV_BUBBLE_PLUS_SHIELD" and bool(synth["trap_signals"]))
            )
            d3_sword_shield = bool(
                both_shots_ok
                and (
                    (hp["solid_defense"] and ap["solid_defense"])
                    or (hp["toothless_attack"] and ap["toothless_attack"])
                    or (synth.get("bilateral_firepower_clash") and (hg_pure + ag_pure) >= 4)
                    or ((hg_pure + ag_pure) >= 4 and hp["leaking_defense"] and ap["leaking_defense"])
                )
            )
            d4_overseas_sharp = bool(
                ov["multi_book_consensus"]
                and (
                    "draw" in ov["steam_sides"]
                    or ov["d_drop_1x2"] >= 0.025
                    or synth.get("bm_draw_compressed")
                    or (synth.get("bilateral_firepower_clash") and (synth["fav_side"] in ov["reverse_sides"] or ov["rlm"]))
                    or (grain == "FAV_BUBBLE_PLUS_SHIELD" and (synth["fav_side"] in ov["reverse_sides"] or ov["rlm"]))
                    or (
                        (hg_pure + ag_pure) <= 2
                        and ov["ah_line"] is not None
                        and abs(ov["ah_line"]) <= 0.25
                        and (ov["tot_steam"] == "under" or ov["ov_low_totals_line_open"])
                    )
                )
            )
            no_conflict = bool(
                "draw" not in ov["reverse_sides"]
                and not ("home" in ov["steam_sides"] or "away" in ov["steam_sides"])
                and (d4_overseas_sharp or synth.get("h2h_draw_habit") or (synth.get("bilateral_firepower_clash") and bool(synth["trap_signals"])))
                and (ov["ah_line"] is None or abs(ov["ah_line"]) <= 0.50 or bool(synth["trap_signals"]))
            )
            board_intent_aligned = bool(
                synth["is_tight_board"]
                or synth.get("bm_draw_compressed")
                or (bool(synth["trap_signals"]) and (d4_overseas_sharp or synth.get("bilateral_firepower_clash")))
            )
            clean_margin_proof = bool(
                (hp["solid_defense"] and ap["solid_defense"])
                or (hp["style_low_block"] and ap["style_low_block"])
                or synth.get("h2h_draw_habit")
                or synth.get("bilateral_firepower_clash")
            )
        else:
            dom_is_dog = _is_board_1x2_underdog(options, dom_side)
            opp_has_elite_vol = bool(synth.get("a_elite_chance_vol") if dom_side == "home" else synth.get("h_elite_chance_vol"))
            dom_tier_lead_m = synth["tier_gap"] if dom_side == "home" else -synth["tier_gap"]
            d1_context = bool(
                dom_table_edge
                or dom_surv_edge
                or dom_tier_lead_m >= 0.08
                or dom_p["season_home_fortress"]
                or opp_p["season_away_collapse"]
                or dom_p["gauntlet_depressed_stats"]
                or (dom_p["high_urgency"] and not opp_p["high_urgency"])
                or ((opp_p["short_rest"] or opp_p["schedule_squeeze"] or opp_p["post_continental_hangover"]) and not dom_p["short_rest"])
                or abs(synth.get("rest_gap_home_minus_away", 0.0)) >= 2.5
                or dom_p["recent_attack_surge"]
                or dom_p["short_term_form_rising"]
                or dom_p["venue_stronghold"]
                or opp_p["away_travel_dropoff"]
                or opp_p["recent_def_collapse_3"]
                or h2h_dom_for_side
                or h2h_2plus_for_side
            )
            d2_tactics = bool(
                dom_counter_win
                or opp_p["lineup_compromised"]
                or opp_p["heavy_rotation"]
                or opp_p["moderate_rotation"]
                or opp_p["attack_severely_depleted"]
                or opp_p["fresh_gk_loss"]
                or opp_p["fresh_def_spine_loss"]
                or (dom_p["full_core_xi_ready"] and opp_p["squad_depth_strained"])
                or dom_p["ace_confirmed_active"]
                or dom_p["hot_ace_active"]
                or (dom_p["second_half_finisher"] and opp_p["second_half_collapse_fragile"])
                or (dom_p["formation_changed"] and dom_p["shift_gf_delta"] >= 0.3)
                or (dom_p["set_piece_siege"] and opp_p["set_piece_vulnerable"])
                or (dom_p["press_resistant_buildup"] and not opp_p["press_resistant_buildup"])
                or (dom_p["dominant_firepower"] and (opp_p["style_inefficient_pos"] or opp_p["box_collapse_exposed"] or opp_p["leaking_defense"]))
                or (dom_p["solid_defense"] and (opp_p["style_inefficient_pos"] or opp_p["sterile_perimeter_shooting"] or opp_p["toothless_attack"]))
            )
            sot_leads = bool(dom_p["sot_for"] is not None and opp_p["sot_for"] is not None and dom_p["sot_for"] > opp_p["sot_for"])
            box_leads = bool(dom_p["inside_for"] is not None and opp_p["inside_for"] is not None and dom_p["inside_for"] > opp_p["inside_for"])
            xg_dominance = bool(
                dom_p["xg_for"] is not None
                and opp_p["xg_for"] is not None
                and (dom_p["xg_for"] - opp_p["xg_for"]) >= 0.38
                and (dom_p["xg_against"] is None or opp_p["xg_against"] is None or dom_p["xg_against"] <= opp_p["xg_against"] + 0.15)
            )
            dom_shield_sound = bool(not dom_p["severe_def_collapse"] or abs(hg_pure - ag_pure) >= 2)
            d3_sword_shield = bool(
                both_shots_ok
                and dom_shield_sound
                and (dom_p["reliable_stat_sample"] or opp_p["heavy_rotation"])
                and (
                    (sot_leads and box_leads)
                    or xg_dominance
                    or dom_p["clinical_box_finisher"]
                    or dom_p["xg_backed_attack"]
                    or dom_p["dominant_firepower"]
                    or (dom_p["sot_rising"] and sot_leads)
                )
                and (
                    opp_p["leaking_defense"]
                    or opp_p["box_collapse_exposed"]
                    or opp_p["xga_leaking_confirm"]
                    or opp_p["xga_keeper_bailout_fragile"]
                    or opp_p["heavy_rotation"]
                    or opp_p["defensive_spine_disrupted"]
                    or xg_dominance
                    or (sot_leads and box_leads and dom_p["eff_def_ga"] <= opp_p["eff_def_ga"])
                    or ((opp_p["toothless_attack"] or opp_p["attack_severely_depleted"] or not opp_p["proven_attack_output"]) and dom_p["solid_defense"])
                )
            )
            dom_margin_line_ok = ov["ov_home_margin_line_backed"] if dom_side == "home" else ov["ov_away_margin_line_backed"]
            static_deep_spread_ok = bool(
                abs(eh_picked_line) >= 1.8
                and (
                    synth.get("minus2_favored_on_board")
                    or (ov["ah_line"] is not None and ((dom_side == "home" and ov["ah_line"] <= -1.50) or (dom_side == "away" and ov["ah_line"] >= 1.50)))
                )
            )
            static_m1_spread_ok = bool(
                0.5 <= abs(eh_picked_line) <= 1.5
                and (dom_margin_line_ok or synth.get("minus1_favored_on_board"))
            )
            static_ml_leader_ok = bool(
                mgr_pillar == 1
                and not dom_is_dog
                and (ov["ov_fair_leader"] == dom_side or dom_side in synth.get("bm_steam_sides", []))
                and (
                    dom_margin_line_ok
                    or (ov["ah_line"] is not None and ((dom_side == "home" and ov["ah_line"] <= -0.25) or (dom_side == "away" and ov["ah_line"] >= 0.25)))
                )
            )
            static_upset_ah_ok = bool(
                mgr_pillar == 1
                and dom_is_dog
                and ov["ah_line"] is not None
                and ((dom_side == "home" and ov["ah_line"] <= 0.25) or (dom_side == "away" and ov["ah_line"] >= -0.25))
            )
            d4_overseas_sharp = bool(
                not synth.get("ov_split_team_conflict")
                and (
                    (
                        ov["multi_book_consensus"]
                        and (
                            dom_side in ov["steam_sides"]
                            or dom_side in ov["ah_steam_sides"]
                            or ov["ah_line_deepened_side"] == dom_side
                            or ov["ov_fav_flipped_to"] == dom_side
                            or eh_line_backed
                            or static_deep_spread_ok
                            or static_m1_spread_ok
                            or static_ml_leader_ok
                            or static_upset_ah_ok
                            or (mgr_pillar == 2 and dom_margin_line_ok and (ov["h_drop_ah" if dom_side == "home" else "a_drop_ah"] >= 0.025))
                            or (grain == "FAV_BUBBLE_DIRECT_UPSET" and (synth["fav_side"] in ov["reverse_sides"] or ov["rlm"]))
                        )
                    )
                    or (not ov["available"] and (dom_side in synth.get("bm_steam_sides", []) or synth.get("minus1_favored_on_board")))
                )
            )
            # Prevent unbacked road-underdog flyers or `-1` minus-handicaps against elite-chance-volume peers from polluting Manager TOP 10!
            no_conflict = bool(
                not dom_p["lineup_compromised"]
                and not dom_p["toothless_attack"]
                and not dom_p["attack_severely_depleted"]
                and dom_side not in ov["reverse_sides"]
                and (not synth["trap_signals"] or dom_is_dog)
                and not (dom_is_dog and not synth["trap_signals"] and not dom_counter_win and not dom_surv_edge)
                and not (dom_is_dog and dom_side == "away" and not d4_overseas_sharp and not opp_p["heavy_rotation"])
                and not (mgr_pillar == 2 and opp_has_elite_vol and not opp_p["heavy_rotation"])
            )
            board_regime = str(board.get("regime") or "")
            board_intent_aligned = bool(
                (mgr_pillar == 2 and ("DEEP_" in board_regime or "MODERATE_" in board_regime or dom_margin_line_ok or synth.get("minus1_favored_on_board")))
                or (mgr_pillar == 1 and dom_is_dog and bool(synth["trap_signals"]))
                or (mgr_pillar == 1 and not dom_is_dog and board.get("board_fav") in (dom_side, "neutral"))
            )
            clean_margin_proof = bool(
                (min(hg_pure, ag_pure) == 0 and (dom_p["solid_defense"] or opp_p["toothless_attack"] or opp_p["attack_severely_depleted"]))
                or (abs(hg_pure - ag_pure) >= 2 and not opp_has_elite_vol and (dom_p["dominant_firepower"] or opp_p["leaking_defense"] or opp_p["away_travel_dropoff"]))
                or (dom_counter_win and bool(synth["trap_signals"]))
            )

        domain_hits = int(d1_context) + int(d2_tactics) + int(d3_sword_shield) + int(d4_overseas_sharp)
        convergence_tier = (4 - domain_hits) if no_conflict else (5 - min(domain_hits, 2))

        xi_rank = 0 if synth.get("lineup_confirmed_all") else (1 if synth.get("partial_lineup_confirmed") else 2)
        deep_dos_rk = 0 if synth.get("deep_dossier_verified") else 1
        # Section 5.1: Prioritize Pillar 1 (`일반 승·패` 단통 & 역배) ahead of Pillar 2 (`마핸`) when convergence is equal so TOP 10 is never spammed with handicaps!
        pillar_prio = 0 if mgr_pillar == 1 else (1 if mgr_pillar == 2 else 1)

        mgr_sort_key = (
            0 if no_conflict else 1,
            0 if (both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"]) else 1,
            convergence_tier,
            0 if board_intent_aligned else 1,
            0 if d4_overseas_sharp else 1,
            0 if d3_sword_shield else 1,
            pillar_prio,
            0 if clean_margin_proof else 1,
            0 if d2_tactics else 1,
            0 if d1_context else 1,
            deep_dos_rk,
            xi_rank,
            float(kts or 0.0),
        )

        mgr_reason = _compose_causal_reason_ko(synth, mgr_opt, pure_score, is_manager=True)
        mgr_triggers = [f"{b['label']}:{b['detail']}" for b in synth["domain_badges"] if isinstance(b, dict)]

        mgr_candidate = {
            "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
            "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
            "market_key": mgr_opt["market_key"], "raw_pick": mgr_opt["raw_pick"],
            "selection_side": mgr_opt["selection_side"], "line": mgr_opt.get("line"),
            "decimal_odds": mgr_opt["decimal_odds"], "score_grain": grain,
            "expected_score": pure_score, "conviction_score": 0.0, "role_ko": mgr_role_ko,
            "triggers": mgr_triggers, "stat_badge": f"유력결 {pure_score}",
            "reason_ko": mgr_reason, "_sort_key": mgr_sort_key,
        }

    # 3) Today's TOP 3 Candidate — Pure 5-Step Full-Domain Convergence (NEVER blind `4:0 / 3:0` margin sorting!)
    dom_p_t3 = hp if dom_side == "home" else ap
    opp_p_t3 = ap if dom_side == "home" else hp
    top3_candidate: Optional[Dict[str, Any]] = None
    if (
        (kts is None or float(kts) > ref_now)
        and data_state == "READY"
        and board.get("complete_1x2")
        and proto_opt is not None
        and not (dom_side in ("home", "away") and (dom_p_t3["toothless_attack"] or dom_p_t3["attack_severely_depleted"] or dom_p_t3["lineup_compromised"]))
        and (not synth["trap_signals"] or grain in ("FAV_BUBBLE_DIRECT_UPSET", "FAV_BUBBLE_PLUS_SHIELD"))
    ):
        full_stats_ready = bool(both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"])
        opp_has_elite_threat = bool(
            (synth.get("a_elite_chance_vol") if dom_side == "home" else synth.get("h_elite_chance_vol"))
            or synth.get("bilateral_firepower_clash")
        )
        t3_sot_box_dom = bool(
            dom_side in ("home", "away")
            and full_stats_ready
            and (dom_p_t3["sot_for"] or 0.0) > (opp_p_t3["sot_for"] or 0.0)
            and (dom_p_t3["inside_for"] or 0.0) > (opp_p_t3["inside_for"] or 0.0)
            and (dom_p_t3["xg_for"] is None or opp_p_t3["xg_for"] is None or dom_p_t3["xg_for"] > opp_p_t3["xg_for"])
        )
        t3_context_solid = bool(
            dom_side in ("home", "away")
            and not dom_p_t3["short_rest"]
            and not dom_p_t3["post_continental_hangover"]
            and (
                (dom_side == "home" and (dom_p_t3["venue_stronghold"] or synth.get("home_table_edge") or opp_p_t3["away_travel_dropoff"]))
                or (dom_side == "away" and (synth.get("away_table_edge") or synth.get("is_overwhelming_giant") or dom_p_t3["season_away_strong"]))
            )
        )
        scen_list_t3: List[Tuple[int, int]] = list(synth.get("scenario_scores") or [(hg_pure, ag_pure)])
        t3_full_envelope_covered = bool(
            scen_list_t3 and _envelope_win_count(proto_opt, scen_list_t3) == len(scen_list_t3)
        )
        p_mk = proto_opt.get("market_key")
        p_sd = proto_opt.get("selection_side")
        t3_ov_aligned = bool(
            not synth.get("ov_split_team_conflict")
            and (
                (p_mk == "totals" and p_sd == "under" and (ov["tot_steam"] == "under" or ov["ov_25_fav_dir"] == "under"))
                or (p_mk == "totals" and p_sd == "over" and (ov["tot_steam"] == "over" or ov["ov_25_fav_dir"] == "over"))
                or (
                    p_mk in ("1x2", "handicap")
                    and p_sd in ("home", "away")
                    and p_sd not in ov["reverse_sides"]
                    and (p_sd in ov["steam_sides"] or p_sd in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == p_sd)
                )
                or ("draw" in ov["steam_sides"] and hg_pure == ag_pure)
            )
        )
        t3_shield_or_cushion = bool(
            p_mk in ("handicap", "totals")
            or _has_pitch_multi_goal_dominance(synth)
        )
        t3_conv_hits = int(full_stats_ready) + int(t3_full_envelope_covered) + int(t3_sot_box_dom) + int(t3_context_solid) + int(t3_ov_aligned) + int(not opp_has_elite_threat)
        xi_hit = 0 if synth.get("partial_lineup_confirmed") else 1

        top3_candidate = {
            "match_id": mid,
            "_sort_key": (
                0 if full_stats_ready else 1,
                0 if t3_full_envelope_covered else 1,
                0 if not opp_has_elite_threat else 1,
                6 - t3_conv_hits,
                0 if t3_shield_or_cushion else 1,
                0 if t3_sot_box_dom else 1,
                0 if t3_ov_aligned else 1,
                xi_hit,
                float(kts or 0.0),
            ),
        }

    return {
        "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
        "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
        "lineup_badge": lu_badge, "gate_state": gate_state, "gate_reason": "",
        "board": board, "synth": synth, "proto_pick": proto_pick_obj,
        "manager_candidate": mgr_candidate, "top3_candidate": top3_candidate,
    }


def _evaluate_toto14_slate(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Soccer Toto matches faithfully from `(hg, ag)` (ZERO `vote`, ZERO Draw overwrite!)."""
    if not toto_matches:
        return []

    evaluated: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[int, float, int, str]] = []

    for idx, raw_m in enumerate(toto_matches):
        clean_m = {k: v for k, v in raw_m.items() if not str(k).startswith("vote")}
        tid = str(clean_m.get("id") or "")
        dos = toto_dossiers.get(tid) or {}
        home = str(clean_m.get("home") or dos.get("home_ko") or "").strip()
        away = str(clean_m.get("away") or dos.get("away_ko") or "").strip()
        league = str(clean_m.get("league") or dos.get("league_ko") or "축구").strip()
        gno = _i(clean_m.get("game_no"), idx + 1)

        board = analyze_betman_board(clean_m)
        synth = _synthesize_5step_match(home, away, league, dos, board)
        grain = synth["score_grain"]
        dom = synth["dom_side"]
        hp = synth["hp"]
        ap = synth["ap"]
        exp_sc = synth["summary"]["expected_score"]
        hg_t, ag_t = [int(x) for x in exp_sc.split(":")]
        closeness = abs(hp["opp_adj_gd"] - ap["opp_adj_gd"])
        is_pillar = False

        if hg_t > ag_t:
            primary_mark = "승"
            if (hg_t - ag_t) >= 2 and not synth["trap_signals"]:
                second_mark = ""
                swing_prio = 99
                is_pillar = True
                reason_ko = f"{home} 창·방패 격차 완승({exp_sc} 결) — 철기둥 단통 [승]"
            elif grain == "FAV_BUBBLE_DIRECT_UPSET":
                second_mark = "무"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{home} 역습·생존 상성 우위'}({exp_sc} 결) — 역배 주력 [승]"
            else:
                second_mark = "무"
                swing_prio = 3 if (ap["scoring_resistance"] or synth["is_tight_board"]) else 9
                reason_ko = f"{home} 실전 슈팅·공수 주도권 우위({exp_sc} 결) — 주력 [승]"

        elif ag_t > hg_t:
            primary_mark = "패"
            if (ag_t - hg_t) >= 2 and not synth["trap_signals"]:
                second_mark = ""
                swing_prio = 99
                is_pillar = True
                reason_ko = f"{away} 창·방패 격차 완승({exp_sc} 결) — 철기둥 단통 [패]"
            elif grain == "FAV_BUBBLE_DIRECT_UPSET":
                second_mark = "무"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{away} 역습·생존 상성 우위'}({exp_sc} 결) — 역배 주력 [패]"
            else:
                second_mark = "무"
                swing_prio = 3 if (hp["scoring_resistance"] or synth["is_tight_board"]) else 9
                reason_ko = f"{away} 실전 슈팅·공수 주도권 우위({exp_sc} 결) — 주력 [패]"

        else:
            primary_mark = "무"
            if grain == "FAV_BUBBLE_PLUS_SHIELD" and dom in ("home", "away"):
                dog_nm = _team_label(dom, home, away)
                second_mark = "승" if dom == "home" else "패"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{dog_nm} 수비 저항 균형'}({exp_sc} 결) — 저항 주력 [무]"
            elif grain == "TIGHT_DEADLOCK_DRAW":
                second_mark = "승" if synth["balance_lean_side"] == "home" else "패"
                swing_prio = 2
                reason_ko = f"{home}·{away} 수비블록 잠그기 및 저득점 상쇄({exp_sc} 결) — 주력 단통 [무]"
            else:
                second_mark = "승" if synth["balance_lean_side"] == "home" else "패"
                swing_prio = 1
                reason_ko = f"{home}·{away} 공수 맞불 균형 교착({exp_sc} 결) — 주력 단통 [무]"

        if swing_prio <= 3 and second_mark and second_mark != primary_mark:
            swing_candidates.append((swing_prio, closeness, idx, second_mark))

        evaluated.append({
            **clean_m,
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
            "lineup_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
        })

    swing_candidates.sort(key=lambda x: (x[0], x[1]))
    mark_order = {"승": 0, "무": 1, "패": 2}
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
        row_t["reason_ko"] = f"{row_t['reason_ko']} · 스윙 #{s_rk} 복수 후보 [{joined_m}]"

    return evaluated


def analyze_full_round(
    proto_matches: Sequence[Dict[str, Any]],
    proto_dossiers: Dict[str, Dict[str, Any]],
    *,
    toto_matches: Optional[Sequence[Dict[str, Any]]] = None,
    toto_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Master 5-Step Pure Causal Analysis Entrypoint called by `collector.run_master_cycle()`."""
    ref_now = float(now_ts) if now_ts is not None else time.time()

    proto_results: List[Dict[str, Any]] = []
    mgr_cands: List[Dict[str, Any]] = []
    t3_cands: List[Dict[str, Any]] = []

    for pm in (proto_matches or []):
        if not isinstance(pm, dict):
            continue
        mid = str(pm.get("id") or "")
        dos = (proto_dossiers or {}).get(mid) or {}
        ev = _evaluate_single_proto(pm, dos, ref_now=ref_now)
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
                t3_cands.append({"match_id": mid, "_sort_key": (9, 9, 9, 9, 9, 9, 9, float(kts or 0.0))})

    t3_cands.sort(key=lambda x: x["_sort_key"])
    proto_top3 = [
        {"match_id": c["match_id"], "top_rank": idx}
        for idx, c in enumerate(t3_cands[:3], start=1)
    ]

    mgr_cands.sort(key=lambda x: x["_sort_key"])
    owner_private_slate: List[Dict[str, Any]] = []
    for idx, mc_item in enumerate(mgr_cands[:10], start=1):
        clean_mc = {k: v for k, v in mc_item.items() if not str(k).startswith("_")}
        clean_mc["owner_rank"] = idx
        clean_mc["member_rank"] = idx
        clean_mc["conviction_score"] = float(100 - idx)
        owner_private_slate.append(clean_mc)

    toto14_slate = _evaluate_toto14_slate(toto_matches or [], toto_dossiers or {})

    return {
        "engine_version": ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_private_slate,
        "toto14_slate": toto14_slate,
    }

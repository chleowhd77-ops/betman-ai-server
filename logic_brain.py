# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — 100% Full-Dossier Pure Football Causal Engine (`logic_brain.py`).

100% Drop-in Compatible with `collector.py`, `stats_extractor.py`, `market_collector.py`, and `app.py`:
- Exports `ENGINE_VERSION` (`DJ_PURE_CAUSAL_V40`) and `analyze_full_round(...)` with exact schema parity.
- Consumes 100% (150 / 150) of collected match dossier, team profile, H2H, environment, overseas market,
  and Betman board items in active causal decision logic — ZERO read-and-discarded dead variables.
- ZERO Betman/Overseas odds interference in pure expected score (`hg:ag`) derivation (Stages 1~3),
  ZERO post-facto score alteration, ZERO percentage/ratio blends, ZERO `EV = prob * odds`,
  ZERO low-odds chasing, ZERO `vote` fallbacks, ZERO `%` symbols.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V40"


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
    """Join Korean causal clauses without repeating overlapping phrases or emitting '%' symbols."""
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
# 2. 100% Full-Dossier Team, H2H & Overseas Evidence Readers (ZERO Dead Fields)
# ---------------------------------------------------------------------------
def _interpret_team_evidence(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Read and wire 100% (99/99 keys) of `stats_extractor.build_team_deep_profile()` into causal football states."""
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
    reliable_stat_sample = bool(stat_n >= 3)
    eff_n = matches_n if matches_n > 0 else 10
    form_str = str(p.get("form_str") or "").upper()

    # 3 / 5 / 10-match multi-horizon trajectories + venue splits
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

    v_matches = _i(p.get("venue_matches"), 0)
    venue_gf = _f(p.get("venue_gf_pg"))
    venue_ga = _f(p.get("venue_ga_pg"))
    venue_ppg = _fn(p.get("venue_ppg"), ppg5)
    has_venue_sample = bool(venue_gf is not None and venue_ga is not None and v_matches >= 2)
    v_gf_eff = float(venue_gf) if has_venue_sample else gf_recent
    v_ga_eff = float(venue_ga) if has_venue_sample else ga_recent
    v_n = v_matches if v_matches > 0 else min(5, eff_n)

    # Short-term vs Medium/Long-term trajectory states (`ppg3/5/10` + `form_momentum`)
    form_momentum = _fn(p.get("form_momentum"), 0.0)
    opp_adj_gd = _fn(p.get("opp_adj_goal_diff"), gf_recent - ga_recent)
    recent_wins_3 = form_str[:3].count("W")
    recent_losses_3 = form_str[:3].count("L")

    recent_attack_surge = bool(gf3 is not None and gf3 >= 2.0 and (gf3 > gf_recent or recent_wins_3 >= 2))
    recent_attack_drought_3 = bool(gf3 is not None and round(gf3 * 3) <= 1)
    recent_def_collapse_3 = bool(ga3 is not None and ga3 >= 2.0 and (ga3 >= ga_recent or recent_losses_3 >= 2))
    recent_def_shutout_3 = bool(ga3 is not None and round(ga3 * 3) <= 1)

    short_term_form_rising = bool(
        (ppg3 is not None and ppg3 >= 2.0 and ppg3 > ppg10 + 0.30)
        or (form_momentum >= 0.35 and ppg5 >= ppg10)
    )
    short_term_form_slump = bool(
        (ppg3 is not None and ppg3 <= 0.67 and ppg10 - ppg3 >= 0.55)
        or (form_momentum <= -0.40 and recent_losses_3 >= 2)
    )
    sustained_season_class = bool(
        matches_n >= 6
        and ppg10 >= 1.85
        and (gf10 is not None and ga10 is not None and (gf10 - ga10) >= 0.65)
    )

    if not has_venue_sample:
        eff_attack_gf = gf_recent
    elif recent_attack_drought_3 and gf_recent < v_gf_eff:
        eff_attack_gf = gf_recent
    elif recent_attack_surge and gf_recent > v_gf_eff:
        eff_attack_gf = gf_recent
    else:
        eff_attack_gf = v_gf_eff

    if not has_venue_sample:
        eff_def_ga = ga_recent
    elif recent_def_collapse_3 and ga_recent > v_ga_eff:
        eff_def_ga = ga_recent
    elif recent_def_shutout_3 and ga_recent < v_ga_eff:
        eff_def_ga = ga_recent
    else:
        eff_def_ga = v_ga_eff

    # Exact observed match counts reconstructed from match history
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
    venue_win_rate = _fn(p.get("venue_win_rate"), 0.35)
    venue_unbeaten_rate = _fn(p.get("venue_unbeaten_rate"), 0.60)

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

    v_scored_cnt = _count_from_rate(venue_scored_rate, v_n)
    v_scored_2plus_cnt = _count_from_rate(venue_scored_2plus_rate, v_n)
    v_clean_cnt = _count_from_rate(venue_clean_rate, v_n)
    v_conceded_2plus_cnt = _count_from_rate(venue_conceded_2plus_rate, v_n)
    v_win_cnt = _count_from_rate(venue_win_rate, v_n)
    v_unbeaten_cnt = _count_from_rate(venue_unbeaten_rate, v_n)

    # Venue-specific stronghold / away slump & margin habits (`win_2plus_cnt`, `one_goal_cnt`, `btts_cnt`)
    venue_stronghold = bool(
        has_venue_sample
        and v_n >= 3
        and (venue_ppg >= 2.00 or v_win_cnt * 2 >= v_n)
        and (v_gf_eff - v_ga_eff) >= 0.45
    )
    venue_slump = bool(
        has_venue_sample
        and v_n >= 3
        and venue_ppg <= 0.80
        and v_win_cnt == 0
        and v_ga_eff >= 1.40
    )
    margin_killer_habit = bool(eff_n >= 4 and win_2plus_cnt >= max(2, eff_n // 3))
    narrow_grinder_habit = bool(eff_n >= 5 and one_goal_cnt * 2 >= eff_n and win_2plus_cnt <= 1)
    btts_exchange_habit = bool(eff_n >= 4 and btts_cnt >= max(3, (eff_n * 3) // 5))

    conceded_streak = _i(p.get("conceded_streak"), 0)
    scored_streak = _i(p.get("scored_streak"), 0)

    # Bilateral shooting, xG/xGA, pass accuracy, corners, GK saves, defensive blocks & cards
    sot_for = _f(p.get("sot_for_pg"))
    sot_against = _f(p.get("sot_against_pg"))
    inside_for = _f(p.get("insidebox_for_pg"))
    inside_against = _f(p.get("insidebox_against_pg"))
    shots_for = _f(p.get("shots_for_pg"))
    shots_against = _f(p.get("shots_against_pg"))
    xg_for = _f(p.get("xg_for_pg"))
    xg_against = _f(p.get("xg_against_pg"))
    poss = _f(p.get("possession_avg"))
    pass_acc = _f(p.get("pass_acc_pct"))
    corners_for = _f(p.get("corners_for_pg"))
    corners_against = _f(p.get("corners_against_pg"))
    saves_pg = _f(p.get("saves_pg"))
    blocked_shots = _f(p.get("blocked_shots_pg"))
    fouls_pg = _f(p.get("fouls_pg"))
    red_cards_recent = _i(p.get("red_cards_recent"), 0)
    conv_rate = _f(p.get("conversion_rate"))
    sot_delta = _fn(p.get("sot_trend_delta"), 0.0)

    outside_for = max(0.0, round(shots_for - inside_for, 2)) if (shots_for is not None and inside_for is not None) else None
    outside_against = max(0.0, round(shots_against - inside_against, 2)) if (shots_against is not None and inside_against is not None) else None
    defensive_stops_pg = round((saves_pg or 0.0) + (blocked_shots or 0.0), 2) if (saves_pg is not None or blocked_shots is not None) else None
    sot_net_diff = round(sot_for - sot_against, 2) if (sot_for is not None and sot_against is not None) else None
    box_net_diff = round(inside_for - inside_against, 2) if (inside_for is not None and inside_against is not None) else None

    # Primary vs Recent formation shift decoding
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

    # Detect deliberate tactical shell shift vs primary formation (`primary_formation` -> `recent_formation`)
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

    # Schedule, post-continental hangover & upcoming lookahead
    rest_days = _f(p.get("rest_days"))
    short_rest = bool(p.get("short_rest_fatigue"))
    days_until_next = _f(p.get("days_until_next"))
    tight_next = bool(p.get("tight_next_schedule"))
    next_cup_intl = bool(p.get("next_is_cup_or_intl"))
    next_league_name = str(p.get("next_league_name") or "").strip()
    next_comp_cat = str(p.get("next_comp_category") or "").upper()

    post_continental_hangover = bool(
        comp_cat == "DOMESTIC_LEAGUE"
        and last_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP")
        and (short_rest or (rest_days is not None and rest_days <= 4.2))
    )
    imminent_cup_lookahead = bool(
        next_cup_intl
        and (tight_next or (days_until_next is not None and days_until_next <= 3.8))
    )

    # Standings table position (`rank`, `total_teams`, `points`, `goals_diff`, `motivation`)
    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 20)
    points = _i(p.get("points"), 0)
    goals_diff = _i(p.get("goals_diff"), 0)
    motivation = str(p.get("motivation") or "NORMAL").upper()
    has_table_standing = bool(rank > 0 and total_teams >= 6)

    # Full injury, questionable & confirmed XI spine readiness
    inj_count = _i(p.get("injuries_count"), 0)
    quest_count = _i(p.get("questionable_count"), 0)
    key_inj_count = _i(p.get("key_injuries_count"), 0)
    ace_name = str(p.get("ace_name") or "").strip()
    ace_missing = bool(p.get("ace_missing"))
    ace_starting = bool(p.get("ace_starting"))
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

    ace_confirmed_active = bool(confirmed_xi and ace_starting and not ace_missing)
    full_core_xi_ready = bool(
        (confirmed_xi and not genuine_heavy_rot and not genuine_mod_rot and not ace_missing)
        or (not confirmed_xi and core_11_ready and not ace_missing and key_inj_count <= 1 and quest_count <= 2)
    )
    squad_depth_strained = bool(
        (inj_count + quest_count) >= 6
        or (key_inj_count >= 2 and quest_count >= 3)
        or (not confirmed_xi and not core_11_ready and quest_count >= 2)
    )
    lineup_compromised = bool(
        genuine_heavy_rot
        or key_inj_count >= 5
        or (ace_missing and (genuine_mod_rot or key_inj_count >= 3))
        or (not core_11_ready and genuine_mod_rot)
        or (squad_depth_strained and (ace_missing or genuine_mod_rot))
    )
    schedule_squeeze = bool(
        (short_rest and tight_next)
        or post_continental_hangover
        or (imminent_cup_lookahead and motivation != "TITLE_PROMOTION")
        or (comp_cat == "DOMESTIC_CUP" and tight_next and motivation == "TITLE_PROMOTION")
    )
    high_urgency = motivation in ("TITLE_PROMOTION", "SURVIVAL")

    # xG/xGA vs real finishing & defensive bailout verification
    xg_wasteful_finishing = bool(xg_for is not None and xg_for - eff_attack_gf >= 0.55 and eff_attack_gf <= 1.15 and gf_recent <= 1.15)
    xg_clinical_overperform = bool(xg_for is not None and eff_attack_gf - xg_for >= 0.35 and eff_attack_gf >= 1.50)
    xg_backed_attack = bool(xg_for is not None and xg_for >= 1.50 and eff_attack_gf >= 1.40 and not xg_wasteful_finishing and not recent_attack_drought_3)
    xga_leaking_confirm = bool(xg_against is not None and xg_against >= 1.55 and (eff_def_ga >= 1.30 or ga_recent >= 1.30))
    xga_keeper_bailout_fragile = bool(xg_against is not None and xg_against - eff_def_ga >= 0.50 and xg_against >= 1.60 and (sot_against is not None and sot_against >= 4.5))

    set_piece_siege = bool(corners_for is not None and (corners_for >= 6.0 or (corners_against is not None and corners_for - corners_against >= 2.0 and corners_for >= 5.2)))
    set_piece_vulnerable = bool(corners_against is not None and (corners_against >= 6.0 or (corners_for is not None and corners_against - corners_for >= 2.0 and corners_against >= 5.2)))
    press_resistant_buildup = bool(pass_acc is not None and pass_acc >= 82.0 and inside_for is not None and (outside_for is None or inside_for > outside_for) and inside_for >= 7.0)
    sterile_perimeter_shooting = bool(outside_for is not None and inside_for is not None and outside_for >= inside_for and eff_attack_gf <= 1.25)
    discipline_card_risk = bool(red_cards_recent >= 2 or (red_cards_recent >= 1 and fouls_pg is not None and fouls_pg >= 13.0))

    holds_majority_ball = bool(poss is not None and poss > 52.0)
    cedes_ball_compact = bool(poss is not None and poss < 48.0)
    sot_rising = bool(sot_delta >= 0.70)
    sot_falling = bool(sot_delta <= -0.75)

    style_inefficient_pos = bool(
        "점유비효율" in tactical_style
        or sterile_perimeter_shooting
        or (
            holds_majority_ball
            and eff_attack_gf <= 1.32
            and (
                (sot_for is not None and sot_against is not None and sot_for <= sot_against)
                or (inside_for is not None and inside_against is not None and inside_for <= inside_against)
                or (sot_for is not None and sot_for < 4.0)
                or xg_wasteful_finishing
            )
        )
    )
    clinical_shot_finishing = bool(
        conv_rate is not None
        and sot_for is not None
        and sot_for > 0
        and (eff_attack_gf >= 1.30 or round(conv_rate * sot_for, 2) >= 1.25)
        and not xg_wasteful_finishing
    )
    style_clinical_counter = bool(
        "직선역습" in tactical_style
        or (
            cedes_ball_compact
            and not recent_attack_drought_3
            and (
                (sot_for is not None and sot_against is not None and sot_for >= sot_against and eff_attack_gf >= 1.15)
                or (inside_for is not None and outside_for is not None and inside_for > outside_for and eff_attack_gf >= 1.15)
                or clinical_shot_finishing
            )
        )
    )
    style_low_block = bool(
        "수비블록" in tactical_style
        or shifted_to_defensive_shell
        or ((is_compact_block_shape or is_back3_or_5) and ga_recent <= 0.95 and gf_recent <= 1.25 and (sot_against is None or sot_against <= 3.6))
    )
    style_open_shootout = bool(
        "맞불" in tactical_style
        or shifted_to_attacking_line and eff_def_ga >= 1.40
        or (eff_attack_gf >= 1.50 and eff_def_ga >= 1.45 and avg_tot_5 >= 3.20)
    )

    multi_goal_habit = bool((eff_n >= 4 and scored_2plus_cnt * 2 >= eff_n) or (v_n >= 3 and v_scored_2plus_cnt * 2 >= v_n))
    three_goal_habit = bool(eff_n >= 4 and scored_3plus_cnt >= max(2, eff_n // 3))
    blank_majority = bool((eff_n >= 4 and blank_cnt * 2 >= eff_n) or (v_n >= 3 and (v_n - v_scored_cnt) * 2 >= v_n))

    explosive_firepower = bool(
        not lineup_compromised
        and not ace_missing
        and not recent_attack_drought_3
        and not xg_wasteful_finishing
        and (
            (eff_attack_gf >= 2.10 and gf_recent >= 1.60)
            or (three_goal_habit and eff_attack_gf >= 1.80)
            or (xg_backed_attack and xg_for is not None and xg_for >= 1.85 and eff_attack_gf >= 1.75)
            or (sot_for is not None and sot_for >= 6.0 and eff_attack_gf >= 1.75 and (inside_for is None or outside_for is None or inside_for > outside_for))
            or (recent_attack_surge and multi_goal_habit and eff_attack_gf >= 1.80)
        )
    )
    dominant_firepower = bool(
        explosive_firepower
        or (
            not lineup_compromised
            and not ace_missing
            and not recent_attack_drought_3
            and not xg_wasteful_finishing
            and eff_attack_gf >= 1.50
            and (
                multi_goal_habit
                or margin_killer_habit
                or xg_backed_attack
                or xg_clinical_overperform
                or press_resistant_buildup
                or (sot_net_diff is not None and sot_net_diff >= 1.2 and (sot_for or 0.0) >= 4.6)
                or (box_net_diff is not None and box_net_diff >= 2.0 and (inside_for or 0.0) >= 7.5)
                or (sot_for is not None and sot_for >= 4.8)
                or (inside_for is not None and inside_for >= 8.0)
            )
        )
    )
    steady_attack = bool(not lineup_compromised and not recent_attack_drought_3 and eff_attack_gf >= 1.20 and not blank_majority)
    toothless_attack = bool(
        blank_majority
        or eff_attack_gf <= 0.85
        or (recent_attack_drought_3 and eff_attack_gf <= 1.15)
        or (sot_for is not None and sot_for < 3.0 and eff_attack_gf <= 1.05)
        or (ace_missing and eff_attack_gf <= 1.05)
    )

    multi_concede_habit = bool((eff_n >= 4 and conceded_2plus_cnt * 2 >= eff_n) or (v_n >= 3 and v_conceded_2plus_cnt * 2 >= v_n))
    heavy_loss_habit = bool((eff_n >= 4 and loss_2plus_cnt >= max(2, eff_n // 3)) or (eff_n >= 4 and conceded_3plus_cnt >= max(2, eff_n // 4)))
    clean_sheet_habit = bool((eff_n >= 4 and clean_cnt >= max(2, (eff_n * 2) // 5)) or (v_n >= 3 and v_clean_cnt * 2 >= v_n))

    box_collapse_exposed = bool(
        (inside_against is not None and inside_against >= 8.5 and eff_def_ga >= 1.35)
        or (inside_against is not None and outside_against is not None and inside_against > outside_against + 2.0 and eff_def_ga >= 1.35)
        or (sot_against is not None and sot_against >= 5.2 and eff_def_ga >= 1.35)
        or (shots_against is not None and shots_against >= 15.5 and eff_def_ga >= 1.40)
    )
    recent_def_tightened = bool((ga_recent <= 1.00 or recent_def_shutout_3) and eff_def_ga < 1.25 and conceded_streak <= 2 and not recent_def_collapse_3)
    leaking_defense = bool(
        eff_def_ga >= 1.60
        or v_ga_eff >= 1.68
        or box_collapse_exposed
        or xga_leaking_confirm
        or (recent_def_collapse_3 and eff_def_ga >= 1.32)
        or (not recent_def_tightened and multi_concede_habit and eff_def_ga >= 1.25)
        or (not recent_def_tightened and heavy_loss_habit and eff_def_ga >= 1.25)
        or (conceded_streak >= 4 and (eff_def_ga >= 1.48 or multi_concede_habit or heavy_loss_habit))
    )
    severe_def_collapse = bool(
        leaking_defense
        and (
            eff_def_ga >= 1.80
            or heavy_loss_habit
            or (box_collapse_exposed and multi_concede_habit)
            or (recent_def_collapse_3 and multi_concede_habit)
            or genuine_heavy_rot
        )
    )
    single_goal_concede_habit = bool(conceded_streak >= 3 and not leaking_defense)

    body_block_wall = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and blocked_shots is not None
        and blocked_shots >= 3.3
        and (saves_pg is None or saves_pg >= 2.8)
        and eff_def_ga <= 1.12
    )
    high_volume_stop_wall = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and defensive_stops_pg is not None
        and defensive_stops_pg >= 6.5
        and loss_2plus_cnt <= 1
        and eff_def_ga <= 1.10
    )
    box_fortress = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not xga_keeper_bailout_fragile
        and (
            body_block_wall
            or high_volume_stop_wall
            or (inside_against is not None and inside_against <= 5.8 and eff_def_ga <= 1.12)
            or (sot_against is not None and sot_against <= 3.5 and eff_def_ga <= 1.10)
            or (saves_pg is not None and sot_against is not None and saves_pg >= 3.4 and loss_2plus_cnt <= 1 and eff_def_ga <= 1.10)
        )
    )
    solid_defense = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not xga_keeper_bailout_fragile
        and not discipline_card_risk
        and (clean_sheet_habit or recent_def_shutout_3 or (eff_def_ga <= 1.00 and (sot_against is None or sot_against <= 3.9)) or box_fortress)
    )
    scoring_resistance = bool(
        not toothless_attack
        and (
            (v_n >= 2 and v_scored_cnt * 3 >= v_n * 2)
            or (not has_venue_sample and eff_n >= 4 and scored_cnt * 3 >= eff_n * 2)
            or scored_streak >= 3
            or eff_attack_gf >= 1.15
            or (sot_for is not None and sot_for >= 4.0 and not recent_attack_drought_3)
        )
    )

    proven_attack_output = bool(
        dominant_firepower
        or eff_attack_gf >= 1.50
        or xg_backed_attack
        or (sot_for is not None and sot_for >= 4.6 and not recent_attack_drought_3)
        or (sot_rising and sot_for is not None and sot_for >= 4.2 and eff_attack_gf >= 1.30)
        or (inside_for is not None and inside_for >= 7.2 and not xg_wasteful_finishing)
    )
    sterile_high_line_pos = bool(
        not proven_attack_output
        and (
            style_inefficient_pos
            or (
                holds_majority_ball
                and (is_high_line_shape or not is_compact_block_shape)
                and eff_attack_gf <= 1.35
                and (sterile_perimeter_shooting or sot_falling or (sot_for is not None and sot_for < 4.0) or xg_wasteful_finishing)
            )
        )
    )
    second_half_counter_dagger = bool(
        not toothless_attack
        and not lineup_compromised
        and not leaking_defense
        and not single_goal_concede_habit
        and eff_def_ga <= 1.18
        and (
            style_clinical_counter
            or (
                cedes_ball_compact
                and (is_back3_or_5 or is_compact_block_shape or style_low_block)
                and (clinical_shot_finishing or (inside_for is not None and inside_for >= 6.0 and (sot_for or 0.0) >= 3.9))
            )
        )
    )
    clinical_box_finisher = bool(
        not toothless_attack
        and not lineup_compromised
        and not xg_wasteful_finishing
        and (
            (inside_for is not None and inside_for >= 8.0 and eff_attack_gf >= 1.50)
            or (clinical_shot_finishing and (sot_for or 0.0) >= 5.0)
            or (xg_backed_attack and inside_for is not None and inside_for >= 7.2)
            or (xg_clinical_overperform and (inside_for is None or inside_for >= 6.8))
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
        "eff_attack_gf": round(eff_attack_gf, 2), "eff_def_ga": round(eff_def_ga, 2),
        "recent_wins_3": recent_wins_3, "recent_losses_3": recent_losses_3,
        "recent_attack_surge": recent_attack_surge, "recent_attack_drought_3": recent_attack_drought_3,
        "recent_def_collapse_3": recent_def_collapse_3, "recent_def_shutout_3": recent_def_shutout_3,
        "short_term_form_rising": short_term_form_rising, "short_term_form_slump": short_term_form_slump,
        "sustained_season_class": sustained_season_class,
        "venue_stronghold": venue_stronghold, "venue_slump": venue_slump,
        "margin_killer_habit": margin_killer_habit, "narrow_grinder_habit": narrow_grinder_habit,
        "btts_exchange_habit": btts_exchange_habit,
        "v_win_cnt": v_win_cnt, "v_unbeaten_cnt": v_unbeaten_cnt,
        "multi_goal_habit": multi_goal_habit, "three_goal_habit": three_goal_habit, "blank_majority": blank_majority,
        "multi_concede_habit": multi_concede_habit, "heavy_loss_habit": heavy_loss_habit, "clean_sheet_habit": clean_sheet_habit,
        "conceded_streak": conceded_streak, "scored_streak": scored_streak,
        "opp_adj_gd": opp_adj_gd, "form_momentum": form_momentum,
        "sot_for": sot_for, "sot_against": sot_against, "sot_net_diff": sot_net_diff,
        "inside_for": inside_for, "inside_against": inside_against, "box_net_diff": box_net_diff,
        "outside_for": outside_for, "outside_against": outside_against,
        "shots_for": shots_for, "shots_against": shots_against,
        "xg_for": xg_for, "xg_against": xg_against,
        "xg_backed_attack": xg_backed_attack, "xg_clinical_overperform": xg_clinical_overperform,
        "xg_wasteful_finishing": xg_wasteful_finishing, "xga_leaking_confirm": xga_leaking_confirm,
        "xga_keeper_bailout_fragile": xga_keeper_bailout_fragile,
        "poss": poss, "pass_acc": pass_acc, "corners_for": corners_for, "corners_against": corners_against,
        "set_piece_siege": set_piece_siege, "set_piece_vulnerable": set_piece_vulnerable,
        "press_resistant_buildup": press_resistant_buildup, "sterile_perimeter_shooting": sterile_perimeter_shooting,
        "saves_pg": saves_pg, "blocked_shots": blocked_shots, "defensive_stops_pg": defensive_stops_pg,
        "body_block_wall": body_block_wall, "high_volume_stop_wall": high_volume_stop_wall,
        "fouls_pg": fouls_pg, "red_cards_recent": red_cards_recent,
        "discipline_card_risk": discipline_card_risk, "conv_rate": conv_rate,
        "clinical_shot_finishing": clinical_shot_finishing, "sot_delta": sot_delta,
        "sot_rising": sot_rising, "sot_falling": sot_falling,
        "primary_formation": primary_formation, "recent_formation": recent_formation,
        "fm_display": fm_display, "backline_type": backline_type,
        "is_back3_or_5": is_back3_or_5, "is_compact_block_shape": is_compact_block_shape, "is_high_line_shape": is_high_line_shape,
        "shifted_to_defensive_shell": shifted_to_defensive_shell, "shifted_to_attacking_line": shifted_to_attacking_line,
        "tactical_style": tactical_style, "formation_changed": formation_changed,
        "tactical_shift_note": tactical_shift_note, "shift_gf_delta": shift_gf_delta, "shift_ga_delta": shift_ga_delta,
        "is_new_manager": is_new_manager, "rest_days": rest_days, "short_rest": short_rest,
        "days_until_next": days_until_next, "tight_next": tight_next, "next_cup_intl": next_cup_intl,
        "next_league_name": next_league_name, "next_comp_cat": next_comp_cat,
        "post_continental_hangover": post_continental_hangover, "imminent_cup_lookahead": imminent_cup_lookahead,
        "rank": rank, "total_teams": total_teams, "points": points, "goals_diff": goals_diff,
        "has_table_standing": has_table_standing, "motivation": motivation,
        "inj_count": inj_count, "quest_count": quest_count, "key_inj_count": key_inj_count,
        "ace_name": ace_name, "ace_missing": ace_missing, "ace_starting": ace_starting,
        "ace_confirmed_active": ace_confirmed_active, "core_11_ready": core_11_ready, "full_core_xi_ready": full_core_xi_ready,
        "squad_depth_strained": squad_depth_strained, "dual_squad_reshuffle": dual_squad_reshuffle,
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
    """Read and wire 100% (23/23 keys) of `stats_extractor.summarize_overseas_market()` for Stage 4~5 market verification."""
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
    ah_line = _f(ov.get("main_asian_line"))
    op_ah_line = _f(ov.get("opening_main_asian_line"))
    ah_shift_home = _fn(ov.get("ah_line_shift_home"), 0.0)
    ah_drop = ov.get("ah_drop_pct") if isinstance(ov.get("ah_drop_pct"), dict) else {}
    ah_by_line = ov.get("asian_handicap_by_line") if isinstance(ov.get("asian_handicap_by_line"), dict) else {}
    fair_ah = ov.get("fair_asian_hcap") if isinstance(ov.get("fair_asian_hcap"), dict) else {}
    eh_by_line = ov.get("euro_handicap_by_line") if isinstance(ov.get("euro_handicap_by_line"), dict) else {}
    fair_eh = ov.get("fair_euro_hcap") if isinstance(ov.get("fair_euro_hcap"), dict) else {}
    eh_drop = ov.get("eh_drop_pct") if isinstance(ov.get("eh_drop_pct"), dict) else {}
    tot_line = _f(ov.get("main_totals_line"))
    tot_by_line = ov.get("totals_by_line") if isinstance(ov.get("totals_by_line"), dict) else {}
    fair_tot = ov.get("fair_totals") if isinstance(ov.get("fair_totals"), dict) else {}
    tot_drop = ov.get("totals_drop_pct") if isinstance(ov.get("totals_drop_pct"), dict) else {}
    rlm = bool(ov.get("reverse_line_movement"))

    oh = _fn(w1.get("home"), 0.0)
    od = _fn(w1.get("draw"), 0.0)
    oa = _fn(w1.get("away"), 0.0)
    open_oh = _fn(op1.get("home"), 0.0)
    open_od = _fn(op1.get("draw"), 0.0)
    open_oa = _fn(op1.get("away"), 0.0)

    # Opening -> Latest 1X2 favorite flip & de-vigged consensus leader (`fair_1x2`)
    open_fav = "home" if (open_oh > 1.0 and open_oa > 1.0 and open_oh + 0.15 < open_oa) else ("away" if (open_oh > 1.0 and open_oa > 1.0 and open_oa + 0.15 < open_oh) else "neutral")
    ov_fav_side = "home" if (oh > 1.0 and oa > 1.0 and oh + 0.18 < oa) else ("away" if (oh > 1.0 and oa > 1.0 and oa + 0.18 < oh) else "neutral")
    ov_fav_flipped_to = ov_fav_side if (open_fav in ("home", "away") and ov_fav_side in ("home", "away") and open_fav != ov_fav_side) else "neutral"

    fh = _fn(fair1.get("home"), 0.0)
    fd = _fn(fair1.get("draw"), 0.0)
    fa = _fn(fair1.get("away"), 0.0)
    ov_fair_leader = "home" if (fh > fa + 0.05 and fh > fd) else ("away" if (fa > fh + 0.05 and fa > fd) else "neutral")

    # 1X2 & AH drop comparison
    h_drop_1x2 = _fn(drop1.get("home"), 0.0)
    d_drop_1x2 = _fn(drop1.get("draw"), 0.0)
    a_drop_1x2 = _fn(drop1.get("away"), 0.0)
    h_drop_ah = _fn(ah_drop.get("home"), 0.0)
    a_drop_ah = _fn(ah_drop.get("away"), 0.0)

    # Asian Handicap opening -> latest line movement (`op_ah_line` -> `ah_line` & `ah_shift_home`)
    eff_ah_shift = ah_shift_home
    if eff_ah_shift == 0.0 and op_ah_line is not None and ah_line is not None:
        eff_ah_shift = round(ah_line - op_ah_line, 3)
    ah_line_deepened_side = "home" if eff_ah_shift < -0.15 else ("away" if eff_ah_shift > 0.15 else "neutral")

    # Overseas Asian Handicap & 3-Way Euro Handicap line pricing (`ah_by_line`, `fair_ah`, `eh_by_line`, `fair_eh`)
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

    # Does overseas AH/EH board structurally back a multi-goal margin or reject it as a shallow pick'em?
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
    ov_home_shallow_ah_caution = bool(ah_line is not None and ah_line > -0.45 and not ov_home_margin_line_backed)
    ov_away_shallow_ah_caution = bool(ah_line is not None and ah_line < 0.45 and not ov_away_margin_line_backed)

    # Overseas Totals main line (`tot_line`), `2.5` quotes (`totals_by_line`), de-vigged `fair_totals`, and drops
    over_drop_val = _fn(tot_drop.get("over"), 0.0)
    under_drop_val = _fn(tot_drop.get("under"), 0.0)
    tot_steam = "over" if (over_drop_val > under_drop_val and over_drop_val > 0.03) else ("under" if (under_drop_val > over_drop_val and under_drop_val > 0.03) else "neutral")

    tot25_q = _lookup_line_dict(tot_by_line, 2.5)
    fair_tot25 = _lookup_line_dict(fair_tot, 2.5)
    ov_o25 = _fn(tot25_q.get("over"), 0.0)
    ov_u25 = _fn(tot25_q.get("under"), 0.0)
    ov_25_fav_dir = "neutral"
    if ov_o25 > 1.0 and ov_u25 > 1.0 and abs(ov_o25 - ov_u25) >= 0.08:
        ov_25_fav_dir = "over" if ov_o25 < ov_u25 else "under"
    elif _fn(fair_tot25.get("over"), 0.0) > _fn(fair_tot25.get("under"), 0.0) + 0.04:
        ov_25_fav_dir = "over"
    elif _fn(fair_tot25.get("under"), 0.0) > _fn(fair_tot25.get("over"), 0.0) + 0.04:
        ov_25_fav_dir = "under"

    ov_high_totals_line_open = bool(tot_line is not None and tot_line >= 3.0)
    ov_low_totals_line_open = bool(tot_line is not None and tot_line <= 2.0)

    return {
        "available": avail, "bookmaker_count": bk_count, "multi_book_consensus": multi_book_consensus,
        "oh": oh, "od": od, "oa": oa,
        "open_oh": open_oh, "open_od": open_od, "open_oa": open_oa,
        "ov_fav_side": ov_fav_side, "ov_fav_flipped_to": ov_fav_flipped_to,
        "ov_fair_leader": ov_fair_leader,
        "h_drop_1x2": h_drop_1x2, "d_drop_1x2": d_drop_1x2, "a_drop_1x2": a_drop_1x2,
        "h_drop_ah": h_drop_ah, "a_drop_ah": a_drop_ah,
        "steam_sides": steam_sides, "reverse_sides": rev_sides, "ah_steam_sides": ah_steam,
        "ah_line": ah_line, "op_ah_line": op_ah_line, "ah_shift_home": eff_ah_shift,
        "ah_line_deepened_side": ah_line_deepened_side,
        "ov_home_margin_line_backed": ov_home_margin_line_backed,
        "ov_away_margin_line_backed": ov_away_margin_line_backed,
        "ov_home_shallow_ah_caution": ov_home_shallow_ah_caution,
        "ov_away_shallow_ah_caution": ov_away_shallow_ah_caution,
        "eh_m1_q": eh_m1_q, "eh_p1_q": eh_p1_q, "eh_m2_q": eh_m2_q, "eh_p2_q": eh_p2_q,
        "eh_drop": eh_drop,
        "tot_line": tot_line, "ov_o25": ov_o25, "ov_u25": ov_u25, "ov_25_fav_dir": ov_25_fav_dir,
        "ov_high_totals_line_open": ov_high_totals_line_open,
        "ov_low_totals_line_open": ov_low_totals_line_open,
        "tot_steam": tot_steam, "rlm": rlm,
    }


# ---------------------------------------------------------------------------
# 3. Ground-Up Pure Pitch "Sword vs Shield" Score Engine (ZERO Odds in Score Derivation)
# ---------------------------------------------------------------------------
def _is_high_event_shootout(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    *,
    h2h_avail: bool,
    h2h_tot: int,
    h2h_goals: float,
    h2h_btts_habit: bool,
    bad_weather: bool,
    class_gap: float = 0.0,
) -> bool:
    """Detect bilateral open-play shootouts (`2:2`, `3:2`, `2:3`) purely from pitch & H2H evidence (ZERO odds input)."""
    if abs(class_gap) >= 0.18 or bad_weather:
        return False
    if hp["solid_defense"] or ap["solid_defense"] or hp["style_low_block"] or ap["style_low_block"]:
        return False
    if hp["toothless_attack"] or ap["toothless_attack"]:
        return False
    if hp["recent_attack_drought_3"] or ap["recent_attack_drought_3"]:
        return False

    combined_attack = hp["eff_attack_gf"] + ap["eff_attack_gf"]
    combined_def_leak = hp["eff_def_ga"] + ap["eff_def_ga"]
    both_rotated_def = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )
    if both_rotated_def and combined_attack >= 2.85 and combined_def_leak >= 2.60:
        return True

    both_shields_open = bool(
        (hp["leaking_defense"] or hp["eff_def_ga"] >= 1.35 or hp["xga_keeper_bailout_fragile"])
        and (ap["leaking_defense"] or ap["eff_def_ga"] >= 1.35 or ap["xga_keeper_bailout_fragile"])
    )
    if not both_shields_open:
        return False

    both_box_active = bool(
        hp["inside_for"] is not None
        and ap["inside_for"] is not None
        and hp["inside_for"] >= 7.2
        and ap["inside_for"] >= 7.2
    )
    mutual_btts_clash = bool(hp["btts_exchange_habit"] and ap["btts_exchange_habit"] and combined_attack >= 2.90)
    return bool(
        (hp["style_open_shootout"] and ap["style_open_shootout"])
        or (combined_attack >= 3.15 and (hp["leaking_defense"] or ap["leaking_defense"]) and combined_def_leak >= 2.85)
        or (both_box_active and combined_attack >= 3.00 and combined_def_leak >= 2.80)
        or mutual_btts_clash
        or (h2h_avail and h2h_tot >= 3 and (h2h_goals >= 3.40 or h2h_btts_habit) and combined_attack >= 2.95)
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


def _derive_pure_team_goals(
    att: Dict[str, Any],
    dfn: Dict[str, Any],
    *,
    is_home: bool,
    class_lead: float,
    table_class_edge: bool,
    att_minor_vs_sup: bool,
    dfn_minor_vs_sup: bool,
    top_flight_peer_clash: bool,
    att_counter_ambush: bool,
    dfn_counter_ambush: bool,
    shootout_env: bool,
    mutual_btts_context: bool,
    h2h_2plus_wins: int,
    strict_referee: bool,
    bad_weather: bool,
) -> int:
    """Derive single-team expected goals (0..4) purely from Attacking Sword vs Defending Shield (ZERO betting odds!)."""
    if att_minor_vs_sup:
        if att["toothless_attack"] or dfn["solid_defense"] or dfn["box_fortress"] or class_lead <= -0.18:
            return 0
        if (att["scoring_resistance"] or is_home) and (
            dfn["leaking_defense"] or dfn["heavy_rotation"] or dfn["xga_keeper_bailout_fragile"]
        ):
            return 1
        return 0

    box_penetration_breach = bool(
        att["inside_for"] is not None
        and att["inside_for"] >= 7.5
        and (
            dfn["box_collapse_exposed"]
            or (dfn["inside_against"] is not None and dfn["inside_against"] >= 7.8)
            or dfn["leaking_defense"]
        )
    )
    sot_suppression_breach = bool(
        att["sot_for"] is not None
        and (att["sot_for"] >= 4.8 or (att["sot_rising"] and att["sot_for"] >= 4.3))
        and not att["xg_wasteful_finishing"]
        and (
            (dfn["sot_against"] is not None and dfn["sot_against"] >= 4.5)
            or (dfn["saves_pg"] is not None and dfn["saves_pg"] < 2.4 and dfn["eff_def_ga"] >= 1.30)
            or att["clinical_shot_finishing"]
        )
    )
    xg_matchup_breach = bool(
        (att["xg_backed_attack"] or att["xg_clinical_overperform"])
        and (dfn["xga_leaking_confirm"] or dfn["xga_keeper_bailout_fragile"] or dfn["leaking_defense"])
    )
    set_piece_or_card_breach = bool(
        (att["set_piece_siege"] and dfn["set_piece_vulnerable"])
        or (dfn["discipline_card_risk"] and (strict_referee or att["set_piece_siege"] or (att["inside_for"] is not None and att["inside_for"] >= 7.5)))
    )
    perimeter_blocked_by_wall = bool(
        att["sterile_perimeter_shooting"]
        and (dfn["body_block_wall"] or dfn["high_volume_stop_wall"] or dfn["box_fortress"] or dfn["is_compact_block_shape"])
    )
    ultra_shutout_wall = bool(
        dfn["solid_defense"]
        and dfn["eff_def_ga"] <= 0.68
        and (dfn["clean_sheet_habit"] or dfn["recent_def_shutout_3"] or dfn["high_volume_stop_wall"])
        and not dfn["heavy_rotation"]
    )

    if att["toothless_attack"] and not dfn["severe_def_collapse"] and not dfn["heavy_rotation"] and not dfn_minor_vs_sup:
        return 0
    if perimeter_blocked_by_wall and not dfn["leaking_defense"] and not set_piece_or_card_breach:
        return 0
    if dfn_counter_ambush and att["sterile_high_line_pos"] and (dfn["solid_defense"] or dfn["box_fortress"]):
        return 0
    if ultra_shutout_wall and not att["explosive_firepower"] and not (is_home and att["clinical_box_finisher"]):
        return 0
    if (
        (dfn["box_fortress"] or dfn["body_block_wall"] or dfn["high_volume_stop_wall"] or dfn["solid_defense"])
        and not shootout_env
        and not att["proven_attack_output"]
        and not att_counter_ambush
        and not set_piece_or_card_breach
        and class_lead < 0.14
        and not table_class_edge
    ):
        if not is_home or att["eff_attack_gf"] <= 1.15 or att["recent_attack_drought_3"] or att["shifted_to_defensive_shell"]:
            return 0

    if (att["lineup_compromised"] or att["recent_attack_drought_3"] or att["post_continental_hangover"] and att["short_term_form_slump"]) and not (dfn_minor_vs_sup and dfn["leaking_defense"]):
        if (dfn["solid_defense"] or dfn["box_fortress"]) and not is_home:
            return 0
        return 1

    sword_multi_capable = bool(
        not att["xg_wasteful_finishing"]
        and not (att["shifted_to_defensive_shell"] and not att["dominant_firepower"])
        and (
            att["explosive_firepower"]
            or att["dominant_firepower"]
            or att["clinical_box_finisher"]
            or att["margin_killer_habit"] and att["steady_attack"]
            or box_penetration_breach
            or xg_matchup_breach
            or (att["steady_attack"] and (sot_suppression_breach or set_piece_or_card_breach))
            or (att_counter_ambush and dfn["eff_def_ga"] >= 1.35)
            or ((class_lead >= 0.16 or table_class_edge) and (att["steady_attack"] or att["venue_stronghold"] or is_home))
        )
    )
    shield_multi_breachable = bool(
        dfn["leaking_defense"]
        or dfn["box_collapse_exposed"]
        or dfn["xga_leaking_confirm"]
        or dfn["xga_keeper_bailout_fragile"]
        or dfn["heavy_rotation"]
        or dfn["squad_depth_strained"] and dfn["eff_def_ga"] >= 1.25
        or dfn["venue_slump"]
        or dfn_minor_vs_sup
        or class_lead >= 0.18
        or (dfn["formation_changed"] and dfn["shift_ga_delta"] >= 0.45)
        or (dfn["discipline_card_risk"] and (strict_referee or dfn["eff_def_ga"] >= 1.30))
    )

    # Narrow 1-goal grinders (`one_goal_cnt` majority & `win_2plus_cnt <= 1`) do NOT inflate to 3+ goals unless facing an inferior collapsed defense
    grinder_ceiling_cap = bool(
        att["narrow_grinder_habit"]
        and not att["explosive_firepower"]
        and not dfn_minor_vs_sup
        and not dfn["severe_def_collapse"]
    )
    elite_peer_shield_cap = bool(
        top_flight_peer_clash
        and dfn["tier"] >= 0.84
        and not (dfn["severe_def_collapse"] and dfn["eff_def_ga"] >= 1.95)
        and not dfn["heavy_rotation"]
    )
    can_score_3plus = bool(
        not bad_weather
        and not grinder_ceiling_cap
        and not elite_peer_shield_cap
        and not att["xg_wasteful_finishing"]
        and (
            (
                (class_lead >= 0.20 or dfn_minor_vs_sup)
                and (att["explosive_firepower"] or att["dominant_firepower"])
                and (shield_multi_breachable or dfn["toothless_attack"] or class_lead >= 0.24)
            )
            or (
                att["explosive_firepower"]
                and (att["three_goal_habit"] or att["margin_killer_habit"] or att["recent_attack_surge"] or (att["xg_for"] is not None and att["xg_for"] >= 2.00))
                and dfn["severe_def_collapse"]
            )
            or (
                att["dominant_firepower"]
                and box_penetration_breach
                and sot_suppression_breach
                and dfn["severe_def_collapse"]
                and (is_home or class_lead >= 0.12 or table_class_edge)
            )
        )
    )
    if can_score_3plus:
        if att["explosive_firepower"] and att["three_goal_habit"] and dfn["severe_def_collapse"] and (class_lead >= 0.22 or dfn_minor_vs_sup):
            return 4
        return 3

    # Narrow 1-goal grinders without margin_killer_habit stay at 1 goal against non-collapsed peer defenses (`1:0` instead of inflated `2:0`)
    grinder_blocks_2nd_goal = bool(
        att["narrow_grinder_habit"]
        and not att["dominant_firepower"]
        and not dfn["severe_def_collapse"]
        and not dfn_minor_vs_sup
        and class_lead < 0.16
    )
    can_score_2 = bool(
        not bad_weather
        and not grinder_blocks_2nd_goal
        and (
            (sword_multi_capable and shield_multi_breachable)
            or (
                att["explosive_firepower"]
                and not dfn["box_fortress"]
                and not ultra_shutout_wall
                and (is_home or dfn["eff_def_ga"] >= 1.18 or h2h_2plus_wins >= 2 or shootout_env)
            )
            or (
                att["dominant_firepower"]
                and not dfn["solid_defense"]
                and not dfn["box_fortress"]
                and (box_penetration_breach or sot_suppression_breach or xg_matchup_breach or h2h_2plus_wins >= 2 or att["margin_killer_habit"])
            )
            or (shootout_env and att["proven_attack_output"] and (dfn["leaking_defense"] or dfn["eff_def_ga"] >= 1.38))
        )
    )
    if can_score_2:
        return 2

    if (
        att["scoring_resistance"]
        or att["proven_attack_output"]
        or att["steady_attack"]
        or att_counter_ambush
        or set_piece_or_card_breach
        or mutual_btts_context and not dfn["box_fortress"]
        or dfn["leaking_defense"]
        or dfn["single_goal_concede_habit"]
        or dfn["heavy_rotation"]
        or (is_home and not att["toothless_attack"] and not dfn["box_fortress"])
    ):
        return 1

    return 0


def _resolve_pure_pitch_tiebreak(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    *,
    hg: int,
    ag: int,
    eff_tier_gap: float,
    home_table_edge: bool,
    away_table_edge: bool,
    home_minor_vs_superior: bool,
    away_minor_vs_superior: bool,
    home_counter_ambush: bool,
    away_counter_ambush: bool,
    both_genuinely_rotated: bool,
    h2h_home_dom: bool,
    h2h_away_dom: bool,
    h2h_draw_habit: bool,
    shootout_env: bool,
) -> Tuple[int, int, str]:
    """When independent Sword-vs-Shield yields `hg == ag`, resolve pure pitch dominance vs genuine draw deadlock."""
    if hg != ag:
        return hg, ag, ("home" if hg > ag else "away")

    h_rot_adv = (
        (ap["rotation_count"] - hp["rotation_count"]) >= 3
        or (ap["lineup_compromised"] and not hp["lineup_compromised"])
        or (hp["full_core_xi_ready"] and ap["squad_depth_strained"] and not hp["squad_depth_strained"])
    )
    a_rot_adv = (
        (hp["rotation_count"] - ap["rotation_count"]) >= 3
        or (hp["lineup_compromised"] and not ap["lineup_compromised"])
        or (ap["full_core_xi_ready"] and hp["squad_depth_strained"] and not ap["squad_depth_strained"])
    )

    h_sot_dom = bool(
        not home_minor_vs_superior
        and hp["sot_for"] is not None
        and ap["sot_for"] is not None
        and (hp["sot_for"] - ap["sot_for"]) >= 0.90
        and (
            (hp["inside_for"] is not None and ap["inside_for"] is not None and hp["inside_for"] > ap["inside_for"] + 1.2)
            or (hp["opp_adj_gd"] > ap["opp_adj_gd"] + 0.30)
        )
    )
    a_sot_dom = bool(
        not away_minor_vs_superior
        and hp["sot_for"] is not None
        and ap["sot_for"] is not None
        and (ap["sot_for"] - hp["sot_for"]) >= 0.90
        and (
            (ap["inside_for"] is not None and hp["inside_for"] is not None and ap["inside_for"] > hp["inside_for"] + 1.2)
            or (ap["opp_adj_gd"] > hp["opp_adj_gd"] + 0.30)
        )
    )

    h_two_way_dom = bool(
        not home_minor_vs_superior
        and (hp["eff_attack_gf"] - ap["eff_attack_gf"]) >= 0.28
        and (ap["eff_def_ga"] - hp["eff_def_ga"]) >= 0.20
        and hp["opp_adj_gd"] >= ap["opp_adj_gd"] + 0.25
    )
    a_two_way_dom = bool(
        not away_minor_vs_superior
        and (ap["eff_attack_gf"] - hp["eff_attack_gf"]) >= 0.28
        and (hp["eff_def_ga"] - ap["eff_def_ga"]) >= 0.20
        and ap["opp_adj_gd"] >= hp["opp_adj_gd"] + 0.25
    )

    h_momentum_venue_dom = bool(
        not home_minor_vs_superior
        and (hp["venue_stronghold"] or hp["short_term_form_rising"] or hp["sustained_season_class"])
        and (ap["venue_slump"] or ap["short_term_form_slump"] or ap["post_continental_hangover"])
        and hp["opp_adj_gd"] >= ap["opp_adj_gd"]
    )
    a_momentum_venue_dom = bool(
        not away_minor_vs_superior
        and (ap["venue_stronghold"] or ap["short_term_form_rising"] or ap["sustained_season_class"])
        and (hp["venue_slump"] or hp["short_term_form_slump"] or hp["post_continental_hangover"])
        and ap["opp_adj_gd"] >= hp["opp_adj_gd"]
    )

    h_context_dom = bool(
        not home_minor_vs_superior
        and (
            home_table_edge
            or h_momentum_venue_dom
            or (hp["high_urgency"] and not ap["high_urgency"] and hp["v_n"] >= 3 and hp["v_unbeaten_cnt"] * 3 >= hp["v_n"] * 2 and hp["opp_adj_gd"] >= ap["opp_adj_gd"])
            or ((ap["schedule_squeeze"] or ap["short_rest"]) and not hp["short_rest"] and not hp["schedule_squeeze"] and hp["opp_adj_gd"] > ap["opp_adj_gd"] + 0.25)
            or (h2h_home_dom and not h2h_draw_habit and hp["eff_attack_gf"] >= ap["eff_attack_gf"])
            or (hp["formation_changed"] and hp["shift_gf_delta"] >= 0.45 and not hp["leaking_defense"] and not ap["solid_defense"])
        )
    )
    a_context_dom = bool(
        not away_minor_vs_superior
        and (
            away_table_edge
            or a_momentum_venue_dom
            or (ap["high_urgency"] and not hp["high_urgency"] and ap["eff_attack_gf"] >= 1.35 and ap["opp_adj_gd"] >= hp["opp_adj_gd"])
            or ((hp["schedule_squeeze"] or hp["short_rest"]) and not ap["short_rest"] and not ap["schedule_squeeze"] and ap["opp_adj_gd"] > hp["opp_adj_gd"] + 0.25)
            or (h2h_away_dom and not h2h_draw_habit and ap["eff_attack_gf"] >= hp["eff_attack_gf"])
            or (ap["formation_changed"] and ap["shift_gf_delta"] >= 0.45 and not ap["leaking_defense"] and not hp["solid_defense"])
        )
    )

    home_breaks = bool(
        not hp["toothless_attack"]
        and (not hp["lineup_compromised"] or both_genuinely_rotated)
        and not a_rot_adv
        and (
            eff_tier_gap >= 0.14
            or away_minor_vs_superior
            or h_rot_adv
            or (home_counter_ambush and not away_counter_ambush and ap["eff_def_ga"] >= 1.25)
            or h_sot_dom
            or h_two_way_dom
            or h_context_dom
        )
    )
    away_breaks = bool(
        not ap["toothless_attack"]
        and (not ap["lineup_compromised"] or both_genuinely_rotated)
        and not h_rot_adv
        and (
            eff_tier_gap <= -0.14
            or home_minor_vs_superior
            or a_rot_adv
            or (away_counter_ambush and not home_counter_ambush and hp["eff_def_ga"] >= 1.25)
            or a_sot_dom
            or a_two_way_dom
            or a_context_dom
        )
    )

    if home_breaks and not away_breaks:
        if hg == 0:
            return 1, 0, "home"
        if hg == 1:
            if (hp["solid_defense"] or hp["box_fortress"]) and not ap["proven_attack_output"] and not shootout_env:
                return 1, 0, "home"
            return 2, 1, "home"
        return (3, 2, "home") if shootout_env else (2, 1, "home")

    if away_breaks and not home_breaks:
        if ag == 0:
            return 0, 1, "away"
        if ag == 1:
            if (ap["solid_defense"] or ap["box_fortress"]) and not hp["proven_attack_output"] and not shootout_env:
                return 0, 1, "away"
            return 1, 2, "away"
        return (2, 3, "away") if shootout_env else (1, 2, "away")

    return hg, ag, "neutral"


def _synthesize_5step_match(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Steps 1~3 derive pure ground-truth `expected_score` (ZERO odds!); Step 4 cross-verifies full market & environment."""
    hp = _interpret_team_evidence("home", home, dossier.get("home") or {})
    ap = _interpret_team_evidence("away", away, dossier.get("away") or {})
    ov = _interpret_overseas_evidence(dossier.get("overseas"))
    h2h = dossier.get("h2h") if isinstance(dossier.get("h2h"), dict) else {}
    env = dossier.get("environment") if isinstance(dossier.get("environment"), dict) else {}

    comp_cat = str(dossier.get("comp_category") or hp["comp_cat"] or "DOMESTIC_LEAGUE").upper()
    is_cup_intl = bool(dossier.get("is_cup_or_intl") or comp_cat != "DOMESTIC_LEAGUE")
    raw_tier_gap = _fn(dossier.get("tier_gap_home_minus_away"), hp["tier"] - ap["tier"])
    lineup_confirmed_all = bool(dossier.get("lineup_confirmed") or (hp["confirmed_xi"] and ap["confirmed_xi"]))
    partial_lineup_confirmed = bool(dossier.get("partial_lineup_confirmed") or hp["confirmed_xi"] or ap["confirmed_xi"])

    # Environment keys (`referee`, `strict_referee`, `venue`, `weather`, `bad_weather`)
    referee_name = str(env.get("referee") or "").strip()
    strict_ref = bool(env.get("strict_referee"))
    venue_name = str(env.get("venue") or "").strip()
    weather_desc = str(env.get("weather") or "").strip()
    bad_weather = bool(env.get("bad_weather"))

    # H2H keys (`available`, `total`, `home_wins`, `draws`, `away_wins`, `home_2plus_wins`, `away_2plus_wins`,
    # `avg_goals`, `btts_rate`, `last_score_for_current_pair`, `days_since_last_h2h`, `immediate_rematch`)
    h2h_avail = bool(h2h.get("available", bool(h2h)))
    h2h_tot = _i(h2h.get("total"), 0) if h2h_avail else 0
    days_since_h2h = _f(h2h.get("days_since_last_h2h"))
    fresh_h2h = bool(h2h_avail and h2h_tot > 0 and (days_since_h2h is None or days_since_h2h <= 900))
    h2h_hw = _i(h2h.get("home_wins"), 0) if fresh_h2h else 0
    h2h_aw = _i(h2h.get("away_wins"), 0) if fresh_h2h else 0
    h2h_dr = _i(h2h.get("draws"), 0) if fresh_h2h else 0
    h2h_h2p = _i(h2h.get("home_2plus_wins"), 0) if fresh_h2h else 0
    h2h_a2p = _i(h2h.get("away_2plus_wins"), 0) if fresh_h2h else 0
    h2h_goals = _fn(h2h.get("avg_goals"), 0.0) if fresh_h2h else 0.0
    h2h_btts_cnt = _count_from_rate(_f(h2h.get("btts_rate")), h2h_tot) if fresh_h2h else 0
    h2h_btts_habit = bool(fresh_h2h and h2h_tot >= 3 and h2h_btts_cnt * 3 >= h2h_tot * 2)
    h2h_home_dom = bool(fresh_h2h and h2h_tot >= 4 and h2h_hw >= h2h_aw + 3)
    h2h_away_dom = bool(fresh_h2h and h2h_tot >= 4 and h2h_aw >= h2h_hw + 3)
    h2h_draw_habit = bool(fresh_h2h and h2h_tot >= 4 and h2h_dr * 2 >= h2h_tot)

    # Step 1: League / Table / Competition Calibration (ZERO betting odds!)
    top_flight_peer_clash = bool(hp["tier"] >= 0.76 and ap["tier"] >= 0.76)
    home_minor_vs_superior = bool(is_cup_intl and raw_tier_gap <= -0.12 and hp["tier"] < 0.76)
    away_minor_vs_superior = bool(is_cup_intl and raw_tier_gap >= 0.12 and ap["tier"] < 0.76)
    eff_tier_gap = 0.0 if top_flight_peer_clash else raw_tier_gap

    same_table_context = bool(
        comp_cat == "DOMESTIC_LEAGUE"
        and hp["has_table_standing"]
        and ap["has_table_standing"]
        and abs(hp["total_teams"] - ap["total_teams"]) <= 2
    )
    rank_span = max(5, hp["total_teams"] // 3)
    home_table_edge = bool(
        same_table_context
        and (ap["rank"] - hp["rank"]) >= rank_span
        and (hp["points"] - ap["points"]) >= 7
        and (hp["goals_diff"] - ap["goals_diff"]) >= 8
    )
    away_table_edge = bool(
        same_table_context
        and (hp["rank"] - ap["rank"]) >= rank_span
        and (ap["points"] - hp["points"]) >= 7
        and (ap["goals_diff"] - hp["goals_diff"]) >= 8
    )

    if eff_tier_gap >= 0.16 or away_minor_vs_superior:
        ap["solid_defense"] = False
        ap["box_fortress"] = False
        ap["body_block_wall"] = False
        ap["high_volume_stop_wall"] = False
        if eff_tier_gap >= 0.20 and (ap["sot_for"] is None or ap["sot_for"] < 5.8):
            ap["scoring_resistance"] = False
    elif eff_tier_gap <= -0.16 or home_minor_vs_superior:
        hp["solid_defense"] = False
        hp["box_fortress"] = False
        hp["body_block_wall"] = False
        hp["high_volume_stop_wall"] = False
        if eff_tier_gap <= -0.20 and (hp["sot_for"] is None or hp["sot_for"] < 5.8):
            hp["scoring_resistance"] = False

    shootout_env = _is_high_event_shootout(
        hp, ap,
        h2h_avail=fresh_h2h,
        h2h_tot=h2h_tot,
        h2h_goals=h2h_goals,
        h2h_btts_habit=h2h_btts_habit,
        bad_weather=bad_weather,
        class_gap=eff_tier_gap,
    )
    mutual_btts_context = bool(
        (hp["btts_exchange_habit"] and ap["btts_exchange_habit"])
        or (h2h_btts_habit and not hp["toothless_attack"] and not ap["toothless_attack"])
    )
    both_genuinely_rotated = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )

    # Step 2: Formation × Tactical Counter Matchup
    home_counter_ambush = bool(
        not home_minor_vs_superior
        and hp["second_half_counter_dagger"]
        and not hp["leaking_defense"]
        and not hp["single_goal_concede_habit"]
        and not ap["proven_attack_output"]
        and (
            ap["sterile_high_line_pos"]
            or (
                ap["is_high_line_shape"]
                and (ap["short_rest"] or ap["schedule_squeeze"])
                and (ap["sot_falling"] or (ap["sot_for"] is not None and ap["sot_for"] < 4.1))
                and ap["eff_attack_gf"] <= 1.38
            )
        )
    )
    away_counter_ambush = bool(
        not away_minor_vs_superior
        and ap["second_half_counter_dagger"]
        and not ap["leaking_defense"]
        and not ap["single_goal_concede_habit"]
        and not hp["proven_attack_output"]
        and (
            hp["sterile_high_line_pos"]
            or (
                hp["is_high_line_shape"]
                and (hp["short_rest"] or hp["schedule_squeeze"])
                and (hp["sot_falling"] or (hp["sot_for"] is not None and hp["sot_for"] < 4.1))
                and hp["eff_attack_gf"] <= 1.38
            )
        )
    )

    # Step 3: Pure Ground-Up "Sword vs Shield" Goal Derivation (100% immune to Betman & Overseas odds!)
    raw_hg = _derive_pure_team_goals(
        hp, ap,
        is_home=True,
        class_lead=(max(eff_tier_gap, 0.18) if away_minor_vs_superior else eff_tier_gap),
        table_class_edge=home_table_edge,
        att_minor_vs_sup=home_minor_vs_superior,
        dfn_minor_vs_sup=away_minor_vs_superior,
        top_flight_peer_clash=top_flight_peer_clash,
        att_counter_ambush=home_counter_ambush,
        dfn_counter_ambush=away_counter_ambush,
        shootout_env=shootout_env,
        mutual_btts_context=mutual_btts_context,
        h2h_2plus_wins=h2h_h2p,
        strict_referee=strict_ref,
        bad_weather=bad_weather,
    )
    raw_ag = _derive_pure_team_goals(
        ap, hp,
        is_home=False,
        class_lead=(max(-eff_tier_gap, 0.18) if home_minor_vs_superior else -eff_tier_gap),
        table_class_edge=away_table_edge,
        att_minor_vs_sup=away_minor_vs_superior,
        dfn_minor_vs_sup=home_minor_vs_superior,
        top_flight_peer_clash=top_flight_peer_clash,
        att_counter_ambush=away_counter_ambush,
        dfn_counter_ambush=home_counter_ambush,
        shootout_env=shootout_env,
        mutual_btts_context=mutual_btts_context,
        h2h_2plus_wins=h2h_a2p,
        strict_referee=strict_ref,
        bad_weather=bad_weather,
    )

    hg, ag, pitch_leader = _resolve_pure_pitch_tiebreak(
        hp, ap,
        hg=raw_hg,
        ag=raw_ag,
        eff_tier_gap=eff_tier_gap,
        home_table_edge=home_table_edge,
        away_table_edge=away_table_edge,
        home_minor_vs_superior=home_minor_vs_superior,
        away_minor_vs_superior=away_minor_vs_superior,
        home_counter_ambush=home_counter_ambush,
        away_counter_ambush=away_counter_ambush,
        both_genuinely_rotated=both_genuinely_rotated,
        h2h_home_dom=h2h_home_dom,
        h2h_away_dom=h2h_away_dom,
        h2h_draw_habit=h2h_draw_habit,
        shootout_env=shootout_env,
    )

    # Step 4: Full Market Design & Sharp Consensus Mirror (NEVER alters pure `hg:ag`!)
    odds_1x2 = board.get("odds_1x2") or {}
    bm_oh = _fn(odds_1x2.get("home"), 0.0)
    bm_od = _fn(odds_1x2.get("draw"), 0.0)
    bm_oa = _fn(odds_1x2.get("away"), 0.0)
    drift_1x2 = board.get("drift_1x2") or {}
    regime = str(board.get("regime") or "NO_HANDICAP_1X2_ONLY")
    options = board.get("offered_options") or []

    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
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
    fav_bm_odd = (bm_oh if fav_side == "home" else bm_oa) if fav_side in ("home", "away") else 0.0
    board_disproves_giant_mismatch = bool(fav_bm_odd > 1.0 and opp_p1 is not None and opp_p1 < fav_bm_odd)
    has_deep_only_minus = bool(
        fav_side in ("home", "away")
        and fav_m1 is None
        and any(
            o.get("market_key") == "handicap"
            and o.get("selection_side") == fav_side
            and ((fav_side == "home" and _fn(o.get("line"), 0.0) <= -1.8) or (fav_side == "away" and _fn(o.get("line"), 0.0) >= 1.8))
            for o in options
        )
    )
    is_overwhelming_giant = bool(
        (fav_tier_lead >= 0.18 and not board_disproves_giant_mismatch)
        or has_deep_only_minus
        or (1.0 < fav_bm_odd <= 1.28 and fav_tier_lead >= 0.12)
        or (fav_m1 is not None and opp_p1 is not None and (fav_m1 - opp_p1) <= -0.80)
    )
    is_tight_board = bool(
        fav_side == "neutral"
        or bool(board.get("is_tight_1x2_balance"))
        or (bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) <= 0.65 and min(bm_oh, bm_oa) >= 1.95)
    )

    # Full Trap Signal Diagnostics (including post-continental hangover, next_league_name, missing_names, RLM & favorite flip!)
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
        elif fav_p["ace_missing"] and (fav_p["moderate_rotation"] or fav_p["key_inj_count"] >= 2) and not dog_p["heavy_rotation"]:
            ace_lbl = f"({fav_p['ace_name']})" if fav_p["ace_name"] else miss_tag
            trap_signals.append(f"{fav_nm} 핵심 주포{ace_lbl} 결장 및 주축 이탈로 박스 안 결정력 반감")
        elif (fav_p["key_inj_count"] >= 4 and fav_p["key_inj_count"] > dog_p["key_inj_count"] + 1) or (fav_p["squad_depth_strained"] and not dog_p["squad_depth_strained"]):
            trap_signals.append(f"{fav_nm} 주축 결장{miss_tag}{quest_tag} 여파로 스쿼드 척추 라인 약화")

        if fav_p["post_continental_hangover"] and not dog_p["post_continental_hangover"]:
            trap_signals.append(f"{fav_nm} 직전 주중 대륙컵·컵대회 혈투 직후 단기 리그 복귀 체력 저하")
        elif fav_p["schedule_squeeze"] and not dog_p["short_rest"] and not dog_p["schedule_squeeze"]:
            nxt_lbl = f"({fav_p['next_league_name']})" if fav_p["next_league_name"] else ""
            if fav_p["imminent_cup_lookahead"] or fav_p["next_comp_cat"] == "CONTINENTAL":
                trap_signals.append(f"{fav_nm} 차기 주요 대회{nxt_lbl} 일정을 앞둔 체력 안배 부담")
            elif fav_p["comp_cat"] == "DOMESTIC_CUP":
                trap_signals.append(f"{fav_nm} 컵대회 일정 속 정규리그 병행 체력 분배 부담")
            elif fav_p["rest_days"] is not None:
                trap_signals.append(f"{fav_nm} {fav_p['rest_days']:.1f}일 만의 단기 강행군 체력 저하")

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

    bm_draw_compressed = bool(1.0 < bm_od <= 2.95)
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
    else:
        balance_lean_side = "home" if (hp["opp_adj_gd"] + 0.10 >= ap["opp_adj_gd"]) else "away"

    if hg == ag:
        both_compact_blocks = bool(
            (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
            and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
        )
        if fav_side in ("home", "away") and not is_tight_board and (trap_signals or dog_p["solid_defense"] or dog_counter_ambush):
            dom_side = dog_side
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
        elif (
            tot_goals_exp <= 2
            and not shootout_env
            and not both_genuinely_rotated
            and not hp["leaking_defense"]
            and not ap["leaking_defense"]
            and (both_compact_blocks or (hp["toothless_attack"] and ap["toothless_attack"]))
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
            score_grain = "HIGH_SCORING_1GOAL_WIN" if (tot_goals_exp >= 5 or (tot_goals_exp >= 3 and shootout_env)) else "CONTESTED_1GOAL_WIN"

    # Domain Badges (`{"label": ..., "detail": ...}`)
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
    elif home_table_edge or away_table_edge:
        t_nm = home if home_table_edge else away
        t_p = hp if home_table_edge else ap
        domain_badges.append({"label": "리그순위", "detail": f"{t_nm} {t_p['rank']}위(득실 {t_p['goals_diff']:+d}) 우위"})
    elif comp_cat != "DOMESTIC_LEAGUE":
        domain_badges.append({"label": "대회성격", "detail": comp_ko_map.get(comp_cat, comp_cat)})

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
        domain_badges.append({"label": "맞대결", "detail": f"{home} {h2h_hw}승 우위"})
    elif h2h_away_dom:
        domain_badges.append({"label": "맞대결", "detail": f"{away} {h2h_aw}승 우위"})
    elif h2h_draw_habit:
        domain_badges.append({"label": "맞대결", "detail": f"최근 {h2h_tot}전 {h2h_dr}무 접전"})
    if strict_ref or bad_weather:
        env_parts = []
        if strict_ref:
            env_parts.append(f"주심({referee_name})" if referee_name else "엄격주심")
        if bad_weather:
            env_parts.append(f"기상({weather_desc})" if weather_desc else "악천후")
        domain_badges.append({"label": "환경변수", "detail": "·".join(env_parts)})

    # Pure Totals Verification Flags (cross-checked against overseas `tot_line` 3.0+ / 2.0-)
    defense_leak_clash = bool(
        (hp["leaking_defense"] and not ap["toothless_attack"])
        or (ap["leaking_defense"] and not hp["toothless_attack"])
        or hp["xga_keeper_bailout_fragile"]
        or ap["xga_keeper_bailout_fragile"]
        or ((hp["discipline_card_risk"] or ap["discipline_card_risk"]) and strict_ref)
    )
    true_under_lock = bool(
        tot_goals_exp <= 2
        and not shootout_env
        and not defense_leak_clash
        and not ov["ov_high_totals_line_open"]
        and ov["tot_steam"] != "over"
        and ov["ov_25_fav_dir"] != "over"
    )
    true_bilateral_over = bool(
        tot_goals_exp >= 3
        and hg >= 1
        and ag >= 1
        and not ov["ov_low_totals_line_open"]
        and ov["tot_steam"] != "under"
    )
    totals_lean = "over" if true_bilateral_over else "under"

    return {
        "home": home, "away": away, "league": league, "comp_cat": comp_cat,
        "hp": hp, "ap": ap, "ov": ov, "h2h": h2h, "env": env,
        "referee_name": referee_name, "strict_ref": strict_ref,
        "venue_name": venue_name, "weather_desc": weather_desc, "bad_weather": bad_weather,
        "fresh_h2h": fresh_h2h, "h2h_home_dom": h2h_home_dom, "h2h_away_dom": h2h_away_dom,
        "h2h_draw_habit": h2h_draw_habit, "h2h_h2p": h2h_h2p, "h2h_a2p": h2h_a2p, "h2h_dr": h2h_dr,
        "home_table_edge": home_table_edge, "away_table_edge": away_table_edge,
        "lineup_confirmed_all": lineup_confirmed_all, "partial_lineup_confirmed": partial_lineup_confirmed,
        "is_cup_intl": is_cup_intl, "tier_gap": eff_tier_gap, "raw_tier_gap": raw_tier_gap,
        "top_flight_peer_clash": top_flight_peer_clash,
        "home_minor_vs_superior": home_minor_vs_superior, "away_minor_vs_superior": away_minor_vs_superior,
        "ov_split_team_conflict": ov_split_team_conflict,
        "is_tight_board": is_tight_board, "is_overwhelming_giant": is_overwhelming_giant,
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
# 4. Score-Compatible Pure Causal Option Selectors (ZERO Post-Facto Score Alteration)
# ---------------------------------------------------------------------------
def _option_wins_on_score(opt: Optional[Dict[str, Any]], hg: int, ag: int) -> bool:
    """Exact mathematical check: does Betman option `opt` WIN on pure ground-up score `(hg, ag)`?"""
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


def _opt_primary_25_totals(
    options: Sequence[Dict[str, Any]],
    direction: str,
    hg: int,
    ag: int,
    main_tline: float = 2.5,
) -> Optional[Dict[str, Any]]:
    """Select genuine `2.5` main goal line ONLY when compatible with `(hg, ag)` (never flights to `3.5/4.5 언더` or `1.5 오버`)."""
    cands = [
        o for o in options
        if o.get("market_key") == "totals"
        and o.get("selection_side") == direction
        and 2.25 <= _fn(o.get("line"), 0.0) <= 2.55
        and _fn(o.get("decimal_odds"), 0.0) > 1.0
        and _option_wins_on_score(o, hg, ag)
    ]
    if not cands:
        return None
    cands.sort(key=lambda x: (abs(_fn(x.get("line"), 2.5) - main_tline), abs(_fn(x.get("line"), 2.5) - 2.5)))
    return cands[0]


def _is_contested_battle_board(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> bool:
    """Stage-4 board equilibrium check: identifies peer battlegrounds where Draw/Resistance is heavily in play."""
    if synth.get("is_overwhelming_giant"):
        return False
    board = synth.get("board") or {}
    if dom_side in ("home", "away"):
        if _is_board_1x2_underdog(options, dom_side):
            return True
        dom_1x2 = _opt_1x2(options, dom_side)
        dom_1x2_od = _fn(dom_1x2.get("decimal_odds"), 0.0) if dom_1x2 else 0.0
        _m1_od, opp_p1_od = _inspect_board_minus1_polarity(options, dom_side)
        if dom_1x2_od > 1.0 and opp_p1_od is not None and opp_p1_od < dom_1x2_od:
            return True
        if opp_p1_od is None and str(board.get("board_fav") or "neutral") == "neutral":
            return True
        return False
    return True


def _opt_plus_shield(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    hg: int,
    ag: int,
) -> Optional[Dict[str, Any]]:
    """Select genuine defensive `+1` (`+0.5`~`+1.5`) plus-handicap shield that WINS on `(hg, ag)`."""
    if team_side not in ("home", "away"):
        return None
    opp_side = _opp_side(team_side)
    t_1x2 = _opt_1x2(options, team_side)
    o_1x2 = _opt_1x2(options, opp_side)
    if t_1x2 and o_1x2:
        t_1x2_od = _fn(t_1x2.get("decimal_odds"), 0.0)
        o_1x2_od = _fn(o_1x2.get("decimal_odds"), 0.0)
        if t_1x2_od > 1.0 and o_1x2_od > 1.0 and (o_1x2_od - t_1x2_od) >= 0.22:
            return None

    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0 or not _option_wins_on_score(o, hg, ag):
            continue
        if (team_side == "home" and 0.5 <= ln <= 1.5) or (team_side == "away" and -1.5 <= ln <= -0.5):
            cands.append(o)
    cands.sort(key=lambda x: (0 if abs(abs(_fn(x.get("line"))) - 1.0) < 1e-6 else 1, abs(_fn(x.get("line")))))
    return cands[0] if cands else None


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
) -> Optional[Dict[str, Any]]:
    """Select minus-handicap line strictly satisfied by `(hg, ag)` (`-1/-1.5` on 2-goal wins; `-2/-2.5/-3.5` on 3+ goal routs)."""
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        if _fn(o.get("decimal_odds"), 0.0) <= 1.0 or not _option_wins_on_score(o, hg, ag):
            continue
        ln = _fn(o.get("line"), 0.0)
        if team_side == "home" and ln <= -1.0:
            if not prefer_deep and ln < -1.5:
                continue
            cands.append(o)
        elif team_side == "away" and ln >= 1.0:
            if not prefer_deep and ln > 1.5:
                continue
            cands.append(o)
    if not cands:
        return None
    if prefer_deep:
        cands.sort(key=lambda x: (0 if 1.5 < abs(_fn(x.get("line"))) <= 3.5 else 1, -abs(_fn(x.get("line")))))
    else:
        cands.sort(key=lambda x: abs(_fn(x.get("line"))))
    return cands[0]


def _select_proto_live_orthodox_option(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    *,
    both_shots_ok: bool,
) -> Dict[str, Any]:
    """Step 5-A (`프로토 LIVE`): Choose the easiest natural orthodox/defensive option that WINS on pure `expected_score` `(hg, ag)`."""
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    tot_goals = hg + ag
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    board = synth["board"]
    league = synth["league"]

    main_tline = _fn(board.get("main_totals_line"), 2.5)
    contested_battle = _is_contested_battle_board(synth, options, dom_side)
    true_under_lock = bool(synth.get("true_under_lock"))
    true_bilateral_over = bool(synth.get("true_bilateral_over"))
    both_stat_samples_solid = bool(both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"])

    u25_opt = _opt_primary_25_totals(options, "under", hg, ag, main_tline)
    o25_opt = _opt_primary_25_totals(options, "over", hg, ag, main_tline)

    is_knockout_cup_or_po = bool(
        synth.get("comp_cat") == "DOMESTIC_CUP"
        or "FA컵" in league
        or "국왕컵" in league
        or "승강" in league
        or "PO" in league.upper()
    )

    if grain == "BLOWOUT_ROUT" and dom_side in ("home", "away"):
        return (
            _opt_1x2(options, dom_side)
            or _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False)
            or options[0]
        )

    if grain in ("CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN") and dom_side in ("home", "away"):
        if not contested_battle:
            return (
                _opt_1x2(options, dom_side)
                or _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False)
                or options[0]
            )
        dom_shield = _opt_plus_shield(options, dom_side, hg, ag)
        if dom_shield is not None:
            return dom_shield
        if grain == "FIREPOWER_2GOAL_WIN" and true_bilateral_over and both_stat_samples_solid and o25_opt is not None:
            return o25_opt
        return _opt_1x2(options, dom_side) or options[0]

    if grain == "FAV_BUBBLE_DIRECT_UPSET" and dom_side in ("home", "away"):
        dom_shield = _opt_plus_shield(options, dom_side, hg, ag)
        if dom_shield is not None:
            return dom_shield
        if tot_goals <= 2 and u25_opt is not None and not synth.get("shootout_env") and not ov["ov_high_totals_line_open"] and ov["tot_steam"] != "over":
            return u25_opt
        if true_bilateral_over and both_stat_samples_solid and o25_opt is not None:
            return o25_opt
        return _opt_1x2(options, dom_side) or options[0]

    if grain in ("CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN") and dom_side in ("home", "away"):
        if not contested_battle:
            return _opt_1x2(options, dom_side) or _opt_plus_shield(options, dom_side, hg, ag) or options[0]

        dom_shield = _opt_plus_shield(options, dom_side, hg, ag)
        if dom_shield is not None:
            return dom_shield

        low_grinder_under = bool(
            tot_goals <= 2
            and u25_opt is not None
            and not synth.get("shootout_env")
            and not ov["ov_high_totals_line_open"]
            and ov["tot_steam"] != "over"
            and ov["ov_25_fav_dir"] != "over"
            and not (hp["leaking_defense"] and ap["leaking_defense"])
        )
        if low_grinder_under:
            return u25_opt

        if true_bilateral_over and both_stat_samples_solid and o25_opt is not None:
            return o25_opt

        return _opt_1x2(options, dom_side) or options[0]

    if grain == "FAV_BUBBLE_PLUS_SHIELD" and dom_side in ("home", "away"):
        dom_shield = _opt_plus_shield(options, dom_side, hg, ag)
        if dom_shield is not None:
            return dom_shield
        if tot_goals <= 2 and true_under_lock and u25_opt is not None:
            return u25_opt
        if tot_goals >= 4 and true_bilateral_over and both_stat_samples_solid and o25_opt is not None:
            return o25_opt
        return _opt_1x2(options, "draw") or options[0]

    if grain == "TIGHT_DEADLOCK_DRAW":
        shield_opt = _opt_best_plus_shield_for_balance(options, synth["balance_lean_side"], hp, ap, hg, ag)
        if true_under_lock and u25_opt is not None:
            return u25_opt
        if shield_opt is not None:
            return shield_opt
        return _opt_1x2(options, "draw") or options[0]

    lean_sd = synth["balance_lean_side"]
    lean_shield = _opt_plus_shield(options, lean_sd, hg, ag)
    any_shield = _opt_best_plus_shield_for_balance(options, lean_sd, hp, ap, hg, ag)

    if tot_goals >= 4:
        if true_bilateral_over and both_stat_samples_solid and o25_opt is not None:
            return o25_opt
        if lean_shield is not None:
            return lean_shield
        if any_shield is not None:
            return any_shield
        return _opt_1x2(options, "draw") or options[0]

    verified_11_under = bool(
        u25_opt is not None
        and true_under_lock
        and hp["eff_def_ga"] <= 1.25
        and ap["eff_def_ga"] <= 1.25
        and (
            is_knockout_cup_or_po
            or ov["tot_steam"] == "under"
            or ov["ov_25_fav_dir"] == "under"
            or ((hp["solid_defense"] or hp["style_low_block"] or hp["box_fortress"]) and (ap["solid_defense"] or ap["style_low_block"] or ap["box_fortress"]))
        )
    )
    if verified_11_under:
        return u25_opt
    if lean_shield is not None:
        return lean_shield
    if any_shield is not None:
        return any_shield
    if true_under_lock and u25_opt is not None:
        return u25_opt
    return _opt_1x2(options, "draw") or _opt_1x2(options, lean_sd) or options[0]


def _compose_causal_reason_ko(
    synth: Dict[str, Any],
    picked_opt: Dict[str, Any],
    aligned_score: str,
    *,
    is_manager: bool,
) -> str:
    """Compose clean, non-repetitive, single-direction Korean football explanation strictly matching `aligned_score` & `picked_opt`."""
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
    lbl = str(picked_opt.get("raw_pick") or picked_opt.get("label") or "")
    odd = _fn(picked_opt.get("decimal_odds"), 0.0)
    odd_txt = f"{odd:.2f}배" if odd > 1.0 else ""

    clauses: List[str] = []

    if grain in ("FAV_BUBBLE_DIRECT_UPSET", "FAV_BUBBLE_PLUS_SHIELD") and dom_side in ("home", "away"):
        dog_nm = _team_label(dom_side, home, away)
        fav_nm = _team_label(_opp_side(dom_side), home, away)
        dog_p = hp if dom_side == "home" else ap
        if traps:
            clauses.append(traps[0])
        if dog_p["second_half_counter_dagger"]:
            d_fm = f"({dog_p['fm_display']}) " if dog_p["fm_display"] else ""
            sot_part = f"유효슈팅 {dog_p['sot_for']:.1f}개" if dog_p["sot_for"] is not None else f"평균 {dog_p['eff_attack_gf']:.2f}득점"
            clauses.append(f"{dog_nm} {d_fm}수비블록 구축 후 후반 고효율 직선 역습 타격({sot_part}) 상성 우위")
        elif dog_p["high_volume_stop_wall"] and dog_p["defensive_stops_pg"] is not None:
            clauses.append(f"{dog_nm} 경기당 선방·블록 합산 {dog_p['defensive_stops_pg']:.1f}회 철벽 방패와 반격 저항 유지")
        elif dog_p["body_block_wall"] and dog_p["blocked_shots"] is not None:
            clauses.append(f"{dog_nm} 경기당 육탄 블록 {dog_p['blocked_shots']:.1f}회·{dog_p['v_ga']:.2f}실점 방패와 반격 저항 유지")
        elif dog_p["solid_defense"]:
            clauses.append(f"{dog_nm} 경기당 {dog_p['v_ga']:.2f}실점 억제력과 반격 저항 유지")
        elif dog_p["scoring_resistance"]:
            clauses.append(f"{dog_nm} 평균 {dog_p['eff_attack_gf']:.2f}득점 반격 화력 유지")
        if ((dom_side in ov["steam_sides"] or (dom_side in synth.get("bm_steam_sides", []) and dom_side not in ov["reverse_sides"])) or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side or ov["rlm"]) and not synth.get("ov_split_team_conflict"):
            clauses.append(f"해외 오즈메이커 배당·핸디 흐름도 {dog_nm} 방향 지지 일치")
        if mk == "handicap":
            clauses.append(f"{fav_nm} 다득점 이탈을 제어하며 승·무 동시 방어하는 {aligned_score} 저항 결로 [{lbl} ({odd_txt})] 직결")
        elif mk == "totals" and sd == "under":
            clauses.append(f"{fav_nm} 지공 정체와 {dog_nm} 수비 제어가 맞물린 {aligned_score} 저득점 결 [{lbl} ({odd_txt})] 직결")
        elif mk == "totals" and sd == "over":
            clauses.append(f"{fav_nm} 수비 뒷공간 노출과 {dog_nm} 반격이 맞부딪히는 {aligned_score} 공방 결 [{lbl} ({odd_txt})] 직결")
        elif sd == "draw":
            clauses.append(f"{fav_nm} 공세를 상쇄하는 {aligned_score} 저항 균형 결로 [{lbl} ({odd_txt})] 직결")
        else:
            clauses.append(f"프로토 방어선을 넘어 {fav_nm} 뒷공간 균열을 직접 타격하는 {aligned_score} 이변 결로 [{lbl} ({odd_txt})] 승부처 직결")

    elif grain in ("TIGHT_DEADLOCK_DRAW", "BALANCED_CONTEST"):
        v_ctx = f"({synth['venue_name']})" if (synth.get("venue_name") and synth.get("bad_weather")) else ""
        clauses.append(f"{home}{v_ctx}(득점 {hp['v_gf']:.2f}·실점 {hp['v_ga']:.2f})과 {away}(득점 {ap['v_gf']:.2f}·실점 {ap['v_ga']:.2f})의 팽팽한 접전 균형")
        if synth.get("both_genuinely_rotated"):
            clauses.append("양 팀 선발 로테이션 가동으로 수비 간격 변동성이 열린 공방 흐름")
        elif grain == "TIGHT_DEADLOCK_DRAW" and (
            hp["style_low_block"] or ap["style_low_block"] or hp["box_fortress"] or ap["box_fortress"] or (hp["solid_defense"] and ap["solid_defense"])
        ):
            clauses.append("양 팀 밀집 수비블록과 육탄 방어·선방 제어로 박스 안 결정적 타격이 상쇄되는 잠그기 상성")
        if synth.get("bad_weather") and synth.get("weather_desc"):
            clauses.append(f"당일 기상 조건({synth['weather_desc']})에 따른 빌드업 속도 저하 반영")
        if "draw" in ov["steam_sides"] or (grain == "TIGHT_DEADLOCK_DRAW" and ov["tot_steam"] == "under"):
            clauses.append("해외 배당 흐름 역시 박빙 저득점 균형 구간 지지")

        if mk == "handicap":
            sh_nm = home if sd == "home" else away
            clauses.append(f"{sh_nm} 승리부터 무승부({aligned_score})까지 동시 방어하는 [{lbl} ({odd_txt})] 정석 방어 직결")
        elif mk == "totals" and sd == "under":
            clauses.append(f"양 팀 수비 억제력 속 다득점이 잠기는 {aligned_score} 저득점 결로 승패 변수를 포괄하는 [{lbl} ({odd_txt})] 정석 직결")
        elif mk == "totals" and sd == "over":
            clauses.append(f"양 팀 수비 뒷공간이 열리며 골 볼륨이 맞부딪히는 {aligned_score} 공방 결에 맞춰 [{lbl} ({odd_txt})] 직결")
        elif is_manager and sd == "draw":
            clauses.append(f"양 팀 박스 억제력과 수비 균형이 정면 상쇄되는 {aligned_score} 교착 승부처 [{lbl} ({odd_txt})] 직결")
        else:
            clauses.append(f"승패 추가 기울지 않는 {aligned_score} 교착 결에 맞춰 [{lbl} ({odd_txt})] 직결")

    elif dom_side in ("home", "away"):
        dom_nm = _team_label(dom_side, home, away)
        opp_nm = _team_label(_opp_side(dom_side), home, away)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        venue_word = "홈" if dom_side == "home" else "원정"
        dom_tier_lead = synth["tier_gap"] if dom_side == "home" else -synth["tier_gap"]
        dom_table_edge = synth.get("home_table_edge") if dom_side == "home" else synth.get("away_table_edge")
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
        elif dom_table_edge and dom_p["rank"] > 0:
            clauses.append(f"{dom_nm} 리그 {dom_p['rank']}위(승점 {dom_p['points']}·득실 {dom_p['goals_diff']:+d})의 탄탄한 시즌 전력 우위")
        elif dom_counter_win:
            d_fm = f"({dom_p['fm_display']}) " if dom_p["fm_display"] else ""
            o_fm = f"({opp_p['fm_display']}) " if opp_p["fm_display"] else ""
            clauses.append(f"{opp_nm} {o_fm}전진 지공 비효율을 역이용하는 {dom_nm} {d_fm}밀집 블록 후 후반 직선 역습 타격 상성")
        elif dom_p["high_urgency"] and not opp_p["high_urgency"]:
            mot_ko = "선두·승격 경쟁" if dom_p["motivation"] == "TITLE_PROMOTION" else "잔류 생존 경쟁"
            clauses.append(f"{dom_nm} {mot_ko} 동기부여 우위 속 초반부터 강한 압박 전개")
        elif not dom_p["toothless_attack"] and dom_sot_leads and dom_p["eff_attack_gf"] >= 1.05:
            box_txt = f"·박스 안 슈팅 {dom_p['inside_for']:.1f}개" if dom_box_leads else ""
            xg_txt = f"(xG {dom_p['xg_for']:.2f})" if dom_p["xg_backed_attack"] and dom_p["xg_for"] is not None else ""
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점{xg_txt} 및 유효슈팅 {dom_p['sot_for']:.1f}개{box_txt}의 공격 창출 우위")
        elif not dom_p["toothless_attack"] and dom_p["inside_for"] is not None and opp_p["inside_for"] is not None and dom_p["inside_for"] > opp_p["inside_for"]:
            clauses.append(f"{dom_nm} {venue_word} 박스 안 타격 집중도({dom_p['inside_for']:.1f} : {opp_p['inside_for']:.1f}) 및 평균 {dom_p['eff_attack_gf']:.2f}득점 결정력 우위")
        elif (dom_p["eff_def_ga"] + 0.12 < opp_p["eff_def_ga"] or dom_p["solid_defense"]) and dom_p["v_ga"] <= 1.20:
            clauses.append(f"{dom_nm} {venue_word} 경기당 {dom_p['v_ga']:.2f}실점 수비 제어력 및 실속 운영 우위")
        elif dom_p["sot_for"] is not None and opp_p["sot_for"] is None and not dom_p["toothless_attack"]:
            if dom_p["v_ga"] <= 1.15:
                clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점(유효슈팅 {dom_p['sot_for']:.1f}개)·{dom_p['v_ga']:.2f}실점의 공수 안정감 우위")
            else:
                clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점(유효슈팅 {dom_p['sot_for']:.1f}개)의 공격 결정력 우위")
        else:
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점 중심의 실전 경기 주도권 우위")

        if dom_p["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT":
            clauses.append(f"{dom_nm} 대륙컵 주력 외국인·공격진 정상 가동")
        elif dom_p["ace_confirmed_active"] and dom_p["ace_name"]:
            clauses.append(f"{dom_nm} 핵심 주포({dom_p['ace_name']}) 선발 가동")
        elif dom_p["recent_attack_surge"] and dom_p["gf3"] is not None:
            clauses.append(f"{dom_nm} 직전 3경기 평균 {dom_p['gf3']:.2f}득점 단기 화력 상승세")
        elif dom_p["sot_rising"] and dom_p["sot_for"] is not None:
            clauses.append(f"{dom_nm} 최근 유효슈팅 상승세({dom_p['sot_for']:.1f}개) 유지")
        elif dom_p["tactical_shift_note"] and dom_p["shift_gf_delta"] >= 0.3 and dom_p["shift_ga_delta"] <= 0.3:
            clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 공격 상승세 반영")
        elif dom_p["tactical_shift_note"] and dom_p["shift_ga_delta"] <= -0.4:
            clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 수비 안정화 반영")
        elif dom_p["set_piece_siege"] and dom_p["corners_for"] is not None and opp_p["set_piece_vulnerable"]:
            clauses.append(f"{dom_nm} 경기당 코너킥 {dom_p['corners_for']:.1f}개 세트피스 공략 우위")
        elif synth.get("fresh_h2h") and h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
            clauses.append(f"직전 맞대결({h2h['last_score_for_current_pair']}) 상성 우위 지속")

        if opp_p["heavy_rotation"] or opp_p["moderate_rotation"]:
            r_why = f"({opp_p['rotation_reason_ko']})" if opp_p["rotation_reason_ko"] else ""
            clauses.append(f"{opp_nm} 선발 {opp_p['rotation_count']}명 교체{r_why}에 따른 수비 조직력 균열")
        elif opp_p["post_continental_hangover"]:
            clauses.append(f"{opp_nm} 주중 대륙컵·컵대회 소화 직후 체력 저하 노출")
        elif opp_p["tactical_shift_note"] and opp_p["shift_ga_delta"] >= 0.4 and opp_p["leaking_defense"]:
            clauses.append(f"{opp_nm} {opp_p['tactical_shift_note']} 수비 불안 및 멀티실점 균열 노출")
        elif opp_p["leaking_defense"]:
            ref_txt = f"(주심 {synth['referee_name']})" if (opp_p["discipline_card_risk"] and synth.get("strict_ref") and synth.get("referee_name")) else ""
            card_txt = f"·퇴장 징계 불안{ref_txt}" if opp_p["discipline_card_risk"] else ""
            clauses.append(f"{opp_nm} 경기당 {opp_p['eff_def_ga']:.2f}실점 허용{card_txt} 및 멀티실점 수비 균열 노출")
        elif opp_p["toothless_attack"] and opp_exp_goals == 0:
            clauses.append(f"{opp_nm} 평균 {opp_p['eff_attack_gf']:.2f}득점 빈공으로 반격 동력 제한")
        elif opp_p["single_goal_concede_habit"] and opp_p["scoring_resistance"] and opp_exp_goals >= 1:
            clauses.append(f"{opp_nm} 연속 실점 흐름이나 대량 실점 없이 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항 유지")
        elif opp_p["scoring_resistance"] and opp_exp_goals >= 1:
            if grain in ("FIREPOWER_2GOAL_WIN", "BLOWOUT_ROUT"):
                clauses.append(f"{opp_nm} 만회골 저항 여지가 있으나 {dom_nm} 박스 타격 화력이 수비벽을 2골 차 이상 압도")
            else:
                clauses.append(f"{opp_nm} 역시 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 승부 구도")
        elif opp_exp_goals == 0 and dom_p["solid_defense"]:
            clauses.append(f"{dom_nm} 단단한 수비 억제력으로 {opp_nm} 반격을 무실점 제어")

        if not synth.get("ov_split_team_conflict"):
            if ov["ah_line_deepened_side"] == dom_side:
                clauses.append(f"해외 아시안 핸디캡 기준점도 {dom_nm} 우세 방향으로 강화 일치")
            elif dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"]:
                clauses.append(f"해외 배당·핸디캡 흐름에서도 {dom_nm} 방향 하락 지지 동반")

        if mk == "totals":
            if sd == "under":
                clauses.append(f"양 팀 수비 억제력과 맞물린 {aligned_score} 저득점 결로 승패 변수를 방어하는 [{lbl} ({odd_txt})] 정석 직결")
            else:
                clauses.append(f"팽팽한 경합 속 양 팀 득점력과 수비 뒷공간 균열이 맞부딪히는 {aligned_score} 난타전 결 [{lbl} ({odd_txt})] 정석 직결")
        elif grain == "BLOWOUT_ROUT":
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 일반 단통을 넘어 다중 핸디캡 기준점과 창·방패 격차가 일치하는 {aligned_score} 대승 결 [{lbl} ({odd_txt})] 승부처 직격")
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
# 5. Per-Match & Full-Round Evaluators (`analyze_full_round` Entrypoint)
# ---------------------------------------------------------------------------
def _select_manager_conviction_target(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    proto_opt: Dict[str, Any],
    *,
    both_shots_ok: bool,
) -> Tuple[Optional[Dict[str, Any]], str, int]:
    """Step 5-B (`관리자 투자픽`): Select high-merit decisive strike strictly winning on pure `expected_score` `(hg, ag)`."""
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    exp_margin = abs(hg - ag)
    tot_goals = hg + ag
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    board = synth["board"]
    regime = str(board.get("regime") or "")

    contested_battle = _is_contested_battle_board(synth, options, dom_side)
    dom_is_1x2_underdog = _is_board_1x2_underdog(options, dom_side)
    deep_minus_board_open = regime in ("DEEP_HOME_MINUS_OPEN", "DEEP_AWAY_MINUS_OPEN")
    both_samples_ok = bool(both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"])

    # Pillar ③: Dual Low-Block / Fortress Deadlock `일반 무승부` (`hg == ag`, `0:0 / 1:1`)
    if hg == ag:
        dual_fortress_deadlock = bool(
            grain == "TIGHT_DEADLOCK_DRAW"
            and both_samples_ok
            and (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
            and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
            and (hp["toothless_attack"] or ap["toothless_attack"] or (hp["box_fortress"] and ap["box_fortress"]))
            and (
                "draw" in ov["steam_sides"]
                or ov["d_drop_1x2"] >= 0.03
                or ov["tot_steam"] == "under"
                or ov["ov_25_fav_dir"] == "under"
                or (not ov["steam_sides"] and (board.get("tot_lean") == "under" or synth.get("bm_draw_compressed")))
            )
            and proto_opt.get("raw_pick") != "일반 무"
        )
        if dual_fortress_deadlock:
            draw_opt = _opt_1x2(options, "draw")
            if draw_opt is not None and _option_wins_on_score(draw_opt, hg, ag):
                return draw_opt, "수비블록·선방 상쇄 무승부 승부처", 3
        return None, "", 0

    if dom_side not in ("home", "away"):
        return None, "", 0

    dom_p = hp if dom_side == "home" else ap
    opp_p = ap if dom_side == "home" else hp
    if dom_p["lineup_compromised"] or not dom_p["identity_resolved"] or dom_side in ov["reverse_sides"]:
        return None, "", 0

    dom_counter_win = bool(
        (dom_side == "home" and synth.get("home_counter_ambush"))
        or (dom_side == "away" and synth.get("away_counter_ambush"))
    )
    h2h_dom_for_side = bool(synth.get("h2h_home_dom") if dom_side == "home" else synth.get("h2h_away_dom"))
    dom_table_edge = bool(synth.get("home_table_edge") if dom_side == "home" else synth.get("away_table_edge"))

    dom_1x2_drop = ov["h_drop_1x2"] if dom_side == "home" else ov["a_drop_1x2"]
    dom_ah_drop = ov["h_drop_ah"] if dom_side == "home" else ov["a_drop_ah"]
    ov_margin_backed = ov["ov_home_margin_line_backed"] if dom_side == "home" else ov["ov_away_margin_line_backed"]
    ov_shallow_caution = ov["ov_home_shallow_ah_caution"] if dom_side == "home" else ov["ov_away_shallow_ah_caution"]

    ov_sharp_dom = bool(
        not synth.get("ov_split_team_conflict")
        and (
            dom_side in ov["steam_sides"]
            or dom_side in ov["ah_steam_sides"]
            or ov["ah_line_deepened_side"] == dom_side
            or ov["ov_fav_flipped_to"] == dom_side
            or dom_1x2_drop >= 0.035
            or dom_ah_drop >= 0.035
            or (grain == "FAV_BUBBLE_DIRECT_UPSET" and (synth["fav_side"] in ov["reverse_sides"] or ov["rlm"]))
        )
    )

    # Case A — 3+ Goal Pure Rout (`3:0, 0:3, 4:0, 0:4, 4:1, 1:4`):
    if exp_margin >= 3:
        if synth["trap_signals"] and not dom_is_1x2_underdog:
            return None, "", 0
        if contested_battle and proto_opt.get("market_key") != "1x2":
            w_opt = _opt_1x2(options, dom_side)
            if w_opt is not None and _option_wins_on_score(w_opt, hg, ag):
                role = "정배 균열·화력 역전 역배 단통" if dom_is_1x2_underdog else "경합 판 화력 압도·단통 승부처"
                return w_opt, role, 1

        deep_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=True)
        if deep_hcap is not None and abs(_fn(deep_hcap.get("line"), 0.0)) >= 1.8:
            return deep_hcap, "다중 마핸 기준점 일치 다득점 대승 마핸", 2

        if not deep_minus_board_open and not ov_shallow_caution:
            m1_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False)
            if m1_hcap is not None:
                return m1_hcap, "체급·화력 압도 다득점 마핸", 2
        return None, "", 0

    # Case B — 2-Goal Pure Win (`2:0 / 0:2 / 3:1 / 1:3`):
    if exp_margin == 2:
        if grain == "FAV_BUBBLE_DIRECT_UPSET" or (contested_battle and proto_opt.get("market_key") != "1x2"):
            w_opt = _opt_1x2(options, dom_side)
            if w_opt is not None and _option_wins_on_score(w_opt, hg, ag):
                role = "정배 균열·후반 역습 타격 역배 단통" if dom_is_1x2_underdog else "경합 판 실전 주도·단통 승부처"
                return w_opt, role, 1

        if synth["trap_signals"]:
            return None, "", 0

        # If overseas main Asian Handicap is capped at a shallow pick'em/quarter-ball (`-0.25 / 0.0`), block reckless `-1 마핸`!
        if ov_shallow_caution and not ov_sharp_dom:
            return None, "", 0

        if contested_battle and not (both_samples_ok and (ov_sharp_dom or ov_margin_backed)):
            return None, "", 0

        minus1_odd, plus1_odd = _inspect_board_minus1_polarity(options, dom_side)
        _m2_od, _p2_od = _inspect_board_minus2_polarity(options, dom_side)
        max_tl = _fn(board.get("max_totals_line"), 0.0)
        shallow_chalk_compromise = bool(
            deep_minus_board_open
            and (
                synth.get("is_overwhelming_giant")
                or (minus1_odd is not None and plus1_odd is not None and minus1_odd < plus1_odd)
                or (_m2_od is not None and _p2_od is not None and _m2_od > _p2_od and 0.0 < max_tl < 3.0)
            )
        )
        if shallow_chalk_compromise:
            return None, "", 0

        m1_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False)
        if m1_hcap is not None:
            role = "화력·박스 타격 2골차 완승 마핸" if min(hg, ag) >= 1 else "무실점 제어 2골차 완승 마핸"
            return m1_hcap, role, 2
        return None, "", 0

    # Case C — 1-Goal Pure Win (`1:0 / 0:1 / 2:1 / 1:2 / 3:2 / 2:3`):
    if proto_opt.get("market_key") == "1x2":
        return None, "", 0

    if grain == "FAV_BUBBLE_DIRECT_UPSET":
        if (
            (dom_p["second_half_counter_dagger"] or dom_p["style_clinical_counter"] or dom_p["steady_attack"] or dom_p["dominant_firepower"])
            and (opp_p["leaking_defense"] or opp_p["lineup_compromised"] or dom_counter_win or synth["trap_signals"])
            and (ov_sharp_dom or opp_p["heavy_rotation"] or dom_counter_win)
        ):
            w_opt = _opt_1x2(options, dom_side)
            if w_opt is not None and _option_wins_on_score(w_opt, hg, ag):
                return w_opt, "정배 균열·후반 역습 타격 역배 단통", 1
        return None, "", 0

    if contested_battle and both_samples_ok and not dom_p["toothless_attack"] and "draw" not in ov["steam_sides"]:
        if synth["trap_signals"] and not dom_is_1x2_underdog:
            return None, "", 0

        shots_outrank_opp = bool(
            dom_p["sot_for"] is not None
            and opp_p["sot_for"] is not None
            and dom_p["sot_for"] > opp_p["sot_for"]
        )
        box_outrank_opp = bool(
            dom_p["inside_for"] is not None
            and opp_p["inside_for"] is not None
            and dom_p["inside_for"] > opp_p["inside_for"]
        )
        attack_gd_outrank_opp = bool(
            dom_p["eff_attack_gf"] > opp_p["eff_attack_gf"]
            and dom_p["opp_adj_gd"] > opp_p["opp_adj_gd"]
        )

        has_pitch_superiority = bool(
            dom_counter_win
            or opp_p["lineup_compromised"]
            or dom_table_edge
            or (dom_p["clinical_box_finisher"] and (opp_p["box_collapse_exposed"] or opp_p["leaking_defense"]))
            or (dom_p["dominant_firepower"] and opp_p["leaking_defense"])
            or (shots_outrank_opp and (box_outrank_opp or attack_gd_outrank_opp))
        )
        has_causal_confirmation = bool(
            ov_sharp_dom
            or ov["ov_fair_leader"] == dom_side
            or dom_counter_win
            or opp_p["lineup_compromised"]
            or dom_table_edge
            or (dom_p["high_urgency"] and not opp_p["high_urgency"])
            or h2h_dom_for_side
            or (shots_outrank_opp and box_outrank_opp and attack_gd_outrank_opp)
        )
        low_event_10_verified = bool(
            tot_goals >= 3
            or (
                (dom_p["solid_defense"] or dom_p["box_fortress"] or dom_p["body_block_wall"])
                and (dom_counter_win or opp_p["lineup_compromised"] or ov_sharp_dom or h2h_dom_for_side or dom_table_edge)
            )
        )
        if has_pitch_superiority and has_causal_confirmation and low_event_10_verified:
            w_opt = _opt_1x2(options, dom_side)
            if w_opt is not None and _option_wins_on_score(w_opt, hg, ag):
                role = "후반 역습 상성·실전 우위 역배 단통" if dom_is_1x2_underdog else "경합 판 실전 주도·단통 승부처"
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
    proto_opt = _select_proto_live_orthodox_option(synth, options, both_shots_ok=both_shots_ok)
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

    # 2) Manager Investment Pick (`mgr_candidate`)
    mgr_opt, mgr_role_ko, mgr_pillar = _select_manager_conviction_target(
        synth,
        options,
        proto_opt,
        both_shots_ok=both_shots_ok,
    )

    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap" and mgr_opt.get("selection_side") == "draw":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap":
            ln_chk = _fn(mgr_opt.get("line"), 0.0)
            sd_chk = mgr_opt.get("selection_side")
            if (sd_chk == "home" and ln_chk > 0.0) or (sd_chk == "away" and ln_chk < 0.0):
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
        dom_counter_win = bool(
            (dom_side == "home" and synth.get("home_counter_ambush"))
            or (dom_side == "away" and synth.get("away_counter_ambush"))
        )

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

        if mgr_opt.get("selection_side") == "draw":
            d1_context = bool(synth.get("h2h_dr", 0) >= 2 or synth.get("bad_weather") or (not hp["high_urgency"] and not ap["high_urgency"]))
            d2_tactics = bool((hp["is_compact_block_shape"] or hp["style_low_block"]) and (ap["is_compact_block_shape"] or ap["style_low_block"]))
            d3_sword_shield = bool(both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"] and hp["box_fortress"] and ap["box_fortress"])
            d4_overseas_sharp = bool("draw" in ov["steam_sides"] or ov["d_drop_1x2"] >= 0.03 or ov["tot_steam"] == "under" or ov["ov_25_fav_dir"] == "under")
        else:
            d1_context = bool(
                dom_table_edge
                or (dom_p["high_urgency"] and not opp_p["high_urgency"])
                or ((opp_p["short_rest"] or opp_p["schedule_squeeze"] or opp_p["post_continental_hangover"]) and not dom_p["short_rest"])
                or dom_p["recent_attack_surge"]
                or dom_p["short_term_form_rising"]
                or dom_p["venue_stronghold"]
                or opp_p["recent_def_collapse_3"]
                or opp_p["venue_slump"]
                or h2h_dom_for_side
                or h2h_2plus_for_side
            )
            d2_tactics = bool(
                dom_counter_win
                or opp_p["lineup_compromised"]
                or opp_p["heavy_rotation"]
                or opp_p["moderate_rotation"]
                or opp_p["ace_missing"]
                or (dom_p["full_core_xi_ready"] and opp_p["squad_depth_strained"])
                or dom_p["ace_confirmed_active"]
                or (dom_p["formation_changed"] and dom_p["shift_gf_delta"] >= 0.3)
                or (dom_p["set_piece_siege"] and opp_p["set_piece_vulnerable"])
            )
            sot_leads = bool(dom_p["sot_for"] is not None and opp_p["sot_for"] is not None and dom_p["sot_for"] > opp_p["sot_for"])
            box_leads = bool(dom_p["inside_for"] is not None and opp_p["inside_for"] is not None and dom_p["inside_for"] > opp_p["inside_for"])
            d3_sword_shield = bool(
                both_shots_ok
                and dom_p["reliable_stat_sample"]
                and ((sot_leads and box_leads) or dom_p["clinical_box_finisher"] or dom_p["xg_backed_attack"] or dom_p["sot_rising"] and sot_leads)
                and (
                    opp_p["leaking_defense"]
                    or opp_p["box_collapse_exposed"]
                    or opp_p["xga_leaking_confirm"]
                    or (mgr_pillar == 2 and opp_p["toothless_attack"] and dom_p["solid_defense"])
                )
            )
            dom_margin_line_ok = ov["ov_home_margin_line_backed"] if dom_side == "home" else ov["ov_away_margin_line_backed"]
            d4_overseas_sharp = bool(
                ov["multi_book_consensus"]
                and not synth.get("ov_split_team_conflict")
                and (
                    dom_side in ov["steam_sides"]
                    or dom_side in ov["ah_steam_sides"]
                    or ov["ah_line_deepened_side"] == dom_side
                    or ov["ov_fav_flipped_to"] == dom_side
                    or eh_line_backed
                    or (mgr_pillar == 2 and dom_margin_line_ok and (ov["h_drop_ah" if dom_side == "home" else "a_drop_ah"] >= 0.03))
                    or (grain == "FAV_BUBBLE_DIRECT_UPSET" and (synth["fav_side"] in ov["reverse_sides"] or ov["rlm"]))
                )
            )

        all_4_domains = bool(d1_context and d2_tactics and d3_sword_shield and d4_overseas_sharp)
        core_3_domains = bool(d3_sword_shield and d4_overseas_sharp and (d1_context or d2_tactics))
        solid_2_domains = bool((d3_sword_shield and (d1_context or d2_tactics or d4_overseas_sharp)) or (d4_overseas_sharp and d2_tactics))
        convergence_tier = 0 if all_4_domains else (1 if core_3_domains else (2 if solid_2_domains else 3))

        is_deep_hcap = bool(mgr_opt.get("market_key") == "handicap" and abs(_fn(mgr_opt.get("line"), 0.0)) >= 1.8)
        if mgr_pillar == 1:
            pillar_order = 0
        elif mgr_pillar == 3 or is_deep_hcap or not synth.get("is_overwhelming_giant"):
            pillar_order = 1
        else:
            pillar_order = 2

        xi_rank = 0 if synth.get("lineup_confirmed_all") else (1 if synth.get("partial_lineup_confirmed") else 2)

        mgr_sort_key = (
            0 if (both_shots_ok and hp["reliable_stat_sample"] and ap["reliable_stat_sample"]) else 1,
            convergence_tier,
            pillar_order,
            0 if d4_overseas_sharp else 1,
            0 if d3_sword_shield else 1,
            0 if d2_tactics else 1,
            xi_rank,
            0 if d1_context else 1,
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

    # 3) Today's TOP 3 Candidate
    dom_p_t3 = hp if dom_side == "home" else ap
    top3_candidate: Optional[Dict[str, Any]] = None
    if (
        (kts is None or float(kts) > ref_now)
        and data_state == "READY"
        and board.get("complete_1x2")
        and dom_side in ("home", "away")
        and not dom_p_t3["toothless_attack"]
        and grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN", "CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN")
        and proto_opt.get("market_key") == "1x2"
        and not synth["trap_signals"]
    ):
        grain_rk = {
            "BLOWOUT_ROUT": 0, "CLEAN_2GOAL_WIN": 1, "FIREPOWER_2GOAL_WIN": 1,
            "CONTESTED_1GOAL_WIN": 2, "HIGH_SCORING_1GOAL_WIN": 2,
        }.get(grain, 3)
        shots_rk = 0 if (both_shots_ok and dom_p_t3["reliable_stat_sample"]) else 1
        ov_hit = 0 if (dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side) else 1
        xi_hit = 0 if synth.get("partial_lineup_confirmed") else 1
        top3_candidate = {
            "match_id": mid,
            "_sort_key": (grain_rk, shots_rk, ov_hit, xi_hit, float(kts or 0.0)),
        }

    return {
        "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
        "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
        "lineup_badge": lu_badge, "gate_state": gate_state, "gate_reason": "",
        "board": board, "synth": synth, "proto_pick": proto_pick_obj,
        "manager_candidate": mgr_candidate, "top3_candidate": top3_candidate,
    }


def _resolve_toto14_pure_1x2_tiebreaker(
    home: str,
    away: str,
    synth: Dict[str, Any],
) -> Tuple[str, str, str, str]:
    """Pure Stage-4 tiebreaker for `BALANCED_CONTEST` (`1:1 / 2:2`) in `승무패 14` (ZERO `vote`!)."""
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    shootout = bool(synth.get("shootout_env"))

    if "draw" in ov["steam_sides"] or ov["d_drop_1x2"] >= 0.035 or (hp["toothless_attack"] and ap["toothless_attack"]):
        sc = "2:2" if shootout else ("0:0" if (hp["toothless_attack"] and ap["toothless_attack"]) else "1:1")
        lean_sec = "승" if synth["balance_lean_side"] == "home" else "패"
        return "무", lean_sec, sc, f"{home}·{away} 공수 균형 및 무승부 흐름 일치({sc} 결) — 주력 단통 [무]"

    h_steam = bool(("home" in ov["steam_sides"] or "home" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "home" or ov["ov_fav_flipped_to"] == "home") and "away" not in ov["steam_sides"])
    a_steam = bool(("away" in ov["steam_sides"] or "away" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "away" or ov["ov_fav_flipped_to"] == "away") and "home" not in ov["steam_sides"])
    h_sot_up = bool(not synth.get("home_minor_vs_superior") and hp["sot_for"] is not None and ap["sot_for"] is not None and hp["sot_for"] > ap["sot_for"])
    a_sot_up = bool(not synth.get("away_minor_vs_superior") and hp["sot_for"] is not None and ap["sot_for"] is not None and ap["sot_for"] > hp["sot_for"])
    h_gd_up = bool((hp["v_gf"] - hp["v_ga"]) > (ap["v_gf"] - ap["v_ga"]) and hp["opp_adj_gd"] >= ap["opp_adj_gd"])
    a_gd_up = bool((ap["v_gf"] - ap["v_ga"]) > (hp["v_gf"] - hp["v_ga"]) and ap["opp_adj_gd"] >= hp["opp_adj_gd"])

    home_reasons: List[str] = []
    away_reasons: List[str] = []
    if h_steam:
        home_reasons.append(f"해외 배당 {home} 지지")
    if a_steam:
        away_reasons.append(f"해외 배당 {away} 지지")
    if h_sot_up:
        home_reasons.append(f"유효슈팅({hp['sot_for']:.1f}:{ap['sot_for']:.1f}) 우위")
    if a_sot_up:
        away_reasons.append(f"유효슈팅({ap['sot_for']:.1f}:{hp['sot_for']:.1f}) 우위")
    if h_gd_up or hp["venue_stronghold"]:
        home_reasons.append(f"{home} 안방 공수득실 우위")
    if a_gd_up or ap["venue_stronghold"]:
        away_reasons.append(f"{away} 원정 공수득실 우위")

    home_causal_break = bool(not hp["toothless_attack"] and not hp["lineup_compromised"] and not a_steam and h_steam and (h_sot_up or h_gd_up or hp["venue_stronghold"] or synth.get("h2h_home_dom")))
    away_causal_break = bool(not ap["toothless_attack"] and not ap["lineup_compromised"] and not h_steam and a_steam and (a_sot_up or a_gd_up or ap["venue_stronghold"] or synth.get("h2h_away_dom")))

    if home_causal_break and not away_causal_break:
        sc = "3:2" if shootout else ("2:1" if ap["scoring_resistance"] else "1:0")
        det = " · ".join(home_reasons[:2]) or f"{home} 안방 주도권 우세"
        return "승", ("패" if shootout else "무"), sc, f"{det}({sc} 결) — 접전 우세 주력 [승]"

    if away_causal_break and not home_causal_break:
        sc = "2:3" if shootout else ("1:2" if hp["scoring_resistance"] else "0:1")
        det = " · ".join(away_reasons[:2]) or f"{away} 원정 결정력 우세"
        return "패", ("승" if shootout else "무"), sc, f"{det}({sc} 결) — 접전 우세 주력 [패]"

    sc = "2:2" if shootout else "1:1"
    lean_sec = "승" if synth["balance_lean_side"] == "home" else "패"
    return "무", lean_sec, sc, f"{home}·{away} 공수 지표 및 배당 균형 팽팽한 교착({sc} 결) — 주력 단통 [무]"


def _evaluate_toto14_slate(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Soccer Toto matches directly from pure ground-up `(hg, ag)` + Stage-4 tiebreak (ZERO `vote`!)."""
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
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{home} 역습 상성 우위'}({exp_sc} 결) — 역배 주력 [승]"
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
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{away} 역습 상성 우위'}({exp_sc} 결) — 역배 주력 [패]"
            else:
                second_mark = "무"
                swing_prio = 3 if (hp["scoring_resistance"] or synth["is_tight_board"]) else 9
                reason_ko = f"{away} 실전 슈팅·공수 주도권 우위({exp_sc} 결) — 주력 [패]"

        else:
            if grain == "TIGHT_DEADLOCK_DRAW":
                primary_mark = "무"
                second_mark = "승" if synth["balance_lean_side"] == "home" else "패"
                swing_prio = 2
                reason_ko = f"{home}·{away} 수비블록 잠그기 및 저득점 교착({exp_sc} 결) — 주력 단통 [무]"
            elif grain == "FAV_BUBBLE_PLUS_SHIELD" and dom in ("home", "away"):
                dog_nm = _team_label(dom, home, away)
                primary_mark = "무"
                second_mark = "승" if dom == "home" else "패"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{dog_nm} 수비 저항 우위'}({exp_sc} 결) — 저항 주력 [무]"
            else:
                primary_mark, second_mark, exp_sc, reason_ko = _resolve_toto14_pure_1x2_tiebreaker(home, away, synth)
                swing_prio = 1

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
            if (
                mid not in existing_t3
                and pp is not None
                and pp.get("market_key") == "1x2"
                and (kts is None or float(kts) > ref_now)
            ):
                t3_cands.append({"match_id": mid, "_sort_key": (5, 1, 1, 1, float(kts or 0.0))})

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

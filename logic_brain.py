# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football Causal Reasoning Engine (`logic_brain.py`).

100% Drop-in Compatible with `collector.py`, `stats_extractor.py`, `market_collector.py`, and `app.py`:
- Exports `ENGINE_VERSION` (`DJ_PURE_CAUSAL_V38`) and `analyze_full_round(...)` with exact schema parity.
- ZERO percentage/ratio weight blends, ZERO 9x9 Poisson math, ZERO `EV = prob * odds`,
  ZERO low-odds chasing (`u25_od <= o25_od`, `minus_od <= plus_od` ranking bonus, `+0.15` shield drop),
  ZERO `vote` fallbacks, ZERO post-facto score shrinking, ZERO `%` symbols.
- Key V38 Ground-Up Pure Causal Architecture:
  1. 100% Full-Dossier Ground-Truth Utilization:
     * Integrates venue-pure scoring/conceding, 3-match short-term surge/drought (`gf3/ga3/ppg3`),
       total/SOT/inside-box shots (for & against), xG/xGA cross-checked against real goals,
       pass accuracy, corner set-piece siege, defensive body-blocks (`blocked_shots_pg`), GK saves,
       red-card/foul disciplinary risk, confirmed ace striker (`ace_starting`) & `core_11_ready`,
       H2H multi-goal/draw history, and overseas 1X2 + Asian Handicap opening->latest line movement.
  2. Cross-League & Continental Level Calibration:
     * Treats major top-flight clashes (e.g. EPL vs Ligue 1 top clubs) as peer battles rather than
       forcing false class-mismatch `-1` handicaps from raw league tier offsets.
     * Prevents minor-league domestic flat-track stats from falsely flagging higher-tier continental
       clubs as toothless bubbles or overriding uncompromised higher-tier hosts without sharp backing.
  3. Ground-Up "Sword vs Shield" Score Derivation BEFORE Target Selection:
     * Derives Home & Away expected goals directly from Attacking Sword vs Defending Shield.
     * Multi-goal attacks facing leaking defenses derive `2:0 / 2:1 / 3:1` honestly (never squashed to `1:0`
       and never routed into suicidal `2.5 언더`), while routine 2-goal wins without 3-goal blowout
       convergence project `2:0` cleanly instead of inflated `3:1`.
  4. Conviction-First `관리자 투자픽 TOP 10` & Pure Orthodox `프로토 LIVE`:
     * Eliminates low-odds minus-handicap ranking privileges and shallow `-1` compromises on `-2`-open giants.
     * Ranks `관리자 투자픽` strictly by 4-Stage Causal Convergence (Context/Momentum + Lineup/Tactics +
       Bilateral Sword/Shield + Overseas Sharp Alignment), prioritizing decisive contested `일반 승·패 단통`,
       favorite-crack `일반 역배`, verified 2-goal `-1` / deep `3:0+` `-2` handicaps, and fortress `무승부`.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V38"


# ---------------------------------------------------------------------------
# 1. Safe Value Readers, Formation Parser & Non-Repetitive Text Deduplicator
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


def _parse_formation_shape(recent_formation: str, backline_type: str) -> Dict[str, Any]:
    """Decode formation string (`3-4-2-1`, `5-3-2`, `4-2-3-1`, `4-3-3`, `4-4-2`) into tactical geometry."""
    fm_clean = str(recent_formation or "").strip()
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


# ---------------------------------------------------------------------------
# 2. Full-Dossier Team & Overseas Evidence Readers (100% Collected Keys, ZERO Ratio Mixing)
# ---------------------------------------------------------------------------
def _interpret_team_evidence(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Read all collected keys from `stats_extractor.build_team_deep_profile()` into pure football states."""
    p = raw_prof if isinstance(raw_prof, dict) else {}

    tier = _fn(p.get("tier"), 0.55)
    comp_cat = str(p.get("comp_category") or "DOMESTIC_LEAGUE").upper()
    last_comp_cat = str(p.get("last_match_comp_category") or comp_cat).upper()
    matches_n = _i(p.get("matches_collected"), 0)
    stat_n = _i(p.get("stat_matches_collected"), 0)
    form_str = str(p.get("form_str") or "").upper()

    gf3 = _f(p.get("gf3"))
    ga3 = _f(p.get("ga3"))
    ppg3 = _f(p.get("ppg3"))
    gf5 = _f(p.get("gf5"))
    ga5 = _f(p.get("ga5"))
    gf10 = _f(p.get("gf10"))
    ga10 = _f(p.get("ga10"))
    ppg5 = _fn(p.get("ppg5"), _fn(p.get("ppg10"), 1.35))

    gf_recent = gf5 if gf5 is not None else (gf10 if gf10 is not None else 1.15)
    ga_recent = ga5 if ga5 is not None else (ga10 if ga10 is not None else 1.15)
    avg_tot_5 = _fn(p.get("avg_total_goals_5"), gf_recent + ga_recent)

    v_matches = _i(p.get("venue_matches"), 0)
    venue_gf = _f(p.get("venue_gf_pg"))
    venue_ga = _f(p.get("venue_ga_pg"))
    venue_ppg = _fn(p.get("venue_ppg"), ppg5)
    has_venue_sample = bool(venue_gf is not None and venue_ga is not None and v_matches >= 2)
    v_gf_eff = float(venue_gf) if (venue_gf is not None and v_matches >= 2) else gf_recent
    v_ga_eff = float(venue_ga) if (venue_ga is not None and v_matches >= 2) else ga_recent

    # Short-term 3-match momentum / drought / collapse (pure observed trajectory, ZERO percentage blend!)
    recent_attack_surge = bool(gf3 is not None and gf3 >= 2.0 and (ppg3 is None or ppg3 >= 1.6))
    recent_attack_drought_3 = bool(gf3 is not None and gf3 <= 0.35)
    recent_def_collapse_3 = bool(ga3 is not None and ga3 >= 2.0)
    recent_def_shutout_3 = bool(ga3 is not None and ga3 <= 0.35)

    # Pure ground-truth venue vs current 5-match state selection (NO 0.55/0.45 or 0.60/0.40 ratio formulas!)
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

    venue_scored_rate = _fn(p.get("venue_scored_rate"), _fn(p.get("scored_rate"), 0.65))
    venue_scored_2plus_rate = _fn(p.get("venue_scored_2plus_rate"), _fn(p.get("scored_2plus_rate"), 0.30))
    venue_clean_rate = _fn(p.get("venue_clean_sheet_rate"), _fn(p.get("clean_sheet_rate"), 0.25))
    venue_conceded_2plus_rate = _fn(p.get("venue_conceded_2plus_rate"), _fn(p.get("conceded_2plus_rate"), 0.25))
    venue_win_rate = _fn(p.get("venue_win_rate"), 0.35)
    venue_unbeaten_rate = _fn(p.get("venue_unbeaten_rate"), 0.60)

    conceded_streak = _i(p.get("conceded_streak"), 0)
    scored_streak = _i(p.get("scored_streak"), 0)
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
    opp_adj_gd = _fn(p.get("opp_adj_goal_diff"), gf_recent - ga_recent)
    form_momentum = _fn(p.get("form_momentum"), 0.0)

    # Full bilateral shooting, xG/xGA, build-up, set-piece, body-block & disciplinary metrics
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

    recent_formation = str(p.get("recent_formation") or p.get("primary_formation") or "")
    backline_type = str(p.get("backline_type") or "")
    tactical_style = str(p.get("tactical_style") or "일반운영형")
    formation_changed = bool(p.get("formation_changed"))
    tactical_shift_note = str(p.get("tactical_shift_note") or "")
    shift_gf_delta = _fn(p.get("shift_gf_delta"), 0.0)
    shift_ga_delta = _fn(p.get("shift_ga_delta"), 0.0)
    is_new_manager = bool(p.get("is_new_manager"))

    fm_shape = _parse_formation_shape(recent_formation, backline_type)
    fm_display = fm_shape["fm_display"]
    is_back3_or_5 = fm_shape["is_back3_or_5"]
    is_compact_block_shape = fm_shape["is_compact_block_shape"]
    is_high_line_shape = fm_shape["is_high_line_shape"]

    rest_days = _f(p.get("rest_days"))
    short_rest = bool(p.get("short_rest_fatigue"))
    days_until_next = _f(p.get("days_until_next"))
    tight_next = bool(p.get("tight_next_schedule"))
    next_cup_intl = bool(p.get("next_is_cup_or_intl"))
    next_league_name = str(p.get("next_league_name") or "")
    next_comp_cat = str(p.get("next_comp_category") or "")

    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 20)
    points = _i(p.get("points"), 0)
    goals_diff = _i(p.get("goals_diff"), 0)
    motivation = str(p.get("motivation") or "NORMAL").upper()

    inj_count = _i(p.get("injuries_count"), 0)
    quest_count = _i(p.get("questionable_count"), 0)
    key_inj_count = _i(p.get("key_injuries_count"), 0)
    ace_name = str(p.get("ace_name") or "")
    ace_missing = bool(p.get("ace_missing"))
    ace_starting = bool(p.get("ace_starting"))
    core_11_ready = bool(p.get("core_11_ready", True))
    missing_names = list(p.get("missing_names") or [])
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

    ace_confirmed_active = bool(confirmed_xi and ace_starting and not ace_missing)
    full_core_xi_ready = bool(
        (confirmed_xi and not genuine_heavy_rot and not genuine_mod_rot and not ace_missing)
        or (not confirmed_xi and core_11_ready and not ace_missing and key_inj_count <= 1)
    )

    lineup_compromised = bool(
        genuine_heavy_rot
        or key_inj_count >= 5
        or (ace_missing and (genuine_mod_rot or key_inj_count >= 3))
        or (not core_11_ready and genuine_mod_rot)
    )
    schedule_squeeze = bool(
        (short_rest and tight_next)
        or (tight_next and next_cup_intl and motivation != "TITLE_PROMOTION")
        or (comp_cat == "DOMESTIC_CUP" and tight_next and motivation == "TITLE_PROMOTION")
    )
    high_urgency = motivation in ("TITLE_PROMOTION", "SURVIVAL")

    # xG vs Real Finishing & xGA vs Real Concession Cross-Verification (NOT a blind switch!)
    xg_wasteful_finishing = bool(
        xg_for is not None
        and xg_for >= 1.55
        and eff_attack_gf <= 1.10
        and gf_recent <= 1.15
    )
    xg_backed_attack = bool(
        xg_for is not None
        and xg_for >= 1.55
        and eff_attack_gf >= 1.45
        and not xg_wasteful_finishing
        and not recent_attack_drought_3
    )
    xga_leaking_confirm = bool(
        xg_against is not None
        and xg_against >= 1.58
        and (eff_def_ga >= 1.32 or ga_recent >= 1.35)
    )
    xga_keeper_bailout_fragile = bool(
        xg_against is not None
        and xg_against >= 1.68
        and (sot_against is not None and sot_against >= 4.8)
    )

    # Set-piece siege, press-resistant box entry, body-block wall & card indiscipline
    set_piece_siege = bool(corners_for is not None and corners_for >= 6.0)
    set_piece_vulnerable = bool(corners_against is not None and corners_against >= 6.0)
    press_resistant_buildup = bool(
        pass_acc is not None
        and pass_acc >= 83.0
        and inside_for is not None
        and inside_for >= 7.5
    )
    sterile_perimeter_shooting = bool(
        shots_for is not None
        and shots_for >= 12.0
        and inside_for is not None
        and inside_for < 5.5
        and eff_attack_gf <= 1.25
    )
    discipline_card_risk = bool(
        red_cards_recent >= 2
        or (red_cards_recent >= 1 and fouls_pg is not None and fouls_pg >= 13.0)
    )

    style_inefficient_pos = bool(
        "점유비효율" in tactical_style
        or sterile_perimeter_shooting
        or (poss is not None and poss >= 56.0 and sot_for is not None and sot_for < 3.9 and gf_recent <= 1.32)
    )
    style_clinical_counter = bool(
        "직선역습" in tactical_style
        or (
            poss is not None
            and poss <= 46.5
            and ((sot_for is not None and sot_for >= 4.1) or (conv_rate is not None and conv_rate >= 0.32))
        )
    )
    style_low_block = bool(
        "수비블록" in tactical_style
        or (ga_recent <= 0.92 and gf_recent <= 1.25 and (sot_against is None or sot_against <= 3.6))
    )
    style_open_shootout = bool(
        "맞불" in tactical_style
        or (eff_attack_gf >= 1.55 and eff_def_ga >= 1.45 and avg_tot_5 >= 3.25)
    )

    # Sword Quality Tiers (strictly honors recent drought & xG wastefulness!)
    explosive_firepower = bool(
        not lineup_compromised
        and not ace_missing
        and not recent_attack_drought_3
        and not xg_wasteful_finishing
        and (
            (eff_attack_gf >= 2.15 and gf_recent >= 1.65)
            or (scored_3plus_rate >= 0.30 and eff_attack_gf >= 1.85)
            or (xg_backed_attack and xg_for is not None and xg_for >= 1.90 and eff_attack_gf >= 1.80)
            or (sot_for is not None and sot_for >= 6.2 and eff_attack_gf >= 1.80 and (inside_for is None or inside_for >= 8.5))
            or (recent_attack_surge and eff_attack_gf >= 1.90 and (sot_for is None or sot_for >= 5.2))
        )
    )
    dominant_firepower = bool(
        explosive_firepower
        or (
            not lineup_compromised
            and not ace_missing
            and not recent_attack_drought_3
            and not xg_wasteful_finishing
            and eff_attack_gf >= 1.55
            and (
                xg_backed_attack
                or (sot_for is not None and sot_for >= 4.8)
                or (inside_for is not None and inside_for >= 8.0)
                or press_resistant_buildup
                or scored_2plus_rate >= 0.50
                or venue_scored_2plus_rate >= 0.55
            )
        )
    )
    steady_attack = bool(
        not lineup_compromised
        and not recent_attack_drought_3
        and eff_attack_gf >= 1.25
        and (sot_for is None or sot_for >= 3.9)
    )
    toothless_attack = bool(
        failed_score_rate >= 0.45
        or eff_attack_gf <= 0.85
        or (recent_attack_drought_3 and eff_attack_gf <= 1.15)
        or (sot_for is not None and sot_for <= 2.9 and eff_attack_gf <= 1.05)
        or (ace_missing and eff_attack_gf <= 1.05)
    )

    # Shield Integrity Tiers (strictly separates 1-goal conceded habit from genuine multi-goal leakage!)
    box_collapse_exposed = bool(
        (inside_against is not None and inside_against >= 8.8 and eff_def_ga >= 1.40)
        or (sot_against is not None and sot_against >= 5.4 and eff_def_ga >= 1.40)
        or (shots_against is not None and shots_against >= 16.0 and eff_def_ga >= 1.45)
    )
    recent_def_tightened = bool(
        (ga_recent <= 1.00 or recent_def_shutout_3)
        and eff_def_ga < 1.28
        and conceded_streak <= 2
        and not recent_def_collapse_3
    )
    leaking_defense = bool(
        eff_def_ga >= 1.62
        or v_ga_eff >= 1.70
        or box_collapse_exposed
        or xga_leaking_confirm
        or (recent_def_collapse_3 and eff_def_ga >= 1.35)
        or (
            not recent_def_tightened
            and (
                (conceded_2plus_rate >= 0.45 and eff_def_ga >= 1.28)
                or (venue_conceded_2plus_rate >= 0.50 and (v_ga_eff >= 1.32 or ga_recent >= 1.20))
                or (conceded_3plus_rate >= 0.25 and eff_def_ga >= 1.30)
                or (loss_2plus_rate >= 0.33 and eff_def_ga >= 1.28)
            )
        )
        or (conceded_streak >= 4 and (eff_def_ga >= 1.50 or conceded_2plus_rate >= 0.40 or loss_2plus_rate >= 0.28))
    )
    severe_def_collapse = bool(
        leaking_defense
        and (
            eff_def_ga >= 1.80
            or conceded_3plus_rate >= 0.25
            or (box_collapse_exposed and (conceded_2plus_rate >= 0.45 or loss_2plus_rate >= 0.30))
            or (recent_def_collapse_3 and conceded_2plus_rate >= 0.45)
            or genuine_heavy_rot
        )
    )
    single_goal_concede_habit = bool(conceded_streak >= 3 and not leaking_defense)

    body_block_wall = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and blocked_shots is not None
        and blocked_shots >= 3.4
        and (saves_pg is None or saves_pg >= 3.0)
        and eff_def_ga <= 1.12
    )
    box_fortress = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not xga_keeper_bailout_fragile
        and (
            body_block_wall
            or (inside_against is not None and inside_against <= 5.8 and eff_def_ga <= 1.12)
            or (sot_against is not None and sot_against <= 3.5 and eff_def_ga <= 1.10)
            or (saves_pg is not None and saves_pg >= 3.5 and loss_2plus_rate <= 0.15 and eff_def_ga <= 1.10)
        )
    )
    solid_defense = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not xga_keeper_bailout_fragile
        and not discipline_card_risk
        and (
            clean_sheet_rate >= 0.40
            or venue_clean_rate >= 0.45
            or recent_def_shutout_3
            or (eff_def_ga <= 1.00 and (sot_against is None or sot_against <= 3.9))
            or box_fortress
        )
    )
    scoring_resistance = bool(
        not toothless_attack
        and (
            venue_scored_rate >= 0.70
            or scored_streak >= 3
            or eff_attack_gf >= 1.18
            or (sot_for is not None and sot_for >= 4.0 and not recent_attack_drought_3)
        )
    )

    proven_attack_output = bool(
        dominant_firepower
        or eff_attack_gf >= 1.50
        or xg_backed_attack
        or (sot_for is not None and sot_for >= 4.6 and not recent_attack_drought_3)
        or (inside_for is not None and inside_for >= 7.2 and not xg_wasteful_finishing)
    )
    sterile_high_line_pos = bool(
        not proven_attack_output
        and (
            style_inefficient_pos
            or (
                poss is not None
                and poss >= 55.5
                and (is_high_line_shape or not is_compact_block_shape)
                and eff_attack_gf <= 1.38
                and (
                    (sot_for is not None and sot_for < 4.0)
                    or (inside_for is not None and inside_for < 5.8)
                    or (conv_rate is not None and conv_rate <= 0.23)
                    or xg_wasteful_finishing
                )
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
                (poss is not None and poss <= 47.0)
                and (is_back3_or_5 or is_compact_block_shape or style_low_block)
                and (
                    (conv_rate is not None and conv_rate >= 0.31 and (sot_for is None or sot_for >= 3.8))
                    or (inside_for is not None and sot_for is not None and sot_for >= 4.1 and inside_for >= 6.0 and conv_rate is not None and conv_rate >= 0.28)
                )
            )
        )
    )
    clinical_box_finisher = bool(
        not toothless_attack
        and not lineup_compromised
        and not xg_wasteful_finishing
        and (
            (inside_for is not None and inside_for >= 8.2 and eff_attack_gf >= 1.55)
            or (sot_for is not None and sot_for >= 5.3 and conv_rate is not None and conv_rate >= 0.30)
            or (xg_backed_attack and inside_for is not None and inside_for >= 7.5)
        )
    )

    return {
        "side": side,
        "team": team_ko,
        "tier": tier,
        "comp_cat": comp_cat,
        "last_comp_cat": last_comp_cat,
        "matches_n": matches_n,
        "stat_n": stat_n,
        "form_str": form_str,
        "gf3": gf3,
        "ga3": ga3,
        "ppg3": ppg3,
        "ppg5": ppg5,
        "venue_ppg": venue_ppg,
        "gf_eff": gf_recent,
        "ga_eff": ga_recent,
        "avg_tot_5": avg_tot_5,
        "v_gf": v_gf_eff,
        "v_ga": v_ga_eff,
        "eff_attack_gf": round(eff_attack_gf, 2),
        "eff_def_ga": round(eff_def_ga, 2),
        "recent_attack_surge": recent_attack_surge,
        "recent_attack_drought_3": recent_attack_drought_3,
        "recent_def_collapse_3": recent_def_collapse_3,
        "recent_def_shutout_3": recent_def_shutout_3,
        "venue_scored_rate": venue_scored_rate,
        "venue_scored_2plus_rate": venue_scored_2plus_rate,
        "venue_clean_rate": venue_clean_rate,
        "venue_conceded_2plus_rate": venue_conceded_2plus_rate,
        "venue_win_rate": venue_win_rate,
        "venue_unbeaten_rate": venue_unbeaten_rate,
        "conceded_streak": conceded_streak,
        "scored_streak": scored_streak,
        "failed_score_rate": failed_score_rate,
        "clean_sheet_rate": clean_sheet_rate,
        "scored_2plus_rate": scored_2plus_rate,
        "conceded_2plus_rate": conceded_2plus_rate,
        "scored_3plus_rate": scored_3plus_rate,
        "conceded_3plus_rate": conceded_3plus_rate,
        "btts_rate": btts_rate,
        "win_2plus_rate": win_2plus_rate,
        "loss_2plus_rate": loss_2plus_rate,
        "one_goal_rate": one_goal_rate,
        "opp_adj_gd": opp_adj_gd,
        "form_momentum": form_momentum,
        "sot_for": sot_for,
        "sot_against": sot_against,
        "inside_for": inside_for,
        "inside_against": inside_against,
        "shots_for": shots_for,
        "shots_against": shots_against,
        "xg_for": xg_for,
        "xg_against": xg_against,
        "xg_backed_attack": xg_backed_attack,
        "xg_wasteful_finishing": xg_wasteful_finishing,
        "xga_leaking_confirm": xga_leaking_confirm,
        "xga_keeper_bailout_fragile": xga_keeper_bailout_fragile,
        "poss": poss,
        "pass_acc": pass_acc,
        "corners_for": corners_for,
        "corners_against": corners_against,
        "set_piece_siege": set_piece_siege,
        "set_piece_vulnerable": set_piece_vulnerable,
        "press_resistant_buildup": press_resistant_buildup,
        "saves_pg": saves_pg,
        "blocked_shots": blocked_shots,
        "body_block_wall": body_block_wall,
        "fouls_pg": fouls_pg,
        "red_cards_recent": red_cards_recent,
        "discipline_card_risk": discipline_card_risk,
        "conv_rate": conv_rate,
        "sot_delta": sot_delta,
        "recent_formation": recent_formation,
        "fm_display": fm_display,
        "backline_type": backline_type,
        "is_back3_or_5": is_back3_or_5,
        "is_compact_block_shape": is_compact_block_shape,
        "is_high_line_shape": is_high_line_shape,
        "tactical_style": tactical_style,
        "formation_changed": formation_changed,
        "tactical_shift_note": tactical_shift_note,
        "shift_gf_delta": shift_gf_delta,
        "shift_ga_delta": shift_ga_delta,
        "is_new_manager": is_new_manager,
        "rest_days": rest_days,
        "short_rest": short_rest,
        "days_until_next": days_until_next,
        "tight_next": tight_next,
        "next_cup_intl": next_cup_intl,
        "next_league_name": next_league_name,
        "next_comp_cat": next_comp_cat,
        "rank": rank,
        "total_teams": total_teams,
        "points": points,
        "goals_diff": goals_diff,
        "motivation": motivation,
        "inj_count": inj_count,
        "quest_count": quest_count,
        "key_inj_count": key_inj_count,
        "ace_name": ace_name,
        "ace_missing": ace_missing,
        "ace_starting": ace_starting,
        "ace_confirmed_active": ace_confirmed_active,
        "core_11_ready": core_11_ready,
        "full_core_xi_ready": full_core_xi_ready,
        "missing_names": missing_names,
        "confirmed_xi": confirmed_xi,
        "rotation_count": rotation_count,
        "raw_lineup_diff": raw_lineup_diff,
        "moderate_rotation": genuine_mod_rot,
        "heavy_rotation": genuine_heavy_rot,
        "rotation_context": rotation_context,
        "rotation_reason_ko": rotation_reason_ko,
        "rotation_reason_short": rotation_reason_short,
        "is_dual_or_return_xi": is_dual_or_return_xi,
        "style_inefficient_pos": style_inefficient_pos,
        "style_clinical_counter": style_clinical_counter,
        "style_low_block": style_low_block,
        "style_open_shootout": style_open_shootout,
        "proven_attack_output": proven_attack_output,
        "sterile_high_line_pos": sterile_high_line_pos,
        "second_half_counter_dagger": second_half_counter_dagger,
        "clinical_box_finisher": clinical_box_finisher,
        "box_fortress": box_fortress,
        "box_collapse_exposed": box_collapse_exposed,
        "single_goal_concede_habit": single_goal_concede_habit,
        "severe_def_collapse": severe_def_collapse,
        "lineup_compromised": lineup_compromised,
        "schedule_squeeze": schedule_squeeze,
        "high_urgency": high_urgency,
        "explosive_firepower": explosive_firepower,
        "dominant_firepower": dominant_firepower,
        "steady_attack": steady_attack,
        "toothless_attack": toothless_attack,
        "leaking_defense": leaking_defense,
        "solid_defense": solid_defense,
        "scoring_resistance": scoring_resistance,
    }


def _interpret_overseas_evidence(ov_raw: Any) -> Dict[str, Any]:
    """Read all collected keys from `stats_extractor.summarize_overseas_market()` including AH line shifts."""
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    avail = bool(ov.get("available"))
    bk_count = _i(ov.get("bookmaker_count"), 0)
    w1 = ov.get("odds_1x2") if isinstance(ov.get("odds_1x2"), dict) else {}
    op1 = ov.get("opening_1x2") if isinstance(ov.get("opening_1x2"), dict) else {}
    drop1 = ov.get("drop_pct_1x2") if isinstance(ov.get("drop_pct_1x2"), dict) else {}
    steam_sides = list(ov.get("steam_sides") or [])
    rev_sides = list(ov.get("reverse_drift_sides") or [])
    ah_steam = list(ov.get("ah_steam_sides") or [])
    ah_line = _f(ov.get("main_asian_line"))
    op_ah_line = _f(ov.get("opening_main_asian_line"))
    ah_shift_home = _fn(ov.get("ah_line_shift_home"), 0.0)
    ah_drop = ov.get("ah_drop_pct") if isinstance(ov.get("ah_drop_pct"), dict) else {}
    eh_drop = ov.get("eh_drop_pct") if isinstance(ov.get("eh_drop_pct"), dict) else {}
    tot_line = _f(ov.get("main_totals_line"))
    tot_drop = ov.get("totals_drop_pct") if isinstance(ov.get("totals_drop_pct"), dict) else {}

    tot_steam = "neutral"
    if _fn(tot_drop.get("over"), 0.0) >= 0.035:
        tot_steam = "over"
    elif _fn(tot_drop.get("under"), 0.0) >= 0.035:
        tot_steam = "under"

    # Opening -> Latest Asian Handicap line deepening (`ah_shift_home < 0` means Home handicap deepened e.g. -0.5 -> -0.75/-1.0)
    ah_line_deepened_side = "neutral"
    if ah_shift_home <= -0.20:
        ah_line_deepened_side = "home"
    elif ah_shift_home >= 0.20:
        ah_line_deepened_side = "away"

    return {
        "available": avail,
        "bookmaker_count": bk_count,
        "oh": _fn(w1.get("home"), 0.0),
        "od": _fn(w1.get("draw"), 0.0),
        "oa": _fn(w1.get("away"), 0.0),
        "open_oh": _fn(op1.get("home"), 0.0),
        "open_oa": _fn(op1.get("away"), 0.0),
        "drop_1x2": drop1,
        "steam_sides": steam_sides,
        "reverse_sides": rev_sides,
        "ah_steam_sides": ah_steam,
        "ah_line": ah_line,
        "op_ah_line": op_ah_line,
        "ah_shift_home": ah_shift_home,
        "ah_line_deepened_side": ah_line_deepened_side,
        "ah_drop": ah_drop,
        "eh_drop": eh_drop,
        "tot_line": tot_line,
        "tot_steam": tot_steam,
        "rlm": bool(ov.get("reverse_line_movement")),
    }


# ---------------------------------------------------------------------------
# 3. Ground-Up "Sword vs Shield" Goal Derivation & 5-Step Pure Causal Synthesis
# ---------------------------------------------------------------------------
def _is_high_event_shootout(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    h2h: Dict[str, Any],
    ov: Dict[str, Any],
    board: Dict[str, Any],
    class_gap: float = 0.0,
) -> bool:
    """Detect genuine bilateral defense-leaking shootouts (`3:2`, `2:3`, `2:2`)."""
    if abs(class_gap) >= 0.18:
        return False
    if hp["solid_defense"] or ap["solid_defense"] or hp["style_low_block"] or ap["style_low_block"]:
        return False
    if hp["toothless_attack"] or ap["toothless_attack"]:
        return False
    if board.get("tot_lean") == "under" or ov["tot_steam"] == "under":
        return False

    combined_attack = hp["eff_attack_gf"] + ap["eff_attack_gf"]
    combined_def_leak = hp["eff_def_ga"] + ap["eff_def_ga"]
    both_rotated_def = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )
    if both_rotated_def and combined_attack >= 2.90 and combined_def_leak >= 2.60:
        return True

    both_vulnerable = bool(
        (hp["leaking_defense"] or hp["eff_def_ga"] >= 1.35 or hp["xga_keeper_bailout_fragile"])
        and (ap["leaking_defense"] or ap["eff_def_ga"] >= 1.35 or ap["xga_keeper_bailout_fragile"])
    )
    if not both_vulnerable:
        return False

    h2h_goals = _fn(h2h.get("avg_goals"), 0.0)
    return bool(
        (hp["style_open_shootout"] and ap["style_open_shootout"])
        or (combined_attack >= 3.20 and (hp["leaking_defense"] or ap["leaking_defense"]) and combined_def_leak >= 2.85)
        or (combined_attack >= 3.15 and (ov["tot_steam"] == "over" or (ov["tot_line"] is not None and ov["tot_line"] >= 3.0)))
        or (h2h_goals >= 3.40 and _fn(h2h.get("btts_rate"), 0.0) >= 0.70 and combined_attack >= 3.00)
    )


def _inspect_board_minus1_polarity(
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> Tuple[Optional[float], Optional[float]]:
    """Return `(minus1_odd_for_dom, plus1_shield_odd_for_opp)` on Betman's primary `±1` handicap line."""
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
    return (
        minus_cands[0][1] if minus_cands else None,
        plus_cands[0][1] if plus_cands else None,
    )


def _inspect_board_minus2_polarity(
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> Tuple[Optional[float], Optional[float]]:
    """Return `(minus2_odd_for_dom, plus2_shield_odd_for_opp)` on Betman's `±2.0 / ±2.5` deep handicap line."""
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
    return (
        minus_cands[0][1] if minus_cands else None,
        plus_cands[0][1] if plus_cands else None,
    )


def _derive_sword_vs_shield_team_goals(
    att: Dict[str, Any],
    dfn: Dict[str, Any],
    *,
    is_leading_side: bool,
    class_lead: float,
    minor_vs_superior: bool,
    shootout_env: bool,
    deep_rout_stage4: bool,
    low_ceiling_pace: bool,
) -> int:
    """Derive single-team expected goals directly from Attacking Sword vs Defending Shield (0, 1, 2, 3, or 4)."""
    # When a minor-league club faces a higher-tier club in Continental/Cup play, its domestic flat-track stats
    # cannot project multi-goal output unless the higher-tier defense is genuinely compromised/leaking in open play.
    if minor_vs_superior and not is_leading_side:
        if att["toothless_attack"] or dfn["solid_defense"] or dfn["box_fortress"] or class_lead <= -0.18:
            return 0
        if att["scoring_resistance"] and (dfn["leaking_defense"] or dfn["heavy_rotation"] or shootout_env):
            return 1
        return 0

    set_piece_breach = bool(att["set_piece_siege"] and (dfn["set_piece_vulnerable"] or dfn["discipline_card_risk"]))
    sword_multi_goal = bool(
        not att["lineup_compromised"]
        and not att["toothless_attack"]
        and not att["recent_attack_drought_3"]
        and not att["xg_wasteful_finishing"]
        and (
            att["explosive_firepower"]
            or att["dominant_firepower"]
            or att["clinical_box_finisher"]
            or att["xg_backed_attack"]
            or (att["eff_attack_gf"] >= 1.80 and (att["sot_for"] is None or att["sot_for"] >= 4.4))
            or (att["steady_attack"] and set_piece_breach)
        )
    )
    shield_multi_vulnerable = bool(
        dfn["leaking_defense"]
        or dfn["box_collapse_exposed"]
        or dfn["xga_leaking_confirm"]
        or dfn["heavy_rotation"]
        or (dfn["discipline_card_risk"] and dfn["eff_def_ga"] >= 1.30)
        or class_lead >= 0.18
    )

    if not is_leading_side:
        if att["toothless_attack"]:
            return 0
        strong_home_or_peer_punch = bool(
            not minor_vs_superior
            and att["proven_attack_output"]
            and att["eff_attack_gf"] >= 1.65
            and (att["inside_for"] is not None and att["inside_for"] >= 7.2)
        )
        if (
            (dfn["solid_defense"] or dfn["box_fortress"] or dfn["body_block_wall"])
            and not shootout_env
            and not att["explosive_firepower"]
            and not strong_home_or_peer_punch
        ):
            return 0
        if shootout_env and sword_multi_goal and (dfn["leaking_defense"] or dfn["eff_def_ga"] >= 1.40):
            return 2
        box_counter_threat = bool(
            not minor_vs_superior
            and att["inside_for"] is not None
            and att["inside_for"] >= 6.5
            and not dfn["solid_defense"]
            and dfn["eff_def_ga"] >= 1.05
        )
        if (att["scoring_resistance"] or box_counter_threat) and (
            dfn["leaking_defense"]
            or dfn["single_goal_concede_habit"]
            or dfn["eff_def_ga"] >= 1.05
            or dfn["xga_keeper_bailout_fragile"]
            or att["clinical_box_finisher"]
            or strong_home_or_peer_punch
            or set_piece_breach
            or shootout_env
        ):
            return 1
        return 0

    # Leading / dominant side Sword vs Opponent Shield
    if low_ceiling_pace and (att["toothless_attack"] or att["recent_attack_drought_3"]):
        return 1

    can_reach_3plus = bool(
        not low_ceiling_pace
        and not minor_vs_superior
        and not att["recent_attack_drought_3"]
        and not att["xg_wasteful_finishing"]
        and (
            (
                deep_rout_stage4
                and (att["explosive_firepower"] or att["dominant_firepower"] or class_lead >= 0.18)
                and (shield_multi_vulnerable or dfn["toothless_attack"])
            )
            or (
                att["explosive_firepower"]
                and (dfn["severe_def_collapse"] or (dfn["leaking_defense"] and shootout_env))
            )
        )
    )
    if can_reach_3plus:
        if deep_rout_stage4 and att["explosive_firepower"] and dfn["severe_def_collapse"] and class_lead >= 0.22:
            return 4
        return 3

    if (sword_multi_goal and shield_multi_vulnerable) or (
        class_lead >= 0.16 and not att["toothless_attack"] and not att["recent_attack_drought_3"] and not dfn["box_fortress"]
    ):
        return 2

    return 1


def _synthesize_5step_match(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Run Steps 1~4 of Pure Football Causal Logic and derive ground-up Sword vs Shield `expected_score`."""
    hp = _interpret_team_evidence("home", home, dossier.get("home") or {})
    ap = _interpret_team_evidence("away", away, dossier.get("away") or {})
    ov = _interpret_overseas_evidence(dossier.get("overseas"))
    h2h = dossier.get("h2h") if isinstance(dossier.get("h2h"), dict) else {}
    env = dossier.get("environment") if isinstance(dossier.get("environment"), dict) else {}
    comp_cat = str(dossier.get("comp_category") or hp["comp_cat"] or "DOMESTIC_LEAGUE").upper()
    is_cup_intl = bool(dossier.get("is_cup_or_intl") or comp_cat != "DOMESTIC_LEAGUE")
    raw_tier_gap = _fn(dossier.get("tier_gap_home_minus_away"), hp["tier"] - ap["tier"])

    # Cross-League Calibration:
    # 1) Major European / Top-Flight Peer Clash (e.g. Brighton 0.95 vs AS Monaco 0.80): both >= 0.76 -> NOT a class mismatch!
    top_flight_peer_clash = bool(hp["tier"] >= 0.76 and ap["tier"] >= 0.76)
    # 2) Minor-league domestic flat-track stats facing a superior continental/cup tier opponent
    home_minor_vs_superior = bool(is_cup_intl and raw_tier_gap <= -0.12 and hp["tier"] < 0.76)
    away_minor_vs_superior = bool(is_cup_intl and raw_tier_gap >= 0.12 and ap["tier"] < 0.76)

    odds_1x2 = board.get("odds_1x2") or {}
    bm_oh = _fn(odds_1x2.get("home"), 0.0)
    bm_od = _fn(odds_1x2.get("draw"), 0.0)
    bm_oa = _fn(odds_1x2.get("away"), 0.0)
    drift_1x2 = board.get("drift_1x2") or {}
    regime = str(board.get("regime") or "NO_HANDICAP_1X2_ONLY")
    options = board.get("offered_options") or []

    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
    bm_rev_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) >= 0.05]

    class_tier_gap = 0.0 if top_flight_peer_clash else raw_tier_gap

    # Determine nominal market favorite (if any)
    if bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) >= 0.28:
        fav_side = "home" if bm_oh < bm_oa else "away"
    elif ov["available"] and ov["oh"] > 1.0 and ov["oa"] > 1.0 and abs(ov["oh"] - ov["oa"]) >= 0.28:
        fav_side = "home" if ov["oh"] < ov["oa"] else "away"
    elif abs(class_tier_gap) >= 0.14:
        fav_side = "home" if class_tier_gap > 0 else "away"
    else:
        fav_side = str(board.get("board_fav") or "neutral")

    dog_side = _opp_side(fav_side) if fav_side in ("home", "away") else "neutral"
    fav_p = hp if fav_side == "home" else (ap if fav_side == "away" else hp)
    dog_p = ap if fav_side == "home" else (hp if fav_side == "away" else ap)
    fav_nm = _team_label(fav_side, home, away)
    dog_nm = _team_label(dog_side, home, away)

    fav_tier_lead = (class_tier_gap if fav_side == "home" else -class_tier_gap) if fav_side in ("home", "away") else 0.0
    dog_is_minor_vs_superior = bool(
        (dog_side == "home" and home_minor_vs_superior)
        or (dog_side == "away" and away_minor_vs_superior)
    )

    fav_m1, opp_p1 = _inspect_board_minus1_polarity(options, fav_side) if fav_side in ("home", "away") else (None, None)
    fav_bm_odd = (bm_oh if fav_side == "home" else bm_oa) if fav_side in ("home", "away") else 0.0
    board_disproves_giant_mismatch = bool(fav_bm_odd > 1.0 and opp_p1 is not None and opp_p1 < fav_bm_odd)
    eff_tier_gap = 0.0 if (board_disproves_giant_mismatch or top_flight_peer_clash) else class_tier_gap

    # Discount minor-league domestic clean-sheet / resistance illusions when facing overwhelming superior class
    if eff_tier_gap >= 0.16 or away_minor_vs_superior:
        ap["solid_defense"] = False
        ap["box_fortress"] = False
        ap["body_block_wall"] = False
        if eff_tier_gap >= 0.20 and (ap["sot_for"] is None or ap["sot_for"] < 5.8):
            ap["scoring_resistance"] = False
    elif eff_tier_gap <= -0.16 or home_minor_vs_superior:
        hp["solid_defense"] = False
        hp["box_fortress"] = False
        hp["body_block_wall"] = False
        if eff_tier_gap <= -0.20 and (hp["sot_for"] is None or hp["sot_for"] < 5.8):
            hp["scoring_resistance"] = False

    shootout_env = _is_high_event_shootout(hp, ap, h2h, ov, board, eff_tier_gap)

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
        or (1.0 < fav_bm_odd <= 1.28)
        or (fav_m1 is not None and opp_p1 is not None and (fav_m1 - opp_p1) <= -0.80)
    )

    # Bilateral Formation × Shooting Efficiency Second-Half Counter Matchup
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
                and ap["sot_delta"] <= -0.75
                and (ap["sot_for"] is not None and ap["sot_for"] < 4.1)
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
                and hp["sot_delta"] <= -0.75
                and (hp["sot_for"] is not None and hp["sot_for"] < 4.1)
                and hp["eff_attack_gf"] <= 1.38
            )
        )
    )
    dog_counter_ambush = bool(
        (dog_side == "home" and home_counter_ambush)
        or (dog_side == "away" and away_counter_ambush)
    )

    # Step 1 & 2: Inspect Favorite Vulnerability / Rotation / Tactical Counter / Market Reverse Traps
    trap_signals: List[str] = []
    both_genuinely_rotated = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )

    if fav_side in ("home", "away") and not is_overwhelming_giant:
        fav_rot_worse = (fav_p["rotation_count"] - dog_p["rotation_count"]) >= 2 or not (
            dog_p["heavy_rotation"] or dog_p["moderate_rotation"]
        )
        if fav_p["heavy_rotation"] and fav_rot_worse:
            r_why = f"({fav_p['rotation_reason_ko']})" if fav_p["rotation_reason_ko"] else ""
            trap_signals.append(f"{fav_nm} 확정 선발 {fav_p['rotation_count']}명 대거 로테이션{r_why}으로 주전 조직력 약화")
        elif fav_p["ace_missing"] and (fav_p["moderate_rotation"] or fav_p["key_inj_count"] >= 2) and not dog_p["heavy_rotation"]:
            trap_signals.append(f"{fav_nm} 핵심 주포 결장 및 주축 이탈로 박스 안 결정력 반감")
        elif fav_p["key_inj_count"] >= 4 and fav_p["key_inj_count"] > dog_p["key_inj_count"] + 1:
            trap_signals.append(f"{fav_nm} 주전급 {fav_p['key_inj_count']}명 부상·결장 공백")

        if fav_p["schedule_squeeze"] and not dog_p["short_rest"] and not dog_p["schedule_squeeze"]:
            if fav_p["next_comp_cat"] == "CONTINENTAL":
                trap_signals.append(f"{fav_nm} 직후 대륙컵 일정을 앞둔 체력 안배 부담")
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

        if (fav_side in ov["reverse_sides"] and dog_side in ov["steam_sides"]) or (
            fav_side in bm_rev_sides and fav_side in ov["reverse_sides"]
        ):
            trap_signals.append(f"해외·국내 시장에서 {fav_nm} 배당 역주행 상승 및 {dog_nm} 방향 자금 지지")
        elif (dog_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dog_side) and fav_side in ov["reverse_sides"]:
            trap_signals.append(f"해외 아시안 핸디캡 기준점이 {dog_nm} 저항 방향으로 이동")

        # Cross-League Fix: NEVER compare minor-league domestic flat-track SOT 1:1 against a higher-tier continental favorite!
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
            trap_signals.append(f"베트맨 배당판과 배당 흐름이 홈 완승 대신 {dog_nm} 플핸 저항 우위로 형성")

    ov_team_steams = {s for s in (list(ov["steam_sides"]) + list(ov["ah_steam_sides"])) if s in ("home", "away")}
    ov_split_team_conflict = len(ov_team_steams) == 2

    # Structured Domain Badges (`{"label": ..., "detail": ...}` required by `app.py`)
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
    elif comp_cat != "DOMESTIC_LEAGUE":
        domain_badges.append({"label": "대회성격", "detail": comp_ko_map.get(comp_cat, comp_cat)})

    if hp["confirmed_xi"] or ap["confirmed_xi"]:
        if hp["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT" or ap["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT":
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
    elif ov["ah_line_deepened_side"] in ("home", "away"):
        st_nm = _team_label(ov["ah_line_deepened_side"], home, away)
        domain_badges.append({"label": "해외흐름", "detail": f"{st_nm} 아시안핸디 기준점 강화"})
    elif ov["steam_sides"] or ov["ah_steam_sides"]:
        st_s = (ov["steam_sides"] or ov["ah_steam_sides"])[0]
        st_nm = "무승부" if st_s == "draw" else _team_label(st_s, home, away)
        domain_badges.append({"label": "해외흐름", "detail": f"{st_nm} 배당 하락 지지"})

    h2h_tot = _i(h2h.get("total"), 0)
    h2h_hw = _i(h2h.get("home_wins"), 0)
    h2h_aw = _i(h2h.get("away_wins"), 0)
    h2h_dr = _i(h2h.get("draws"), 0)
    h2h_home_dom = bool(h2h_tot >= 4 and h2h_hw >= h2h_aw + 3)
    h2h_away_dom = bool(h2h_tot >= 4 and h2h_aw >= h2h_hw + 3)
    h2h_draw_habit = bool(h2h_tot >= 4 and h2h_dr >= 3)
    if h2h_home_dom:
        domain_badges.append({"label": "맞대결", "detail": f"{home} {h2h_hw}승 우위"})
    elif h2h_away_dom:
        domain_badges.append({"label": "맞대결", "detail": f"{away} {h2h_aw}승 우위"})
    elif h2h_draw_habit:
        domain_badges.append({"label": "맞대결", "detail": f"최근 {h2h_tot}전 {h2h_dr}무 접전"})
    if env.get("strict_referee") or env.get("bad_weather"):
        domain_badges.append({"label": "환경변수", "detail": "주심·기상 조건 반영"})

    # Step 3 & 4: Determine Match Control & Derive Ground-Up Sword vs Shield Expected Score
    is_tight_board = (
        fav_side == "neutral"
        or bool(board.get("is_tight_1x2_balance"))
        or (bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) <= 0.65 and min(bm_oh, bm_oa) >= 1.95)
    )

    if away_minor_vs_superior and not hp["lineup_compromised"]:
        balance_lean_side = "home"
    elif home_minor_vs_superior and not ap["lineup_compromised"]:
        balance_lean_side = "away"
    else:
        balance_lean_side = "home" if (hp["opp_adj_gd"] + 0.12 >= ap["opp_adj_gd"]) else "away"
        if ("away" in ov["steam_sides"] or ov["ah_line_deepened_side"] == "away") and "home" not in ov["steam_sides"]:
            balance_lean_side = "away"
        elif ("home" in ov["steam_sides"] or ov["ah_line_deepened_side"] == "home") and "away" not in ov["steam_sides"]:
            balance_lean_side = "home"
        elif away_counter_ambush and not home_counter_ambush:
            balance_lean_side = "away"
        elif home_counter_ambush and not away_counter_ambush:
            balance_lean_side = "home"

    confirmed_multi_market_reverse = bool(
        fav_side in ("home", "away")
        and fav_side in ov["reverse_sides"]
        and (
            dog_side in ov["ah_steam_sides"]
            or ov["ah_line_deepened_side"] == dog_side
            or dog_side in bm_steam_sides
            or fav_side in bm_rev_sides
            or (dog_side in ov["steam_sides"] and not dog_p["leaking_defense"] and not dog_p["single_goal_concede_habit"])
        )
    )
    severe_trap = bool(
        fav_side in ("home", "away")
        and trap_signals
        and not (both_genuinely_rotated and is_tight_board)
        and (
            len(trap_signals) >= 2
            or (fav_p["heavy_rotation"] and not dog_p["heavy_rotation"])
            or (fav_p["lineup_compromised"] and dog_p["scoring_resistance"] and not dog_p["lineup_compromised"])
            or confirmed_multi_market_reverse
            or (not dog_is_minor_vs_superior and fav_p["style_inefficient_pos"] and dog_p["style_clinical_counter"] and not dog_p["leaking_defense"])
            or (
                fav_p["toothless_attack"]
                and not dog_p["toothless_attack"]
                and not dog_is_minor_vs_superior
                and (fav_tier_lead < 0.14 or board_disproves_giant_mismatch)
                and (
                    fav_p["sterile_high_line_pos"]
                    or (
                        fav_p["sot_for"] is not None
                        and dog_p["sot_for"] is not None
                        and dog_p["sot_for"] > fav_p["sot_for"]
                    )
                )
            )
            or (
                dog_counter_ambush
                and (
                    dog_p["box_fortress"]
                    or fav_p["short_rest"]
                    or fav_p["schedule_squeeze"]
                    or fav_p["eff_def_ga"] >= 1.28
                    or dog_side in ov["steam_sides"]
                    or dog_side in ov["ah_steam_sides"]
                )
            )
        )
    )

    # Case B-Severe: Nominal Favorite Caught in Confirmed Severe Trap
    if severe_trap:
        dog_def_sound_for_upset = bool(not dog_p["leaking_defense"] and not dog_p["single_goal_concede_habit"])
        if (
            dog_p["scoring_resistance"]
            and not dog_p["lineup_compromised"]
            and not (dog_is_minor_vs_superior and not fav_p["lineup_compromised"] and dog_side not in ov["steam_sides"])
            and (
                dog_def_sound_for_upset
                or (
                    dog_side in ov["steam_sides"]
                    and (dog_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dog_side)
                    and (fav_p["lineup_compromised"] or fav_p["leaking_defense"])
                )
            )
            and (
                fav_p["leaking_defense"]
                or fav_p["lineup_compromised"]
                or dog_side in ov["steam_sides"]
                or dog_side in bm_steam_sides
                or (
                    dog_counter_ambush
                    and fav_p["eff_def_ga"] >= 1.35
                    and (dog_side in ov["ah_steam_sides"] or fav_side in ov["reverse_sides"])
                )
            )
        ):
            dom_side = dog_side
            score_grain = "FAV_BUBBLE_DIRECT_UPSET"
            if shootout_env and fav_p["scoring_resistance"]:
                expected_score = "3:2" if dog_side == "home" else "2:3"
            elif fav_p["toothless_attack"] and dog_p["solid_defense"]:
                expected_score = "1:0" if dog_side == "home" else "0:1"
            else:
                expected_score = "2:1" if dog_side == "home" else "1:2"
        else:
            dom_side = dog_side
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
            both_toothless = bool(hp["toothless_attack"] and ap["toothless_attack"])
            expected_score = "2:2" if shootout_env else ("0:0" if (both_toothless and hp["solid_defense"] and ap["solid_defense"]) else "1:1")

    # Case A: Evenly Matched / Tight Balance Board (Ground-Up Sword vs Shield Derivation!)
    elif is_tight_board:
        h_rot_adv = ap["rotation_count"] - hp["rotation_count"] >= 2
        a_rot_adv = hp["rotation_count"] - ap["rotation_count"] >= 2

        h_adj_gd = hp["opp_adj_gd"] + max(0.0, raw_tier_gap * 2.5)
        a_adj_gd = ap["opp_adj_gd"] + max(0.0, -raw_tier_gap * 2.5)
        home_lower_div = bool(raw_tier_gap <= -0.10 or home_minor_vs_superior)
        away_lower_div = bool(raw_tier_gap >= 0.10 or away_minor_vs_superior)

        home_sharp_backed = bool(
            ("home" in ov["steam_sides"] or "home" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "home")
            and not ov_split_team_conflict
        )
        away_sharp_backed = bool(
            ("away" in ov["steam_sides"] or "away" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "away")
            and not ov_split_team_conflict
        )

        # Minor-league clubs in Continental cups CANNOT override an uncompromised higher-tier opponent from raw domestic GF/SOT alone!
        home_pitch_edge = bool(
            not hp["toothless_attack"]
            and (not hp["lineup_compromised"] or both_genuinely_rotated)
            and not a_rot_adv
            and not ("home" in ov["reverse_sides"] and away_sharp_backed and not ap["lineup_compromised"])
            and not (both_genuinely_rotated and "home" in ov["reverse_sides"])
            and (
                not home_minor_vs_superior
                or (home_sharp_backed and ("home" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "home"))
                or ap["lineup_compromised"]
            )
            and (
                (away_minor_vs_superior and not hp["toothless_attack"] and (hp["steady_attack"] or hp["solid_defense"] or raw_tier_gap >= 0.14))
                or (not home_lower_div and hp["eff_attack_gf"] - ap["eff_attack_gf"] >= 0.30 and ap["eff_def_ga"] - hp["eff_def_ga"] >= 0.18)
                or (not home_lower_div and (hp["dominant_firepower"] or hp["eff_attack_gf"] >= 1.75) and ap["leaking_defense"] and not ap["dominant_firepower"])
                or (not home_lower_div and home_counter_ambush and not away_counter_ambush and home_sharp_backed)
                or (not home_lower_div and hp["clinical_box_finisher"] and (ap["box_collapse_exposed"] or ap["leaking_defense"]) and not ap["proven_attack_output"])
                or (not home_minor_vs_superior and hp["sot_for"] is not None and ap["sot_for"] is not None and hp["sot_for"] - ap["sot_for"] >= 0.85 and h_adj_gd >= a_adj_gd + 0.15)
                or (home_sharp_backed and hp["eff_attack_gf"] >= ap["eff_attack_gf"] - 0.10 and not home_minor_vs_superior)
                or (not home_lower_div and hp["high_urgency"] and not ap["high_urgency"] and hp["venue_unbeaten_rate"] >= 0.68)
                or (h2h_home_dom and hp["eff_attack_gf"] >= ap["eff_attack_gf"] - 0.10)
                or h_rot_adv
                or (not home_lower_div and hp["formation_changed"] and hp["shift_gf_delta"] >= 0.45 and not hp["leaking_defense"])
            )
        )
        away_pitch_edge = bool(
            not ap["toothless_attack"]
            and (not ap["lineup_compromised"] or both_genuinely_rotated)
            and not h_rot_adv
            and not ("away" in ov["reverse_sides"] and home_sharp_backed and not hp["lineup_compromised"])
            and not (both_genuinely_rotated and "away" in ov["reverse_sides"])
            and (
                not away_minor_vs_superior
                or (away_sharp_backed and ("away" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "away"))
                or hp["lineup_compromised"]
            )
            and (
                (home_minor_vs_superior and not ap["toothless_attack"] and (ap["steady_attack"] or ap["solid_defense"] or raw_tier_gap <= -0.14))
                or (not away_lower_div and ap["eff_attack_gf"] - hp["eff_attack_gf"] >= 0.30 and hp["eff_def_ga"] - ap["eff_def_ga"] >= 0.18)
                or (not away_lower_div and (ap["dominant_firepower"] or ap["eff_attack_gf"] >= 1.75) and hp["leaking_defense"] and not hp["dominant_firepower"])
                or (not away_lower_div and away_counter_ambush and not home_counter_ambush and away_sharp_backed)
                or (not away_lower_div and ap["clinical_box_finisher"] and (hp["box_collapse_exposed"] or hp["leaking_defense"]) and not hp["proven_attack_output"])
                or (not away_minor_vs_superior and ap["sot_for"] is not None and hp["sot_for"] is not None and ap["sot_for"] - hp["sot_for"] >= 0.85 and a_adj_gd >= h_adj_gd + 0.15)
                or (away_sharp_backed and ap["eff_attack_gf"] >= hp["eff_attack_gf"] - 0.10 and not away_minor_vs_superior)
                or (not away_lower_div and ap["high_urgency"] and not hp["high_urgency"] and ap["eff_attack_gf"] >= 1.35)
                or (h2h_away_dom and ap["eff_attack_gf"] >= hp["eff_attack_gf"] - 0.10)
                or a_rot_adv
                or (not away_lower_div and ap["formation_changed"] and ap["shift_gf_delta"] >= 0.45 and not ap["leaking_defense"])
            )
        )

        if home_pitch_edge and not away_pitch_edge:
            dom_side = "home"
            hg = _derive_sword_vs_shield_team_goals(
                hp, ap,
                is_leading_side=True,
                class_lead=eff_tier_gap,
                minor_vs_superior=home_minor_vs_superior,
                shootout_env=shootout_env,
                deep_rout_stage4=False,
                low_ceiling_pace=False,
            )
            ag = _derive_sword_vs_shield_team_goals(
                ap, hp,
                is_leading_side=False,
                class_lead=-eff_tier_gap,
                minor_vs_superior=away_minor_vs_superior,
                shootout_env=shootout_env,
                deep_rout_stage4=False,
                low_ceiling_pace=False,
            )
            if hg <= ag:
                hg = ag + 1
            if hg - ag >= 2 and not (ap["leaking_defense"] and (hp["dominant_firepower"] or hp["clinical_box_finisher"]) and (home_sharp_backed or ap["toothless_attack"])):
                # In tight boards without full multi-goal dominance + opponent collapse, keep honest 1-goal margin (`2:1` if leaking, `1:0` if tight)
                if ap["leaking_defense"] or ap["scoring_resistance"]:
                    hg, ag = 2, 1
                else:
                    hg, ag = 1, 0
            expected_score = f"{hg}:{ag}"
            if hg - ag >= 2:
                score_grain = "CLEAN_2GOAL_WIN" if ag == 0 else "FIREPOWER_2GOAL_WIN"
            elif hg + ag >= 5 or (hg + ag >= 3 and shootout_env):
                score_grain = "HIGH_SCORING_1GOAL_WIN"
            else:
                score_grain = "CONTESTED_1GOAL_WIN"

        elif away_pitch_edge and not home_pitch_edge:
            dom_side = "away"
            ag = _derive_sword_vs_shield_team_goals(
                ap, hp,
                is_leading_side=True,
                class_lead=-eff_tier_gap,
                minor_vs_superior=away_minor_vs_superior,
                shootout_env=shootout_env,
                deep_rout_stage4=False,
                low_ceiling_pace=False,
            )
            hg = _derive_sword_vs_shield_team_goals(
                hp, ap,
                is_leading_side=False,
                class_lead=eff_tier_gap,
                minor_vs_superior=home_minor_vs_superior,
                shootout_env=shootout_env,
                deep_rout_stage4=False,
                low_ceiling_pace=False,
            )
            if ag <= hg:
                ag = hg + 1
            if ag - hg >= 2 and not (hp["leaking_defense"] and (ap["dominant_firepower"] or ap["clinical_box_finisher"]) and (away_sharp_backed or hp["toothless_attack"])):
                if hp["leaking_defense"] or hp["scoring_resistance"]:
                    hg, ag = 1, 2
                else:
                    hg, ag = 0, 1
            expected_score = f"{hg}:{ag}"
            if ag - hg >= 2:
                score_grain = "CLEAN_2GOAL_WIN" if hg == 0 else "FIREPOWER_2GOAL_WIN"
            elif hg + ag >= 5 or (hg + ag >= 3 and shootout_env):
                score_grain = "HIGH_SCORING_1GOAL_WIN"
            else:
                score_grain = "CONTESTED_1GOAL_WIN"

        else:
            dom_side = "neutral"
            both_compact_blocks = bool(
                (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
                and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
            )
            verified_low_block_deadlock = bool(
                not shootout_env
                and not both_genuinely_rotated
                and not hp["leaking_defense"]
                and not ap["leaking_defense"]
                and both_compact_blocks
                and not hp["dominant_firepower"]
                and not ap["dominant_firepower"]
            )
            if verified_low_block_deadlock:
                score_grain = "TIGHT_DEADLOCK_DRAW"
                expected_score = "0:0" if ((hp["toothless_attack"] and ap["toothless_attack"]) or env.get("bad_weather")) else "1:1"
            else:
                score_grain = "BALANCED_CONTEST"
                both_open_def = bool(
                    shootout_env
                    or both_genuinely_rotated
                    or ((hp["leaking_defense"] or hp["eff_def_ga"] >= 1.38) and (ap["leaking_defense"] or ap["eff_def_ga"] >= 1.38) and not hp["toothless_attack"] and not ap["toothless_attack"])
                )
                expected_score = "2:2" if both_open_def else "1:1"

    # Case B-Mild: Non-tight structural favorite with minor caution signal
    elif fav_side in ("home", "away") and trap_signals:
        if fav_p["toothless_attack"] and not dog_is_minor_vs_superior and (fav_tier_lead < 0.14 or board_disproves_giant_mismatch):
            dom_side = dog_side
            score_grain = "FAV_BUBBLE_PLUS_SHIELD"
            expected_score = "1:1"
        else:
            dom_side = fav_side
            if shootout_env and dog_p["scoring_resistance"]:
                score_grain = "HIGH_SCORING_1GOAL_WIN"
                expected_score = "3:2" if fav_side == "home" else "2:3"
            elif dog_p["leaking_defense"] and fav_p["dominant_firepower"] and dog_p["toothless_attack"]:
                score_grain = "CLEAN_2GOAL_WIN"
                expected_score = "2:0" if fav_side == "home" else "0:2"
            else:
                score_grain = "CONTESTED_1GOAL_WIN"
                if (dog_p["scoring_resistance"] and not dog_p["toothless_attack"]) or (fav_p["dominant_firepower"] and dog_p["leaking_defense"]):
                    expected_score = "2:1" if fav_side == "home" else "1:2"
                else:
                    expected_score = "1:0" if fav_side == "home" else "0:1"

    # Case C: Uncompromised Favorite / Clear Structural Leader (Ground-Up Sword vs Shield!)
    else:
        dom_side = fav_side if fav_side in ("home", "away") else ("home" if hp["opp_adj_gd"] >= ap["opp_adj_gd"] else "away")
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        dom_tier_lead = eff_tier_gap if dom_side == "home" else -eff_tier_gap
        dom_minor_vs_sup = home_minor_vs_superior if dom_side == "home" else away_minor_vs_superior
        opp_minor_vs_sup = away_minor_vs_superior if dom_side == "home" else home_minor_vs_superior
        opp_has_counter_ambush = away_counter_ambush if dom_side == "home" else home_counter_ambush

        bm_dom_odd = bm_oh if dom_side == "home" else bm_oa
        ov_dom_odd = ov["oh"] if dom_side == "home" else ov["oa"]

        minus1_odd, plus1_odd = _inspect_board_minus1_polarity(options, dom_side)
        minus2_odd, plus2_odd = _inspect_board_minus2_polarity(options, dom_side)
        hcap_gap: Optional[float] = (
            round(minus1_odd - plus1_odd, 3)
            if (minus1_odd is not None and plus1_odd is not None)
            else None
        )
        eh_line_for_dom = -1.0 if dom_side == "home" else 1.0
        eh_dom_drop = _fn((ov["eh_drop"].get(eh_line_for_dom) or {}).get(dom_side), 0.0)
        max_tline_open = _fn(board.get("max_totals_line"), 0.0)

        # Low-ceiling pace-management favorite (e.g. Getafe 0-goal recent drought + Betman caps goal line at 2.5 & rejects -2)
        board_backs_m2 = bool(minus2_odd is not None and plus2_odd is not None and minus2_odd <= plus2_odd)
        low_ceiling_pace = bool(
            (0.0 < max_tline_open < 3.0 and not board_backs_m2 and not dom_p["explosive_firepower"])
            or dom_p["recent_attack_drought_3"]
            or dom_p["toothless_attack"]
        )

        dom_has_deep_only_minus = bool(
            hcap_gap is None
            and any(
                o.get("market_key") == "handicap"
                and o.get("selection_side") == dom_side
                and ((dom_side == "home" and _fn(o.get("line"), 0.0) <= -1.8) or (dom_side == "away" and _fn(o.get("line"), 0.0) >= 1.8))
                for o in options
            )
        )
        if dom_has_deep_only_minus:
            true_deep_rout_board = not low_ceiling_pace
            board_supports_2goal_margin = not (dom_p["toothless_attack"] and dom_p["recent_attack_drought_3"])
        elif hcap_gap is not None:
            true_deep_rout_board = bool(hcap_gap <= -0.35 and not low_ceiling_pace)
            if dom_side == "home":
                board_supports_2goal_margin = bool(
                    hcap_gap <= 0.45
                    or (hcap_gap <= 0.85 and opp_p["severe_def_collapse"] and dom_p["dominant_firepower"])
                )
            else:
                board_supports_2goal_margin = bool(
                    hcap_gap <= 0.30
                    or (hcap_gap <= 0.65 and opp_p["severe_def_collapse"] and dom_p["dominant_firepower"])
                )
        else:
            if bm_dom_odd > 1.0:
                true_deep_rout_board = bool(bm_dom_odd <= 1.30 and not low_ceiling_pace)
                board_supports_2goal_margin = bool(bm_dom_odd <= (1.58 if dom_side == "home" else 1.46))
            elif ov_dom_odd > 1.0:
                true_deep_rout_board = bool(ov_dom_odd <= 1.38 and not low_ceiling_pace)
                board_supports_2goal_margin = bool(ov_dom_odd <= (1.70 if dom_side == "home" else 1.56))
            else:
                true_deep_rout_board = bool(dom_tier_lead >= 0.24 and not low_ceiling_pace)
                board_supports_2goal_margin = bool(dom_tier_lead >= 0.18)

        sharp_margin_support = bool(
            dom_side in ov["ah_steam_sides"]
            or ov["ah_line_deepened_side"] == dom_side
            or eh_dom_drop >= 0.035
            or (dom_side in ov["steam_sides"] and dom_side in bm_steam_sides)
        )

        # Peer-level resilience check (fixes Brighton vs AS Monaco false 3:1!)
        opp_peer_resilient = bool(
            (dom_tier_lead <= 0.10 or top_flight_peer_clash)
            and not true_deep_rout_board
            and not opp_p["lineup_compromised"]
            and not opp_p["toothless_attack"]
            and not opp_p["leaking_defense"]
            and opp_p["scoring_resistance"]
            and not sharp_margin_support
        )
        # Also if dominant team has NO real attacking superiority (`not dominant_firepower` & SOT not leading) against a top-flight peer, never inflate to 2-goal win!
        lack_attack_for_peer_margin = bool(
            top_flight_peer_clash
            and not dom_p["dominant_firepower"]
            and not dom_p["clinical_box_finisher"]
            and not opp_p["leaking_defense"]
            and not opp_p["lineup_compromised"]
        )
        dom_fragile_shootout_risk = bool(
            (dom_p["leaking_defense"] or dom_p["eff_def_ga"] >= 1.50)
            and not dom_p["explosive_firepower"]
            and opp_p["scoring_resistance"]
            and not opp_p["leaking_defense"]
            and dom_tier_lead < 0.14
            and not true_deep_rout_board
        )
        ace_injury_margin_caution = bool(dom_p["ace_missing"] and dom_p["key_inj_count"] >= 2)

        can_project_2plus_margin = bool(
            not dom_p["lineup_compromised"]
            and not dom_p["toothless_attack"]
            and not dom_p["recent_attack_drought_3"]
            and not ace_injury_margin_caution
            and dom_side not in ov["reverse_sides"]
            and board_supports_2goal_margin
            and not opp_peer_resilient
            and not lack_attack_for_peer_margin
            and not dom_fragile_shootout_risk
            and not (opp_has_counter_ambush and opp_p["box_fortress"] and not true_deep_rout_board and dom_tier_lead < 0.15)
        )

        dom_goals = _derive_sword_vs_shield_team_goals(
            dom_p, opp_p,
            is_leading_side=True,
            class_lead=dom_tier_lead if not opp_minor_vs_sup else max(dom_tier_lead, 0.18),
            minor_vs_superior=dom_minor_vs_sup,
            shootout_env=shootout_env,
            deep_rout_stage4=bool(true_deep_rout_board and can_project_2plus_margin),
            low_ceiling_pace=low_ceiling_pace,
        )
        opp_goals = _derive_sword_vs_shield_team_goals(
            opp_p, dom_p,
            is_leading_side=False,
            class_lead=-dom_tier_lead,
            minor_vs_superior=opp_minor_vs_sup,
            shootout_env=shootout_env,
            deep_rout_stage4=False,
            low_ceiling_pace=low_ceiling_pace,
        )

        # Enforce causal margin consistency
        if not can_project_2plus_margin:
            # 1-goal victory grain (`1:0`, `2:1`, `3:2`)
            if shootout_env and opp_p["scoring_resistance"] and not opp_p["toothless_attack"]:
                dom_goals, opp_goals = 3, 2
            elif opp_goals >= 1 or (opp_p["scoring_resistance"] and not opp_p["toothless_attack"] and not dom_p["solid_defense"]):
                dom_goals, opp_goals = 2, 1
            else:
                dom_goals, opp_goals = 1, 0
        else:
            # Ensure genuine 2+ goal margin ONLY when Sword vs Shield actually opened a 2+ goal gap
            sot_gap = (dom_p["sot_for"] - opp_p["sot_for"]) if (dom_p["sot_for"] is not None and opp_p["sot_for"] is not None) else None
            box_gap = (dom_p["inside_for"] - opp_p["inside_for"]) if (dom_p["inside_for"] is not None and opp_p["inside_for"] is not None) else None
            bilateral_2goal_proof = bool(
                opp_p["leaking_defense"]
                or opp_p["toothless_attack"]
                or opp_p["lineup_compromised"]
                or opp_minor_vs_sup
                or dom_tier_lead >= 0.16
                or (dom_p["clinical_box_finisher"] and opp_p["box_collapse_exposed"])
                or (sharp_margin_support and ((sot_gap is not None and sot_gap >= 1.4) or (box_gap is not None and box_gap >= 2.5)))
            )
            if not bilateral_2goal_proof:
                if opp_goals >= 1:
                    dom_goals, opp_goals = 2, 1
                else:
                    dom_goals, opp_goals = 1, 0
            else:
                if dom_goals - opp_goals < 2:
                    # Default 2-goal victory in real football is `2:0` when defense holds / opponent lacks explosive punch;
                    # `3:1` ONLY when dom truly has 3-goal firepower AND opponent breaches defense!
                    if opp_goals >= 1 and (dom_p["explosive_firepower"] or (dom_p["dominant_firepower"] and opp_p["leaking_defense"] and not dom_p["solid_defense"])):
                        dom_goals, opp_goals = 3, 1
                    else:
                        dom_goals, opp_goals = 2, 0

        hg_final = dom_goals if dom_side == "home" else opp_goals
        ag_final = opp_goals if dom_side == "home" else dom_goals
        expected_score = f"{hg_final}:{ag_final}"
        margin_final = abs(hg_final - ag_final)

        if margin_final >= 3 or (true_deep_rout_board and margin_final >= 2 and max(hg_final, ag_final) >= 3):
            score_grain = "BLOWOUT_ROUT"
        elif margin_final == 2:
            score_grain = "CLEAN_2GOAL_WIN" if min(hg_final, ag_final) == 0 else "FIREPOWER_2GOAL_WIN"
        else:
            score_grain = "HIGH_SCORING_1GOAL_WIN" if (hg_final + ag_final >= 5 or (hg_final + ag_final >= 3 and shootout_env)) else "CONTESTED_1GOAL_WIN"

    hg_exp, ag_exp = [int(x) for x in expected_score.split(":")]
    tot_goals_exp = hg_exp + ag_exp

    # Pure ground-truth Under lock verification (NEVER true when an active attack faces a leaking defense!)
    defense_leak_clash = bool(
        (hp["leaking_defense"] and not ap["toothless_attack"])
        or (ap["leaking_defense"] and not hp["toothless_attack"])
        or hp["xga_keeper_bailout_fragile"]
        or ap["xga_keeper_bailout_fragile"]
        or ((hp["discipline_card_risk"] or ap["discipline_card_risk"]) and bool(env.get("strict_referee")))
    )
    true_under_lock = bool(
        tot_goals_exp <= 2
        and not shootout_env
        and not defense_leak_clash
        and ov["tot_steam"] != "over"
    )
    totals_lean = "over" if (tot_goals_exp >= 3 or shootout_env) else "under"

    return {
        "home": home,
        "away": away,
        "league": league,
        "comp_cat": comp_cat,
        "hp": hp,
        "ap": ap,
        "ov": ov,
        "h2h": h2h,
        "env": env,
        "is_cup_intl": is_cup_intl,
        "tier_gap": eff_tier_gap,
        "raw_tier_gap": raw_tier_gap,
        "top_flight_peer_clash": top_flight_peer_clash,
        "home_minor_vs_superior": home_minor_vs_superior,
        "away_minor_vs_superior": away_minor_vs_superior,
        "ov_split_team_conflict": ov_split_team_conflict,
        "is_tight_board": is_tight_board,
        "is_overwhelming_giant": is_overwhelming_giant,
        "home_counter_ambush": home_counter_ambush,
        "away_counter_ambush": away_counter_ambush,
        "dog_counter_ambush": dog_counter_ambush,
        "shootout_env": shootout_env,
        "true_under_lock": true_under_lock,
        "defense_leak_clash": defense_leak_clash,
        "both_genuinely_rotated": both_genuinely_rotated,
        "balance_lean_side": balance_lean_side,
        "board": board,
        "fav_side": fav_side,
        "dog_side": dog_side,
        "dom_side": dom_side,
        "score_grain": score_grain,
        "totals_lean": totals_lean,
        "trap_signals": trap_signals,
        "domain_badges": domain_badges[:5],
        "lambda_home": float(hg_exp),
        "mu_away": float(ag_exp),
        "summary": {
            "expected_score": expected_score,
            "score_grain": score_grain,
        },
    }


# ---------------------------------------------------------------------------
# 4. Pure Causal Option Selectors (ZERO Low-Odds Chasing) & Narrative Builder
# ---------------------------------------------------------------------------
def _opt_1x2(options: Sequence[Dict[str, Any]], side: str) -> Optional[Dict[str, Any]]:
    for o in options:
        if o.get("market_key") == "1x2" and o.get("selection_side") == side:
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
) -> Optional[Dict[str, Any]]:
    """Select genuine `2.5` (`2.0~2.5`) main goal line ONLY (never flights to `3.5/4.5 언더` or `1.5 오버`)."""
    cands = [
        o for o in options
        if o.get("market_key") == "totals"
        and o.get("selection_side") == direction
        and 2.0 <= _fn(o.get("line"), 0.0) <= 2.55
    ]
    if not cands:
        return None
    cands.sort(key=lambda x: abs(_fn(x.get("line"), 2.5) - 2.5))
    return cands[0]


def _is_contested_battle_board(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    dom_side: str,
) -> bool:
    """Identify contested peer battlegrounds where Draw/Resistance is heavily in play."""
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


def _opt_plus_shield(options: Sequence[Dict[str, Any]], team_side: str) -> Optional[Dict[str, Any]]:
    """Select genuine defensive `+1` (`+0.5`~`+1.5`) plus-handicap shield covering Win + Draw.

    - Rejects auxiliary `+1` reverse handicaps on clear 1X2 favorites (`1.08~1.70배`).
    - ZERO `od > min(opp_minus_odds) + 0.15` odds-gap drop filter: never abandons a logical `+1 플핸`
      just because its odds are attractive!
    """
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
        if od <= 1.0:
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
) -> Optional[Dict[str, Any]]:
    primary = _opt_plus_shield(options, lean_side)
    if primary is not None:
        return primary
    alt_side = _opp_side(lean_side)
    lead_p = hp if lean_side == "home" else ap
    alt_p = hp if alt_side == "home" else ap
    if not (alt_p["lineup_compromised"] and not lead_p["lineup_compromised"]):
        return _opt_plus_shield(options, alt_side)
    return None


def _opt_minus_handicap(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    *,
    prefer_deep: bool,
) -> Optional[Dict[str, Any]]:
    """Select minus-handicap line matching proven goal-margin grain (`-1/-1.5` or `-2/-3.5` on verified deep routs)."""
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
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
        cands.sort(key=lambda x: (0 if 1.5 < abs(_fn(x.get("line"))) <= 3.5 else 1, abs(abs(_fn(x.get("line"))) - 2.0)))
    else:
        cands.sort(key=lambda x: abs(_fn(x.get("line"))))
    return cands[0]


def _opt_main_totals(
    options: Sequence[Dict[str, Any]],
    direction: str,
    main_line: float,
) -> Optional[Dict[str, Any]]:
    cands = [
        o for o in options
        if o.get("market_key") == "totals"
        and o.get("selection_side") == direction
        and 2.0 <= _fn(o.get("line"), 0.0) <= 3.5
    ]
    if not cands:
        cands = [o for o in options if o.get("market_key") == "totals" and o.get("selection_side") == direction]
    if not cands:
        return None
    cands.sort(key=lambda x: (abs(_fn(x.get("line"), 2.5) - main_line), abs(_fn(x.get("line"), 2.5) - 2.5)))
    return cands[0]


def _verify_badge_score_consistency(base_score: str, picked_opt: Dict[str, Any], dom_side: str) -> str:
    """Safety invariant guard (Rule 4.5): picks are already chosen FROM `base_score`, so `base_score` stays intact unless an edge fallback occurred."""
    parts = [int(x) for x in base_score.split(":")]
    hg, ag = parts[0], parts[1]
    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    ln = _fn(picked_opt.get("line"), 0.0)

    if mk == "totals":
        if sd == "over" and (hg + ag) <= ln:
            need = int(math.floor(ln)) + 1
            if dom_side == "home":
                hg, ag = max(2, need - 1), max(1, need - max(2, need - 1))
            elif dom_side == "away":
                ag, hg = max(2, need - 1), max(1, need - max(2, need - 1))
            else:
                hg = ag = max(2, (need + 1) // 2)
        elif sd == "under" and (hg + ag) >= ln:
            max_g = max(0, int(math.ceil(ln)) - 1)
            if max_g <= 1:
                hg, ag = (1, 0) if dom_side == "home" else ((0, 1) if dom_side == "away" else (0, 0))
            elif dom_side == "home":
                hg, ag = (2, 0) if (hg - ag) >= 2 else (1, 0)
            elif dom_side == "away":
                hg, ag = (0, 2) if (ag - hg) >= 2 else (0, 1)
            else:
                hg, ag = (1, 1)
    elif mk == "1x2":
        if sd == "home" and hg <= ag:
            hg = ag + 1
        elif sd == "away" and ag <= hg:
            ag = hg + 1
        elif sd == "draw" and hg != ag:
            hg = ag = max(0, min(hg, ag))
    elif mk == "handicap":
        diff_after = (hg + ln) - ag
        if sd == "home" and diff_after <= 0:
            req_margin = int(math.floor(-ln)) + 1 if ln < 0 else 0
            if req_margin >= 2:
                hg = max(hg, ag + req_margin)
            else:
                hg = ag = max(1, min(hg, ag))
        elif sd == "away" and diff_after >= 0:
            req_margin = int(math.floor(ln)) + 1 if ln > 0 else 0
            if req_margin >= 2:
                ag = max(ag, hg + req_margin)
            else:
                hg = ag = max(1, min(hg, ag))

    return f"{hg}:{ag}"


def _compose_causal_reason_ko(
    synth: Dict[str, Any],
    picked_opt: Dict[str, Any],
    aligned_score: str,
    *,
    is_manager: bool,
) -> str:
    """Compose clean, non-repetitive, single-direction Korean football explanation using full ground-truth evidence."""
    home = synth["home"]
    away = synth["away"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    h2h = synth["h2h"]
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    traps = synth["trap_signals"]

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
        elif dog_p["body_block_wall"] and dog_p["blocked_shots"] is not None:
            clauses.append(f"{dog_nm} 경기당 육탄 블록 {dog_p['blocked_shots']:.1f}회·{dog_p['v_ga']:.2f}실점 방패와 반격 저항 유지")
        elif dog_p["solid_defense"]:
            clauses.append(f"{dog_nm} 경기당 {dog_p['v_ga']:.2f}실점 억제력과 반격 저항 유지")
        elif dog_p["scoring_resistance"]:
            clauses.append(f"{dog_nm} 평균 {dog_p['eff_attack_gf']:.2f}득점 반격 화력 유지")
        if (dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side) and not synth.get("ov_split_team_conflict"):
            clauses.append(f"해외 오즈메이커 배당·핸디 흐름도 {dog_nm} 방향 지지 일치")
        if mk == "handicap":
            clauses.append(f"{fav_nm} 다득점 이탈을 제어하며 승·무 동시 방어하는 {aligned_score} 저항 결로 [{lbl} ({odd_txt})] 직결")
        elif sd == "draw":
            clauses.append(f"{fav_nm} 공세를 상쇄하는 {aligned_score} 저항 균형 결로 [{lbl} ({odd_txt})] 직결")
        else:
            clauses.append(f"프로토 플핸 방어를 넘어 {fav_nm} 후반 뒷공간 균열을 직접 타격하는 {aligned_score} 역습 결로 [{lbl} ({odd_txt})] 승부처 직결")

    elif grain in ("TIGHT_DEADLOCK_DRAW", "BALANCED_CONTEST"):
        clauses.append(f"{home}(득점 {hp['v_gf']:.2f}·실점 {hp['v_ga']:.2f})과 {away}(득점 {ap['v_gf']:.2f}·실점 {ap['v_ga']:.2f})의 팽팽한 접전 균형")
        if synth.get("both_genuinely_rotated"):
            clauses.append("양 팀 선발 로테이션 가동으로 수비 간격 변동성이 열린 공방 흐름")
        elif grain == "TIGHT_DEADLOCK_DRAW" and (
            hp["style_low_block"] or ap["style_low_block"] or hp["box_fortress"] or ap["box_fortress"] or (hp["solid_defense"] and ap["solid_defense"])
        ):
            clauses.append("양 팀 밀집 수비블록과 육탄 방어·선방 제어로 박스 안 결정적 타격이 상쇄되는 잠그기 상성")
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
        opp_minor_vs_sup = synth.get("away_minor_vs_superior") if dom_side == "home" else synth.get("home_minor_vs_superior")
        dom_counter_win = bool(
            (dom_side == "home" and synth.get("home_counter_ambush"))
            or (dom_side == "away" and synth.get("away_counter_ambush"))
        )

        both_sot_known = bool(dom_p["sot_for"] is not None and opp_p["sot_for"] is not None)
        dom_sot_leads = bool(both_sot_known and (dom_p["sot_for"] or 0.0) >= (opp_p["sot_for"] or 0.0))
        dom_box_leads = bool(
            dom_p["inside_for"] is not None
            and (opp_p["inside_for"] is None or dom_p["inside_for"] >= opp_p["inside_for"])
        )

        if dom_tier_lead >= 0.15 or opp_minor_vs_sup:
            clauses.append(f"{dom_nm} 상위 리그·스쿼드 체급 우위와 {venue_word} 경기 주도권 장악")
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
        elif dom_p["tactical_shift_note"] and dom_p["shift_gf_delta"] >= 0.3 and dom_p["shift_ga_delta"] <= 0.3:
            clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 공격 상승세 반영")
        elif dom_p["tactical_shift_note"] and dom_p["shift_ga_delta"] <= -0.4:
            clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 수비 안정화 반영")
        elif dom_p["set_piece_siege"] and dom_p["corners_for"] is not None and opp_p["set_piece_vulnerable"]:
            clauses.append(f"{dom_nm} 경기당 코너킥 {dom_p['corners_for']:.1f}개 세트피스 공략 우위")
        elif h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
            clauses.append(f"직전 맞대결({h2h['last_score_for_current_pair']}) 상성 우위 지속")

        if opp_p["heavy_rotation"] or opp_p["moderate_rotation"]:
            r_why = f"({opp_p['rotation_reason_ko']})" if opp_p["rotation_reason_ko"] else ""
            clauses.append(f"{opp_nm} 선발 {opp_p['rotation_count']}명 교체{r_why}에 따른 수비 조직력 균열")
        elif opp_p["tactical_shift_note"] and opp_p["shift_ga_delta"] >= 0.4 and opp_p["leaking_defense"]:
            clauses.append(f"{opp_nm} {opp_p['tactical_shift_note']} 수비 불안 및 멀티실점 균열 노출")
        elif opp_p["leaking_defense"]:
            card_txt = "·퇴장 징계 불안" if opp_p["discipline_card_risk"] else ""
            clauses.append(f"{opp_nm} 경기당 {opp_p['eff_def_ga']:.2f}실점 허용{card_txt} 및 멀티실점 수비 균열 노출")
        elif opp_p["toothless_attack"]:
            clauses.append(f"{opp_nm} 평균 {opp_p['eff_attack_gf']:.2f}득점 빈공으로 반격 동력 제한")
        elif opp_p["single_goal_concede_habit"] and opp_p["scoring_resistance"] and (int(aligned_score.split(":")[1 if dom_side == "home" else 0]) >= 1):
            clauses.append(f"{opp_nm} 연속 실점 흐름이나 대량 실점 없이 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항 유지")
        elif opp_p["scoring_resistance"] and (int(aligned_score.split(":")[1 if dom_side == "home" else 0]) >= 1):
            if grain in ("FIREPOWER_2GOAL_WIN", "BLOWOUT_ROUT"):
                clauses.append(f"{opp_nm} 만회골 저항 여지가 있으나 {dom_nm} 박스 타격 화력이 수비벽을 2골 차 이상 압도")
            else:
                clauses.append(f"{opp_nm} 역시 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 승부 구도")
        elif int(aligned_score.split(":")[1 if dom_side == "home" else 0]) == 0 and dom_p["solid_defense"]:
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
                clauses.append(f"팽팽한 경합 속 양 팀 창과 수비 균열이 맞부딪히는 {aligned_score} 공방 결 [{lbl} ({odd_txt})] 정석 직결")
        elif grain == "BLOWOUT_ROUT":
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 일반 단통을 넘어 핸디캡 기준점과 화력 격차가 일치하는 {aligned_score} 대승 결로 [{lbl} ({odd_txt})] 승부처 직격")
            else:
                clauses.append(f"확실한 {aligned_score} 대승 결에서 가장 순리대로 적중하는 [{lbl} ({odd_txt})] 정석 직결")
        elif grain in ("CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN"):
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 일반 단통을 넘어 창·방패 격차로 2골 차 이상 벌리는 {aligned_score} 완승 결로 [{lbl} ({odd_txt})] 승부처 직결")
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
            "match_id": mid,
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
            "gate_reason": str(dossier.get("data_reason") or "양 팀 최근 전적·실전 스탯 수집 대기 중입니다."),
            "board": board,
            "synth": {},
            "proto_pick": None,
            "manager_candidate": None,
            "top3_candidate": None,
        }

    if not board.get("has_1x2") or not options:
        return {
            "match_id": mid,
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
            "gate_reason": "베트맨 일반 승·무·패 본체 배당 오픈 대기 중입니다 (본체 배당 누락 상태 픽 산출 차단).",
            "board": board,
            "synth": {},
            "proto_pick": None,
            "manager_candidate": None,
            "top3_candidate": None,
        }

    hrs_to_ko = ((float(kts) - ref_now) / 3600.0) if kts is not None else 6.0
    if not board.get("has_handicap") and not board.get("has_totals") and hrs_to_ko > 3.0:
        gate_state = "T3H_1X2_ONLY"
    else:
        gate_state = "READY"

    synth = _synthesize_5step_match(home, away, league, dossier, board)
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    main_tline = _fn(board.get("main_totals_line"), 2.5)
    tot_lean = synth["totals_lean"]
    base_exp_score = synth["summary"]["expected_score"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    both_shots_ok = bool(dossier.get("both_shots_observed"))
    true_under_lock = bool(synth.get("true_under_lock"))
    dom_is_1x2_underdog = _is_board_1x2_underdog(options, dom_side)

    # -----------------------------------------------------------------------
    # 1) Proto LIVE Pick (`proto_opt`): Pure Ground-Up Score -> Easiest Natural Target (ZERO Low-Odds Chasing!)
    #    - 2+ goal wins & clear favorite 1-goal wins: straight `일반 승·패`!
    #    - Contested battlegrounds:
    #      * Open `+1 플핸` shield on `dom_side` (covers Win + Draw across all scores), OR
    #      * Genuine `2.5 언더` ONLY when `true_under_lock` holds (`expected_score <= 2` goals AND zero active defense leak), OR
    #      * Genuine `2.5 오버` ONLY when `expected_score >= 3` goals AND `both_shots_observed` is True!
    # -----------------------------------------------------------------------
    contested_battle = _is_contested_battle_board(synth, options, dom_side)
    u25_opt = _opt_primary_25_totals(options, "under")
    o25_opt = _opt_primary_25_totals(options, "over")
    base_hg, base_ag = [int(x) for x in base_exp_score.split(":")]
    base_tot_goals = base_hg + base_ag

    is_knockout_cup_or_po = bool(
        synth.get("comp_cat") == "DOMESTIC_CUP"
        or "FA컵" in league
        or "국왕컵" in league
        or "승강" in league
        or "PO" in league.upper()
    )

    proto_opt: Optional[Dict[str, Any]] = None
    if grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN") and dom_side in ("home", "away"):
        if contested_battle and grain != "BLOWOUT_ROUT":
            dom_shield = _opt_plus_shield(options, dom_side)
            if dom_shield is not None:
                proto_opt = dom_shield
            elif base_tot_goals >= 3 and both_shots_ok and o25_opt is not None and ov["tot_steam"] != "under":
                proto_opt = o25_opt
            else:
                proto_opt = _opt_1x2(options, dom_side)
        else:
            proto_opt = _opt_1x2(options, dom_side)
            if proto_opt is None:
                proto_opt = _opt_minus_handicap(options, dom_side, prefer_deep=False)
            if proto_opt is None and both_shots_ok:
                proto_opt = _opt_main_totals(options, tot_lean, main_tline)

    elif grain in ("CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN") and dom_side in ("home", "away"):
        if not contested_battle:
            proto_opt = _opt_1x2(options, dom_side) or _opt_plus_shield(options, dom_side)
        else:
            dom_shield = _opt_plus_shield(options, dom_side)
            under_25_verified = bool(
                u25_opt is not None
                and true_under_lock
                and grain != "HIGH_SCORING_1GOAL_WIN"
                and base_tot_goals <= 2
            )
            over_25_verified = bool(
                o25_opt is not None
                and both_shots_ok
                and base_tot_goals >= 3
                and ov["tot_steam"] != "under"
            )
            if dom_shield is not None:
                # Underdog `+1 플핸` covers both Win (`1:0 / 2:1`) AND Draw (`0:0 / 1:1 / 2:2`) without breaking on 3-goal games!
                proto_opt = dom_shield
            elif under_25_verified:
                proto_opt = u25_opt
            elif over_25_verified:
                proto_opt = o25_opt
            else:
                proto_opt = _opt_1x2(options, dom_side)

    elif grain == "FAV_BUBBLE_DIRECT_UPSET" and dom_side in ("home", "away"):
        proto_opt = (
            _opt_plus_shield(options, dom_side)
            or (u25_opt if (true_under_lock and base_tot_goals <= 2) else None)
            or (o25_opt if (both_shots_ok and base_tot_goals >= 3 and ov["tot_steam"] != "under") else None)
            or _opt_1x2(options, dom_side)
        )

    elif grain == "FAV_BUBBLE_PLUS_SHIELD" and dom_side in ("home", "away"):
        proto_opt = (
            _opt_plus_shield(options, dom_side)
            or (u25_opt if (true_under_lock and base_tot_goals <= 2) else None)
            or (o25_opt if (both_shots_ok and base_tot_goals >= 4) else None)
            or _opt_1x2(options, "draw")
        )

    elif grain == "BALANCED_CONTEST":
        lean_sd = synth["balance_lean_side"]
        lean_shield = _opt_plus_shield(options, lean_sd)
        any_shield = _opt_best_plus_shield_for_balance(options, lean_sd, hp, ap)
        strict_balance_under = bool(
            u25_opt is not None
            and true_under_lock
            and hp["eff_def_ga"] <= 1.28
            and ap["eff_def_ga"] <= 1.28
            and (
                ov["tot_steam"] == "under"
                or is_knockout_cup_or_po
                or ((hp["solid_defense"] or hp["style_low_block"] or hp["box_fortress"]) and (ap["solid_defense"] or ap["style_low_block"] or ap["box_fortress"]))
            )
        )
        if base_tot_goals >= 4 and both_shots_ok and o25_opt is not None:
            proto_opt = o25_opt
        elif strict_balance_under:
            proto_opt = u25_opt
        elif lean_shield is not None:
            proto_opt = lean_shield
        elif both_shots_ok and o25_opt is not None and (ov["tot_steam"] == "over" or synth.get("defense_leak_clash")):
            proto_opt = o25_opt
        elif any_shield is not None:
            proto_opt = any_shield
        elif u25_opt is not None and true_under_lock:
            proto_opt = u25_opt
        else:
            proto_opt = _opt_1x2(options, "draw") or _opt_1x2(options, lean_sd)

    elif grain == "TIGHT_DEADLOCK_DRAW":
        shield_opt = _opt_best_plus_shield_for_balance(options, synth["balance_lean_side"], hp, ap)
        proto_opt = (u25_opt if true_under_lock else None) or shield_opt or _opt_1x2(options, "draw")

    if proto_opt is None:
        proto_opt = _opt_1x2(options, dom_side if dom_side in ("home", "away") else "home") or options[0]

    aligned_proto_score = _verify_badge_score_consistency(base_exp_score, proto_opt, dom_side)
    synth["summary"]["expected_score"] = aligned_proto_score
    proto_reason = _compose_causal_reason_ko(synth, proto_opt, aligned_proto_score, is_manager=False)
    proto_badge = f"유력결 {aligned_proto_score}"

    proto_pick_obj = {
        "raw_pick": proto_opt["raw_pick"],
        "label": proto_opt["raw_pick"],
        "decimal_odds": proto_opt["decimal_odds"],
        "market_key": proto_opt["market_key"],
        "selection_side": proto_opt["selection_side"],
        "line": proto_opt.get("line"),
        "expected_score": aligned_proto_score,
        "reason_ko": proto_reason,
        "stat_badge": proto_badge,
        "score_grain": grain,
    }

    # -----------------------------------------------------------------------
    # 2) Manager Investment Pick (`mgr_candidate`): Conviction-First 4-Stage Pure Causal Selection
    #    - ZERO low-odds minus-handicap ranking privilege (`my_od <= min(opp_odds)` DELETED!)
    #    - ZERO shallow low-merit `-1` chalk compromises on `-2`-open heavy favorites!
    #    - Ranked strictly by 4-Stage Causal Convergence across Pillar ① (decisive `일반 승·패 단통` & `일반 역배`),
    #      Pillar ② (verified 2-goal `-1 마핸` & deep `3:0+` `-2/-3.5 마핸`), and Pillar ③ (dual fortress `일반 무승부`).
    # -----------------------------------------------------------------------
    mgr_opt: Optional[Dict[str, Any]] = None
    mgr_role_ko = ""
    mgr_pillar = 0
    is_passive_chalk_minus1 = False
    mgr_triggers: List[str] = [
        f"{b['label']}:{b['detail']}" for b in synth["domain_badges"] if isinstance(b, dict)
    ]

    dom_p = hp if dom_side == "home" else ap
    opp_p = ap if dom_side == "home" else hp
    regime = str(board.get("regime") or "")
    minus1_odd, plus1_odd = _inspect_board_minus1_polarity(options, dom_side)
    minus2_odd, plus2_odd = _inspect_board_minus2_polarity(options, dom_side)
    dom_counter_win = bool(
        (dom_side == "home" and synth.get("home_counter_ambush"))
        or (dom_side == "away" and synth.get("away_counter_ambush"))
    )

    h2h_obj = synth.get("h2h") or {}
    h2h_tot_m = _i(h2h_obj.get("total"), 0)
    h2h_dom_for_side = bool(
        h2h_tot_m >= 4
        and (
            (dom_side == "home" and _i(h2h_obj.get("home_wins"), 0) >= _i(h2h_obj.get("away_wins"), 0) + 3)
            or (dom_side == "away" and _i(h2h_obj.get("away_wins"), 0) >= _i(h2h_obj.get("home_wins"), 0) + 3)
        )
    )
    h2h_2plus_for_side = bool(
        (dom_side == "home" and _i(h2h_obj.get("home_2plus_wins"), 0) >= 2)
        or (dom_side == "away" and _i(h2h_obj.get("away_2plus_wins"), 0) >= 2)
    )

    board_backs_minus2 = bool(minus2_odd is not None and plus2_odd is not None and minus2_odd <= plus2_odd)
    eh_deep_line = -2.0 if dom_side == "home" else 2.0
    ov_backs_minus2 = bool(
        _fn((ov["eh_drop"].get(eh_deep_line) or {}).get(dom_side), 0.0) > 0.0
        or (ov["ah_line"] is not None and ((dom_side == "home" and ov["ah_line"] <= -1.75) or (dom_side == "away" and ov["ah_line"] >= 1.75)))
    )
    max_tline_open = _fn(board.get("max_totals_line"), 0.0)
    deep_minus_board_open = regime in ("DEEP_HOME_MINUS_OPEN", "DEEP_AWAY_MINUS_OPEN")

    low_ceiling_management_chalk = bool(
        deep_minus_board_open
        and not board_backs_minus2
        and not ov_backs_minus2
        and 0.0 < max_tline_open < 3.0
        and not dom_p["explosive_firepower"]
    )

    exp_margin = abs(base_hg - base_ag)

    if grain == "BLOWOUT_ROUT" and dom_side in ("home", "away") and exp_margin >= 2:
        deep_rout_verified = bool(
            deep_minus_board_open
            and exp_margin >= 3
            and not dom_p["lineup_compromised"]
            and (
                (board_backs_minus2 and (dom_p["dominant_firepower"] or opp_p["toothless_attack"] or opp_p["leaking_defense"]))
                or (ov_backs_minus2 and (dom_p["explosive_firepower"] or dom_p["dominant_firepower"]) and (opp_p["toothless_attack"] or opp_p["leaking_defense"]))
                or (minus1_odd is None and dom_p["dominant_firepower"])
            )
        )
        if deep_rout_verified:
            mgr_opt = _opt_minus_handicap(options, dom_side, prefer_deep=True)
            if mgr_opt is not None:
                mgr_role_ko = "다중 마핸 기준점 일치 다득점 대승 마핸"
                mgr_pillar = 2
        elif not low_ceiling_management_chalk:
            # Rule 5.1: On heavy chalks where `-2` is open (`DEEP_MINUS_OPEN`), DO NOT settle for a shallow
            # low-merit `-1` compromise unless ALL 4 causal stages (including live overseas AH/EH sharp steam or opponent heavy rotation) actively back a rout!
            sharp_or_rot_catalyst = bool(
                dom_side in ov["ah_steam_sides"]
                or ov["ah_line_deepened_side"] == dom_side
                or opp_p["heavy_rotation"]
                or (dom_p["explosive_firepower"] and opp_p["severe_def_collapse"])
            )
            if not deep_minus_board_open or sharp_or_rot_catalyst:
                mgr_opt = _opt_minus_handicap(options, dom_side, prefer_deep=False)
                if mgr_opt is not None:
                    mgr_role_ko = "체급·화력 압도 다득점 마핸"
                    mgr_pillar = 2
                    is_passive_chalk_minus1 = bool(deep_minus_board_open and not (dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side))

    elif grain in ("CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN") and dom_side in ("home", "away") and exp_margin >= 2:
        if contested_battle and proto_opt.get("market_key") != "1x2":
            mgr_opt = _opt_1x2(options, dom_side)
            if mgr_opt is not None:
                mgr_role_ko = "후반 역습 상성·실전 우위 역배 단통" if dom_is_1x2_underdog else "경합 판 실전 주도·단통 승부처"
                mgr_pillar = 1
        elif not contested_battle and not low_ceiling_management_chalk and not deep_minus_board_open:
            mgr_opt = _opt_minus_handicap(options, dom_side, prefer_deep=False)
            if mgr_opt is not None:
                mgr_role_ko = "화력·박스 타격 2골차 완승 마핸" if grain == "FIREPOWER_2GOAL_WIN" else "무실점 제어 2골차 완승 마핸"
                mgr_pillar = 2

    elif grain in ("FAV_BUBBLE_DIRECT_UPSET", "CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN") and dom_side in ("home", "away"):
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

        if grain == "FAV_BUBBLE_DIRECT_UPSET":
            if (
                not dom_p["lineup_compromised"]
                and (dom_p["second_half_counter_dagger"] or dom_p["style_clinical_counter"] or dom_p["steady_attack"] or dom_p["dominant_firepower"])
                and (opp_p["leaking_defense"] or opp_p["lineup_compromised"] or dom_counter_win)
                and (dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side or synth["fav_side"] in ov["reverse_sides"])
            ):
                mgr_opt = _opt_1x2(options, dom_side)
                mgr_role_ko = "정배 균열·후반 역습 타격 역배 단통"
                mgr_pillar = 1

        elif contested_battle:
            has_pitch_superiority = bool(
                dom_counter_win
                or opp_p["lineup_compromised"]
                or (dom_p["clinical_box_finisher"] and (opp_p["box_collapse_exposed"] or opp_p["leaking_defense"]))
                or (dom_p["dominant_firepower"] and opp_p["leaking_defense"])
                or (shots_outrank_opp and (box_outrank_opp or attack_gd_outrank_opp))
            )
            has_causal_confirmation = bool(
                dom_side in ov["steam_sides"]
                or dom_side in ov["ah_steam_sides"]
                or ov["ah_line_deepened_side"] == dom_side
                or dom_counter_win
                or opp_p["lineup_compromised"]
                or (dom_p["high_urgency"] and not opp_p["high_urgency"])
                or h2h_dom_for_side
                or (shots_outrank_opp and box_outrank_opp and attack_gd_outrank_opp)
            )
            low_event_1goal_safe = bool(
                base_tot_goals >= 3
                or (
                    (dom_p["solid_defense"] or dom_p["box_fortress"] or dom_p["body_block_wall"])
                    and (
                        dom_counter_win
                        or opp_p["lineup_compromised"]
                        or ((dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side) and (dom_p["clinical_box_finisher"] or opp_p["leaking_defense"]))
                    )
                )
            )
            no_fav_trap = bool(not synth["trap_signals"] or dom_is_1x2_underdog)
            if (
                both_shots_ok
                and not dom_p["lineup_compromised"]
                and not dom_p["toothless_attack"]
                and no_fav_trap
                and "draw" not in ov["steam_sides"]
                and has_pitch_superiority
                and has_causal_confirmation
                and low_event_1goal_safe
            ):
                mgr_opt = _opt_1x2(options, dom_side)
                mgr_role_ko = (
                    "후반 역습 상성·실전 우위 역배 단통"
                    if dom_is_1x2_underdog
                    else "경합 판 실전 주도·단통 승부처"
                )
                mgr_pillar = 1

    elif grain == "TIGHT_DEADLOCK_DRAW":
        dual_fortress_deadlock = bool(
            both_shots_ok
            and (hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
            and (ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
            and (hp["toothless_attack"] or ap["toothless_attack"] or (hp["box_fortress"] and ap["box_fortress"]))
            and (
                "draw" in ov["steam_sides"]
                or ov["tot_steam"] == "under"
                or (not ov["steam_sides"] and board.get("tot_lean") == "under")
            )
            and proto_opt.get("raw_pick") != "일반 무"
        )
        if dual_fortress_deadlock:
            mgr_opt = _opt_1x2(options, "draw")
            if mgr_opt is not None:
                mgr_role_ko = "수비블록·선방 상쇄 무승부 승부처"
                mgr_pillar = 3

    # Strict Non-Overlap & Menu Identity Guardrails (Rule 5.1)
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

    mgr_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None and (kts is None or float(kts) > ref_now):
        market_conflict = bool(
            (dom_side in ("home", "away") and dom_side in ov["reverse_sides"])
            or (grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN") and bool(synth["trap_signals"]))
        )

        if not market_conflict:
            mgr_score = _verify_badge_score_consistency(base_exp_score, mgr_opt, dom_side)
            mgr_reason = _compose_causal_reason_ko(synth, mgr_opt, mgr_score, is_manager=True)

            # 4-Stage Independent Causal Domain Verification (ZERO low-odds handicap privilege!)
            xi_verified = bool(hp["confirmed_xi"] and ap["confirmed_xi"])
            xi_partial = bool(hp["confirmed_xi"] or ap["confirmed_xi"])

            eh_picked_line = _fn(mgr_opt.get("line"), 0.0) if mgr_opt.get("market_key") == "handicap" else 0.0
            eh_line_steaming = bool(
                eh_picked_line != 0.0
                and dom_side in ("home", "away")
                and _fn((ov["eh_drop"].get(eh_picked_line) or {}).get(dom_side), 0.0) > 0.0
            )

            # Domain 1: Context / Urgency / Schedule / Short-Term Momentum / H2H
            if mgr_opt.get("selection_side") == "draw":
                d1_context = bool(
                    _i(h2h_obj.get("draws"), 0) >= 2
                    or (not hp["high_urgency"] and not ap["high_urgency"])
                    or bool(synth["env"].get("bad_weather"))
                )
            else:
                d1_context = bool(
                    (dom_p["high_urgency"] and not opp_p["high_urgency"])
                    or ((opp_p["short_rest"] or opp_p["schedule_squeeze"]) and not dom_p["short_rest"])
                    or dom_p["recent_attack_surge"]
                    or opp_p["recent_def_collapse_3"]
                    or h2h_dom_for_side
                    or h2h_2plus_for_side
                )

            # Domain 2: Lineup Readiness / Striker Active / Opponent Rotation / Tactical Matchup
            if mgr_opt.get("selection_side") == "draw":
                d2_tactics = bool((hp["is_compact_block_shape"] or hp["style_low_block"]) and (ap["is_compact_block_shape"] or ap["style_low_block"]))
            else:
                d2_tactics = bool(
                    dom_counter_win
                    or opp_p["lineup_compromised"]
                    or opp_p["heavy_rotation"]
                    or opp_p["moderate_rotation"]
                    or opp_p["ace_missing"]
                    or dom_p["ace_confirmed_active"]
                    or (dom_p["formation_changed"] and dom_p["shift_gf_delta"] >= 0.3)
                    or (dom_p["set_piece_siege"] and opp_p["set_piece_vulnerable"])
                )

            # Domain 3: Bilateral Sword vs Shield Pitch Superiority
            if mgr_opt.get("selection_side") == "draw":
                d3_sword_shield = bool(both_shots_ok and hp["box_fortress"] and ap["box_fortress"])
            else:
                sot_leads = bool(dom_p["sot_for"] is not None and opp_p["sot_for"] is not None and dom_p["sot_for"] > opp_p["sot_for"])
                box_leads = bool(dom_p["inside_for"] is not None and opp_p["inside_for"] is not None and dom_p["inside_for"] > opp_p["inside_for"])
                d3_sword_shield = bool(
                    both_shots_ok
                    and (
                        (sot_leads and box_leads)
                        or dom_p["clinical_box_finisher"]
                        or dom_p["xg_backed_attack"]
                    )
                    and (
                        opp_p["leaking_defense"]
                        or opp_p["box_collapse_exposed"]
                        or opp_p["xga_leaking_confirm"]
                        or (mgr_pillar == 2 and opp_p["toothless_attack"] and dom_p["solid_defense"])
                    )
                )

            # Domain 4: Overseas Sharp Flow Alignment (1X2 / AH Line Shift / AH Steam / EH Drop)
            if mgr_opt.get("selection_side") == "draw":
                d4_overseas_sharp = bool("draw" in ov["steam_sides"] or ov["tot_steam"] == "under")
            else:
                d4_overseas_sharp = bool(
                    not synth.get("ov_split_team_conflict")
                    and (
                        dom_side in ov["steam_sides"]
                        or dom_side in ov["ah_steam_sides"]
                        or ov["ah_line_deepened_side"] == dom_side
                        or eh_line_steaming
                        or (grain == "FAV_BUBBLE_DIRECT_UPSET" and synth["fav_side"] in ov["reverse_sides"])
                    )
                )

            # Pure Causal Convergence Tiers (NO low-odds bonus, NO raw mismatch SOT gap bias!)
            all_4_domains = bool(d1_context and d2_tactics and d3_sword_shield and d4_overseas_sharp)
            core_3_domains = bool(
                d3_sword_shield
                and d4_overseas_sharp
                and (d1_context or d2_tactics)
            )
            solid_2_domains = bool(
                (d3_sword_shield and (d1_context or d2_tactics or d4_overseas_sharp))
                or (d4_overseas_sharp and d2_tactics)
            )
            convergence_tier = 0 if all_4_domains else (1 if core_3_domains else (2 if solid_2_domains else 3))

            # Rule 5.1 Pillar Priority:
            # Pillar ① (contested decisive 1X2 & upset) + non-passive tactical 2-goal/deep handicaps lead;
            # passive heavy-chalk shallow `-1` compromises never jump ahead of tactical conviction picks!
            if is_passive_chalk_minus1:
                pillar_rank = 2
            elif mgr_pillar == 1:
                pillar_rank = 0
            elif mgr_pillar == 2 and (not synth.get("is_overwhelming_giant") or abs(_fn(mgr_opt.get("line"), 0.0)) >= 1.8):
                pillar_rank = 0
            else:
                pillar_rank = 1

            mgr_sort_key = (
                0 if both_shots_ok else 1,
                convergence_tier,
                pillar_rank,
                0 if d4_overseas_sharp else 1,
                0 if d3_sword_shield else 1,
                0 if d2_tactics else 1,
                0 if xi_verified else (1 if xi_partial else 2),
                0 if d1_context else 1,
                float(kts or 0.0),
            )

            mgr_candidate = {
                "match_id": mid,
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
                "conviction_score": 0.0,
                "role_ko": mgr_role_ko,
                "triggers": mgr_triggers,
                "stat_badge": f"유력결 {mgr_score}",
                "reason_ko": mgr_reason,
                "_sort_key": mgr_sort_key,
            }

    # 3) Today's TOP 3 Candidate (upcoming, complete data, uncompromised causal + sharp alignment)
    top3_candidate: Optional[Dict[str, Any]] = None
    if (
        (kts is None or float(kts) > ref_now)
        and data_state == "READY"
        and board.get("complete_1x2")
        and dom_side in ("home", "away")
        and not dom_p["toothless_attack"]
        and grain in ("BLOWOUT_ROUT", "CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN", "CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN")
        and proto_opt.get("market_key") == "1x2"
        and not synth["trap_signals"]
    ):
        grain_rk = {
            "BLOWOUT_ROUT": 0,
            "CLEAN_2GOAL_WIN": 1,
            "FIREPOWER_2GOAL_WIN": 1,
            "CONTESTED_1GOAL_WIN": 2,
            "HIGH_SCORING_1GOAL_WIN": 2,
        }.get(grain, 3)
        shots_rk = 0 if both_shots_ok else 1
        ov_hit = 0 if (dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == dom_side) else 1
        xi_hit = 0 if (hp["confirmed_xi"] or ap["confirmed_xi"]) else 1
        top3_candidate = {
            "match_id": mid,
            "_sort_key": (grain_rk, shots_rk, ov_hit, xi_hit, float(kts or 0.0)),
        }

    return {
        "match_id": mid,
        "fixture_id": fid,
        "home": home,
        "away": away,
        "league": league,
        "match_time": match_time,
        "kickoff_ts": kts,
        "home_logo": h_logo,
        "away_logo": a_logo,
        "lineup_badge": lu_badge,
        "gate_state": gate_state,
        "gate_reason": "",
        "board": board,
        "synth": synth,
        "proto_pick": proto_pick_obj,
        "manager_candidate": mgr_candidate,
        "top3_candidate": top3_candidate,
    }


def _resolve_toto14_pure_1x2_tiebreaker(
    home: str,
    away: str,
    synth: Dict[str, Any],
) -> Tuple[str, str, str, str]:
    """Pure causal hierarchy resolver for `BALANCED_CONTEST` in `승무패 14` (ZERO `vote` & ZERO indicator-count sums)."""
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    h2h = synth["h2h"]
    shootout = bool(synth.get("shootout_env"))

    if "draw" in ov["steam_sides"] or (hp["toothless_attack"] and ap["toothless_attack"]):
        sc = "2:2" if shootout else ("0:0" if (hp["toothless_attack"] and ap["toothless_attack"]) else "1:1")
        lean_sec = "승" if synth["balance_lean_side"] == "home" else "패"
        return "무", lean_sec, sc, f"{home}·{away} 공수 균형 및 무승부 흐름 일치({sc} 결) — 주력 단통 [무]"

    h_steam = bool(("home" in ov["steam_sides"] or "home" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "home") and "away" not in ov["steam_sides"])
    a_steam = bool(("away" in ov["steam_sides"] or "away" in ov["ah_steam_sides"] or ov["ah_line_deepened_side"] == "away") and "home" not in ov["steam_sides"])
    h_sot_up = bool(not synth.get("home_minor_vs_superior") and hp["sot_for"] is not None and ap["sot_for"] is not None and hp["sot_for"] > ap["sot_for"])
    a_sot_up = bool(not synth.get("away_minor_vs_superior") and hp["sot_for"] is not None and ap["sot_for"] is not None and ap["sot_for"] > hp["sot_for"])
    h_gd_up = bool((hp["v_gf"] - hp["v_ga"]) > (ap["v_gf"] - ap["v_ga"]) and hp["opp_adj_gd"] >= ap["opp_adj_gd"])
    a_gd_up = bool((ap["v_gf"] - ap["v_ga"]) > (hp["v_gf"] - hp["v_ga"]) and ap["opp_adj_gd"] >= hp["opp_adj_gd"])
    h_h2h_up = bool(_i(h2h.get("total"), 0) >= 4 and _i(h2h.get("home_wins"), 0) > _i(h2h.get("away_wins"), 0) + 1)
    a_h2h_up = bool(_i(h2h.get("total"), 0) >= 4 and _i(h2h.get("away_wins"), 0) > _i(h2h.get("home_wins"), 0) + 1)

    home_reasons: List[str] = []
    away_reasons: List[str] = []

    if ap["lineup_compromised"] and not hp["lineup_compromised"]:
        home_reasons.append(f"{away} 전력 이탈 공백")
    if hp["lineup_compromised"] and not ap["lineup_compromised"]:
        away_reasons.append(f"{home} 전력 이탈 공백")
    if synth.get("home_counter_ambush") and not synth.get("away_counter_ambush"):
        home_reasons.append("후반 직선 역습 상성 우위")
    if synth.get("away_counter_ambush") and not synth.get("home_counter_ambush"):
        away_reasons.append("후반 직선 역습 상성 우위")
    if h_steam:
        home_reasons.append(f"해외 배당 {home} 지지")
    if a_steam:
        away_reasons.append(f"해외 배당 {away} 지지")
    if h_sot_up:
        home_reasons.append(f"유효슈팅({hp['sot_for']:.1f}:{ap['sot_for']:.1f}) 우위")
    if a_sot_up:
        away_reasons.append(f"유효슈팅({ap['sot_for']:.1f}:{hp['sot_for']:.1f}) 우위")
    if h_gd_up:
        home_reasons.append(f"{home} 안방 공수득실 우위")
    if a_gd_up:
        away_reasons.append(f"{away} 원정 공수득실 우위")
    if hp["high_urgency"] and not ap["high_urgency"]:
        home_reasons.append(f"{home} 순위 동기부여 우위")
    if ap["high_urgency"] and not hp["high_urgency"]:
        away_reasons.append(f"{away} 순위 동기부여 우위")
    if h_h2h_up:
        home_reasons.append("맞대결 전적 우세")
    if a_h2h_up:
        away_reasons.append("맞대결 전적 우세")

    home_causal_break = bool(
        not hp["toothless_attack"]
        and not hp["lineup_compromised"]
        and not a_steam
        and (
            (ap["lineup_compromised"] and (h_sot_up or h_gd_up or h_steam))
            or (synth.get("home_counter_ambush") and not synth.get("away_counter_ambush") and (h_steam or h_gd_up))
            or (h_steam and (h_sot_up or h_gd_up or (hp["high_urgency"] and not ap["high_urgency"]) or h_h2h_up))
            or (h_sot_up and h_gd_up and ((hp["high_urgency"] and not ap["high_urgency"]) or h_h2h_up))
        )
    )
    away_causal_break = bool(
        not ap["toothless_attack"]
        and not ap["lineup_compromised"]
        and not h_steam
        and (
            (hp["lineup_compromised"] and (a_sot_up or a_gd_up or a_steam))
            or (synth.get("away_counter_ambush") and not synth.get("home_counter_ambush") and (a_steam or a_gd_up))
            or (a_steam and (a_sot_up or a_gd_up or (ap["high_urgency"] and not hp["high_urgency"]) or a_h2h_up))
            or (a_sot_up and a_gd_up and ((ap["high_urgency"] and not hp["high_urgency"]) or a_h2h_up))
        )
    )

    if home_causal_break and not away_causal_break:
        sc = "3:2" if shootout else ("2:1" if ap["scoring_resistance"] else "1:0")
        sec = "패" if shootout else "무"
        det = " · ".join(home_reasons[:2]) or f"{home} 안방 주도권 우세"
        return "승", sec, sc, f"{det}({sc} 결) — 접전 우세 주력 [승]"

    if away_causal_break and not home_causal_break:
        sc = "2:3" if shootout else ("1:2" if hp["scoring_resistance"] else "0:1")
        sec = "승" if shootout else "무"
        det = " · ".join(away_reasons[:2]) or f"{away} 원정 결정력 우세"
        return "패", sec, sc, f"{det}({sc} 결) — 접전 우세 주력 [패]"

    sc = "2:2" if shootout else "1:1"
    lean_sec = "승" if synth["balance_lean_side"] == "home" else "패"
    return "무", lean_sec, sc, f"{home}·{away} 공수 지표 및 배당 균형 팽팽한 교착({sc} 결) — 주력 단통 [무]"


def _evaluate_toto14_slate(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Soccer Toto matches on pure 1X2 merit (ZERO `vote` usage, honest deadlocked `무`)."""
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
        ov = synth["ov"]
        exp_sc = synth["summary"]["expected_score"]
        closeness = abs(hp["opp_adj_gd"] - ap["opp_adj_gd"])
        is_pillar = False

        if grain == "TIGHT_DEADLOCK_DRAW":
            primary_mark = "무"
            second_mark = "승" if synth["balance_lean_side"] == "home" else "패"
            swing_prio = 2
            reason_ko = f"{home}·{away} 수비블록 잠그기 및 저득점 교착({exp_sc} 결) — 주력 단통 [무]"
        elif grain == "BALANCED_CONTEST":
            primary_mark, second_mark, exp_sc, reason_ko = _resolve_toto14_pure_1x2_tiebreaker(home, away, synth)
            swing_prio = 1
        elif grain == "FAV_BUBBLE_PLUS_SHIELD" and dom in ("home", "away"):
            dog_p = hp if dom == "home" else ap
            fav_p = ap if dom == "home" else hp
            dog_nm = _team_label(dom, home, away)
            if (
                (dog_p["second_half_counter_dagger"] or dog_p["style_clinical_counter"] or dog_p["venue_win_rate"] >= 0.45 or dom in ov["steam_sides"])
                and (fav_p["leaking_defense"] or fav_p["lineup_compromised"] or synth.get("dog_counter_ambush"))
                and "draw" not in ov["steam_sides"]
            ):
                primary_mark = "승" if dom == "home" else "패"
                second_mark = "무"
                exp_sc = "2:1" if dom == "home" else "1:2"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{dog_nm} 후반 역습 타격 우위'}({exp_sc} 결) — 이변 주력 [{primary_mark}]"
            else:
                primary_mark = "무"
                second_mark = "승" if dom == "home" else "패"
                swing_prio = 1
                reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{dog_nm} 수비 저항 우위'}({exp_sc} 결) — 저항 주력 [무]"
        elif grain == "FAV_BUBBLE_DIRECT_UPSET":
            primary_mark = "승" if dom == "home" else "패"
            second_mark = "무"
            swing_prio = 1
            reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else '역습 상성 우위'}({exp_sc} 결) — 역배 주력 [{primary_mark}]"
        elif grain in ("CONTESTED_1GOAL_WIN", "HIGH_SCORING_1GOAL_WIN"):
            primary_mark = "승" if dom == "home" else "패"
            second_mark = "무"
            opp_res = ap["scoring_resistance"] if dom == "home" else hp["scoring_resistance"]
            swing_prio = 3 if opp_res else 9
            win_nm = _team_label(dom, home, away)
            reason_ko = f"{win_nm} 실전 슈팅·공수 주도권 우위({exp_sc} 결) — 주력 [{primary_mark}]"
        else:
            primary_mark = "승" if dom == "home" else "패"
            second_mark = ""
            swing_prio = 99
            is_pillar = True
            win_nm = _team_label(dom, home, away)
            reason_ko = f"{win_nm} 화력 압도 및 상대 수비 균열({exp_sc} 결) — 철기둥 단통 [{primary_mark}]"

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

    # Conviction-First 4-Stage Pure Causal Ranking up to TOP 10 (ZERO low-odds handicap privilege!)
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

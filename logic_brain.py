# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Complete Full-Dossier Pure Football Causal Engine (`logic_brain.py`).

Fully Drop-in Compatible with `collector.py`, `stats_extractor.py`, `market_collector.py`, and `app.py`:
- Exports `ENGINE_VERSION` (`DJ_PURE_CAUSAL_V54`) and `analyze_full_round(...)` with exact schema parity.
- Consumes 100-pct of collected match dossier (28), team profile (264), H2H (26), environment (5), overseas market (26),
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

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V54"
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
# 2. Complete Full-Dossier Team & Overseas Contextual Evidence Readers (Stage 1)
# ---------------------------------------------------------------------------
def _interpret_team_evidence(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Read and contextualize all 264/264 keys of `stats_extractor.build_team_deep_profile()`.

    Key Causal Principles (ZERO arbitrary blind cutoffs, ZERO percentage blends):
    1) Every raw continuous metric (season/recent/venue goals, 1st/2nd-half splits, shot/box/xG quality,
       keeper saves & blocks, exact match frequencies, opponent schedule tier) is preserved intact.
    2) Defense & attack metrics are explicitly anchored to the caliber of opposition faced (`sample_opp_tier`,
       `attack_tested_tier`, `shield_tested_tier`), preventing lower-division / weak-schedule numbers
       (e.g., League Two cup underdogs) from being compared at face value against top-flight records.
    3) High `saves + blocks` under heavy box shot/xGA concession is classified as `keeper_siege_stressed`
       (goalkeeper bailout overload), NEVER mislabeled as an impenetrable `box_fortress`.
    4) Natural match tempo (`venue_total_goals_pg`, `xg_total_pg`, `controlled_low_tempo`, `open_high_tempo`)
       and human-readable Korean evidence notes (`evidence_notes_ko`) are recorded for transparent reasoning.
    """
    p = raw_prof if isinstance(raw_prof, dict) else {}

    team_id = _i(p.get("team_id"), 0)
    raw_name = str(p.get("name") or "").strip()
    display_team = team_ko if team_ko else (raw_name or "팀")
    identity_resolved = bool(team_id > 0 or raw_name)

    raw_name_tier = _fn(p.get("tier"), 0.55)
    comp_cat = str(p.get("comp_category") or "DOMESTIC_LEAGUE").upper()

    # Empirical Multi-Season Team Caliber (eliminates fallen big-club name-value illusion like Tottenham 17th -> 12th)
    prev_season_rank = _i(p.get("prev_season_rank"), 0)
    prev_season_tot = _i(p.get("prev_season_total_teams"), 20)
    prev_season_ppg = _f(p.get("prev_season_ppg"))
    prev_season_gd_pg = _f(p.get("prev_season_gd_pg"))
    has_prev_season_table = bool(prev_season_rank > 0 and prev_season_tot >= 8)

    cur_rank_pre = _i(p.get("rank"), 0)
    cur_tot_pre = _i(p.get("total_teams"), 20)
    cur_pts_pre = _i(p.get("points"), 0)
    cur_pl_pre = _i(p.get("table_played") or p.get("season_played"), 0)
    cur_ppg_pre = (cur_pts_pre / cur_pl_pre) if cur_pl_pre >= 4 else None

    opp_t10_pre = _f(p.get("opp_tier_avg10")) or _f(p.get("opp_tier_avg5"))
    league_env_tier = opp_t10_pre if (opp_t10_pre is not None and abs(opp_t10_pre - raw_name_tier) <= 0.14) else min(raw_name_tier, 0.91)

    prev_fallen_mid_low = bool(
        has_prev_season_table
        and (
            prev_season_rank > (prev_season_tot // 2)
            or (prev_season_ppg is not None and prev_season_ppg <= 1.38)
            or (prev_season_gd_pg is not None and prev_season_gd_pg < 0.0)
        )
    )
    cur_fallen_mid_low = bool(
        cur_rank_pre > 0
        and cur_tot_pre >= 8
        and cur_pl_pre >= 6
        and (
            cur_rank_pre >= (cur_tot_pre // 2)
            or (cur_ppg_pre is not None and cur_ppg_pre <= 1.50)
        )
    )
    prev_elite_top = bool(
        has_prev_season_table
        and (
            prev_season_rank <= max(4, prev_season_tot // 5)
            or (prev_season_ppg is not None and prev_season_ppg >= 1.90)
        )
    )
    cur_elite_top = bool(
        cur_rank_pre > 0
        and cur_tot_pre >= 8
        and cur_pl_pre >= 6
        and (
            cur_rank_pre <= max(4, cur_tot_pre // 5)
            or (cur_ppg_pre is not None and cur_ppg_pre >= 1.95)
        )
    )
    fallen_name_bubble = bool(
        raw_name_tier >= 0.91
        and (
            (prev_fallen_mid_low and (cur_fallen_mid_low or cur_pl_pre < 6))
            or (not has_prev_season_table and cur_fallen_mid_low and (cur_ppg_pre or 2.0) <= 1.35)
        )
    )
    surging_challenger_class = bool(
        raw_name_tier <= 0.90
        and ((prev_elite_top and cur_elite_top) or (cur_elite_top and cur_pl_pre >= 10 and (cur_ppg_pre or 0.0) >= 2.05))
    )
    if fallen_name_bubble:
        # Strip legacy Big-6 / giant name inflation down to actual mid/lower-table league performance!
        perf_drop = 0.06 if (prev_season_rank >= max(14, (prev_season_tot * 3) // 4) or (cur_rank_pre >= max(14, (cur_tot_pre * 3) // 4))) else 0.045
        tier = round(max(0.72, min(raw_name_tier - perf_drop, league_env_tier)), 3)
    elif surging_challenger_class:
        tier = round(min(1.02, max(raw_name_tier + 0.035, league_env_tier + 0.03)), 3)
    else:
        tier = raw_name_tier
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
    season_venue_wins = _i(p.get("season_venue_wins"), 0)
    season_venue_draws = _i(p.get("season_venue_draws"), 0)
    season_venue_losses = _i(p.get("season_venue_losses"), 0)
    season_venue_gf = _f(p.get("season_venue_gf_pg"))
    season_venue_ga = _f(p.get("season_venue_ga_pg"))
    season_venue_ppg = _f(p.get("season_venue_ppg"))
    season_venue_win_r = _f(p.get("season_venue_win_rate"))
    season_venue_unb_r = _f(p.get("season_venue_unbeaten_rate"))
    has_season_venue = bool(season_venue_played >= 5 and season_venue_gf is not None and season_venue_ga is not None)

    v_matches = _i(p.get("venue_matches"), 0)
    venue_wins_raw = _i(p.get("venue_wins"), 0)
    venue_draws_raw = _i(p.get("venue_draws"), 0)
    venue_losses_raw = _i(p.get("venue_losses"), 0)
    venue_gf = _f(p.get("venue_gf_pg"))
    venue_ga = _f(p.get("venue_ga_pg"))
    raw_v_ppg = _f(p.get("venue_ppg"))
    has_recent_venue = bool(venue_gf is not None and venue_ga is not None and v_matches >= 2)
    has_venue_sample = bool(has_recent_venue or has_season_venue)

    # 2) Opponent Schedule Difficulty & Opponent-Level Stratification (`non_elite_*` vs `vs_tough_*`)
    opp_tier_avg5 = _f(p.get("opp_tier_avg5"))
    opp_tier_avg10 = _f(p.get("opp_tier_avg10"))
    tough_opp5 = _i(p.get("tough_opp_count5"), 0)
    tough_opp10 = _i(p.get("tough_opp_count10"), 0)
    weak_opp5 = _i(p.get("weak_opp_count5"), 0)
    weak_opp10 = _i(p.get("weak_opp_count10"), 0)

    sample_opp_tier = round(
        float(opp_tier_avg5) if opp_tier_avg5 is not None else (float(opp_tier_avg10) if opp_tier_avg10 is not None else tier),
        3,
    )
    season_opp_tier = round(
        float(opp_tier_avg10) if opp_tier_avg10 is not None else sample_opp_tier,
        3,
    )
    schedule_difficulty_gap = round(sample_opp_tier - tier, 3)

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

    vs_peer_n = _i(p.get("vs_peer_matches"), 0)
    vs_peer_w = _i(p.get("vs_peer_wins"), 0)
    vs_peer_d = _i(p.get("vs_peer_draws"), 0)
    vs_peer_l = _i(p.get("vs_peer_losses"), 0)
    vs_peer_gf = _f(p.get("vs_peer_gf_pg"))
    vs_peer_ga = _f(p.get("vs_peer_ga_pg"))
    vs_peer_ppg = _f(p.get("vs_peer_ppg"))
    vs_peer_sot_for = _f(p.get("vs_peer_sot_for_pg"))
    vs_peer_sot_against = _f(p.get("vs_peer_sot_against_pg"))
    vs_peer_xg_for = _f(p.get("vs_peer_xg_for_pg"))
    vs_peer_xg_against = _f(p.get("vs_peer_xg_against_pg"))

    vs_weak_n = _i(p.get("vs_weak_matches"), 0)
    vs_weak_w = _i(p.get("vs_weak_wins"), 0)
    vs_weak_gf = _f(p.get("vs_weak_gf_pg"))
    vs_weak_ga = _f(p.get("vs_weak_ga_pg"))
    vs_weak_ppg = _f(p.get("vs_weak_ppg"))

    tough_sched_chk = bool(tough_opp5 >= 2 or tough_opp10 >= 4 or schedule_difficulty_gap >= 0.03)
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
    weak_only_bully = bool(
        vs_weak_n >= 2
        and vs_weak_w >= 2
        and (vs_weak_ppg is not None and vs_weak_ppg >= 2.00)
        and (
            (vs_peer_n >= 2 and vs_peer_w == 0 and (vs_peer_ppg is not None and vs_peer_ppg <= 1.00))
            or (
                (vs_peer_n + vs_tough_n) >= 4
                and vs_peer_w == 0
                and (vs_tough_ppg is None or vs_tough_ppg <= 0.80)
                and (vs_peer_gf is None or vs_peer_gf <= 1.15)
            )
        )
    )
    peer_battle_proven = bool(
        vs_peer_n >= 3
        and vs_peer_w >= vs_peer_l + 1
        and (vs_peer_ppg is not None and vs_peer_ppg >= 1.75)
        and (vs_peer_gf is not None and vs_peer_ga is not None and vs_peer_gf > vs_peer_ga)
    )
    flat_track_inflated = bool(
        weak_only_bully
        or (
            (weak_opp5 >= 3 or weak_opp10 >= 5 or schedule_difficulty_gap <= -0.05)
            and vs_tough_n >= 2
            and (vs_tough_ppg is not None and vs_tough_ppg <= 0.65)
            and (vs_tough_gf is not None and vs_tough_gf <= 0.85)
        )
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
    lower_tier_untested_sample = bool(
        sample_opp_tier <= 0.75
        and season_opp_tier <= 0.75
        and not giant_killer_proven
        and not tough_match_shield_proven
    )

    # 3) 1st-Half vs 2nd-Half & 15-Minute Timing Dynamics (`score.halftime` + `/teams/statistics` + `half=true` SOT/xG)
    ht_n = _i(p.get("ht_matches"), 0)
    fh_gf = _f(p.get("first_half_gf_pg"))
    fh_ga = _f(p.get("first_half_ga_pg"))
    sh_gf = _f(p.get("second_half_gf_pg"))
    sh_ga = _f(p.get("second_half_ga_pg"))
    ht_cs_rate = _f(p.get("ht_clean_sheet_rate"))
    sh_surge_cnt = _i(p.get("second_half_surge_cnt"), 0)
    sh_collapse_cnt = _i(p.get("second_half_collapse_cnt"), 0)

    early_15_gf_share = _f(p.get("early_15_gf_share"))
    early_15_ga_share = _f(p.get("early_15_ga_share"))
    late_76_gf_share = _f(p.get("late_76_gf_share"))
    late_76_ga_share = _f(p.get("late_76_ga_share"))
    season_sh_gf_share = _f(p.get("season_sh_gf_share"))
    season_sh_ga_share = _f(p.get("season_sh_ga_share"))
    season_main_formation = str(p.get("season_main_formation") or "").strip()
    season_pen_scored = _i(p.get("season_penalties_scored"), 0)
    season_pen_missed = _i(p.get("season_penalties_missed"), 0)

    half_stat_n = _i(p.get("half_stat_matches"), 0)
    fh_sot_for = _f(p.get("fh_sot_for_pg"))
    sh_sot_for = _f(p.get("sh_sot_for_pg"))
    fh_sot_against = _f(p.get("fh_sot_against_pg"))
    sh_sot_against = _f(p.get("sh_sot_against_pg"))
    fh_xg_for = _f(p.get("fh_xg_for_pg"))
    sh_xg_for = _f(p.get("sh_xg_for_pg"))
    fh_xg_against = _f(p.get("fh_xg_against_pg"))
    sh_xg_against = _f(p.get("sh_xg_against_pg"))

    first_half_total_pg = round(fh_gf + fh_ga, 2) if (fh_gf is not None and fh_ga is not None) else None
    second_half_total_pg = round(sh_gf + sh_ga, 2) if (sh_gf is not None and sh_ga is not None) else None

    early_blitz_habit = bool(
        (early_15_gf_share is not None and early_15_gf_share >= 0.24 and (fh_gf is None or fh_gf >= 0.65))
        or (half_stat_n >= 3 and fh_xg_for is not None and fh_xg_for >= 0.85 and (fh_sot_for or 0.0) >= 2.5)
    )
    early_concede_fragile = bool(
        (early_15_ga_share is not None and early_15_ga_share >= 0.25 and (fh_ga is None or fh_ga >= 0.65))
        or (half_stat_n >= 3 and fh_xg_against is not None and fh_xg_against >= 0.88)
    )
    second_half_shot_surge = bool(
        half_stat_n >= 3
        and (
            (sh_xg_for is not None and fh_xg_for is not None and sh_xg_for >= 0.85 and (sh_xg_for - fh_xg_for) >= 0.25 and (sh_xg_against is None or sh_xg_for > sh_xg_against))
            or (sh_sot_for is not None and fh_sot_for is not None and sh_sot_for >= 2.6 and (sh_sot_for - fh_sot_for) >= 0.8 and (sh_sot_against is None or sh_sot_for > sh_sot_against))
        )
    )
    second_half_shot_leak = bool(
        half_stat_n >= 3
        and (
            (sh_xg_against is not None and fh_xg_against is not None and sh_xg_against >= 0.90 and (sh_xg_against - fh_xg_against) >= 0.28)
            or (sh_sot_against is not None and fh_sot_against is not None and sh_sot_against >= 2.8 and (sh_sot_against - fh_sot_against) >= 0.9)
        )
    )

    first_half_lock_habit = bool(
        (
            ht_n >= 4
            and (ht_cs_rate is not None and ht_cs_rate >= 0.65)
            and (fh_ga is not None and fh_ga <= 0.38)
        )
        or (
            half_stat_n >= 3
            and (fh_sot_against is not None and fh_sot_against <= 1.35)
            and (fh_xg_against is None or fh_xg_against <= 0.45)
            and (fh_ga is None or fh_ga <= 0.40)
        )
    )
    second_half_finisher = bool(
        (
            ht_n >= 4
            and (
                sh_surge_cnt * 2 >= ht_n
                or (sh_gf is not None and fh_gf is not None and sh_ga is not None and sh_gf >= 0.95 and sh_gf > fh_gf and sh_gf > sh_ga)
            )
        )
        or (
            late_76_gf_share is not None
            and late_76_gf_share >= 0.30
            and (season_sh_gf_share is None or season_sh_gf_share >= 0.58)
            and (sh_gf is not None and sh_ga is not None and sh_gf > sh_ga)
        )
        or (second_half_shot_surge and (sh_gf is None or sh_gf >= 0.75))
    )
    second_half_collapse_fragile = bool(
        (
            ht_n >= 4
            and (
                sh_collapse_cnt >= 2
                or (sh_ga is not None and fh_ga is not None and sh_ga >= 1.05 and (sh_ga - fh_ga) >= 0.40)
            )
        )
        or (
            late_76_ga_share is not None
            and late_76_ga_share >= 0.32
            and (season_sh_ga_share is None or season_sh_ga_share >= 0.60)
            and (ga_recent >= 1.25 or second_half_shot_leak)
        )
        or (second_half_shot_leak and ga_recent >= 1.35)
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
        not fallen_name_bubble
        and (
            (matches_n >= 6 and ppg10 >= 1.85 and gf10 is not None and ga10 is not None and (gf10 - ga10) >= 0.60)
            or (season_played >= 10 and season_gf_pg is not None and season_ga_pg is not None and (season_gf_pg - season_ga_pg) >= 0.65)
            or (prev_elite_top and cur_elite_top)
        )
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
    post_shift_n = _i(p.get("post_shift_matches"), 0)
    post_shift_gf = _f(p.get("post_shift_gf_pg"))
    post_shift_ga = _f(p.get("post_shift_ga_pg"))
    post_shift_sot = _f(p.get("post_shift_sot_pg"))

    tactical_attack_collapsed = bool(
        raw_fm_changed
        and not gauntlet_depressed_stats
        and (raw_shift_gf_d <= -0.50 or ("득점" in raw_shift_note and "→0.0" in raw_shift_note) or (post_shift_n >= 2 and post_shift_gf == 0.0))
        and ((post_shift_gf is not None and post_shift_gf <= 0.55) or (gf3 is not None and gf3 <= 0.80) or gf_recent <= 0.90 or ("→0.0" in raw_shift_note))
        and (xg_for is None or xg_for < 1.35 or (post_shift_sot is not None and post_shift_sot <= 3.5))
    )
    # Defensive/midfield-anchor formation shift that slowed live scoring to ~1.0 goal/match & low SOT (`<= 4.0`), e.g. Brisbane `3-5-2 -> 3-1-4-2 (득점 1.7 -> 1.0)`
    tactical_scoring_slowed = bool(
        raw_fm_changed
        and not tactical_attack_collapsed
        and raw_shift_gf_d <= -0.40
        and (
            (post_shift_gf is not None and post_shift_gf <= 1.25)
            or (gf3 is not None and gf3 <= 1.25)
            or gf_recent <= 1.25
        )
        and (
            (post_shift_sot is not None and post_shift_sot <= 4.0)
            or (sot_for is None or sot_for <= 4.0)
        )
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
        blended_goal_att = min(raw_goal_att, gf_recent, post_shift_gf if post_shift_gf is not None else (gf3 if gf3 is not None else gf_recent))
    elif tactical_scoring_slowed:
        shift_ref_gf = post_shift_gf if post_shift_gf is not None else (gf3 if gf3 is not None else gf_recent)
        blended_goal_att = min(raw_goal_att, max(0.95, shift_ref_gf))
    elif use_season_domestic_venue and season_venue_gf is not None:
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
    elif use_season_domestic_venue and season_venue_ga is not None:
        blended_goal_def = float(season_venue_ga)
    elif tactical_scoring_slowed and post_shift_n >= 2 and post_shift_ga is not None and post_shift_ga <= 0.85 and ga_recent <= 1.05:
        blended_goal_def = min(raw_goal_def, max(post_shift_ga, ga_recent))
    elif recent_def_shutout_3 and ga_recent < raw_goal_def and (xg_against is None or xg_against <= raw_goal_def):
        blended_goal_def = ga_recent
    elif base_ga10 > raw_goal_def and ga_recent > raw_goal_def and not has_season_venue:
        blended_goal_def = min(ga_recent, base_ga10)
    else:
        blended_goal_def = raw_goal_def

    pitch_sot_for = v_sot_for if (v_stat_n >= 3 and v_sot_for is not None and not use_season_domestic_venue) else sot_for
    pitch_sot_against = v_sot_against if (v_stat_n >= 3 and v_sot_against is not None and not use_season_domestic_venue) else sot_against
    pitch_inside_for = v_inside_for if (v_stat_n >= 3 and v_inside_for is not None and not use_season_domestic_venue) else inside_for
    pitch_xg_for = v_xg_for if (v_stat_n >= 3 and v_xg_for is not None and not use_season_domestic_venue) else xg_for
    pitch_xg_against = v_xg_against if (v_stat_n >= 3 and v_xg_against is not None and not use_season_domestic_venue) else xg_against

    has_unstatted_cup_mix = bool((matches_n - stat_n) >= 2)
    wasteful_raw_finishing = bool(
        reliable_stat_sample
        and not gauntlet_depressed_stats
        and pitch_xg_for is not None
        and pitch_xg_for > blended_goal_att
        and gf_recent <= 1.00
        and (gf10 is None or gf10 <= 1.10)
        and (conv_rate is not None and conv_rate < 0.22)
    )
    cup_inflated_raw_att = bool(
        reliable_stat_sample
        and has_unstatted_cup_mix
        and pitch_xg_for is not None
        and blended_goal_att > pitch_xg_for
        and (pitch_sot_for is not None and pitch_sot_for < 4.0)
        and (blended_goal_att - pitch_xg_for) >= 0.60
    )
    # Never overwrite a proven venue shot-suppressing shield (`pitch_xg_against <= 1.08` & `pitch_sot_against <= 3.3`) with away-mixed xGA!
    venue_shot_shield_proven = bool(
        (pitch_xg_against is not None and pitch_xg_against <= 1.08)
        and (pitch_sot_against is not None and pitch_sot_against <= 3.3)
    )
    cup_deflated_raw_def = bool(
        reliable_stat_sample
        and has_unstatted_cup_mix
        and not venue_shot_shield_proven
        and pitch_xg_against is not None
        and (
            (pitch_xg_against > blended_goal_def and (pitch_xg_against - blended_goal_def) >= 0.45)
            or (has_venue_sample and v_ga_eff > ga_recent and pitch_xg_against > ga_recent and (v_ga_eff - ga_recent) >= 0.60)
        )
    )

    if cup_inflated_raw_att and pitch_xg_for is not None:
        eff_attack_gf = pitch_xg_for
    elif wasteful_raw_finishing:
        eff_attack_gf = min(blended_goal_att, gf_recent)
    else:
        eff_attack_gf = blended_goal_att

    if cup_deflated_raw_def and pitch_xg_against is not None:
        eff_def_ga = max(pitch_xg_against, v_ga_eff if has_venue_sample else pitch_xg_against)
    else:
        eff_def_ga = blended_goal_def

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
    v_win_cnt = venue_wins_raw if (has_recent_venue and v_matches > 0 and (venue_wins_raw + venue_draws_raw + venue_losses_raw) > 0) else _count_from_rate(venue_win_rate, v_n)
    v_draw_cnt = venue_draws_raw if (has_recent_venue and v_matches > 0 and (venue_wins_raw + venue_draws_raw + venue_losses_raw) > 0) else max(0, _count_from_rate(venue_unbeaten_rate, v_n) - v_win_cnt)
    v_loss_cnt = venue_losses_raw if (has_recent_venue and v_matches > 0 and (venue_wins_raw + venue_draws_raw + venue_losses_raw) > 0) else max(0, v_n - v_win_cnt - v_draw_cnt)
    v_unbeaten_cnt = v_win_cnt + v_draw_cnt

    proven_home_win_dominance = bool(
        side == "home"
        and (
            (has_season_venue and season_venue_played >= 5 and season_venue_wins * 10 >= season_venue_played * 6 and season_venue_wins >= season_venue_losses + 3)
            or (has_recent_venue and v_matches >= 4 and v_win_cnt * 10 >= v_matches * 7 and v_loss_cnt <= 1)
        )
    )
    proven_away_road_warrior = bool(
        side == "away"
        and (
            (has_season_venue and season_venue_played >= 5 and season_venue_wins >= season_venue_losses + 2 and (season_venue_wins + season_venue_draws) * 10 >= season_venue_played * 7)
            or (has_recent_venue and v_matches >= 4 and v_win_cnt >= 3 and v_loss_cnt <= 1)
        )
    )
    chronic_venue_loser = bool(
        (has_season_venue and season_venue_played >= 5 and season_venue_losses * 2 >= season_venue_played and season_venue_wins <= 1)
        or (has_recent_venue and v_matches >= 4 and v_loss_cnt >= 3 and v_win_cnt == 0)
    )

    eff_v_gf_chk = eff_attack_gf if cup_inflated_raw_att else v_gf_eff
    season_home_fortress = bool(
        side == "home"
        and (
            proven_home_win_dominance
            or (
                has_season_venue
                and (not short_term_form_slump or faced_elite_gauntlet or last_comp_cat in ("CONTINENTAL", "DOMESTIC_CUP"))
                and (
                    ((season_venue_ppg or 0.0) >= 2.00 and (season_venue_gf or 0.0) >= (season_venue_ga or 9.0) + 0.55)
                    or ((season_venue_unb_r or 0.0) >= 0.80 and (season_venue_ga or 9.0) <= 1.00 and (season_venue_gf or 0.0) >= 1.40)
                )
            )
        )
    )
    season_away_strong = bool(
        side == "away"
        and not recent_attack_drought_3
        and not short_term_form_slump
        and (
            proven_away_road_warrior
            or (
                has_season_venue
                and (season_venue_ppg or 0.0) >= 1.80
                and (season_venue_gf or 0.0) >= (season_venue_ga or 0.0) + 0.40
            )
        )
    )
    season_away_collapse = bool(
        side == "away"
        and not short_term_form_rising
        and (
            (chronic_venue_loser and v_ga_eff >= 1.45)
            or (
                has_season_venue
                and (
                    ((season_venue_ppg or 9.0) <= 0.78 and (season_venue_ga or 0.0) >= 1.60)
                    or ((season_venue_win_r or 9.0) <= 0.14 and (season_venue_ga or 0.0) >= 1.55)
                )
            )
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

    # 7) Primary vs Recent Formation Shift Decoding (anchored with `/teams/statistics` season_main_formation)
    primary_formation = str(p.get("primary_formation") or season_main_formation or "").strip()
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
        and (
            (primary_formation and recent_formation and prim_shape["is_high_line_shape"] and (is_compact_block_shape or is_back3_or_5))
            or (tactical_scoring_slowed and (is_compact_block_shape or is_back3_or_5) and ga_recent <= 1.05)
        )
    )
    defensive_shift_grinder = bool(
        tactical_scoring_slowed
        and (is_back3_or_5 or is_compact_block_shape)
        and ga_recent <= 1.05
        and (pitch_sot_against is None or pitch_sot_against <= 3.6)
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
    raw_short_rest_flag = bool(p.get("short_rest_fatigue"))
    short_rest = bool(
        (rest_days is not None and rest_days <= 3.6)
        or (rest_days is None and raw_short_rest_flag)
        or (raw_short_rest_flag and rest_days is not None and rest_days <= 3.85)
    )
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
        and not season_away_collapse
        and v_ga_eff < 2.15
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

    # 9) Positional Spine Absences, Suspensions/Yellow Trouble, Predicted Starting 11 & Opponent Formation Matchup
    inj_count = _i(p.get("injuries_count"), 0)
    quest_count = _i(p.get("questionable_count"), 0)
    key_inj_count = _i(p.get("key_injuries_count"), 0)
    gk_key_missing = bool(p.get("gk_key_missing"))
    def_key_missing_cnt = _i(p.get("def_key_missing_count"), 0)
    att_key_missing_cnt = _i(p.get("att_key_missing_count"), 0)

    suspended_count = _i(p.get("suspended_count"), 0)
    key_suspended_count = _i(p.get("key_suspended_count"), 0)
    suspended_names = [str(x).strip() for x in (p.get("suspended_names") or []) if str(x).strip()]
    yellow_trouble_cnt = _i(p.get("yellow_trouble_starters_count"), 0)
    yellow_trouble_names = [str(x).strip() for x in (p.get("yellow_trouble_names") or []) if str(x).strip()]

    predicted_xi_ready = bool(p.get("predicted_xi_ready"))
    expected_formation = str(p.get("expected_formation") or recent_formation or primary_formation or "").strip()
    expected_xi_names = [str(x).strip() for x in (p.get("expected_xi_names") or []) if str(x).strip()]
    exp_core_active = _f(p.get("expected_core_starters_active"))
    expected_core_starters_active = int(round(exp_core_active)) if exp_core_active is not None else None
    expected_missing_core_cnt = _i(p.get("expected_missing_core_count"), key_inj_count)
    untested_backup_cnt = _i(p.get("untested_backup_starters_count"), 0)
    exp_xi_quest_cnt = _i(p.get("expected_xi_questionable_count"), 0)
    exp_xi_rec_goals = _i(p.get("expected_xi_recent_goals"), 0)
    missing_rec_goals = _i(p.get("missing_recent_goals"), 0)
    exp_xi_sea_goals = _i(p.get("expected_xi_season_goals"), 0)
    missing_sea_goals = _i(p.get("missing_season_goals"), 0)

    # `/fixtures/players` Per-Player Ratings, Key Passes, Defensive Actions, Duels & Dribbles
    player_stat_n = _i(p.get("player_stat_matches"), 0)
    exp_xi_rating = _f(p.get("expected_xi_avg_rating"))
    missing_key_rating = _f(p.get("missing_key_avg_rating"))
    exp_xi_kp_pg = _f(p.get("expected_xi_key_passes_pg"))
    missing_kp_pg = _f(p.get("missing_key_passes_pg"))
    exp_xi_def_act_pg = _f(p.get("expected_xi_def_actions_pg"))
    missing_def_act_pg = _f(p.get("missing_def_actions_pg"))
    duel_win_rate = _f(p.get("team_duel_win_rate"))
    dribbles_won_pg = _f(p.get("dribbles_won_pg"))

    confirmed_xi = bool(p.get("confirmed_xi"))

    # `/players/topassists` Playmaker & `/sidelined` Fresh-vs-Long-Term Absence Split
    top_playmaker_name = str(p.get("top_playmaker_name") or "").strip()
    top_playmaker_assists = _i(p.get("top_playmaker_assists"), 0)
    top_playmaker_missing = bool(p.get("top_playmaker_missing"))
    fresh_key_missing_cnt = _i(p.get("fresh_key_missing_count"), 0)
    long_term_absent_cnt = _i(p.get("long_term_absent_count"), 0)
    fresh_missing_names = [str(x).strip() for x in (p.get("fresh_missing_names") or []) if str(x).strip()]
    long_term_missing_names = [str(x).strip() for x in (p.get("long_term_missing_names") or []) if str(x).strip()]

    playmaker_creativity_drained = bool(
        (top_playmaker_missing and top_playmaker_assists >= 4 and (exp_xi_kp_pg is None or exp_xi_kp_pg < 6.5))
        or (missing_kp_pg is not None and exp_xi_kp_pg is not None and missing_kp_pg >= 2.8 and missing_kp_pg > exp_xi_kp_pg * 0.65)
    )
    defensive_ball_winners_drained = bool(
        missing_def_act_pg is not None
        and exp_xi_def_act_pg is not None
        and missing_def_act_pg >= 6.5
        and missing_def_act_pg >= exp_xi_def_act_pg * 0.40
    )
    high_impact_star_missing = bool(
        missing_key_rating is not None
        and exp_xi_rating is not None
        and missing_key_rating >= 7.25
        and (missing_key_rating - exp_xi_rating) >= 0.35
        and fresh_key_missing_cnt >= 1
    )
    long_term_only_injury_illusion = bool(
        not confirmed_xi
        and inj_count >= 2
        and fresh_key_missing_cnt == 0
        and key_suspended_count == 0
        and long_term_absent_cnt >= max(1, inj_count - 1)
    )

    if expected_formation and not recent_formation:
        fm_shape_exp = _parse_formation_shape(expected_formation, backline_type)
        fm_display = fm_shape_exp["fm_display"] or fm_display
        is_back3_or_5 = is_back3_or_5 or fm_shape_exp["is_back3_or_5"]
        is_compact_block_shape = is_compact_block_shape or fm_shape_exp["is_compact_block_shape"]
        is_high_line_shape = is_high_line_shape or fm_shape_exp["is_high_line_shape"]

    # Opponent-Formation Historical Matchup Evidence (25 keys)
    vs_opp_fm_target = str(p.get("vs_opp_fm_target") or "").strip()
    vs_opp_fm_family = str(p.get("vs_opp_fm_family") or "UNKNOWN").strip()
    vs_exact_fm_n = _i(p.get("vs_exact_fm_matches"), 0)
    vs_exact_fm_w = _i(p.get("vs_exact_fm_wins"), 0)
    vs_exact_fm_d = _i(p.get("vs_exact_fm_draws"), 0)
    vs_exact_fm_l = _i(p.get("vs_exact_fm_losses"), 0)
    vs_exact_fm_gf = _f(p.get("vs_exact_fm_gf_pg"))
    vs_exact_fm_ga = _f(p.get("vs_exact_fm_ga_pg"))

    vs_opp_shape_n = _i(p.get("vs_opp_shape_matches"), 0)
    vs_opp_shape_w = _i(p.get("vs_opp_shape_wins"), 0)
    vs_opp_shape_d = _i(p.get("vs_opp_shape_draws"), 0)
    vs_opp_shape_l = _i(p.get("vs_opp_shape_losses"), 0)
    vs_opp_shape_ppg = _f(p.get("vs_opp_shape_ppg"))
    vs_opp_shape_gf = _f(p.get("vs_opp_shape_gf_pg"))
    vs_opp_shape_ga = _f(p.get("vs_opp_shape_ga_pg"))
    vs_opp_shape_sot_for = _f(p.get("vs_opp_shape_sot_for_pg"))
    vs_opp_shape_sot_against = _f(p.get("vs_opp_shape_sot_against_pg"))
    vs_opp_shape_opp_tier = _f(p.get("vs_opp_shape_opp_tier"))

    pair_shape_n = _i(p.get("pair_shape_matches"), 0)
    pair_shape_w = _i(p.get("pair_shape_wins"), 0)
    pair_shape_d = _i(p.get("pair_shape_draws"), 0)
    pair_shape_l = _i(p.get("pair_shape_losses"), 0)
    pair_shape_ppg = _f(p.get("pair_shape_ppg"))
    pair_shape_gf = _f(p.get("pair_shape_gf_pg"))
    pair_shape_ga = _f(p.get("pair_shape_ga_pg"))

    fm_sample_caliber_ok = bool(
        not lower_tier_untested_sample
        and (vs_opp_shape_opp_tier is None or vs_opp_shape_opp_tier >= tier - 0.12)
    )
    formation_matchup_proven_edge = bool(
        fm_sample_caliber_ok
        and vs_opp_fm_family != "UNKNOWN"
        and (
            (vs_exact_fm_n >= 2 and vs_exact_fm_w >= vs_exact_fm_l + 2 and (vs_exact_fm_gf or 0.0) >= (vs_exact_fm_ga or 0.0) + 0.50)
            or (pair_shape_n >= 3 and pair_shape_w >= pair_shape_l + 2 and (pair_shape_ppg or 0.0) >= 2.00 and (pair_shape_gf or 0.0) > (pair_shape_ga or 0.0))
            or (
                vs_opp_shape_n >= 3
                and vs_opp_shape_w >= vs_opp_shape_l + 2
                and (vs_opp_shape_ppg or 0.0) >= 2.00
                and (vs_opp_shape_gf or 0.0) >= (vs_opp_shape_ga or 0.0) + 0.50
                and (vs_opp_shape_sot_for is None or vs_opp_shape_sot_against is None or vs_opp_shape_sot_for >= vs_opp_shape_sot_against)
            )
        )
    )
    formation_matchup_struggle = bool(
        vs_opp_fm_family != "UNKNOWN"
        and (vs_opp_shape_opp_tier is None or vs_opp_shape_opp_tier <= tier + 0.08)
        and (
            (vs_exact_fm_n >= 2 and vs_exact_fm_w == 0 and (vs_exact_fm_l >= 2 or (vs_exact_fm_d >= 1 and vs_exact_fm_l >= 1)) and (vs_exact_fm_gf or 0.0) <= 0.85)
            or (pair_shape_n >= 3 and pair_shape_w == 0 and pair_shape_l >= 2 and (pair_shape_ppg or 9.0) <= 0.65 and (pair_shape_gf or 0.0) < (pair_shape_ga or 0.0))
            or (
                vs_opp_shape_n >= 3
                and vs_opp_shape_w == 0
                and (vs_opp_shape_l >= 2 or (vs_opp_shape_d >= 2 and (vs_opp_shape_gf or 0.0) <= 0.80))
                and (vs_opp_shape_ppg or 9.0) <= 0.70
                and (vs_opp_shape_sot_for is None or vs_opp_shape_sot_against is None or vs_opp_shape_sot_for <= vs_opp_shape_sot_against)
            )
        )
    )
    fam_ko_map = {
        "BACK3_5": "3백·5백블록",
        "BACK4_COMPACT": "4백밀집",
        "BACK4_HIGH_ATTACK": "4백전진형",
    }
    if vs_exact_fm_n >= 2 and vs_opp_fm_target:
        fm_matchup_note_ko = f"상대{vs_opp_fm_target}전 {vs_exact_fm_n}전 {vs_exact_fm_w}승{vs_exact_fm_d}무{vs_exact_fm_l}패({vs_exact_fm_gf or 0.0:.1f}득·{vs_exact_fm_ga or 0.0:.1f}실)"
    elif pair_shape_n >= 2 and vs_opp_fm_family in fam_ko_map:
        fm_matchup_note_ko = f"맞포메이션(vs{fam_ko_map[vs_opp_fm_family]}) {pair_shape_n}전 {pair_shape_w}승{pair_shape_d}무{pair_shape_l}패({pair_shape_gf or 0.0:.1f}득·{pair_shape_ga or 0.0:.1f}실)"
    elif vs_opp_shape_n >= 2 and vs_opp_fm_family in fam_ko_map:
        fm_matchup_note_ko = f"vs{fam_ko_map[vs_opp_fm_family]} {vs_opp_shape_n}전 {vs_opp_shape_w}승{vs_opp_shape_d}무{vs_opp_shape_l}패({vs_opp_shape_gf or 0.0:.1f}득·{vs_opp_shape_ga or 0.0:.1f}실)"
    else:
        fm_matchup_note_ko = ""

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
        or key_suspended_count >= 2
        or (yellow_trouble_cnt >= 3 and (fouls_pg is not None and fouls_pg >= 12.0))
        or (red_cards_recent >= 1 and ((fouls_pg is not None and fouls_pg >= 12.5) or (yellow_cards_pg is not None and yellow_cards_pg >= 2.4)))
        or (fouls_pg is not None and fouls_pg >= 14.8)
        or (yellow_cards_pg is not None and yellow_cards_pg >= 2.9)
    )
    card_suspension_strain = bool(
        key_suspended_count >= 1
        or suspended_count >= 2
        or (
            red_cards_recent >= 1
            and (key_inj_count >= 1 or genuine_mod_rot or (fouls_pg is not None and fouls_pg >= 12.5) or (yellow_cards_pg is not None and yellow_cards_pg >= 2.5))
        )
    )

    # Pre-lineup Predicted Starting-11 integrity vs reserve-only injury noise!
    predicted_best_xi_intact = bool(
        not confirmed_xi
        and predicted_xi_ready
        and len(expected_xi_names) >= 11
        and expected_core_starters_active is not None
        and expected_core_starters_active >= 9
        and untested_backup_cnt <= 1
        and exp_xi_quest_cnt <= 1
        and not gk_key_missing
        and def_key_missing_cnt <= 1
        and not ace_missing
    )
    predicted_xi_weakened = bool(
        not confirmed_xi
        and predicted_xi_ready
        and not long_term_only_injury_illusion
        and (
            fresh_key_missing_cnt >= 3
            or (expected_missing_core_cnt >= 3 and (fresh_key_missing_cnt >= 1 or long_term_absent_cnt == 0))
            or untested_backup_cnt >= 3
            or high_impact_star_missing
            or (expected_missing_core_cnt >= 2 and (exp_xi_quest_cnt >= 2 or key_suspended_count >= 1 or fresh_key_missing_cnt >= 2))
        )
    )
    lineup_firepower_drained = bool(
        (missing_rec_goals >= 3 and missing_rec_goals > exp_xi_rec_goals)
        or (not long_term_only_injury_illusion and missing_sea_goals >= 8 and missing_sea_goals > exp_xi_sea_goals)
        or (playmaker_creativity_drained and (ace_missing or exp_xi_rec_goals <= 3))
    )
    lineup_firepower_intact = bool(
        not playmaker_creativity_drained
        and (
            (exp_xi_rec_goals >= 3 and exp_xi_rec_goals >= missing_rec_goals * 2)
            or (exp_xi_sea_goals >= 10 and exp_xi_sea_goals >= missing_sea_goals * 2)
        )
    )

    fresh_gk_loss = bool(gk_key_missing and not long_term_only_injury_illusion and (confirmed_xi or eff_def_ga >= 1.25 or recent_def_collapse_3 or predicted_xi_ready))
    fresh_def_spine_loss = bool(
        (confirmed_xi and def_key_missing_cnt >= 2)
        or (not long_term_only_injury_illusion and def_key_missing_cnt >= 2 and (eff_def_ga >= 1.25 or recent_def_collapse_3 or key_inj_count >= 3 or key_suspended_count >= 1 or defensive_ball_winners_drained))
        or (not long_term_only_injury_illusion and defensive_ball_winners_drained and def_key_missing_cnt >= 1)
    )
    ace_confirmed_active = bool(confirmed_xi and ace_starting and not ace_missing)
    hot_ace_active = bool(
        bool(ace_name)
        and not ace_missing
        and (
            (
                ace_confirmed_active
                and (
                    ace_recent_goals >= 3
                    or (ace_recent_goals >= 2 and (ace_season_goals >= 8 or (ace_goal_share is not None and ace_goal_share >= 0.36)))
                )
            )
            or (
                not confirmed_xi
                and (
                    ace_recent_goals >= 4
                    or (ace_recent_goals >= 3 and (ace_season_goals >= 7 or (ace_goal_share is not None and ace_goal_share >= 0.38)))
                )
            )
        )
    )
    multi_threat_scoring_depth = bool(
        (distinct_scorers >= 4 and not one_man_scoring_dep and att_key_missing_cnt <= 1)
        or (lineup_firepower_intact and distinct_scorers >= 3 and not lineup_firepower_drained)
    )
    attack_severely_depleted = bool(
        not recent_attack_surge
        and (
            lineup_firepower_drained
            or (confirmed_xi and ((ace_missing and one_man_scoring_dep) or att_key_missing_cnt >= 2 or (ace_missing and (genuine_heavy_rot or genuine_mod_rot))))
            or (not confirmed_xi and ace_missing and one_man_scoring_dep and (gf3 is None or gf3 < 1.45) and not lineup_firepower_intact)
            or (not confirmed_xi and att_key_missing_cnt >= 2 and eff_attack_gf <= 1.20 and not lineup_firepower_intact)
        )
    )

    full_core_xi_ready = bool(
        not fresh_gk_loss
        and not fresh_def_spine_loss
        and not attack_severely_depleted
        and (
            (confirmed_xi and not genuine_heavy_rot and not genuine_mod_rot and (not ace_missing or multi_threat_scoring_depth) and key_inj_count <= 1)
            or predicted_best_xi_intact
            or (not confirmed_xi and core_11_ready and not predicted_xi_weakened and (not ace_missing or multi_threat_scoring_depth) and key_inj_count <= 1 and quest_count <= 1 and key_suspended_count == 0 and red_cards_recent == 0)
        )
    )
    squad_depth_strained = bool(
        fresh_gk_loss
        or fresh_def_spine_loss
        or attack_severely_depleted
        or predicted_xi_weakened
        or high_impact_star_missing
        or (not long_term_only_injury_illusion and (fresh_key_missing_cnt >= 2 or key_inj_count >= 2))
        or (not long_term_only_injury_illusion and key_inj_count >= 1 and (exp_xi_quest_cnt >= 2 or card_suspension_strain))
        or (not long_term_only_injury_illusion and not predicted_best_xi_intact and (inj_count - long_term_absent_cnt + quest_count) >= 5 and (expected_core_starters_active is None or expected_core_starters_active <= 8))
        or (not confirmed_xi and not core_11_ready)
        or card_suspension_strain
    )
    defensive_spine_disrupted = bool(
        fresh_gk_loss
        or fresh_def_spine_loss
        or genuine_heavy_rot
        or (genuine_mod_rot and (recent_def_collapse_3 or def_key_missing_cnt >= 1 or key_inj_count >= 2 or card_suspension_strain))
        or (predicted_xi_weakened and (def_key_missing_cnt >= 1 or untested_backup_cnt >= 3))
        or (squad_depth_strained and (recent_def_collapse_3 or eff_def_ga >= 1.35 or discipline_card_risk))
    )
    lineup_compromised = bool(
        genuine_heavy_rot
        or key_inj_count >= 3
        or expected_missing_core_cnt >= 4
        or untested_backup_cnt >= 4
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

    # 10) xG/xGA, Offsides, Perimeter, Siege-Overload vs True Shield & Tempo Profiles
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
        and not tactical_scoring_slowed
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
            and not tactical_scoring_slowed
            and not playmaker_creativity_drained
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

    # Distinguish true shot-suppressing defensive wall vs keeper-bailout siege survival (`keeper_siege_stressed`)!
    # A team holding opponents to <= 3.1 SOT against and <= 1.08 xGA via blocked perimeter shots (like Juventus 2.2 SOT, 0.93 xGA) is NOT siege-stressed!
    low_danger_shot_suppression = bool(
        (pitch_sot_against is not None and pitch_sot_against <= 3.1)
        and (pitch_xg_against is not None and pitch_xg_against <= 1.08)
    )
    heavy_box_traffic_allowed = bool(
        not low_danger_shot_suppression
        and (
            (inside_against is not None and inside_against >= 8.0 and (pitch_xg_against is None or pitch_xg_against >= 1.22))
            or (shots_against is not None and shots_against >= 14.5 and (pitch_sot_against is None or pitch_sot_against >= 4.0))
            or (pitch_sot_against is not None and pitch_sot_against >= 4.5)
            or (pitch_xg_against is not None and pitch_xg_against >= 1.35)
        )
    )
    keeper_siege_stressed = bool(
        not low_danger_shot_suppression
        and (
            xga_keeper_bailout_fragile
            or (
                defensive_stops_pg is not None
                and defensive_stops_pg >= 5.8
                and (heavy_box_traffic_allowed or (saves_pg is not None and saves_pg >= 3.9 and (pitch_sot_against is None or pitch_sot_against >= 4.3)))
            )
        )
    )
    body_block_wall = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not severe_def_collapse
        and not keeper_siege_stressed
        and not lower_tier_untested_sample
        and blocked_shots is not None
        and (
            (
                not leaking_defense
                and blocked_shots >= 3.3
                and (pitch_sot_against is None or pitch_sot_against <= 3.9)
                and (inside_against is None or inside_against <= 7.2)
                and eff_def_ga <= 1.12
            )
            or (
                blocked_shots >= 4.6
                and (pitch_xg_against is not None and pitch_xg_against <= 1.18)
                and (pitch_sot_against is not None and pitch_sot_against <= 3.7)
            )
        )
    )
    high_volume_stop_wall = bool(
        not leaking_defense
        and not genuine_heavy_rot
        and not gk_key_missing
        and not keeper_siege_stressed
        and not lower_tier_untested_sample
        and defensive_stops_pg is not None
        and defensive_stops_pg >= 6.0
        and (blocked_shots is not None and saves_pg is not None and blocked_shots >= saves_pg)
        and (pitch_sot_against is not None and pitch_sot_against <= 3.8)
        and (inside_against is None or inside_against <= 7.0)
        and (pitch_xg_against is None or pitch_xg_against <= 1.18)
        and loss_2plus_cnt <= 1
        and eff_def_ga <= 1.10
    )
    box_fortress = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not xga_keeper_bailout_fragile
        and not keeper_siege_stressed
        and (
            body_block_wall
            or high_volume_stop_wall
            or (not leaking_defense and inside_against is not None and inside_against <= 5.6 and (pitch_xg_against is None or pitch_xg_against <= 1.15) and eff_def_ga <= 1.08)
            or (not leaking_defense and pitch_sot_against is not None and pitch_sot_against <= 3.3 and (inside_against is None or inside_against <= 6.8) and eff_def_ga <= 1.08)
        )
    )
    solid_shot_suppression = bool(
        not keeper_siege_stressed
        and (
            not reliable_stat_sample
            or (
                (pitch_sot_against is None or pitch_sot_against <= 4.15)
                and (pitch_xg_against is None or pitch_xg_against <= 1.26)
                and (inside_against is None or inside_against <= 7.6)
            )
        )
    )
    solid_defense = bool(
        not genuine_heavy_rot
        and not defensive_spine_disrupted
        and not second_half_collapse_fragile
        and not xga_keeper_bailout_fragile
        and not keeper_siege_stressed
        and not discipline_card_risk
        and (
            box_fortress
            or (
                not leaking_defense
                and solid_shot_suppression
                and (clean_sheet_habit or recent_def_shutout_3 or first_half_lock_habit or (eff_def_ga <= 1.05 and (pitch_sot_against is None or pitch_sot_against <= 3.8)))
            )
        )
    )

    # Tested Competition Caliber Ceilings (`attack_tested_tier`, `shield_tested_tier`)
    attack_tested_tier = round(
        max(tier, sample_opp_tier + 0.06)
        if giant_killer_proven
        else (
            min(tier, sample_opp_tier - 0.04)
            if flat_track_inflated
            else (max(tier, sample_opp_tier) if (steady_attack and not lower_tier_untested_sample) else sample_opp_tier)
        ),
        3,
    )
    shield_tested_tier = round(
        max(tier, sample_opp_tier + 0.06)
        if tough_match_shield_proven
        else (
            min(tier, sample_opp_tier - 0.04)
            if keeper_siege_stressed
            else (max(tier, sample_opp_tier) if (solid_defense and not lower_tier_untested_sample) else sample_opp_tier)
        ),
        3,
    )

    # Natural Match Tempo & Event-Volume Profile (prevents low-tempo 1.00-GA control teams from being forced into Over!)
    venue_total_goals_pg = round(v_gf_eff + v_ga_eff, 2)
    season_venue_total_pg = (
        round(float(season_venue_gf) + float(season_venue_ga), 2)
        if (has_season_venue and season_venue_gf is not None and season_venue_ga is not None)
        else None
    )
    xg_total_pg = (
        round(float(pitch_xg_for) + float(pitch_xg_against), 2)
        if (pitch_xg_for is not None and pitch_xg_against is not None)
        else None
    )
    controlled_low_tempo = bool(
        not style_open_shootout
        and not leaking_defense
        and not severe_def_collapse
        and (
            (
                venue_total_goals_pg <= 2.65
                and avg_tot_5 <= 2.65
                and (
                    (venue_total_goals_pg <= 2.45 and avg_tot_5 <= 2.55 and (xg_total_pg is None or xg_total_pg <= 2.50))
                    or (xg_total_pg is not None and xg_total_pg <= 2.32 and eff_def_ga <= 1.12)
                    or (solid_defense and (first_half_lock_habit or narrow_grinder_habit or style_low_block) and eff_attack_gf <= 1.55)
                )
            )
            or (defensive_shift_grinder and avg_tot_5 <= 2.25)
        )
    )
    open_high_tempo = bool(
        not controlled_low_tempo
        and (
            style_open_shootout
            or (
                (not has_venue_sample or venue_total_goals_pg >= 2.45)
                and (avg_tot_5 >= 2.95 or venue_total_goals_pg >= 3.00 or (xg_total_pg is not None and xg_total_pg >= 2.85))
                and (xg_total_pg is None or xg_total_pg >= 2.55)
                and (leaking_defense or btts_exchange_habit or multi_goal_habit or keeper_siege_stressed)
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
        and not keeper_siege_stressed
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

    # 11) Transparent Step-by-Step Evidence Summary Notes (for audit & human inspection)
    v_label = "홈" if side == "home" else "원정"
    ev_notes: List[str] = [
        f"{display_team}({v_label}·체급 {tier:.2f}/상대평균 {sample_opp_tier:.2f}): 실효 {eff_attack_gf:.2f}득점·{eff_def_ga:.2f}실점"
    ]
    if pitch_sot_for is not None and pitch_sot_against is not None:
        xg_part = f", xG {pitch_xg_for:.2f}:xGA {pitch_xg_against:.2f}" if (pitch_xg_for is not None and pitch_xg_against is not None) else ""
        box_part = f", 박스타격 {pitch_inside_for:.1f}:{inside_against:.1f}" if (pitch_inside_for is not None and inside_against is not None) else ""
        ev_notes.append(f"유효슈팅 {pitch_sot_for:.1f}:{pitch_sot_against:.1f}{box_part}{xg_part}")
    if keeper_siege_stressed:
        ev_notes.append(f"수비과부하(선방·블록 {defensive_stops_pg or 0.0:.1f}회 속 박스슈팅 다량 허용)")
    elif solid_defense:
        ev_notes.append(f"수비제어안정(무실점 {clean_cnt}/{eff_n}회·검증체급 {shield_tested_tier:.2f})")
    if lower_tier_untested_sample:
        ev_notes.append(f"하위체급표본(상대체급 {sample_opp_tier:.2f} 중심·상위강팀 검증 부재)")
    elif weak_only_bully:
        ev_notes.append(
            f"약팀전용양학(하위권전 {vs_weak_n}전 {vs_weak_w}승 {vs_weak_gf or 0.0:.2f}득점 vs 동급전 {vs_peer_n}전 {vs_peer_w}승{vs_peer_d}무{vs_peer_l}패 {vs_peer_gf or 0.0:.2f}득점)"
        )
    elif gauntlet_depressed_stats and non_elite_gf is not None:
        peer_sub = f"·동급전 {vs_peer_gf:.2f}득점" if (vs_peer_n >= 2 and vs_peer_gf is not None) else ""
        ev_notes.append(f"강팀연전착시(상위강팀 {tough_opp5}연전·비강팀상대 {non_elite_gf:.2f}득점{peer_sub})")
    if has_season_venue and season_venue_played >= 5:
        ev_notes.append(f"시즌{v_label} {season_venue_played}전 {season_venue_wins}승{season_venue_draws}무{season_venue_losses}패")
    elif has_recent_venue and v_matches >= 3:
        ev_notes.append(f"최근{v_label} {v_matches}전 {v_win_cnt}승{v_draw_cnt}무{v_loss_cnt}패")
    if fallen_name_bubble and has_prev_season_table:
        ev_notes.append(f"이름값거품제거(전시즌 {prev_season_rank}/{prev_season_tot}위·실전체급 {raw_name_tier:.2f}→{tier:.2f})")
    elif has_prev_season_table and prev_season_ppg is not None:
        ev_notes.append(f"전시즌 {prev_season_rank}/{prev_season_tot}위(승점 {prev_season_ppg:.2f})")
    if not confirmed_xi and predicted_xi_ready and expected_core_starters_active is not None:
        rt_tag = f"·선발평점 {exp_xi_rating:.2f}" if exp_xi_rating is not None else ""
        kp_tag = f"·키패스 {exp_xi_kp_pg:.1f}" if exp_xi_kp_pg is not None else ""
        fresh_tag = f"·신규핵심이탈({','.join(fresh_missing_names[:2])})" if fresh_missing_names else (f"·장기부상적응({long_term_absent_cnt}명)" if long_term_only_injury_illusion else "")
        pm_tag = f"·도우미결장({top_playmaker_name})" if top_playmaker_missing and top_playmaker_name else (f"·도우미({top_playmaker_name} {top_playmaker_assists}도움)" if (top_playmaker_name and top_playmaker_assists >= 3) else "")
        susp_tag = f"·징계결장({','.join(suspended_names[:2])})" if suspended_names else ""
        yel_tag = f"·경고누적주의({len(yellow_trouble_names)}명)" if len(yellow_trouble_names) >= 2 else ""
        ev_notes.append(
            f"예상베스트11(주전 {expected_core_starters_active}/11명{rt_tag}{kp_tag}·선발득점 {exp_xi_rec_goals}골/결장공백 {missing_rec_goals}골{fresh_tag}{pm_tag}{susp_tag}{yel_tag})"
        )
    if fm_matchup_note_ko:
        ev_notes.append(fm_matchup_note_ko)
    if tactical_scoring_slowed and tactical_shift_note:
        ev_notes.append(f"수비안정전환({tactical_shift_note}·1골실속운영)")
    if controlled_low_tempo:
        ev_notes.append(f"저템포실속운영(구장합산 {venue_total_goals_pg:.2f}골·최근 {avg_tot_5:.2f}골)")
    elif open_high_tempo:
        xg_t_str = f"·xG합산 {xg_total_pg:.2f}" if xg_total_pg is not None else ""
        ev_notes.append(f"고템포개방흐름(최근합산 {avg_tot_5:.2f}골·구장 {venue_total_goals_pg:.2f}골{xg_t_str})")

    return {
        "side": side, "team_id": team_id, "team": display_team, "identity_resolved": identity_resolved,
        "tier": tier, "comp_cat": comp_cat, "last_comp_cat": last_comp_cat,
        "sample_opp_tier": sample_opp_tier, "season_opp_tier": season_opp_tier,
        "schedule_difficulty_gap": schedule_difficulty_gap,
        "attack_tested_tier": attack_tested_tier, "shield_tested_tier": shield_tested_tier,
        "lower_tier_untested_sample": lower_tier_untested_sample,
        "opp_tier_avg5": opp_tier_avg5, "opp_tier_avg10": opp_tier_avg10,
        "tough_opp5": tough_opp5, "tough_opp10": tough_opp10,
        "weak_opp5": weak_opp5, "weak_opp10": weak_opp10,
        "matches_n": matches_n, "stat_n": stat_n, "reliable_stat_sample": reliable_stat_sample,
        "eff_n": eff_n, "v_n": v_n, "v_matches": v_matches, "v_stat_n": v_stat_n, "form_str": form_str,
        "gf3": gf3, "ga3": ga3, "ppg3": ppg3, "gf5": gf5, "ga5": ga5, "gf10": gf10, "ga10": ga10,
        "ppg5": ppg5, "ppg10": ppg10, "venue_ppg": venue_ppg, "gf_eff": gf_recent, "ga_eff": ga_recent,
        "avg_tot_5": avg_tot_5, "v_gf": v_gf_eff, "v_ga": v_ga_eff, "has_venue_sample": has_venue_sample,
        "venue_total_goals_pg": venue_total_goals_pg, "season_venue_total_pg": season_venue_total_pg,
        "xg_total_pg": xg_total_pg, "controlled_low_tempo": controlled_low_tempo, "open_high_tempo": open_high_tempo,
        "has_season_venue": has_season_venue, "season_played": season_played,
        "season_gf_pg": season_gf_pg, "season_ga_pg": season_ga_pg,
        "season_venue_played": season_venue_played, "season_venue_gf": season_venue_gf,
        "season_venue_ga": season_venue_ga, "season_venue_ppg": season_venue_ppg,
        "season_venue_win_r": season_venue_win_r, "season_venue_unb_r": season_venue_unb_r,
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
        "ht_n": ht_n, "fh_gf": fh_gf, "fh_ga": fh_ga, "sh_gf": sh_gf, "sh_ga": sh_ga,
        "ht_cs_rate": ht_cs_rate, "sh_surge_cnt": sh_surge_cnt, "sh_collapse_cnt": sh_collapse_cnt,
        "first_half_total_pg": first_half_total_pg, "second_half_total_pg": second_half_total_pg,
        "first_half_lock_habit": first_half_lock_habit, "second_half_finisher": second_half_finisher,
        "second_half_collapse_fragile": second_half_collapse_fragile,
        "eff_attack_gf": round(eff_attack_gf, 2), "eff_def_ga": round(eff_def_ga, 2),
        "tactical_attack_collapsed": tactical_attack_collapsed,
        "recent_wins_3": recent_wins_3, "recent_losses_3": recent_losses_3,
        "recent_attack_surge": recent_attack_surge, "recent_attack_drought_3": recent_attack_drought_3,
        "recent_def_collapse_3": recent_def_collapse_3, "recent_def_shutout_3": recent_def_shutout_3,
        "short_term_form_rising": short_term_form_rising, "short_term_form_slump": short_term_form_slump,
        "sustained_season_class": sustained_season_class,
        "venue_stronghold": venue_stronghold, "venue_slump": venue_slump,
        "away_travel_dropoff": away_travel_dropoff, "home_fortress_boost": home_fortress_boost,
        "scored_rate": scored_rate, "failed_score_rate": failed_score_rate, "clean_sheet_rate": clean_sheet_rate,
        "scored_2plus_rate": scored_2plus_rate, "conceded_2plus_rate": conceded_2plus_rate,
        "scored_3plus_rate": scored_3plus_rate, "conceded_3plus_rate": conceded_3plus_rate,
        "btts_rate": btts_rate, "win_2plus_rate": win_2plus_rate, "loss_2plus_rate": loss_2plus_rate, "one_goal_rate": one_goal_rate,
        "venue_scored_rate": venue_scored_rate, "venue_scored_2plus_rate": venue_scored_2plus_rate,
        "venue_clean_rate": venue_clean_rate, "venue_conceded_2plus_rate": venue_conceded_2plus_rate,
        "venue_win_rate": venue_win_rate, "venue_unbeaten_rate": venue_unbeaten_rate,
        "scored_cnt": scored_cnt, "blank_cnt": blank_cnt, "clean_cnt": clean_cnt,
        "scored_2plus_cnt": scored_2plus_cnt, "conceded_2plus_cnt": conceded_2plus_cnt,
        "scored_3plus_cnt": scored_3plus_cnt, "conceded_3plus_cnt": conceded_3plus_cnt,
        "btts_cnt": btts_cnt, "win_2plus_cnt": win_2plus_cnt, "loss_2plus_cnt": loss_2plus_cnt, "one_goal_cnt": one_goal_cnt,
        "margin_killer_habit": margin_killer_habit, "narrow_grinder_habit": narrow_grinder_habit,
        "resists_multi_goal_loss": resists_multi_goal_loss, "btts_exchange_habit": btts_exchange_habit,
        "v_win_cnt": v_win_cnt, "v_unbeaten_cnt": v_unbeaten_cnt,
        "multi_goal_habit": multi_goal_habit, "three_goal_habit": three_goal_habit, "blank_majority": blank_majority,
        "multi_concede_habit": multi_concede_habit, "heavy_loss_habit": heavy_loss_habit, "clean_sheet_habit": clean_sheet_habit,
        "conceded_streak": conceded_streak, "scored_streak": scored_streak,
        "opp_adj_gd": opp_adj_gd, "form_momentum": form_momentum,
        "sot_for": pitch_sot_for, "sot_against": pitch_sot_against, "sot_net_diff": sot_net_diff,
        "raw_sot_for": sot_for, "raw_sot_against": sot_against,
        "v_sot_for": v_sot_for, "v_sot_against": v_sot_against,
        "inside_for": pitch_inside_for, "inside_against": inside_against, "box_net_diff": box_net_diff,
        "v_inside_for": v_inside_for,
        "outside_for": outside_for, "outside_against": outside_against,
        "shots_for": shots_for, "shots_against": shots_against,
        "xg_for": pitch_xg_for, "xg_against": pitch_xg_against,
        "v_xg_for": v_xg_for, "v_xg_against": v_xg_against,
        "xg_backed_attack": xg_backed_attack, "xg_clinical_overperform": xg_clinical_overperform,
        "xg_wasteful_finishing": xg_wasteful_finishing, "xga_leaking_confirm": xga_leaking_confirm,
        "xga_keeper_bailout_fragile": xga_keeper_bailout_fragile,
        "keeper_siege_stressed": keeper_siege_stressed,
        "poss": poss, "pass_acc": pass_acc, "corners_for": corners_for, "corners_against": corners_against,
        "offsides_pg": offsides_pg,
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
        "ace_goal_share": ace_goal_share, "distinct_scorers": distinct_scorers,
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
        "proven_home_win_dominance": proven_home_win_dominance,
        "proven_away_road_warrior": proven_away_road_warrior,
        "chronic_venue_loser": chronic_venue_loser,
        "season_venue_wins": season_venue_wins, "season_venue_draws": season_venue_draws, "season_venue_losses": season_venue_losses,
        "v_draw_cnt": v_draw_cnt, "v_loss_cnt": v_loss_cnt,
        "suspended_count": suspended_count, "key_suspended_count": key_suspended_count, "suspended_names": suspended_names,
        "yellow_trouble_cnt": yellow_trouble_cnt, "yellow_trouble_names": yellow_trouble_names,
        "predicted_xi_ready": predicted_xi_ready, "expected_formation": expected_formation, "expected_xi_names": expected_xi_names,
        "expected_core_starters_active": expected_core_starters_active, "expected_missing_core_cnt": expected_missing_core_cnt,
        "untested_backup_cnt": untested_backup_cnt, "exp_xi_quest_cnt": exp_xi_quest_cnt,
        "exp_xi_rec_goals": exp_xi_rec_goals, "missing_rec_goals": missing_rec_goals,
        "exp_xi_sea_goals": exp_xi_sea_goals, "missing_sea_goals": missing_sea_goals,
        "predicted_best_xi_intact": predicted_best_xi_intact, "predicted_xi_weakened": predicted_xi_weakened,
        "lineup_firepower_drained": lineup_firepower_drained, "lineup_firepower_intact": lineup_firepower_intact,
        "formation_matchup_proven_edge": formation_matchup_proven_edge,
        "formation_matchup_struggle": formation_matchup_struggle,
        "fm_matchup_note_ko": fm_matchup_note_ko,
        "raw_name_tier": raw_name_tier, "fallen_name_bubble": fallen_name_bubble, "surging_challenger_class": surging_challenger_class,
        "has_prev_season_table": has_prev_season_table, "prev_season_rank": prev_season_rank, "prev_season_tot": prev_season_tot,
        "prev_season_ppg": prev_season_ppg, "prev_season_gd_pg": prev_season_gd_pg,
        "early_15_gf_share": early_15_gf_share, "early_15_ga_share": early_15_ga_share,
        "late_76_gf_share": late_76_gf_share, "late_76_ga_share": late_76_ga_share,
        "season_sh_gf_share": season_sh_gf_share, "season_sh_ga_share": season_sh_ga_share,
        "season_main_formation": season_main_formation,
        "season_pen_scored": season_pen_scored, "season_pen_missed": season_pen_missed,
        "early_blitz_habit": early_blitz_habit, "early_concede_fragile": early_concede_fragile,
        "half_stat_n": half_stat_n, "fh_sot_for": fh_sot_for, "sh_sot_for": sh_sot_for,
        "fh_sot_against": fh_sot_against, "sh_sot_against": sh_sot_against,
        "fh_xg_for": fh_xg_for, "sh_xg_for": sh_xg_for, "fh_xg_against": fh_xg_against, "sh_xg_against": sh_xg_against,
        "second_half_shot_surge": second_half_shot_surge, "second_half_shot_leak": second_half_shot_leak,
        "tactical_scoring_slowed": tactical_scoring_slowed, "defensive_shift_grinder": defensive_shift_grinder,
        "player_stat_n": player_stat_n, "exp_xi_rating": exp_xi_rating, "missing_key_rating": missing_key_rating,
        "exp_xi_kp_pg": exp_xi_kp_pg, "missing_kp_pg": missing_kp_pg,
        "exp_xi_def_act_pg": exp_xi_def_act_pg, "missing_def_act_pg": missing_def_act_pg,
        "duel_win_rate": duel_win_rate, "dribbles_won_pg": dribbles_won_pg,
        "top_playmaker_name": top_playmaker_name, "top_playmaker_assists": top_playmaker_assists, "top_playmaker_missing": top_playmaker_missing,
        "fresh_key_missing_cnt": fresh_key_missing_cnt, "long_term_absent_cnt": long_term_absent_cnt,
        "fresh_missing_names": fresh_missing_names, "long_term_missing_names": long_term_missing_names,
        "playmaker_creativity_drained": playmaker_creativity_drained,
        "defensive_ball_winners_drained": defensive_ball_winners_drained,
        "high_impact_star_missing": high_impact_star_missing,
        "long_term_only_injury_illusion": long_term_only_injury_illusion,
        "vs_peer_n": vs_peer_n, "vs_peer_w": vs_peer_w, "vs_peer_d": vs_peer_d, "vs_peer_l": vs_peer_l,
        "vs_peer_gf": vs_peer_gf, "vs_peer_ga": vs_peer_ga, "vs_peer_ppg": vs_peer_ppg,
        "vs_peer_sot_for": vs_peer_sot_for, "vs_peer_sot_against": vs_peer_sot_against,
        "vs_peer_xg_for": vs_peer_xg_for, "vs_peer_xg_against": vs_peer_xg_against,
        "vs_weak_n": vs_weak_n, "vs_weak_w": vs_weak_w, "vs_weak_gf": vs_weak_gf, "vs_weak_ga": vs_weak_ga, "vs_weak_ppg": vs_weak_ppg,
        "weak_only_bully": weak_only_bully, "peer_battle_proven": peer_battle_proven,
        "post_shift_n": post_shift_n, "post_shift_gf": post_shift_gf, "post_shift_ga": post_shift_ga, "post_shift_sot": post_shift_sot,
        "leaking_defense": leaking_defense, "solid_defense": solid_defense, "scoring_resistance": scoring_resistance,
        "evidence_notes_ko": " | ".join(ev_notes),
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
    """Read and contextualize all 26/26 keys of `stats_extractor.summarize_overseas_market()` as pure reference signals.

    - ZERO interference in Stages 1~3 pitch score derivation.
    - Preserves full 1X2, 2-way Asian Handicap, 3-way European Handicap (`±1 / ±2 핸디무` included),
      and multi-line Totals (`2.5 / 3.5 / 4.5`) opening-to-current flow, RLM, and shallow-spread cautions.
    """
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
    ov_3way_tossup = bool(
        oh > 1.0
        and od > 1.0
        and oa > 1.0
        and (1.0 / min(oh, oa)) <= ((1.0 / od) + (1.0 / max(oh, oa)))
        and (max(oh, oa) - min(oh, oa)) <= abs(od - max(oh, oa))
    )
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

    # Full Asian & 3-Way Euro Handicap (`home`, `draw`, `away`) line quotes — including `±1 / ±2 핸디무` reference!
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
    fair_eh_m2 = _lookup_line_dict(fair_eh, -2.0)
    fair_eh_p2 = _lookup_line_dict(fair_eh, 2.0)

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

    # Genuine Shallow Asian Handicap Cautions (replaces dead `False` placeholders!)
    ov_home_shallow_ah_caution = bool(
        multi_book_consensus
        and ov_fav_side == "home"
        and ah_line is not None
        and ah_line > -0.50
        and (eff_ah_shift >= 0.12 or "home" in rev_sides or (a_drop_ah > h_drop_ah + 0.03))
    )
    ov_away_shallow_ah_caution = bool(
        multi_book_consensus
        and ov_fav_side == "away"
        and ah_line is not None
        and ah_line < 0.50
        and (eff_ah_shift <= -0.12 or "away" in rev_sides or (h_drop_ah > a_drop_ah + 0.03))
    )

    # 3-Way Euro Handicap exact 1-goal & 2-goal draw (`±1 핸디무` / `±2 핸디무`) overseas pricing & drop signals
    eh_m1_draw_drop = _fn((_lookup_line_dict(eh_drop, -1.0)).get("draw"), 0.0)
    eh_p1_draw_drop = _fn((_lookup_line_dict(eh_drop, 1.0)).get("draw"), 0.0)
    eh_m2_draw_drop = _fn((_lookup_line_dict(eh_drop, -2.0)).get("draw"), 0.0)
    eh_p2_draw_drop = _fn((_lookup_line_dict(eh_drop, 2.0)).get("draw"), 0.0)
    ov_eh_m1_draw_backed = bool(eh_m1_draw_drop >= 0.025 or _fn(fair_eh_m1.get("draw"), 0.0) >= 0.26)
    ov_eh_p1_draw_backed = bool(eh_p1_draw_drop >= 0.025 or _fn(fair_eh_p1.get("draw"), 0.0) >= 0.26)
    ov_eh_m2_draw_backed = bool(eh_m2_draw_drop >= 0.025 or _fn(fair_eh_m2.get("draw"), 0.0) >= 0.22)
    ov_eh_p2_draw_backed = bool(eh_p2_draw_drop >= 0.025 or _fn(fair_eh_p2.get("draw"), 0.0) >= 0.22)

    # Full Totals lines (`2.5`, `3.5`, `4.5` / `main_totals_line` + `opening_main_totals_line` shift + `totals_drop_by_line`)
    eff_tot_shift = tot_line_shift
    if eff_tot_shift == 0.0 and op_tot_line is not None and tot_line is not None:
        eff_tot_shift = round(tot_line - op_tot_line, 3)
    dp_t25 = _lookup_line_dict(tot_drop_by_line, 2.5)
    dp_t35 = _lookup_line_dict(tot_drop_by_line, 3.5)
    dp_t45 = _lookup_line_dict(tot_drop_by_line, 4.5)
    over_drop_val = max(_fn(tot_drop.get("over"), 0.0), _fn(dp_t25.get("over"), 0.0), _fn(dp_t35.get("over"), 0.0), _fn(dp_t45.get("over"), 0.0))
    under_drop_val = max(_fn(tot_drop.get("under"), 0.0), _fn(dp_t25.get("under"), 0.0), _fn(dp_t35.get("under"), 0.0), _fn(dp_t45.get("under"), 0.0))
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
    tot45_q = _lookup_line_dict(tot_by_line, 4.5)
    fair_tot45 = _lookup_line_dict(fair_tot, 4.5)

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

    ov_o45 = _fn(tot45_q.get("over"), 0.0)
    ov_u45 = _fn(tot45_q.get("under"), 0.0)
    ov_45_fav_dir = "neutral"
    if ov_o45 > 1.0 and ov_u45 > 1.0 and abs(ov_o45 - ov_u45) >= 0.08:
        ov_45_fav_dir = "over" if ov_o45 < ov_u45 else "under"
    elif _fn(fair_tot45.get("over"), 0.0) > _fn(fair_tot45.get("under"), 0.0) + 0.04:
        ov_45_fav_dir = "over"
    elif _fn(fair_tot45.get("under"), 0.0) > _fn(fair_tot45.get("over"), 0.0) + 0.04:
        ov_45_fav_dir = "under"

    ov_high_totals_line_open = bool(tot_line is not None and tot_line >= 3.0)
    ov_low_totals_line_open = bool(tot_line is not None and tot_line <= 2.25)

    # Human-readable overseas reference note for transparent reasoning traces
    mk_notes: List[str] = []
    if avail:
        if oh > 1.0 and od > 1.0 and oa > 1.0:
            op_txt = f"(오프닝 {open_oh:.2f}/{open_od:.2f}/{open_oa:.2f})" if (open_oh > 1.0 and open_oa > 1.0) else ""
            mk_notes.append(f"해외1X2 {oh:.2f}/{od:.2f}/{oa:.2f}{op_txt}")
        if ah_line is not None:
            op_ah_txt = f"(초기 {op_ah_line:+g})" if (op_ah_line is not None and abs(ah_line - op_ah_line) >= 0.05) else ""
            mk_notes.append(f"주력AH {ah_line:+g}{op_ah_txt}")
        if tot_line is not None:
            mk_notes.append(f"주력언오버 {tot_line:g}({tot_steam if tot_steam != 'neutral' else ov_25_fav_dir})")
        if rlm:
            mk_notes.append("역배당흐름(RLM)감지")

    return {
        "available": avail, "bookmaker_count": bk_count, "multi_book_consensus": multi_book_consensus,
        "oh": oh, "od": od, "oa": oa,
        "open_oh": open_oh, "open_od": open_od, "open_oa": open_oa,
        "fh": fh, "fd": fd, "fa": fa, "ov_3way_tossup": ov_3way_tossup,
        "ov_fav_side": ov_fav_side, "ov_fav_flipped_to": ov_fav_flipped_to,
        "ov_fair_leader": ov_fair_leader, "ov_fair_draw_strong": ov_fair_draw_strong,
        "h_drop_1x2": h_drop_1x2, "d_drop_1x2": d_drop_1x2, "a_drop_1x2": a_drop_1x2,
        "h_drop_ah": h_drop_ah, "a_drop_ah": a_drop_ah,
        "steam_sides": steam_sides, "reverse_sides": rev_sides, "ah_steam_sides": ah_steam,
        "ah_line": ah_line, "op_ah_line": op_ah_line, "ah_shift_home": eff_ah_shift,
        "ah_line_deepened_side": ah_line_deepened_side,
        "ah_by_line": ah_by_line, "fair_ah": fair_ah,
        "ov_home_margin_line_backed": ov_home_margin_line_backed,
        "ov_away_margin_line_backed": ov_away_margin_line_backed,
        "ov_home_shallow_ah_caution": ov_home_shallow_ah_caution,
        "ov_away_shallow_ah_caution": ov_away_shallow_ah_caution,
        "ov_eh_m1_draw_backed": ov_eh_m1_draw_backed,
        "ov_eh_p1_draw_backed": ov_eh_p1_draw_backed,
        "ov_eh_m2_draw_backed": ov_eh_m2_draw_backed,
        "ov_eh_p2_draw_backed": ov_eh_p2_draw_backed,
        "eh_m1_draw_drop": eh_m1_draw_drop, "eh_p1_draw_drop": eh_p1_draw_drop,
        "eh_m2_draw_drop": eh_m2_draw_drop, "eh_p2_draw_drop": eh_p2_draw_drop,
        "eh_by_line": eh_by_line, "fair_eh": fair_eh,
        "eh_m1_q": eh_m1_q, "eh_p1_q": eh_p1_q, "eh_m2_q": eh_m2_q, "eh_p2_q": eh_p2_q,
        "fair_eh_m1": fair_eh_m1, "fair_eh_p1": fair_eh_p1, "fair_eh_m2": fair_eh_m2, "fair_eh_p2": fair_eh_p2,
        "eh_drop": eh_drop, "tot_by_line": tot_by_line, "fair_tot": fair_tot,
        "tot_line": tot_line, "op_tot_line": op_tot_line, "tot_line_shift": eff_tot_shift,
        "over_drop_val": over_drop_val, "under_drop_val": under_drop_val,
        "ov_o25": ov_o25, "ov_u25": ov_u25, "ov_25_fav_dir": ov_25_fav_dir,
        "ov_o35": ov_o35, "ov_u35": ov_u35, "ov_35_fav_dir": ov_35_fav_dir,
        "ov_o45": ov_o45, "ov_u45": ov_u45, "ov_45_fav_dir": ov_45_fav_dir,
        "ov_high_totals_line_open": ov_high_totals_line_open,
        "ov_low_totals_line_open": ov_low_totals_line_open,
        "tot_steam": tot_steam, "rlm": rlm,
        "market_note_ko": " · ".join(mk_notes) if mk_notes else "해외배당 미수집",
    }

# ---------------------------------------------------------------------------
# 3. Pure 4-Step Football Causal Matchup & Market-Reference Engine (Stage 2)
#    (ZERO Checkbox Pillar Counting, ZERO Odds in Score Derivation, Full Reasoning Trace)
# ---------------------------------------------------------------------------
def _is_high_event_shootout(
    hp: Dict[str, Any],
    ap: Dict[str, Any],
    *,
    home_division_mismatch: bool,
    away_division_mismatch: bool,
    h2h_avail: bool,
    h2h_tot: int,
    h2h_goals: float,
    h2h_btts_habit: bool,
    h2h_high_scoring: bool,
    h2h_low_scoring: bool,
    bad_weather: bool,
) -> bool:
    """Detect genuine bilateral open-play shootouts organically from caliber-matched pitch & H2H evidence."""
    if home_division_mismatch or away_division_mismatch:
        return False
    if (hp["solid_defense"] and ap["solid_defense"]) or (hp["style_low_block"] and ap["style_low_block"]):
        return False
    if hp["controlled_low_tempo"] and ap["controlled_low_tempo"]:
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
        (hp["leaking_defense"] or hp["keeper_siege_stressed"] or hp["eff_def_ga"] >= 1.32 or hp["xga_keeper_bailout_fragile"] or hp["second_half_collapse_fragile"])
        and (ap["leaking_defense"] or ap["keeper_siege_stressed"] or ap["eff_def_ga"] >= 1.32 or ap["xga_keeper_bailout_fragile"] or ap["second_half_collapse_fragile"])
    )
    if not both_shields_open:
        return False

    mutual_btts_clash = bool(hp["btts_exchange_habit"] and ap["btts_exchange_habit"] and (combined_attack >= 2.70 or both_box_active))
    return bool(
        (hp["open_high_tempo"] and ap["open_high_tempo"])
        or (hp["style_open_shootout"] and ap["style_open_shootout"])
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
    bm_hcap_steam_home = bool(any("핸디승" in s for s in steam_opts) and not any("핸디승" in r for r in rev_opts))
    bm_hcap_steam_away = bool(any("핸디패" in s for s in steam_opts) and not any("핸디패" in r for r in rev_opts))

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
    home_division_mismatch: bool,
    away_division_mismatch: bool,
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
    """Derive `(hg, ag, pitch_leader, scenario_meta)` via Pure Causal Matchup Chain.

    - ZERO `0/1` checkbox pillar counting (7-item checkbox scoreboard completely abolished!).
    - ZERO betting odds input, ZERO percentage/ratio blends.
    - Directly models:
      (A) Competition-caliber & opponent-tier context matching (`h_matchup_*`, `a_matchup_*`)
      (B) Match tempo & spatial openness (`LOCKED_LOW_TEMPO`, `BILATERAL_OPEN_SHOOTOUT`, `ONE_WAY_SIEGE`, `TACTICAL_COUNTER_CONTEST`, `BALANCED_TACTICAL_BATTLE`)
      (C) Home Sword vs Away Shield `(h_1, h_2, h_3)` & Away Sword vs Home Shield `(a_1, a_2, a_3)`
      (D) Unanswered causal winning mechanisms vs head-on collision equilibrium -> `(hg, ag)` + `scenario_scores`.
    """
    # --- A. Caliber-Contextualized Attack, Shooting & Defensive Views ---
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
        home_division_mismatch
        or home_table_edge
        or hp["tier"] >= ap["tier"] + 0.05
        or (hp["has_table_standing"] and hp["rank"] <= max(3, hp["total_teams"] // 6))
    )
    a_is_elite_opp_for_h = bool(
        away_division_mismatch
        or away_table_edge
        or ap["tier"] >= hp["tier"] + 0.05
        or (ap["has_table_standing"] and ap["rank"] <= max(3, ap["total_teams"] // 6))
    )
    a_is_weak_opp_for_h = bool(
        not a_is_elite_opp_for_h
        and (home_division_mismatch or home_table_edge or home_upper_vs_lower or hp["tier"] >= ap["tier"] + 0.04)
        and (ap["in_relegation_zone"] or ap["away_travel_dropoff"] or ap["venue_slump"] or ap["leaking_defense"] or home_upper_vs_lower or home_division_mismatch)
    )
    h_is_weak_opp_for_a = bool(
        not h_is_elite_opp_for_a
        and (away_division_mismatch or away_table_edge or away_upper_vs_lower or ap["tier"] >= hp["tier"] + 0.04)
        and (hp["in_relegation_zone"] or hp["venue_slump"] or hp["leaking_defense"] or away_upper_vs_lower or away_division_mismatch)
    )

    a_is_peer_opp_for_h = bool(not a_is_elite_opp_for_h and not a_is_weak_opp_for_h)
    h_is_peer_opp_for_a = bool(not h_is_elite_opp_for_a and not h_is_weak_opp_for_a)

    h_matchup_gf = (
        hp["vs_tough_gf"]
        if (a_is_elite_opp_for_h and hp["flat_track_inflated"] and hp["vs_tough_gf"] is not None)
        else (
            min(hp["eff_attack_gf"], hp["vs_peer_gf"])
            if (a_is_peer_opp_for_h and hp["weak_only_bully"] and hp["vs_peer_gf"] is not None)
            else (
                max(hp["eff_attack_gf"], min(2.60, hp["non_elite_gf"]))
                if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and not hp["tactical_scoring_slowed"] and hp["non_elite_gf"] is not None)
                else (
                    max(hp["eff_attack_gf"], min(2.10, hp["vs_peer_gf"]))
                    if (a_is_peer_opp_for_h and hp["gauntlet_depressed_stats"] and not hp["tactical_scoring_slowed"] and hp["vs_peer_n"] >= 2 and hp["vs_peer_gf"] is not None)
                    else hp["eff_attack_gf"]
                )
            )
        )
    )
    a_matchup_gf = (
        ap["vs_tough_gf"]
        if (h_is_elite_opp_for_a and ap["flat_track_inflated"] and ap["vs_tough_gf"] is not None)
        else (
            min(ap["eff_attack_gf"], ap["vs_peer_gf"])
            if (h_is_peer_opp_for_a and ap["weak_only_bully"] and ap["vs_peer_gf"] is not None)
            else (
                max(ap["eff_attack_gf"], min(2.60, ap["non_elite_gf"]))
                if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and not ap["tactical_scoring_slowed"] and ap["non_elite_gf"] is not None)
                else (
                    max(ap["eff_attack_gf"], min(2.10, ap["vs_peer_gf"]))
                    if (h_is_peer_opp_for_a and ap["gauntlet_depressed_stats"] and not ap["tactical_scoring_slowed"] and ap["vs_peer_n"] >= 2 and ap["vs_peer_gf"] is not None)
                    else ap["eff_attack_gf"]
                )
            )
        )
    )
    h_matchup_sot = (
        hp["vs_tough_sot_for"]
        if (a_is_elite_opp_for_h and hp["flat_track_inflated"] and hp["vs_tough_sot_for"] is not None)
        else (
            hp["vs_peer_sot_for"]
            if (a_is_peer_opp_for_h and hp["weak_only_bully"] and hp["vs_peer_sot_for"] is not None)
            else (
                max(hp["sot_for"] or 0.0, hp["non_elite_sot_for"] or 0.0)
                if (a_is_weak_opp_for_h and hp["gauntlet_depressed_stats"] and (hp["sot_for"] is not None or hp["non_elite_sot_for"] is not None))
                else hp["sot_for"]
            )
        )
    )
    a_matchup_sot = (
        ap["vs_tough_sot_for"]
        if (h_is_elite_opp_for_a and ap["flat_track_inflated"] and ap["vs_tough_sot_for"] is not None)
        else (
            ap["vs_peer_sot_for"]
            if (h_is_peer_opp_for_a and ap["weak_only_bully"] and ap["vs_peer_sot_for"] is not None)
            else (
                max(ap["sot_for"] or 0.0, ap["non_elite_sot_for"] or 0.0)
                if (h_is_weak_opp_for_a and ap["gauntlet_depressed_stats"] and (ap["sot_for"] is not None or ap["non_elite_sot_for"] is not None))
                else ap["sot_for"]
            )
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

    # Structural Class Superiority (strictly suppresses lower-division face-value form illusions!)
    h_class_sup = bool(
        home_division_mismatch
        or home_table_edge
        or home_upper_vs_lower
        or (not away_division_mismatch and hp["tier"] >= ap["tier"] + 0.04)
        or (not away_division_mismatch and hp["sustained_season_class"] and not ap["sustained_season_class"] and hp["opp_adj_gd"] >= ap["opp_adj_gd"] + 0.35)
    )
    a_class_sup = bool(
        away_division_mismatch
        or away_table_edge
        or away_upper_vs_lower
        or (not home_division_mismatch and ap["tier"] >= hp["tier"] + 0.04)
        or (not home_division_mismatch and ap["sustained_season_class"] and not hp["sustained_season_class"] and ap["opp_adj_gd"] >= hp["opp_adj_gd"] + 0.35)
    )

    def _has_high_volume_chance_creation(tm: Dict[str, Any], sot_m: Optional[float], xg_m: Optional[float], *, vs_superior_div: bool) -> bool:
        if vs_superior_div and not tm["giant_killer_proven"]:
            return False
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

    h_elite_chance_vol = _has_high_volume_chance_creation(hp, h_matchup_sot, h_matchup_xg, vs_superior_div=away_division_mismatch)
    a_elite_chance_vol = _has_high_volume_chance_creation(ap, a_matchup_sot, a_matchup_xg, vs_superior_div=home_division_mismatch)

    # Short-rest favorite facing rested intact compact / 3-back defensive shell (e.g., pre-rotation PSV vs Telstar)
    h_short_rest_vs_shell = bool(
        (hp["short_rest"] or hp["post_continental_hangover"])
        and rest_gap_home_minus_away <= -3.0
        and not ap["heavy_rotation"]
        and not ap["defensive_spine_disrupted"]
        and not ap["keeper_siege_stressed"]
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
        and not hp["keeper_siege_stressed"]
        and (
            hp["shifted_to_defensive_shell"]
            or hp["is_back3_or_5"]
            or hp["tactical_attack_collapsed"]
            or (hp["formation_changed"] and hp["shift_gf_delta"] <= -0.50)
            or hp["is_compact_block_shape"]
            or hp["style_low_block"]
        )
    )

    # --- B. Match Tempo & Spatial Openness Regime ---
    both_low_block_lock = bool(
        not shootout_env
        and not h2h_high_scoring
        and not h_elite_chance_vol
        and not a_elite_chance_vol
        and not home_division_mismatch
        and not away_division_mismatch
        and (hp["controlled_low_tempo"] or hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["toothless_attack"] or hp["first_half_lock_habit"])
        and (ap["controlled_low_tempo"] or ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["toothless_attack"] or ap["first_half_lock_habit"])
    )
    home_imposes_low_tempo = bool(
        not shootout_env
        and not away_division_mismatch
        and not a_elite_chance_vol
        and hp["controlled_low_tempo"]
        and not hp["leaking_defense"]
        and (ap["controlled_low_tempo"] or ap["away_travel_dropoff"] or ap["post_continental_hangover"] or ap["short_rest"] or ap["toothless_attack"] or not ap["open_high_tempo"])
    )
    away_imposes_low_tempo = bool(
        not shootout_env
        and not home_division_mismatch
        and not h_elite_chance_vol
        and ap["controlled_low_tempo"]
        and not ap["leaking_defense"]
        and (hp["controlled_low_tempo"] or hp["venue_slump"] or hp["post_continental_hangover"] or hp["short_rest"] or hp["toothless_attack"] or not hp["open_high_tempo"])
    )
    low_tempo_locked_game = bool(both_low_block_lock or home_imposes_low_tempo or away_imposes_low_tempo)

    # Caliber-verified shot quality comparisons (never credits lower-division unverified stats against a top-flight team!)
    h_sot_outshoots = bool(
        not away_division_mismatch
        and h_matchup_sot is not None
        and a_matchup_sot is not None
        and (h_matchup_sot >= a_matchup_sot + 0.45 or home_division_mismatch)
    )
    a_sot_outshoots = bool(
        not home_division_mismatch
        and h_matchup_sot is not None
        and a_matchup_sot is not None
        and (a_matchup_sot >= h_matchup_sot + 0.45 or away_division_mismatch)
    )
    h_box_outshoots = bool(
        not away_division_mismatch
        and hp["inside_for"] is not None
        and ap["inside_for"] is not None
        and (hp["inside_for"] >= ap["inside_for"] + 0.80 or home_division_mismatch)
    )
    a_box_outshoots = bool(
        not home_division_mismatch
        and hp["inside_for"] is not None
        and ap["inside_for"] is not None
        and (ap["inside_for"] >= hp["inside_for"] + 0.80 or away_division_mismatch)
    )
    h_xg_outcreates = bool(
        not away_division_mismatch
        and h_matchup_xg is not None
        and a_matchup_xg is not None
        and h_matchup_xg >= a_matchup_xg + 0.18
        and not hp["xg_wasteful_finishing"]
    )
    a_xg_outcreates = bool(
        not home_division_mismatch
        and h_matchup_xg is not None
        and a_matchup_xg is not None
        and a_matchup_xg >= h_matchup_xg + 0.18
        and not ap["xg_wasteful_finishing"]
    )

    h_xi_quality_leads = bool(
        not away_division_mismatch
        and (
            (hp["exp_xi_rating"] is not None and ap["exp_xi_rating"] is not None and (hp["exp_xi_rating"] - ap["exp_xi_rating"]) >= 0.18)
            or (hp["exp_xi_kp_pg"] is not None and ap["exp_xi_kp_pg"] is not None and (hp["exp_xi_kp_pg"] - ap["exp_xi_kp_pg"]) >= 2.2 and not hp["playmaker_creativity_drained"])
            or (hp["dribbles_won_pg"] is not None and ap["dribbles_won_pg"] is not None and (hp["dribbles_won_pg"] - ap["dribbles_won_pg"]) >= 3.5 and (hp["exp_xi_kp_pg"] or 0.0) >= (ap["exp_xi_kp_pg"] or 0.0))
        )
    )
    a_xi_quality_leads = bool(
        not home_division_mismatch
        and (
            (ap["exp_xi_rating"] is not None and hp["exp_xi_rating"] is not None and (ap["exp_xi_rating"] - hp["exp_xi_rating"]) >= 0.18)
            or (ap["exp_xi_kp_pg"] is not None and hp["exp_xi_kp_pg"] is not None and (ap["exp_xi_kp_pg"] - hp["exp_xi_kp_pg"]) >= 2.2 and not ap["playmaker_creativity_drained"])
            or (ap["dribbles_won_pg"] is not None and hp["dribbles_won_pg"] is not None and (ap["dribbles_won_pg"] - hp["dribbles_won_pg"]) >= 3.5 and (ap["exp_xi_kp_pg"] or 0.0) >= (hp["exp_xi_kp_pg"] or 0.0))
        )
    )
    h_duel_dominance = bool(
        not away_division_mismatch
        and hp["duel_win_rate"] is not None
        and ap["duel_win_rate"] is not None
        and (hp["duel_win_rate"] - ap["duel_win_rate"]) >= 0.045
    )
    a_duel_dominance = bool(
        not home_division_mismatch
        and ap["duel_win_rate"] is not None
        and hp["duel_win_rate"] is not None
        and (ap["duel_win_rate"] - hp["duel_win_rate"]) >= 0.045
    )

    h_phys_edge = bool(
        not away_division_mismatch
        and (
            (home_survival_edge and (ap["table_complacent_midtable"] or ap["schedule_squeeze"] or ap["away_travel_dropoff"]))
            or (hp["high_urgency"] and ap["table_complacent_midtable"])
            or (hp["fresh_legs_ready"] and (ap["short_rest"] or ap["post_continental_hangover"] or rest_gap_home_minus_away >= 3.5))
            or (rest_gap_home_minus_away > 0 and ap["post_continental_hangover"] and not hp["post_continental_hangover"])
            or (hp["second_half_finisher"] and ap["second_half_collapse_fragile"] and not hp["short_rest"])
            or (h_duel_dominance and rest_gap_home_minus_away >= 1.5)
        )
    )
    a_phys_edge = bool(
        not home_division_mismatch
        and (
            (away_survival_edge and (hp["table_complacent_midtable"] or hp["schedule_squeeze"] or hp["venue_slump"]))
            or (ap["high_urgency"] and hp["table_complacent_midtable"])
            or (
                not ((h_class_sup or hp["season_home_fortress"]) and not hp["heavy_rotation"] and not hp["lineup_compromised"])
                and (
                    (ap["fresh_legs_ready"] and (hp["short_rest"] or hp["post_continental_hangover"] or rest_gap_home_minus_away <= -3.5))
                    or (rest_gap_home_minus_away < 0 and hp["post_continental_hangover"] and not ap["post_continental_hangover"])
                )
            )
            or (ap["second_half_finisher"] and hp["second_half_collapse_fragile"] and not ap["short_rest"])
            or (a_duel_dominance and rest_gap_home_minus_away <= -1.5)
        )
    )

    # --- C. Caliber-Adjusted Sword vs Opponent Shield Penetration ---
    def _sword_pierces_shield(
        att: Dict[str, Any],
        dfn: Dict[str, Any],
        *,
        att_is_home: bool,
        att_gf_m: float,
        att_xg_m: Optional[float],
        dfn_ga_m: float,
        att_has_div_edge: bool,
        dfn_has_div_edge: bool,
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
    ) -> Tuple[bool, bool, bool, str]:
        # 1) Lower-division / untested caliber underdog facing superior top-flight shield (e.g., Bradford vs Man City)
        if dfn_has_div_edge:
            dfn_backup_broken = bool(dfn["heavy_rotation"] and (dfn["defensive_spine_disrupted"] or dfn["fresh_gk_loss"] or dfn["severe_def_collapse"]))
            dfn_non_elite_leaks = bool(dfn["non_elite_n"] >= 2 and (dfn["non_elite_ga"] or 0.0) >= 1.55 and att["steady_attack"])
            if att["giant_killer_proven"] or dfn_backup_broken or dfn_non_elite_leaks:
                can_minnow_2 = bool(dfn["heavy_rotation"] and dfn["severe_def_collapse"] and att["giant_killer_proven"])
                return True, can_minnow_2, False, "상위체급 로테이션·비강팀 실점 틈새 1골 저항"
            return False, False, False, f"상위체급({dfn['tier']:.2f}/상대수준 {dfn['sample_opp_tier']:.2f}) 방패 앞 하위체급 미검증 공격 차단"

        # 2) Superior division giant attacking lower-division / untested shield (e.g., Man City vs Bradford, Barcelona vs Malaga)
        if att_has_div_edge:
            if att["heavy_rotation"] and att["toothless_attack"] and dfn["tough_match_shield_proven"]:
                return True, False, False, "대거 로테이션·빈공 여파로 1골 제한"
            can_giant_2 = not (att["attack_severely_depleted"] and att["heavy_rotation"] and dfn["tough_match_shield_proven"])
            can_giant_3 = bool(
                can_giant_2
                and not att_rest_capped_by_shell
                and (
                    att["dominant_firepower"]
                    or att["explosive_firepower"]
                    or att["steady_attack"]
                    or dfn["keeper_siege_stressed"]
                    or dfn["leaking_defense"]
                    or dfn["lower_tier_untested_sample"]
                )
            )
            why_g = "체급·대진수준 격차 및 상대 수비과부하 공략 다득점 관통" if can_giant_3 else "상위 리그 체급 우위 멀티골 관통"
            return True, can_giant_2, can_giant_3, why_g

        # 3) Comparable-caliber matchup penetration
        weather_blunted = bool(
            bad_weather
            and att["short_pass_weather_sensitive"]
            and not att["direct_physical_weather_suited"]
            and (dfn["solid_defense"] or dfn["box_fortress"] or dfn["is_compact_block_shape"])
        )
        setpiece_card_crack = bool(
            (att["set_piece_siege"] and dfn["set_piece_vulnerable"])
            or (bad_weather and att["direct_physical_weather_suited"] and dfn["set_piece_vulnerable"])
            or ((dfn["discipline_card_risk"] or dfn["yellow_trouble_cnt"] >= 2) and strict_ref)
            or (dfn["card_suspension_strain"] and dfn["defensive_spine_disrupted"])
            or dfn["fresh_gk_loss"]
        )
        late_second_half_crack = bool(
            (att["second_half_finisher"] or att["second_half_shot_surge"])
            and not att["short_rest"]
            and (dfn["second_half_collapse_fragile"] or dfn["second_half_shot_leak"] or dfn["post_continental_hangover"] or dfn["short_rest"])
        )
        early_blitz_crack = bool(att["early_blitz_habit"] and dfn["early_concede_fragile"])
        impenetrable_wall_even_vs_elite = bool(
            dfn["box_fortress"]
            and dfn["clean_sheet_habit"]
            and not dfn["defensive_spine_disrupted"]
            and not dfn["keeper_siege_stressed"]
            and not dfn["short_rest"]
            and (dfn["sot_against"] is not None and dfn["sot_against"] <= 3.1)
            and (dfn["xg_against"] is None or dfn["xg_against"] <= 0.98)
        )
        shield_can_shutout = bool(
            not dfn["severe_def_collapse"]
            and not dfn["heavy_rotation"]
            and not dfn["defensive_spine_disrupted"]
            and not dfn["fresh_gk_loss"]
            and not dfn["keeper_siege_stressed"]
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
                or (not dfn["leaking_defense"] and not att_is_home and (dfn["season_home_fortress"] or (dfn["controlled_low_tempo"] and dfn_ga_m <= 1.05)) and not att_elite_vol)
            )
        )
        att_blunted = bool(
            att["toothless_attack"]
            or att["tactical_attack_collapsed"]
            or att["attack_severely_depleted"]
            or att["lineup_firepower_drained"]
            or (att["playmaker_creativity_drained"] and not att["multi_threat_scoring_depth"])
            or att["xg_wasteful_finishing"]
            or weather_blunted
            or (att["formation_matchup_struggle"] and (dfn["solid_defense"] or dfn["is_compact_block_shape"] or dfn["is_back3_or_5"]))
            or (att["sterile_perimeter_shooting"] and (dfn["box_fortress"] or dfn["body_block_wall"] or dfn["is_compact_block_shape"]))
            or (att["offside_trap_caught_often"] and dfn["is_compact_block_shape"])
            or (dfn_counter and att["sterile_high_line_pos"])
            or (not att_is_home and att["away_travel_dropoff"] and not att_elite_vol and not att_class_sup)
            or (not att_is_home and (att["post_continental_hangover"] or att["short_rest"]) and dfn["controlled_low_tempo"] and dfn_ga_m <= 1.05 and not att_elite_vol)
            or (dfn_class_sup and att["flat_track_inflated"] and not att["giant_killer_proven"])
        )
        shield_unlocking_key = bool(
            att_elite_vol
            or att["hot_ace_active"]
            or att_counter
            or setpiece_card_crack
            or late_second_half_crack
            or early_blitz_crack
            or (att["formation_matchup_proven_edge"] and att["steady_attack"] and not dfn["box_fortress"])
            or (att["xg_backed_attack"] and (dfn["leaking_defense"] or dfn["keeper_siege_stressed"] or dfn["xga_leaking_confirm"]))
            or (att_class_sup and att["steady_attack"] and (att_is_home or h2h_dom_att or att_gf_m >= 1.45))
            or (att_outshoots and att_gf_m >= 1.50 and not dfn["box_fortress"])
        )
        genuine_breach_route = bool(
            shield_unlocking_key
            or (
                not att["xg_wasteful_finishing"]
                and not att["toothless_attack"]
                and not att["attack_severely_depleted"]
                and (
                    dfn["severe_def_collapse"]
                    or dfn["heavy_rotation"]
                    or dfn["defensive_spine_disrupted"]
                    or dfn["keeper_siege_stressed"]
                    or (dfn["leaking_defense"] and (att["steady_attack"] or att["scoring_resistance"] or att_phys_sup or att_outshoots))
                    or (att_class_sup and (att["steady_attack"] or att_is_home or h2h_dom_att or att_gf_m >= 1.30))
                    or (att_outshoots and (att["steady_attack"] or att["scoring_resistance"]) and not dfn["solid_defense"])
                    or (att_is_home and att["steady_attack"] and (dfn["post_continental_hangover"] or dfn["short_rest"] or dfn["away_travel_dropoff"]) and not dfn["box_fortress"])
                    or (mutual_btts_context and not dfn["solid_defense"] and not low_tempo_locked_game)
                    or (shootout_env and att["scoring_resistance"])
                )
            )
        )

        if att["toothless_attack"] and not (dfn["severe_def_collapse"] or dfn["heavy_rotation"] or dfn["fresh_gk_loss"]):
            return False, False, False, f"빈공({att_gf_m:.2f}득점)으로 득점 루트 부재"
        if shield_can_shutout and (att_blunted or not shield_unlocking_key):
            return False, False, False, f"상대 수비제어({dfn_ga_m:.2f}실점) 및 공격 둔화로 무득점 억제"
        if not genuine_breach_route:
            return False, False, False, "유효 타격 루트 부족으로 무득점 수렴"

        # 2+ Goals Penetration Check (low-tempo control teams without multi-goal firepower stay at 1 goal!)
        if dfn_class_sup and not (
            dfn["severe_def_collapse"]
            or dfn["heavy_rotation"]
            or dfn["defensive_spine_disrupted"]
            or (dfn["leaking_defense"] and (att_elite_vol or att["giant_killer_proven"] or (att_is_home and att_phys_sup and att_gf_m >= 1.65)))
        ):
            return True, False, False, "1골 타격 가능하나 상위 전력 수비 제어로 멀티골 제한"
        if shield_can_shutout and not (att["explosive_firepower"] and att_class_sup):
            return True, False, False, "상대 수비블록 저항으로 1골 상한"
        if att_blunted and not dfn["severe_def_collapse"]:
            return True, False, False, "공격 효율 저하로 1골 상한"
        if (att["defensive_shift_grinder"] or (att["tactical_scoring_slowed"] and (att["short_rest"] or (att["sot_for"] is not None and att["sot_for"] <= 3.85)))) and not dfn["heavy_rotation"] and not dfn["fresh_gk_loss"]:
            return True, False, False, f"전술 수비안정 전환({att['tactical_shift_note'] or '실속잠그기'}) 및 슈팅 절제로 1골 실속 상한"
        if att["controlled_low_tempo"] and not att["dominant_firepower"] and not att_elite_vol and not dfn["severe_def_collapse"] and not dfn["heavy_rotation"]:
            return True, False, False, f"저템포 실속 운영(구장합산 {att['venue_total_goals_pg']:.2f}골) 특성상 1골 중심 운영"

        multi_sword = bool(
            att_elite_vol
            or att["dominant_firepower"]
            or (att_class_sup and (att["multi_goal_habit"] or att["margin_killer_habit"] or att["xg_backed_attack"] or att_gf_m >= 1.52))
            or (att_outshoots and (att["multi_goal_habit"] or att_gf_m >= 1.55 or (att_xg_m is not None and att_xg_m >= 1.50)) and not att["xg_wasteful_finishing"])
            or (late_second_half_crack and att["steady_attack"] and att_gf_m >= 1.48)
            or (shootout_env and att["steady_attack"] and att_gf_m >= 1.45)
        )
        multi_shield_open = bool(
            dfn["severe_def_collapse"]
            or dfn["heavy_rotation"]
            or dfn["leaking_defense"]
            or dfn["keeper_siege_stressed"]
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
        if not (multi_sword and multi_shield_open):
            return True, False, False, f"1골 관통 우위(실효 {att_gf_m:.2f}득점 vs {dfn_ga_m:.2f}실점)"

        # 3+ Goals Penetration Check
        tier_lead_att = (eff_tier_gap if att_is_home else -eff_tier_gap)
        if att_rest_capped_by_shell and tier_lead_att < 0.14 and not dfn["severe_def_collapse"]:
            return True, True, False, "멀티골(2골) 관통 우위이나 단기휴식·상대 밀집블록으로 3골 이상 폭주 제한"

        if att_is_home:
            can_3 = bool(
                not dfn["resists_multi_goal_loss"]
                and not dfn["solid_defense"]
                and (
                    (tier_lead_att >= 0.10 and (att["explosive_firepower"] or att["dominant_firepower"]) and (dfn["leaking_defense"] or dfn["away_travel_dropoff"] or dfn["keeper_siege_stressed"]))
                    or ((att["explosive_firepower"] or att["collective_box_firepower"]) and (dfn["severe_def_collapse"] or dfn["heavy_rotation"] or dfn["season_away_collapse"]))
                    or (att["dominant_firepower"] and (dfn["severe_def_collapse"] or dfn["season_away_collapse"]) and (att_class_sup or att_outshoots))
                )
            )
        else:
            can_3 = bool(
                not dfn["resists_multi_goal_loss"]
                and not dfn["solid_defense"]
                and not dfn["season_home_fortress"]
                and (
                    (tier_lead_att >= 0.10 and (att["explosive_firepower"] or att["dominant_firepower"]) and (dfn["severe_def_collapse"] or dfn["leaking_defense"]))
                    or (att["explosive_firepower"] and (dfn["severe_def_collapse"] or dfn["heavy_rotation"]))
                )
            )
        return True, True, can_3, ("화력 폭발·수비 붕괴 맞물린 3골+ 대승 관통" if can_3 else f"멀티골(2골) 타격 우위(실효 {att_gf_m:.2f}득점)")

    h_1, h_2, h_3, h_pen_why = _sword_pierces_shield(
        hp, ap,
        att_is_home=True,
        att_gf_m=h_matchup_gf,
        att_xg_m=h_matchup_xg,
        dfn_ga_m=a_matchup_def_ga,
        att_has_div_edge=home_division_mismatch,
        dfn_has_div_edge=away_division_mismatch,
        att_elite_vol=h_elite_chance_vol,
        att_class_sup=h_class_sup,
        dfn_class_sup=a_class_sup,
        att_counter=home_counter_ambush,
        dfn_counter=away_counter_ambush,
        att_phys_sup=h_phys_edge,
        att_outshoots=(h_sot_outshoots or h_xg_outcreates or h_box_outshoots),
        att_rest_capped_by_shell=h_short_rest_vs_shell,
        h2h_dom_att=(h2h_home_dom or h2h_h2p >= 2 or h2h_rematch_side == "home"),
        h2h_shutout_by_dfn=h2h_away_shutout_bogey,
    )
    a_1, a_2, a_3, a_pen_why = _sword_pierces_shield(
        ap, hp,
        att_is_home=False,
        att_gf_m=a_matchup_gf,
        att_xg_m=a_matchup_xg,
        dfn_ga_m=h_matchup_def_ga,
        att_has_div_edge=away_division_mismatch,
        dfn_has_div_edge=home_division_mismatch,
        att_elite_vol=a_elite_chance_vol,
        att_class_sup=a_class_sup,
        dfn_class_sup=h_class_sup,
        att_counter=away_counter_ambush,
        dfn_counter=home_counter_ambush,
        att_phys_sup=a_phys_edge,
        att_outshoots=(a_sot_outshoots or a_xg_outcreates or a_box_outshoots),
        att_rest_capped_by_shell=a_short_rest_vs_shell,
        h2h_dom_att=(h2h_away_dom or h2h_a2p >= 2 or h2h_rematch_side == "away"),
        h2h_shutout_by_dfn=h2h_home_shutout_bogey,
    )

    # --- D. Pure Causal Winning Mechanisms (ZERO Checkbox Pillar Sums!) ---
    h_sword_clearly_leads = bool(
        not hp["toothless_attack"]
        and not hp["attack_severely_depleted"]
        and (
            home_division_mismatch
            or (h_sot_outshoots and (h_box_outshoots or h_xg_outcreates or h_matchup_gf >= a_matchup_gf + 0.15))
            or (h_xg_outcreates and (h_box_outshoots or h_matchup_gf >= a_matchup_gf + 0.20))
            or (not hp["reliable_stat_sample"] and h_matchup_gf >= a_matchup_gf + 0.30 and hp["multi_goal_habit"] and not ap["multi_goal_habit"])
        )
    )
    a_sword_clearly_leads = bool(
        not ap["toothless_attack"]
        and not ap["attack_severely_depleted"]
        and (
            away_division_mismatch
            or (a_sot_outshoots and (a_box_outshoots or a_xg_outcreates or a_matchup_gf >= h_matchup_gf + 0.15))
            or (a_xg_outcreates and (a_box_outshoots or a_matchup_gf >= h_matchup_gf + 0.20))
            or (not ap["reliable_stat_sample"] and a_matchup_gf >= h_matchup_gf + 0.30 and ap["multi_goal_habit"] and not hp["multi_goal_habit"])
        )
    )
    h_shield_clearly_tighter = bool(
        not hp["severe_def_collapse"]
        and not hp["fresh_gk_loss"]
        and not away_division_mismatch
        and (
            home_division_mismatch
            or (hp["solid_defense"] and not ap["solid_defense"])
            or ((ap["leaking_defense"] or ap["keeper_siege_stressed"]) and not hp["leaking_defense"] and not hp["keeper_siege_stressed"])
            or (
                h_matchup_def_ga + 0.22 <= a_matchup_def_ga
                and (hp["xg_against"] is None or ap["xg_against"] is None or hp["xg_against"] <= ap["xg_against"] + 0.05)
            )
        )
    )
    a_shield_clearly_tighter = bool(
        not ap["severe_def_collapse"]
        and not ap["fresh_gk_loss"]
        and not home_division_mismatch
        and not (a_is_weak_opp_for_h and hp["faced_elite_gauntlet"])
        and (
            away_division_mismatch
            or (ap["solid_defense"] and not hp["solid_defense"])
            or ((hp["leaking_defense"] or hp["keeper_siege_stressed"]) and not ap["leaking_defense"] and not ap["keeper_siege_stressed"])
            or (
                a_matchup_def_ga + 0.22 <= h_matchup_def_ga
                and (ap["xg_against"] is None or hp["xg_against"] is None or ap["xg_against"] <= hp["xg_against"] + 0.05)
            )
        )
    )

    # Identify active causal winning mechanisms on each side
    home_causal_mechanisms: List[str] = []
    away_causal_mechanisms: List[str] = []

    if not hp["lineup_compromised"]:
        if home_division_mismatch:
            home_causal_mechanisms.append("상위리그·대진체급 압도")
        elif (h_class_sup and not a_class_sup and (hp["home_fortress_boost"] or ap["away_travel_dropoff"] or h_sword_clearly_leads or h_shield_clearly_tighter)) or (hp["proven_home_win_dominance"] and (h_phys_edge or ap["away_travel_dropoff"])):
            home_causal_mechanisms.append("시즌전력·안방승률우위")
        if home_counter_ambush and not away_counter_ambush:
            home_causal_mechanisms.append("밀집수비 후 직선역습 상성")
        elif hp["formation_matchup_proven_edge"] and not ap["formation_matchup_proven_edge"] and (ap["formation_matchup_struggle"] or not a_class_sup):
            home_causal_mechanisms.append("상대 포메이션 천적공략 상성")
        if (
            (ap["heavy_rotation"] and not hp["heavy_rotation"])
            or (hp["full_core_xi_ready"] and (ap["lineup_compromised"] or ap["predicted_xi_weakened"] or ap["lineup_firepower_drained"]))
            or (ap["fresh_gk_loss"] and not hp["fresh_gk_loss"])
        ):
            home_causal_mechanisms.append("상대 선발누수·척추이탈 균열")
        if h_sword_clearly_leads and (h_shield_clearly_tighter or ap["leaking_defense"] or ap["keeper_siege_stressed"]):
            home_causal_mechanisms.append("창(슈팅·xG)·방패 공수 동시우위")
        elif h_shield_clearly_tighter and (ap["away_travel_dropoff"] or ap["post_continental_hangover"] or ap["short_rest"] or ap["toothless_attack"]):
            home_causal_mechanisms.append("수비제어·상대원정체력저하")
        if h_phys_edge and not a_elite_chance_vol:
            home_causal_mechanisms.append("휴식체력·후반집중력·동기우위")
        if (h2h_home_dom or h2h_rematch_side == "home") and not a_sword_clearly_leads:
            home_causal_mechanisms.append("맞대결 천적상성")

    if not ap["lineup_compromised"]:
        if away_division_mismatch:
            away_causal_mechanisms.append("상위리그·대진체급 압도")
        elif (a_class_sup and not h_class_sup and (ap["venue_stronghold"] or hp["venue_slump"] or a_sword_clearly_leads or a_shield_clearly_tighter)) or (ap["proven_away_road_warrior"] and hp["chronic_venue_loser"]):
            away_causal_mechanisms.append("시즌전력·원정주도권우위")
        if away_counter_ambush and not home_counter_ambush:
            away_causal_mechanisms.append("밀집수비 후 직선역습 상성")
        elif ap["formation_matchup_proven_edge"] and not hp["formation_matchup_proven_edge"] and (hp["formation_matchup_struggle"] or not h_class_sup):
            away_causal_mechanisms.append("상대 포메이션 천적공략 상성")
        if (
            (hp["heavy_rotation"] and not ap["heavy_rotation"])
            or (ap["full_core_xi_ready"] and (hp["lineup_compromised"] or hp["predicted_xi_weakened"] or hp["lineup_firepower_drained"]))
            or (hp["fresh_gk_loss"] and not ap["fresh_gk_loss"])
        ):
            away_causal_mechanisms.append("홈팀 선발누수·척추이탈 균열")
        if a_sword_clearly_leads and (a_shield_clearly_tighter or hp["leaking_defense"] or hp["keeper_siege_stressed"]):
            away_causal_mechanisms.append("창(슈팅·xG)·방패 공수 동시우위")
        elif a_shield_clearly_tighter and (hp["venue_slump"] or hp["post_continental_hangover"] or hp["toothless_attack"]) and not hp["home_fortress_boost"]:
            away_causal_mechanisms.append("원정수비제어·홈공격침묵")
        if a_phys_edge and not h_elite_chance_vol and not hp["season_home_fortress"]:
            away_causal_mechanisms.append("휴식체력·후반집중력·동기우위")
        if (h2h_away_dom or h2h_rematch_side == "away") and not h_sword_clearly_leads:
            away_causal_mechanisms.append("맞대결 천적상성")
        if a_elite_chance_vol and not h_elite_chance_vol and a_sword_clearly_leads:
            away_causal_mechanisms.append("박스내 찬스창출(xG·슈팅) 화력우위")

    if h_elite_chance_vol and not a_elite_chance_vol and h_sword_clearly_leads and "박스내 찬스창출(xG·슈팅) 화력우위" not in home_causal_mechanisms and not hp["lineup_compromised"]:
        home_causal_mechanisms.append("박스내 찬스창출(xG·슈팅) 화력우위")
    if h_xi_quality_leads and not a_xi_quality_leads and not hp["lineup_compromised"] and (h_sword_clearly_leads or h_shield_clearly_tighter):
        home_causal_mechanisms.append("선발11 실전평점·키패스창출 우위")
    if a_xi_quality_leads and not h_xi_quality_leads and not ap["lineup_compromised"] and (a_sword_clearly_leads or a_shield_clearly_tighter):
        away_causal_mechanisms.append("선발11 실전평점·키패스창출 우위")
    if a_is_peer_opp_for_h and hp["peer_battle_proven"] and ap["weak_only_bully"] and not hp["lineup_compromised"]:
        home_causal_mechanisms.append("동급대진 실전우위(상대 약팀전용 양학거품)")
    if h_is_peer_opp_for_a and ap["peer_battle_proven"] and hp["weak_only_bully"] and not ap["lineup_compromised"]:
        away_causal_mechanisms.append("동급대진 실전우위(홈 약팀전용 양학거품)")

    home_has_unanswered_edge = bool(home_causal_mechanisms and not away_causal_mechanisms)
    away_has_unanswered_edge = bool(away_causal_mechanisms and not home_causal_mechanisms)

    # STRICT causal consistency: NEVER jump to `2:2` unless BOTH sides proved multi-goal penetration (`h_2 and a_2`)!
    bilateral_firepower_clash = bool(
        h_1
        and a_1
        and h_2
        and a_2
        and not low_tempo_locked_game
        and not home_division_mismatch
        and not away_division_mismatch
    )

    if home_division_mismatch or away_division_mismatch or (h_3 and not a_1) or (a_3 and not h_1):
        match_tempo_regime = "ONE_WAY_SIEGE"
    elif bilateral_firepower_clash or shootout_env:
        match_tempo_regime = "BILATERAL_OPEN_SHOOTOUT"
    elif low_tempo_locked_game or (not h_2 and not a_2):
        match_tempo_regime = "LOCKED_LOW_TEMPO"
    elif home_counter_ambush or away_counter_ambush:
        match_tempo_regime = "TACTICAL_COUNTER_CONTEST"
    else:
        match_tempo_regime = "BALANCED_TACTICAL_BATTLE"

    def _finalize_with_envelope(hg_out: int, ag_out: int, leader_out: str, flow_reason: str) -> Tuple[int, int, str, Dict[str, Any]]:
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
                    _add_sc(3, 2 if bool(home_causal_mechanisms) else 3)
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
                _add_sc(min(hg_out, 3), 0)
                _add_sc(2, 0)
                if a_1 or (ap["scoring_resistance"] and not away_division_mismatch):
                    _add_sc(min(hg_out, 3), 1)
                    _add_sc(2, 1)
            elif diff_g >= 3:
                _add_sc(hg_out - 1, ag_out)
                if a_1:
                    _add_sc(hg_out, 1)
            elif diff_g == 2:
                _add_sc(hg_out - 1, ag_out)
                if a_1 and ag_out == 0 and not hp["solid_defense"] and not home_division_mismatch:
                    _add_sc(2, 1)
                if h_3 and not h_short_rest_vs_shell and (ap["severe_def_collapse"] or home_division_mismatch):
                    _add_sc(hg_out + 1, ag_out)
            else:
                if hg_out == 1 and ag_out == 0:
                    _add_sc(0, 0)
                    if a_1 or (not hp["solid_defense"] and not home_division_mismatch):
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
                if h_1 or (hp["scoring_resistance"] and not home_division_mismatch):
                    _add_sc(1, min(ag_out, 3))
                    _add_sc(1, 2)
            elif diff_g >= 3:
                _add_sc(hg_out, ag_out - 1)
                if h_1:
                    _add_sc(1, ag_out)
            elif diff_g == 2:
                _add_sc(hg_out, ag_out - 1)
                if h_1 and hg_out == 0 and not ap["solid_defense"] and not away_division_mismatch:
                    _add_sc(1, 2)
                if a_3 and not a_short_rest_vs_shell and (hp["severe_def_collapse"] or away_division_mismatch):
                    _add_sc(hg_out, ag_out + 1)
            else:
                if hg_out == 0 and ag_out == 1:
                    _add_sc(0, 0)
                    if h_1 or (not ap["solid_defense"] and not away_division_mismatch):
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
            if hg_out == 0:
                _add_sc(1, 0)
                _add_sc(0, 1)
                if h_1 and a_1:
                    _add_sc(1, 1)
            elif hg_out == 1:
                if low_tempo_locked_game or h2h_low_scoring or hp["solid_defense"] or ap["solid_defense"]:
                    _add_sc(0, 0)
                if h_1 and (home_causal_mechanisms or not away_causal_mechanisms):
                    _add_sc(1, 0)
                if a_1 and (away_causal_mechanisms or not home_causal_mechanisms):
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
            "match_tempo_regime": match_tempo_regime,
            "bilateral_firepower_clash": bilateral_firepower_clash,
            "low_tempo_locked_game": low_tempo_locked_game,
            "short_rest_vs_shell_cap": bool(h_short_rest_vs_shell or a_short_rest_vs_shell),
            "h_elite_chance_vol": h_elite_chance_vol,
            "a_elite_chance_vol": a_elite_chance_vol,
            "home_causal_mechanisms": home_causal_mechanisms,
            "away_causal_mechanisms": away_causal_mechanisms,
            "home_has_unanswered_edge": home_has_unanswered_edge,
            "away_has_unanswered_edge": away_has_unanswered_edge,
            "h_pen_why": h_pen_why,
            "a_pen_why": a_pen_why,
            "flow_reason_ko": flow_reason,
            "h_matchup_gf": round(h_matchup_gf, 2),
            "a_matchup_gf": round(a_matchup_gf, 2),
            "h_matchup_def_ga": round(h_matchup_def_ga, 2),
            "a_matchup_def_ga": round(a_matchup_def_ga, 2),
        }
        return hg_out, ag_out, leader_out, meta

    # --- E. Pure Causal Scoreline Resolution (Cases 1 ~ 6) ---
    # Case 1: Mutual 0-goal block or deadlocked low-block stalemate
    if (not h_1 and not a_1) or (
        both_low_block_lock
        and not home_has_unanswered_edge
        and not away_has_unanswered_edge
        and (hp["toothless_attack"] or ap["solid_defense"] or h2h_low_scoring)
        and (ap["toothless_attack"] or hp["solid_defense"] or h2h_low_scoring)
    ):
        return _finalize_with_envelope(0, 0, "neutral", "양 팀 수비블록·저템포 상쇄로 결정적 침투 루트가 모두 잠기는 0:0 교착")

    # Case 2: Only Home pierces Away's shield (`h_1 and not a_1`) -> Clean-sheet Home Win
    if h_1 and not a_1:
        if h_3:
            is_4_nil = bool(
                not h_short_rest_vs_shell
                and hp["explosive_firepower"]
                and hp["three_goal_habit"]
                and (home_division_mismatch or (eff_tier_gap >= 0.12 and ap["severe_def_collapse"]))
            )
            return _finalize_with_envelope(4 if is_4_nil else 3, 0, "home", "홈 일방 화력 관통 및 원정 반격 원천 차단 대승")
        if h_2:
            return _finalize_with_envelope(2, 0, "home", "홈 멀티골 관통 및 무실점 수비 제어 완승")
        return _finalize_with_envelope(1, 0, "home", "홈 수비 제어 속 1골 결정력 우위 실속승")

    # Case 3: Only Away pierces Home's shield (`a_1 and not h_1`) -> Clean-sheet Away Win
    if a_1 and not h_1:
        if a_3:
            is_0_4 = bool(
                not a_short_rest_vs_shell
                and ap["explosive_firepower"]
                and ap["three_goal_habit"]
                and (away_division_mismatch or (eff_tier_gap <= -0.12 and hp["severe_def_collapse"]))
            )
            return _finalize_with_envelope(0, 4 if is_0_4 else 3, "away", "원정 일방 화력 관통 및 홈 반격 원천 차단 대승")
        if a_2:
            return _finalize_with_envelope(0, 2, "away", "원정 멀티골 관통 및 무실점 수비 제어 완승")
        return _finalize_with_envelope(0, 1, "away", "원정 수비 제어 속 1골 결정력 우위 실속승")

    # Case 4: Bilateral Firepower Clash (`h_2 and a_2` or open elite shootout)
    if bilateral_firepower_clash:
        h_late_decisive = bool(
            (h_3 and not a_3 and (ap["severe_def_collapse"] or ap["heavy_rotation"] or h_class_sup))
            or (home_has_unanswered_edge and not ap["full_core_xi_ready"])
            or (
                home_has_unanswered_edge
                and hp["second_half_finisher"]
                and (ap["second_half_collapse_fragile"] or ap["short_rest"] or ap["post_continental_hangover"])
                and not hp["short_rest"]
            )
        )
        a_late_decisive = bool(
            (a_3 and not h_3 and (hp["severe_def_collapse"] or hp["heavy_rotation"] or a_class_sup))
            or (away_has_unanswered_edge and not hp["full_core_xi_ready"])
            or (
                away_has_unanswered_edge
                and ap["second_half_finisher"]
                and (hp["second_half_collapse_fragile"] or hp["short_rest"] or hp["post_continental_hangover"])
                and not ap["short_rest"]
            )
        )
        if h_late_decisive and not a_late_decisive:
            if h_3 and (ap["severe_def_collapse"] or home_division_mismatch or eff_tier_gap >= 0.08):
                return _finalize_with_envelope(3, 1, "home", "양방향 난타전 속 홈 박스 화력·후반 뒷심 우위 3:1 제압")
            return _finalize_with_envelope(2, 1, "home", "양팀 수비 개방 맞불 속 홈 결정력·체력 우위 2:1 제압")
        if a_late_decisive and not h_late_decisive:
            if a_3 and (hp["severe_def_collapse"] or away_division_mismatch or eff_tier_gap <= -0.08):
                return _finalize_with_envelope(1, 3, "away", "양방향 난타전 속 원정 박스 화력·후반 뒷심 우위 1:3 제압")
            return _finalize_with_envelope(1, 2, "away", "양팀 수비 개방 맞불 속 원정 결정력·체력 우위 1:2 제압")
        return _finalize_with_envelope(2, 2, "neutral", "양측 상반된 공격 무기와 수비 균열이 정면 충돌하는 2:2 맞불 균형")

    # Case 5: Asymmetric Multi-Goal Ceiling (`h_2 and not a_2` or `a_2 and not h_2`)
    if h_2 and not a_2:
        home_shutout_lock = bool(
            (hp["solid_defense"] or hp["box_fortress"] or hp["clean_sheet_habit"] or h2h_home_shutout_bogey)
            and not hp["defensive_spine_disrupted"]
            and not hp["keeper_siege_stressed"]
            and not hp["second_half_collapse_fragile"]
            and not hp["post_continental_hangover"]
            and not a_elite_chance_vol
        )
        away_has_non_toothless_pulse = bool(
            ap["steady_attack"]
            or ap["scoring_resistance"]
            or ap["gauntlet_depressed_stats"]
            or (ap["non_elite_gf"] is not None and ap["non_elite_gf"] >= 1.20)
            or (ap["xg_for"] is not None and ap["xg_for"] >= 1.08)
        )
        away_gets_consolation = bool(
            a_1
            and not home_shutout_lock
            and not home_division_mismatch
            and (
                a_elite_chance_vol
                or away_counter_ambush
                or ((hp["fresh_gk_loss"] or hp["fresh_def_spine_loss"]) and (hp["leaking_defense"] or hp["keeper_siege_stressed"]) and away_has_non_toothless_pulse)
                or (hp["severe_def_collapse"] and away_has_non_toothless_pulse)
                or (hp["leaking_defense"] and (ap["steady_attack"] or a_matchup_gf >= 1.20))
                or (hp["keeper_siege_stressed"] and ap["steady_attack"])
                or (hp["defensive_spine_disrupted"] and ap["steady_attack"])
                or (hp["second_half_collapse_fragile"] and ap["second_half_finisher"])
                or (hp["post_continental_hangover"] and ap["steady_attack"] and not ap["away_travel_dropoff"] and not h_class_sup)
                or (ap["scoring_resistance"] and (shootout_env or (mutual_btts_context and a_matchup_gf >= 1.22) or (ap["hot_ace_active"] and not ap["away_travel_dropoff"])))
            )
        )
        if not away_gets_consolation:
            return _finalize_with_envelope(3 if h_3 else 2, 0, "home", "홈 멀티골 화력 우위 및 원정 만회골 억제 무실점 완승")
        if h_3:
            return _finalize_with_envelope(3, 1, "home", "원정 1골 저항이 있으나 홈 3골 화력이 압도하는 3:1 완승")
        return _finalize_with_envelope(2, 1, "home", "홈 멀티골 화력 우위 속 원정 1골 만회가 동반되는 2:1 승리")

    if a_2 and not h_2:
        away_shutout_lock = bool(
            (ap["solid_defense"] or ap["box_fortress"] or ap["clean_sheet_habit"] or h2h_away_shutout_bogey)
            and not ap["defensive_spine_disrupted"]
            and not ap["keeper_siege_stressed"]
            and not ap["second_half_collapse_fragile"]
            and not ap["post_continental_hangover"]
            and not ap["short_rest"]
            and not h_elite_chance_vol
        )
        home_has_non_toothless_pulse = bool(
            hp["steady_attack"]
            or hp["scoring_resistance"]
            or hp["gauntlet_depressed_stats"]
            or (hp["non_elite_gf"] is not None and hp["non_elite_gf"] >= 1.20)
            or (hp["xg_for"] is not None and hp["xg_for"] >= 1.08)
        )
        home_gets_consolation = bool(
            h_1
            and not away_shutout_lock
            and not away_division_mismatch
            and (
                h_elite_chance_vol
                or home_counter_ambush
                or ((ap["fresh_gk_loss"] or ap["fresh_def_spine_loss"]) and (ap["leaking_defense"] or ap["keeper_siege_stressed"]) and home_has_non_toothless_pulse)
                or (ap["severe_def_collapse"] and home_has_non_toothless_pulse)
                or (ap["leaking_defense"] and (hp["steady_attack"] or h_matchup_gf >= 1.20))
                or (ap["keeper_siege_stressed"] and hp["steady_attack"])
                or (ap["defensive_spine_disrupted"] and hp["steady_attack"])
                or (ap["second_half_collapse_fragile"] and hp["second_half_finisher"])
                or (ap["post_continental_hangover"] and hp["steady_attack"] and not hp["venue_slump"] and not a_class_sup)
                or (hp["scoring_resistance"] and (shootout_env or (mutual_btts_context and h_matchup_gf >= 1.22) or (hp["hot_ace_active"] and not hp["venue_slump"])))
            )
        )
        if not home_gets_consolation:
            return _finalize_with_envelope(0, 3 if a_3 else 2, "away", "원정 멀티골 화력 우위 및 홈 만회골 억제 무실점 완승")
        if a_3:
            return _finalize_with_envelope(1, 3, "away", "홈 1골 저항이 있으나 원정 3골 화력이 압도하는 1:3 완승")
        return _finalize_with_envelope(1, 2, "away", "원정 멀티골 화력 우위 속 홈 1골 만회가 동반되는 1:2 승리")

    # Case 6: Both sides have 1-goal ceiling ONLY (`h_1 and a_1 and not h_2 and not a_2`)
    # NEVER fabricates a phantom 2nd goal (`2:1 / 1:2`) when neither team has multi-goal penetration!
    if not h2h_draw_habit and not both_genuinely_rotated:
        if home_has_unanswered_edge and (h_shield_clearly_tighter or home_imposes_low_tempo or home_counter_ambush or ap["away_travel_dropoff"] or ap["post_continental_hangover"]):
            return _finalize_with_envelope(1, 0, "home", f"저득점 1골 승부 속 홈 우위({', '.join(home_causal_mechanisms[:2])})로 원정 실점 억제 1:0 신승")
        if away_has_unanswered_edge and not hp["home_fortress_boost"] and (a_shield_clearly_tighter or away_imposes_low_tempo or away_counter_ambush or hp["venue_slump"] or hp["post_continental_hangover"]):
            return _finalize_with_envelope(0, 1, "away", f"저득점 1골 승부 속 원정 우위({', '.join(away_causal_mechanisms[:2])})로 홈 실점 억제 0:1 신승")

    if low_tempo_locked_game and h2h_low_scoring and (hp["first_half_lock_habit"] and ap["first_half_lock_habit"]):
        return _finalize_with_envelope(0, 0, "neutral", "전반 잠그기·맞대결 저득점 징크스가 겹친 0:0 무승부")

    return _finalize_with_envelope(1, 1, "neutral", "양 팀 모두 멀티골 돌파력 없이 1골씩 주고받으며 균형을 이루는 1:1 접전")


def _synthesize_5step_match(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Full 5-Step Pure Football Causal Synthesis consuming 100-pct of Team (206), H2H (26), Overseas (26), Env (5), Dossier (28) & Betman Board items.

    - Stages 1~3 derive `(hg, ag)`, `match_tempo_regime`, and `scenario_scores` purely from football causality (ZERO odds!).
    - Stage 4 interprets Betman line design & Overseas movements as pure reference context (`market_reference`) and records full step-by-step Korean reasoning traces (`reasoning_trace`).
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
    raw_tier_gap = round(hp["tier"] - ap["tier"], 3)
    lineup_confirmed_all = bool(dossier.get("lineup_confirmed") or (hp["confirmed_xi"] and ap["confirmed_xi"]))
    partial_lineup_confirmed = bool(dossier.get("partial_lineup_confirmed") or hp["confirmed_xi"] or ap["confirmed_xi"])

    referee_name = str(env.get("referee") or "").strip()
    strict_ref = bool(env.get("strict_referee"))
    venue_name = str(env.get("venue") or "").strip()
    weather_desc = str(env.get("weather") or "").strip()
    bad_weather = bool(env.get("bad_weather"))

    # H2H 24-item causal interpretation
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
    h2h_sv_hgf = _f(h2h.get("same_venue_home_gf_pg")) if fresh_h2h else None
    h2h_sv_agf = _f(h2h.get("same_venue_away_gf_pg")) if fresh_h2h else None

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
    h2h_home_shutout_bogey = bool(
        fresh_h2h
        and (
            (h2h_tot >= 3 and h2h_h_cs_rate is not None and h2h_h_cs_rate >= 0.67)
            or (h2h_sv_tot >= 3 and h2h_sv_agf is not None and h2h_sv_agf <= 0.45)
        )
    )
    h2h_away_shutout_bogey = bool(
        fresh_h2h
        and (
            (h2h_tot >= 3 and h2h_a_cs_rate is not None and h2h_a_cs_rate >= 0.67)
            or (h2h_sv_tot >= 3 and h2h_sv_hgf is not None and h2h_sv_hgf <= 0.45)
        )
    )

    h2h_home_dom = bool(
        fresh_h2h
        and (
            (h2h_tot >= 4 and h2h_hw >= h2h_aw + 3)
            or (h2h_rec_tot >= 3 and h2h_rec_hw >= 3 and h2h_rec_aw == 0)
            or (h2h_sv_tot >= 3 and h2h_sv_hw >= 3 and h2h_sv_aw == 0)
            or (h2h_sv_tot >= 4 and h2h_sv_hw * 10 >= h2h_sv_tot * 6 and h2h_sv_hw >= h2h_sv_aw + 3 and (h2h_sv_hgf is None or h2h_sv_agf is None or h2h_sv_hgf > h2h_sv_agf))
        )
    )
    h2h_away_dom = bool(
        fresh_h2h
        and (
            (h2h_tot >= 4 and h2h_aw >= h2h_hw + 3)
            or (h2h_rec_tot >= 3 and h2h_rec_aw >= 3 and h2h_rec_hw == 0)
            or (h2h_sv_tot >= 3 and h2h_sv_aw >= 3 and h2h_sv_hw == 0)
            or (h2h_sv_tot >= 4 and h2h_sv_aw * 10 >= h2h_sv_tot * 6 and h2h_sv_aw >= h2h_sv_hw + 3 and (h2h_sv_agf is None or h2h_sv_hgf is None or h2h_sv_agf > h2h_sv_hgf))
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

    # Competition Caliber & Division Mismatch Detection (uses BOTH league tier AND actual tested opponent caliber!)
    tested_opp_gap = round(hp["sample_opp_tier"] - ap["sample_opp_tier"], 3)
    season_opp_gap = round(hp["season_opp_tier"] - ap["season_opp_tier"], 3)

    home_division_mismatch = bool(
        (is_cup_intl and raw_tier_gap >= 0.10 and (ap["tier"] <= 0.83 or ap["lower_tier_untested_sample"] or tested_opp_gap >= 0.10))
        or (raw_tier_gap >= 0.14 and (tested_opp_gap >= 0.08 or season_opp_gap >= 0.08))
        or (tested_opp_gap >= 0.16 and season_opp_gap >= 0.14 and hp["tier"] >= ap["tier"] + 0.05)
    )
    away_division_mismatch = bool(
        (is_cup_intl and raw_tier_gap <= -0.10 and (hp["tier"] <= 0.83 or hp["lower_tier_untested_sample"] or tested_opp_gap <= -0.10))
        or (raw_tier_gap <= -0.14 and (tested_opp_gap <= -0.08 or season_opp_gap <= -0.08))
        or (tested_opp_gap <= -0.16 and season_opp_gap <= -0.14 and ap["tier"] >= hp["tier"] + 0.05)
    )

    top_flight_peer_clash = bool(
        not home_division_mismatch
        and not away_division_mismatch
        and hp["tier"] >= 0.85
        and ap["tier"] >= 0.85
        and abs(raw_tier_gap) <= 0.03
    )
    home_minor_vs_superior = away_division_mismatch
    away_minor_vs_superior = home_division_mismatch
    eff_tier_gap = (
        max(raw_tier_gap, tested_opp_gap)
        if home_division_mismatch
        else (min(raw_tier_gap, tested_opp_gap) if away_division_mismatch else (0.0 if top_flight_peer_clash else raw_tier_gap))
    )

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

    home_survival_edge = bool(hp["relegation_survival_fight"] and not ap["relegation_survival_fight"] and not ap["title_promotion_push"] and not away_division_mismatch)
    away_survival_edge = bool(ap["relegation_survival_fight"] and not hp["relegation_survival_fight"] and not hp["title_promotion_push"] and not home_division_mismatch)
    rest_gap_home_minus_away = (
        round(float(hp["rest_days"]) - float(ap["rest_days"]), 2)
        if (hp["rest_days"] is not None and ap["rest_days"] is not None)
        else 0.0
    )

    shootout_env = _is_high_event_shootout(
        hp, ap,
        home_division_mismatch=home_division_mismatch,
        away_division_mismatch=away_division_mismatch,
        h2h_avail=fresh_h2h,
        h2h_tot=h2h_tot,
        h2h_goals=h2h_goals,
        h2h_btts_habit=h2h_btts_habit,
        h2h_high_scoring=h2h_high_scoring,
        h2h_low_scoring=h2h_low_scoring,
        bad_weather=bad_weather,
    )
    mutual_btts_context = bool(
        not home_division_mismatch
        and not away_division_mismatch
        and (
            (hp["btts_exchange_habit"] and ap["btts_exchange_habit"])
            or (h2h_btts_habit and not hp["toothless_attack"] and not ap["toothless_attack"])
        )
    )
    both_genuinely_rotated = bool(
        (hp["heavy_rotation"] or hp["moderate_rotation"])
        and (ap["heavy_rotation"] or ap["moderate_rotation"])
    )

    # Tactical Counter-Ambush (strictly guarded against untested lower-division minnows!)
    home_counter_ambush = bool(
        not away_division_mismatch
        and hp["second_half_counter_dagger"]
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
        not home_division_mismatch
        and ap["second_half_counter_dagger"]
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

    # Stages 1~3: Pure Causal Matchup Score & Scenario Envelope (ZERO odds input!)
    hg, ag, pitch_leader, scenario_meta = _derive_bilateral_scenario_score(
        hp, ap,
        eff_tier_gap=eff_tier_gap,
        home_division_mismatch=home_division_mismatch,
        away_division_mismatch=away_division_mismatch,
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

    # Stage 4: Betman Board Design & Overseas Flow Reference Cross-Check (NEVER alters pure `hg:ag`!)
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

    bm_rev_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) >= 0.05]
    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
    if bm_tot["bm_hcap_steam_home"] and "home" not in bm_steam_sides and "home" not in bm_rev_sides:
        bm_steam_sides.append("home")
    if bm_tot["bm_hcap_steam_away"] and "away" not in bm_steam_sides and "away" not in bm_rev_sides:
        bm_steam_sides.append("away")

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
        (fav_tier_lead >= 0.16 and not board_disproves_giant_mismatch)
        or (dog_is_minor_vs_superior and not board_disproves_giant_mismatch)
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
    if fav_side in ("home", "away") and not is_overwhelming_giant and not dog_is_minor_vs_superior:
        fav_rot_worse = (fav_p["rotation_count"] - dog_p["rotation_count"]) >= 2 or not (
            dog_p["heavy_rotation"] or dog_p["moderate_rotation"]
        )
        eff_fav_miss_list = fav_p["fresh_missing_names"] if fav_p["fresh_missing_names"] else fav_p["missing_names"]
        miss_tag = f"({', '.join(eff_fav_miss_list[:2])})" if eff_fav_miss_list else ""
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
            susp_lbl = f"·징계({', '.join(fav_p['suspended_names'][:2])})" if fav_p["suspended_names"] else ("·퇴장/경고 징계" if fav_p["card_suspension_strain"] else "")
            xi_hole_lbl = f"(예상주전 {fav_p['expected_missing_core_cnt']}명 이탈)" if (not fav_p["confirmed_xi"] and fav_p["expected_missing_core_cnt"] >= 3) else ""
            trap_signals.append(f"{fav_nm} 주축 결장{miss_tag}{xi_hole_lbl}{quest_tag}{susp_lbl} 여파로 스쿼드 척추 라인 약화")

        fav_rest_deficit = (
            round(float(dog_p["rest_days"]) - float(fav_p["rest_days"]), 1)
            if (fav_p["rest_days"] is not None and dog_p["rest_days"] is not None)
            else 0.0
        )
        fav_has_real_rest_disadvantage = bool(
            (fav_p["rest_days"] is not None and dog_p["rest_days"] is not None and fav_rest_deficit >= 1.8)
            or (fav_p["rest_days"] is not None and dog_p["rest_days"] is None and fav_p["rest_days"] <= 3.3)
        )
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
            elif fav_p["rest_days"] is not None and fav_has_real_rest_disadvantage:
                trap_signals.append(f"{fav_nm} 휴식 열세({fav_p['rest_days']:.1f}일 vs {dog_p['rest_days']:.1f}일) 속 단기 강행군 체력 부담")
        elif fav_rest_deficit >= 3.5 and fav_p["leaking_defense"] and not home_fav_class_shield:
            trap_signals.append(f"{fav_nm} 휴식 열세({fav_p['rest_days']:.1f}일 vs {dog_p['rest_days']:.1f}일) 및 평균 {fav_p['eff_def_ga']:.2f}실점 수비 부담")
        elif fav_p["away_travel_dropoff"] and dog_p["home_fortress_boost"]:
            trap_signals.append(f"{fav_nm} 원정 경기력 급락(원정 {fav_p['v_gf']:.2f}득점·{fav_p['v_ga']:.2f}실점) vs {dog_nm} 안방 강세")

        if (
            dog_p["relegation_survival_fight"]
            and not home_fav_class_shield
            and (fav_p["table_complacent_midtable"] or (fav_p["schedule_squeeze"] and fav_has_real_rest_disadvantage) or fav_p["away_travel_dropoff"])
        ):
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
        elif fav_p["formation_matchup_struggle"] and (dog_p["formation_matchup_proven_edge"] or dog_p["solid_defense"]):
            trap_signals.append(f"{fav_nm} 상대 포메이션 상성 열세({fav_p['fm_matchup_note_ko']}) 및 공략 난조")
        elif fav_p["style_inefficient_pos"] and (dog_p["style_clinical_counter"] or dog_p["solid_defense"]):
            trap_signals.append(f"{fav_nm} 점유율 대비 유효슈팅 비효율 지공 vs {dog_nm} 수비블록 역습 상성")

        if dog_p["is_new_manager"] and not dog_p["leaking_defense"] and not dog_p["single_goal_concede_habit"]:
            trap_signals.append(f"{dog_nm} 신임 감독 부임 반등 효과 및 수비 집중력 상승")

        fav_shallow_ah_warn = bool(
            (fav_side == "home" and ov["ov_home_shallow_ah_caution"])
            or (fav_side == "away" and ov["ov_away_shallow_ah_caution"])
        )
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
            elif fav_shallow_ah_warn:
                trap_signals.append(f"해외 아시안 핸디캡 얕은 기준점({ov['ah_line']:+g}) 역행으로 {fav_nm} 단통 불안 경보")

        if (
            fav_p["toothless_attack"]
            and not dog_p["toothless_attack"]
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
            fav_p["weak_only_bully"]
            and not dog_p["weak_only_bully"]
            and not dog_p["in_relegation_zone"]
        ):
            trap_signals.append(
                f"{fav_nm} 하위권 약팀 전용 승리 거품(동급 이상 {fav_p['vs_peer_n']}전 무승·평균 {fav_p['vs_peer_gf'] or 0.0:.2f}득점)"
            )
        elif (
            fav_p["fallen_name_bubble"]
            and not dog_p["fallen_name_bubble"]
            and same_table_context
            and dog_p["points"] >= fav_p["points"] - 2
            and (dog_p["venue_stronghold"] or dog_p["resists_multi_goal_loss"] or fav_p["away_travel_dropoff"] or fav_p["style_inefficient_pos"])
        ):
            prev_rk_txt = f"전시즌 {fav_p['prev_season_rank']}위·" if fav_p["has_prev_season_table"] else ""
            trap_signals.append(
                f"{fav_nm} 과거 이름값 정배 거품({prev_rk_txt}현 {fav_p['rank']}위 {fav_p['points']}점 vs {dog_nm} {dog_p['rank']}위 {dog_p['points']}점)"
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

    if home_division_mismatch and not hp["lineup_compromised"]:
        balance_lean_side = "home"
    elif away_division_mismatch and not ap["lineup_compromised"]:
        balance_lean_side = "away"
    elif dog_side in ("home", "away") and trap_signals and not dog_p["lineup_compromised"]:
        balance_lean_side = dog_side
    elif scenario_meta["home_has_unanswered_edge"]:
        balance_lean_side = "home"
    elif scenario_meta["away_has_unanswered_edge"]:
        balance_lean_side = "away"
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
            (hp["controlled_low_tempo"] or hp["style_low_block"] or hp["solid_defense"] or hp["box_fortress"] or hp["body_block_wall"])
            and (ap["controlled_low_tempo"] or ap["style_low_block"] or ap["solid_defense"] or ap["box_fortress"] or ap["body_block_wall"])
        )
        if fav_side in ("home", "away") and not is_tight_board and not dog_is_minor_vs_superior and not scenario_meta["bilateral_firepower_clash"] and (trap_signals or dog_counter_ambush or (dog_p["solid_defense"] and (fav_p["sterile_high_line_pos"] or fav_p["toothless_attack"] or fav_p["lineup_compromised"]))):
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
    no_2goal_margin_in_scenarios = not any(
        ((sh - sa) >= 2 if dom_side == "home" else (sa - sh) >= 2)
        for sh, sa in scenario_meta["scenario_scores"]
    )
    opp_tactical_margin_shield = bool(
        not opp_p_curr["leaking_defense"]
        and not opp_p_curr["severe_def_collapse"]
        and (
            opp_p_curr["eff_def_ga"] <= 1.15
            or (opp_p_curr["xg_against"] is not None and opp_p_curr["xg_against"] <= 1.15)
        )
    )
    exact_1goal_margin_fit = bool(
        margin_final == 1
        and dom_side in ("home", "away")
        and (
            dom_p_curr["narrow_grinder_habit"]
            or dom_p_curr["controlled_low_tempo"]
            or dom_p_curr["defensive_shift_grinder"]
            or dom_p_curr["tactical_scoring_slowed"]
            or opp_p_curr["resists_multi_goal_loss"]
            or opp_p_curr["box_fortress"]
            or opp_p_curr["solid_defense"]
            or (no_2goal_margin_in_scenarios and opp_tactical_margin_shield)
            or (dom_side == "home" and ov["ov_eh_m1_draw_backed"])
            or (dom_side == "away" and ov["ov_eh_p1_draw_backed"])
        )
    )
    exact_2goal_margin_fit = bool(
        margin_final == 2
        and dom_side in ("home", "away")
        and (
            scenario_meta["short_rest_vs_shell_cap"]
            or opp_p_curr["style_low_block"]
            or opp_p_curr["is_compact_block_shape"]
            or (dom_side == "home" and ov["ov_eh_m2_draw_backed"])
            or (dom_side == "away" and ov["ov_eh_p2_draw_backed"])
        )
    )

    main_tline_bm = bm_tot["main_tl"]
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

    defense_leak_clash = bool(
        not home_division_mismatch
        and not away_division_mismatch
        and (
            (hp["leaking_defense"] and not ap["toothless_attack"])
            or (ap["leaking_defense"] and not hp["toothless_attack"])
            or hp["xga_keeper_bailout_fragile"]
            or ap["xga_keeper_bailout_fragile"]
            or hp["keeper_siege_stressed"]
            or ap["keeper_siege_stressed"]
            or ((hp["discipline_card_risk"] or ap["discipline_card_risk"]) and strict_ref)
        )
    )
    true_under_lock = bool(
        tot_goals_exp <= 2
        and scenario_meta["env_max_total"] <= 2
        and not shootout_env
        and not scenario_meta["bilateral_firepower_clash"]
        and ov["tot_steam"] != "over"
        and bm_tot["bm_tot_steam"] != "over"
    )
    true_bilateral_over = bool(
        (
            scenario_meta["bilateral_firepower_clash"]
            or shootout_env
            or (
                tot_goals_exp >= 3
                and hg >= 1
                and ag >= 1
                and (hp["open_high_tempo"] or ap["open_high_tempo"] or defense_leak_clash)
                and not (hp["controlled_low_tempo"] and ap["controlled_low_tempo"])
            )
        )
        and ov["tot_steam"] != "under"
        and bm_tot["bm_tot_steam"] != "under"
        and not ov["ov_low_totals_line_open"]
        and main_tline_bm > 2.0
    )
    totals_over_supported = bool(
        true_bilateral_over
        or (
            tot_goals_exp > main_tline_bm
            and (hp["open_high_tempo"] or ap["open_high_tempo"])
            and ov["tot_steam"] != "under"
            and bm_tot["bm_tot_steam"] != "under"
            and not ov["ov_low_totals_line_open"]
        )
    )
    totals_under_supported = bool(
        true_under_lock
        or high_total_line_inflated_bubble
        or (
            tot_goals_exp < main_tline_bm
            and (scenario_meta["low_tempo_locked_game"] or scenario_meta["short_rest_vs_shell_cap"] or hp["controlled_low_tempo"] or ap["controlled_low_tempo"])
            and ov["tot_steam"] != "over"
            and bm_tot["bm_tot_steam"] != "over"
        )
    )
    totals_lean = "over" if tot_goals_exp > main_tline_bm else "under"

    market_supports_dom = bool(
        dom_side in ("home", "away")
        and not ov_split_team_conflict
        and dom_side not in ov["reverse_sides"]
        and (
            dom_side in ov["steam_sides"]
            or dom_side in ov["ah_steam_sides"]
            or ov["ah_line_deepened_side"] == dom_side
            or dom_side in bm_steam_sides
            or (dom_side == "home" and ov["ov_home_margin_line_backed"])
            or (dom_side == "away" and ov["ov_away_margin_line_backed"])
        )
    )

    # Badges for UI display
    domain_badges: List[Dict[str, str]] = []
    comp_ko_map = {
        "CONTINENTAL": "대륙컵(챔스)",
        "DOMESTIC_CUP": "자국 컵대회",
        "NATIONAL_TEAM": "국가대항전",
        "FRIENDLY": "친선경기",
        "DOMESTIC_LEAGUE": "정규리그",
    }
    if abs(eff_tier_gap) >= 0.12 or home_division_mismatch or away_division_mismatch:
        hi_nm = home if (eff_tier_gap > 0 or home_division_mismatch) else away
        domain_badges.append({"label": comp_ko_map.get(comp_cat, "체급비교"), "detail": f"{hi_nm} 리그·대진체급 우위"})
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

    # --- Transparent Step 1~4 Logical Reasoning Trace Construction ---
    rest_txt = (
        f"휴식일 {hp['rest_days']:.1f}일 vs {ap['rest_days']:.1f}일"
        if (hp["rest_days"] is not None and ap["rest_days"] is not None)
        else "휴식일 정상"
    )
    table_txt = (
        f"순위 {hp['rank']}위({hp['points']}점·득실 {hp['goals_diff']:+d}) vs {ap['rank']}위({ap['points']}점·득실 {ap['goals_diff']:+d})"
        if (hp["has_table_standing"] and ap["has_table_standing"])
        else f"체급 {hp['tier']:.2f}(상대평균 {hp['sample_opp_tier']:.2f}) vs {ap['tier']:.2f}(상대평균 {ap['sample_opp_tier']:.2f})"
    )
    step1_trace = f"[1단계 판·체급·일정] {comp_ko_map.get(comp_cat, comp_cat)} | {table_txt} | {rest_txt}"
    if home_division_mismatch:
        step1_trace += f" -> {home} 상위리그·대진수준 격차 우위({away} 하위체급 표본 액면가 배제)"
    elif away_division_mismatch:
        step1_trace += f" -> {away} 상위리그·대진수준 격차 우위({home} 하위체급 표본 액면가 배제)"

    if lineup_confirmed_all or partial_lineup_confirmed:
        xi_mode = "확정선발" if lineup_confirmed_all else "부분확정"
        rot_txt = f"로테이션 {hp['rotation_count']}명 vs {ap['rotation_count']}명, 결장 {hp['inj_count']}명 vs {ap['inj_count']}명"
    else:
        xi_mode = "예상베스트11"
        h_core_txt = f"주전{hp['expected_core_starters_active']}/11(결장{hp['inj_count']})" if hp["expected_core_starters_active"] is not None else f"결장{hp['inj_count']}명"
        a_core_txt = f"주전{ap['expected_core_starters_active']}/11(결장{ap['inj_count']})" if ap["expected_core_starters_active"] is not None else f"결장{ap['inj_count']}명"
        susp_parts = []
        if hp["suspended_count"] > 0:
            susp_parts.append(f"{home} 징계{hp['suspended_count']}명")
        if ap["suspended_count"] > 0:
            susp_parts.append(f"{away} 징계{ap['suspended_count']}명")
        susp_join = f", {'·'.join(susp_parts)}" if susp_parts else ""
        rot_txt = f"{home} {h_core_txt} vs {away} {a_core_txt}{susp_join}"
    fm_txt = f"{hp['fm_display'] or '기본'}({hp['tactical_style']}) vs {ap['fm_display'] or '기본'}({ap['tactical_style']})"
    fm_match_parts = [x for x in (f"{home} {hp['fm_matchup_note_ko']}" if hp["fm_matchup_note_ko"] else "", f"{away} {ap['fm_matchup_note_ko']}" if ap["fm_matchup_note_ko"] else "") if x]
    fm_match_txt = f" | 맞상성: {' / '.join(fm_match_parts)}" if fm_match_parts else ""
    step2_trace = f"[2단계 선발·전술상성] {xi_mode}({rot_txt}) | 포메이션 {fm_txt}{fm_match_txt} | 경기템포={scenario_meta['match_tempo_regime']}"

    scen_fmt = ", ".join(f"{sh}:{sa}" for sh, sa in scenario_meta["scenario_scores"])
    step3_trace = (
        f"[3단계 창·방패→스코어결] {home} 공략({scenario_meta['h_pen_why']}) vs {away} 공략({scenario_meta['a_pen_why']}) "
        f"-> {scenario_meta['flow_reason_ko']} | 유력결 {expected_score} (시나리오 범위: {scen_fmt})"
    )

    bm_1x2_txt = f"베트맨1X2 {bm_oh:.2f}/{bm_od:.2f}/{bm_oa:.2f}" if bm_oh > 1.0 else "베트맨1X2 대기"
    bm_tl_txt = f"주기준점 {main_tline_bm:g}(언더 {bm_tot['u_main']:.2f}/오버 {bm_tot['o_main']:.2f})" if bm_tot["u_main"] > 1.0 else f"주기준점 {main_tline_bm:g}"
    trap_txt = f" | 정배경보: {trap_signals[0]}" if trap_signals else " | 정배거품경보 없음"
    step4_trace = f"[4단계 배당·기준점참고] {bm_1x2_txt}, {bm_tl_txt} | {ov['market_note_ko']}{trap_txt}"

    reasoning_trace = {
        "step1_frame_ko": step1_trace.replace(_PCT_CHAR, "할"),
        "step2_tactics_xi_ko": step2_trace.replace(_PCT_CHAR, "할"),
        "step3_sword_shield_ko": step3_trace.replace(_PCT_CHAR, "할"),
        "step4_market_ref_ko": step4_trace.replace(_PCT_CHAR, "할"),
        "home_evidence_ko": hp["evidence_notes_ko"].replace(_PCT_CHAR, "할"),
        "away_evidence_ko": ap["evidence_notes_ko"].replace(_PCT_CHAR, "할"),
    }

    return {
        "match_id": dos_match_id, "league_id": dos_league_id, "season": dos_season,
        "api_league_name": api_league_nm, "deep_dossier_verified": deep_dossier_verified,
        "home": home, "away": away, "league": league, "comp_cat": comp_cat,
        "hp": hp, "ap": ap, "ov": ov, "h2h": h2h, "env": env, "bm_tot": bm_tot,
        "scenario_scores": scenario_meta["scenario_scores"],
        "env_min_total": scenario_meta["env_min_total"],
        "env_max_total": scenario_meta["env_max_total"],
        "match_tempo_regime": scenario_meta["match_tempo_regime"],
        "low_tempo_locked_game": scenario_meta["low_tempo_locked_game"],
        "bilateral_firepower_clash": scenario_meta["bilateral_firepower_clash"],
        "short_rest_vs_shell_cap": scenario_meta["short_rest_vs_shell_cap"],
        "h_elite_chance_vol": scenario_meta["h_elite_chance_vol"],
        "a_elite_chance_vol": scenario_meta["a_elite_chance_vol"],
        "home_causal_mechanisms": scenario_meta["home_causal_mechanisms"],
        "away_causal_mechanisms": scenario_meta["away_causal_mechanisms"],
        "home_has_unanswered_edge": scenario_meta["home_has_unanswered_edge"],
        "away_has_unanswered_edge": scenario_meta["away_has_unanswered_edge"],
        "home_division_mismatch": home_division_mismatch,
        "away_division_mismatch": away_division_mismatch,
        "referee_name": referee_name, "strict_ref": strict_ref,
        "venue_name": venue_name, "weather_desc": weather_desc, "bad_weather": bad_weather,
        "fresh_h2h": fresh_h2h, "h2h_home_dom": h2h_home_dom, "h2h_away_dom": h2h_away_dom,
        "h2h_draw_habit": h2h_draw_habit, "h2h_low_scoring": h2h_low_scoring, "h2h_high_scoring": h2h_high_scoring,
        "h2h_h2p": h2h_h2p, "h2h_a2p": h2h_a2p, "h2h_dr": h2h_dr,
        "home_table_edge": home_table_edge, "away_table_edge": away_table_edge,
        "home_survival_edge": home_survival_edge, "away_survival_edge": away_survival_edge,
        "rest_gap_home_minus_away": rest_gap_home_minus_away,
        "exact_1goal_margin_fit": exact_1goal_margin_fit,
        "exact_2goal_margin_fit": exact_2goal_margin_fit,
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
        "totals_over_supported": totals_over_supported, "totals_under_supported": totals_under_supported,
        "market_supports_dom": market_supports_dom,
        "defense_leak_clash": defense_leak_clash, "both_genuinely_rotated": both_genuinely_rotated,
        "balance_lean_side": balance_lean_side, "pitch_leader": pitch_leader,
        "bm_draw_compressed": bm_draw_compressed, "bm_steam_sides": bm_steam_sides,
        "board": board, "fav_side": fav_side, "dog_side": dog_side, "dom_side": dom_side,
        "score_grain": score_grain, "totals_lean": totals_lean,
        "trap_signals": trap_signals, "domain_badges": domain_badges[:5],
        "reasoning_trace": reasoning_trace,
        "reasoning_lines_ko": [
            reasoning_trace["step1_frame_ko"],
            reasoning_trace["step2_tactics_xi_ko"],
            reasoning_trace["step3_sword_shield_ko"],
            reasoning_trace["step4_market_ref_ko"],
        ],
        "lambda_home": float(hg), "mu_away": float(ag),
        "summary": {"expected_score": expected_score, "score_grain": score_grain},
    }


# ---------------------------------------------------------------------------
# 4. Open-Option Perturbation & Scenario Evaluators (Stage 3 — ZERO Arbitrary Bans)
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


def _single_goal_perturbations(hg: int, ag: int) -> List[Tuple[int, int, str]]:
    """Generate all valid single-goal perturbations around `(hg, ag)` (`-1골` / `+1골` on each side)."""
    perts: List[Tuple[int, int, str]] = []
    if hg > 0:
        perts.append((hg - 1, ag, "home_minus"))
    if ag > 0:
        perts.append((hg, ag - 1, "away_minus"))
    perts.append((hg + 1, ag, "home_plus"))
    perts.append((hg, ag + 1, "away_plus"))
    return perts


def _perturbation_survival_stats(
    opt: Optional[Dict[str, Any]],
    hg: int,
    ag: int,
    synth: Dict[str, Any],
) -> Tuple[int, int, int, bool]:
    """Evaluate how resilient `opt` is to 1-goal and 2-goal perturbations around `(hg, ag)` under the match's tempo regime.

    Returns `(survived_1g, total_1g, tempo_matched_survived, survives_2g_drop)`.
    - ZERO odds input, ZERO percentage math — pure scoreline & match-tempo resilience geometry!
    """
    perts = _single_goal_perturbations(hg, ag)
    tot_1g = len(perts)
    if not isinstance(opt, dict) or tot_1g == 0:
        return 0, tot_1g, 0, False

    hp_p = synth.get("hp") or {}
    ap_p = synth.get("ap") or {}
    open_upward = bool(
        synth.get("bilateral_firepower_clash")
        or synth.get("shootout_env")
        or synth.get("match_tempo_regime") == "BILATERAL_OPEN_SHOOTOUT"
        or ((hp_p.get("open_high_tempo") or ap_p.get("open_high_tempo") or synth.get("defense_leak_clash")) and (hg + ag) >= 3)
    )
    locked_downward = bool(
        synth.get("low_tempo_locked_game")
        or synth.get("short_rest_vs_shell_cap")
        or synth.get("match_tempo_regime") == "LOCKED_LOW_TEMPO"
        or ((hp_p.get("controlled_low_tempo") or ap_p.get("controlled_low_tempo")) and (hg + ag) <= 2)
    )

    surv_1g = 0
    tempo_surv = 0
    for sh, sa, p_kind in perts:
        if _option_wins_on_score(opt, sh, sa):
            surv_1g += 1
            tempo_surv += 1
            if open_upward and p_kind in ("home_plus", "away_plus"):
                tempo_surv += 1
            elif locked_downward and p_kind in ("home_minus", "away_minus"):
                tempo_surv += 1

    # Check 2-goal downward cushion for big wins (e.g. `3:0 -> 1:0`, `4:0 -> 2:0`)
    surv_2g_drop = False
    if hg - ag >= 2 and hg >= 2:
        surv_2g_drop = bool(_option_wins_on_score(opt, hg - 2 if hg - 2 > ag else ag + 1, ag))
    elif ag - hg >= 2 and ag >= 2:
        surv_2g_drop = bool(_option_wins_on_score(opt, hg, ag - 2 if ag - 2 > hg else hg + 1))

    return surv_1g, tot_1g, tempo_surv, surv_2g_drop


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


def _counterpart_handicap_odd(options: Sequence[Dict[str, Any]], line: float, opp_side: str) -> float:
    for o in options:
        if (
            o.get("market_key") == "handicap"
            and o.get("selection_side") == opp_side
            and abs(_fn(o.get("line"), 0.0) - line) < 0.06
        ):
            return _fn(o.get("decimal_odds"), 0.0)
    return 0.0


def _is_valid_proto_defensive_option(
    opt: Dict[str, Any],
    hg: int,
    ag: int,
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
) -> Tuple[bool, str]:
    """Check if an open option winning on `(hg, ag)` is causally valid for `프로토 LIVE`.

    - ZERO odds height or odds movement vetoes: odds never disqualify a football-derived `프로토 LIVE` candidate.
    - Judges strictly by pure Stage 1~3 football evidence (score, defense/firepower/caliber) and menu role.
    """
    if _fn(opt.get("decimal_odds"), 0.0) <= 1.0 or not _option_wins_on_score(opt, hg, ag):
        return False, "스코어 불일치"

    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    ln = _fn(opt.get("line"), 0.0)
    tot_g = hg + ag

    board = synth["board"]
    hp = synth["hp"]
    ap = synth["ap"]
    dom_side = synth["dom_side"]
    main_tline = _fn(board.get("main_totals_line"), 2.5)
    allow_hi_under = bool(synth.get("short_rest_vs_shell_cap") or synth.get("high_total_line_inflated_bubble"))

    if mk == "totals":
        if sd == "under":
            if ln > main_tline + 0.55:
                return False, "보조 상위 언더 회피 배제"
            if ln >= 3.25 and tot_g >= 3 and not allow_hi_under:
                return False, "3골+ 개방 스코어에 상위 언더 배제"
            return True, "정석 언더 방어"
        if sd == "over":
            if ln <= 1.75 and main_tline > 1.85:
                return False, "보조 하위 1.5 오버 회피 배제"
            if ln > main_tline + 0.55 and tot_g < int(round(ln + 0.5)):
                return False, "과도한 상위 기준점 오버 배제"
            pitch_over_open = bool(
                synth.get("bilateral_firepower_clash")
                or synth.get("shootout_env")
                or hp["open_high_tempo"]
                or ap["open_high_tempo"]
                or synth.get("defense_leak_clash")
            )
            if synth.get("low_tempo_locked_game") and not pitch_over_open:
                return False, "저템포 수비제어 흐름에 무리한 오버 배제"
            return True, "정석 오버 관통"
        return False, "비정상 언오버"

    if mk == "handicap":
        if sd == "draw":
            return False, "정확한 골차 핀포인트(±핸디무)는 관리자픽 전용"
        is_plus = bool((sd == "home" and ln > 0.0) or (sd == "away" and ln < 0.0))
        if not is_plus:
            w_same = _opt_1x2(options, sd)
            if w_same is not None:
                return False, "프로토 LIVE는 마핸 대신 더 넓은 일반 승·패/언오버 우선"
            return True, "기준점 마핸"

        sh_p = hp if sd == "home" else ap
        opp_p = ap if sd == "home" else hp
        if (sd == "home" and synth.get("away_division_mismatch")) or (sd == "away" and synth.get("home_division_mismatch")):
            return False, "하부리그 체급 열세팀 플핸 방어 배제"
        if dom_side in ("home", "away") and sd != dom_side:
            if abs(ln) < 1.8:
                return False, "우세팀 반대편 플핸 불일치"
            if (
                sh_p["leaking_defense"]
                or sh_p["keeper_siege_stressed"]
                or sh_p["severe_def_collapse"]
                or sh_p["heavy_rotation"]
                or sh_p["lineup_compromised"]
                or sh_p["defensive_spine_disrupted"]
                or not sh_p["resists_multi_goal_loss"]
            ):
                return False, "수비불안 열세팀 +2 플핸 배제"
            if opp_p["explosive_firepower"] or opp_p["dominant_firepower"]:
                return False, "상대 멀티골 화력 우세 속 열세팀 +2 플핸 배제"
        else:
            if abs(ln) >= 1.8 and (sh_p["severe_def_collapse"] or sh_p["heavy_rotation"]) and (opp_p["dominant_firepower"] or opp_p["explosive_firepower"]):
                return False, "수비붕괴·상대화력 압도 구도 보조 플핸 배제"
        return True, "승·무 동시방어 플핸"

    if mk == "1x2":
        return True, ("일반 무승부" if sd == "draw" else "일반 단통")

    return False, "미지원 마켓"


def _select_proto_live_orthodox_option(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Step 5-A (`프로토 LIVE`): Evaluate ALL open Betman options winning on `(hg, ag)` and select the widest, most perturbation-resilient orthodox path.

    - ZERO hardcoded `2:1 -> always 2.5 Over` shortcut!
    - ZERO static odds height comparisons or low-odds chasing (odds are referenced strictly for movement flow `steam` / `reverse_sides`)!
    - Records full side-by-side option comparison into `synth["proto_option_comparisons"]` for transparent verification.
    """
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    dom_side = synth["dom_side"]
    ov = synth["ov"]
    bm_tot = synth["bm_tot"]
    board = synth["board"]
    main_tline = _fn(board.get("main_totals_line"), 2.5)
    scenario_scores: List[Tuple[int, int]] = list(synth.get("scenario_scores") or [(hg, ag)])

    evaluated_cands: List[Tuple[Tuple[Any, ...], Dict[str, Any], str]] = []
    comparison_notes: List[str] = []

    for o in options:
        if not _option_wins_on_score(o, hg, ag) or _fn(o.get("decimal_odds"), 0.0) <= 1.0:
            continue
        is_valid, v_note = _is_valid_proto_defensive_option(o, hg, ag, synth, options)
        lbl = str(o.get("raw_pick") or o.get("label") or "")
        od = _fn(o.get("decimal_odds"), 0.0)
        if not is_valid:
            comparison_notes.append(f"{lbl}({od:.2f}):제외[{v_note}]")
            continue

        env_wins = _envelope_win_count(o, scenario_scores)
        surv_1g, tot_1g, tempo_surv, surv_2g_drop = _perturbation_survival_stats(o, hg, ag, synth)

        mk = str(o.get("market_key") or "")
        sd = str(o.get("selection_side") or "")
        ln = _fn(o.get("line"), 0.0)

        # Structural width class (100-pct independent of static odds numbers!):
        is_aligned_plus_shield = bool(
            mk == "handicap"
            and ((sd == "home" and ln > 0.0) or (sd == "away" and ln < 0.0))
            and (sd == dom_side or (hg == ag and sd == synth.get("balance_lean_side")))
        )
        # Pure causal & movement-flow harmony tie-breaker when two options share identical perturbation/scenario width
        if mk == "totals" and sd == "over":
            causal_market_fit = bool(
                synth.get("totals_over_supported")
                or ov["tot_steam"] == "over"
                or bm_tot["bm_tot_steam"] == "over"
            )
            line_closeness = -_fn(ln, 2.5)
        elif mk == "totals" and sd == "under":
            causal_market_fit = bool(
                synth.get("totals_under_supported")
                or ov["tot_steam"] == "under"
                or bm_tot["bm_tot_steam"] == "under"
            )
            line_closeness = -abs(_fn(ln, 2.5) - main_tline)
        elif mk == "handicap":
            causal_market_fit = bool(is_aligned_plus_shield and sd not in ov["reverse_sides"])
            line_closeness = -abs(abs(ln) - 1.0)
        else:
            # 1x2 (`일반 승·무·패`)
            has_unanswered = bool(
                (sd == "home" and synth.get("home_has_unanswered_edge"))
                or (sd == "away" and synth.get("away_has_unanswered_edge"))
            )
            no_trap_on_pick = not (sd == synth.get("fav_side") and bool(synth.get("trap_signals")))
            causal_market_fit = bool((has_unanswered and no_trap_on_pick) or synth.get("market_supports_dom"))
            line_closeness = 0.0

        # Higher tuple = wider, safer, more causally resilient orthodox path!
        rank_tuple = (
            1 if (surv_1g == tot_1g and env_wins == len(scenario_scores)) else 0,
            1 if (is_aligned_plus_shield and env_wins == len(scenario_scores)) else 0,
            env_wins,
            tempo_surv,
            surv_1g,
            1 if surv_2g_drop else 0,
            1 if causal_market_fit else 0,
            1 if is_aligned_plus_shield else 0,
            line_closeness,
        )
        evaluated_cands.append((rank_tuple, o, f"{lbl}({od:.2f}):시나리오{env_wins}/{len(scenario_scores)}·1골변수{surv_1g}/{tot_1g}"))

    if not evaluated_cands:
        fallback = (
            (_opt_1x2(options, dom_side) if dom_side in ("home", "away") else _opt_1x2(options, "draw"))
            or options[0]
        )
        synth["proto_option_comparisons"] = comparison_notes
        return fallback

    evaluated_cands.sort(key=lambda x: x[0], reverse=True)
    for _, _, note_s in evaluated_cands:
        comparison_notes.append(note_s)
    synth["proto_option_comparisons"] = comparison_notes
    return evaluated_cands[0][1]


def _has_pitch_multi_goal_dominance(synth: Dict[str, Any]) -> bool:
    """Pure Stage 1~3 Football Check (ZERO odds, ZERO pillar sums!): Does `dom_side` hold uncontested multi-goal pitch dominance?"""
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

    has_unanswered = bool(
        synth.get("home_has_unanswered_edge") if dom_side == "home" else synth.get("away_has_unanswered_edge")
    )
    dom_class_edge = bool(
        (synth.get("home_table_edge") or synth.get("home_division_mismatch") or synth.get("tier_gap", 0.0) >= 0.04)
        if dom_side == "home"
        else (synth.get("away_table_edge") or synth.get("away_division_mismatch") or synth.get("tier_gap", 0.0) <= -0.04)
    )
    if exp_margin >= 3:
        return True
    return bool(
        has_unanswered
        and (dom_p["dominant_firepower"] or dom_p["explosive_firepower"] or dom_class_edge or dom_p["season_home_fortress"])
        and (
            opp_p["leaking_defense"]
            or opp_p["keeper_siege_stressed"]
            or opp_p["severe_def_collapse"]
            or opp_p["away_travel_dropoff"]
            or opp_p["venue_slump"]
            or opp_p["heavy_rotation"]
            or opp_p["toothless_attack"]
        )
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

        if mk == "handicap" and sd == "draw":
            clauses.append(f"접전 이변 우세와 상대 저항이 정확히 {abs(hg_s - ag_s)}골 차({aligned_score})로 맞물리는 [{lbl} ({odd_txt})] 승부처 직결")
        elif mk == "handicap":
            if abs(ln) >= 1.8:
                clauses.append(f"{dog_nm} 승·무승부는 물론 {fav_nm}의 1골 차 신승 변수까지 모두 방어하는 {aligned_score} 저항 결 [{lbl} ({odd_txt})] 직결")
            else:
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
            elif hp["controlled_low_tempo"] or ap["controlled_low_tempo"] or hp["style_low_block"] or ap["style_low_block"] or hp["box_fortress"] or ap["box_fortress"] or (hp["solid_defense"] and ap["solid_defense"]):
                clauses.append("양 팀 밀집 수비블록과 저템포 실점 제어로 박스 안 결정적 타격이 상쇄되는 잠그기 상성")
        if synth.get("bad_weather") and synth.get("weather_desc"):
            clauses.append(f"당일 기상 조건({synth['weather_desc']})에 따른 빌드업 둔화 반영")
        if "draw" in ov["steam_sides"] or ov["d_drop_1x2"] >= 0.03 or (grain == "TIGHT_DEADLOCK_DRAW" and ov["tot_steam"] == "under"):
            clauses.append("해외 배당 흐름 역시 무승부·박빙 균형 구간 지지")

        if mk == "handicap":
            sh_nm = home if sd == "home" else away
            opp_sh_nm = away if sd == "home" else home
            abs_ln = abs(ln)
            if abs_ln >= 2.8:
                clauses.append(f"{sh_nm} 승·무승부({aligned_score})는 물론 {opp_sh_nm}의 1~2골 차 승리 변수까지 모두 포괄하는 [{lbl} ({odd_txt})] 정석 방어 직결")
            elif abs_ln >= 1.8:
                clauses.append(f"{sh_nm} 승·무승부({aligned_score})는 물론 {opp_sh_nm}의 1골 차 신승 변수까지 모두 방어하는 [{lbl} ({odd_txt})] 정석 방어 직결")
            else:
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
        dom_div_mismatch = synth.get("home_division_mismatch") if dom_side == "home" else synth.get("away_division_mismatch")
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

        if dom_div_mismatch or dom_tier_lead >= 0.15:
            clauses.append(f"{dom_nm} 상위 리그·대진체급(상대평균 {dom_p['sample_opp_tier']:.2f} vs {opp_p['sample_opp_tier']:.2f}) 압도와 {venue_word} 주도권 장악")
        elif dom_p["gauntlet_depressed_stats"] and dom_p["non_elite_gf"] is not None and (dom_tier_lead >= 0.05 or dom_table_edge) and (opp_p["in_relegation_zone"] or opp_p["away_travel_dropoff"] or opp_p["leaking_defense"]):
            clauses.append(f"{dom_nm} 직전 강팀 연전 이후 중하위권 상대 평균 {dom_p['non_elite_gf']:.2f}득점 화력 복원 우위")
        elif dom_surv_edge:
            clauses.append(f"{dom_nm} 강등권 잔류 생존 사투 총력전 동기부여와 압박 집중력 우위")
        elif dom_table_edge and dom_p["rank"] > 0:
            clauses.append(f"{dom_nm} 리그 {dom_p['rank']}위(승점 {dom_p['points']}·득실 {dom_p['goals_diff']:+d})의 탄탄한 시즌 전력 우위")
        elif dom_p["proven_home_win_dominance"] and dom_p["has_season_venue"] and dom_p["season_venue_played"] >= 5:
            clauses.append(
                f"{dom_nm} 시즌 홈 {dom_p['season_venue_played']}전 {dom_p['season_venue_wins']}승{dom_p['season_venue_draws']}무{dom_p['season_venue_losses']}패(평균 {dom_p['v_gf']:.2f}득점)의 안방 강세 우위"
            )
        elif dom_p["season_home_fortress"] and dom_p["season_venue_ppg"] is not None:
            clauses.append(f"{dom_nm} 시즌 홈 경기당 승점 {dom_p['season_venue_ppg']:.2f}점·평균 {dom_p['v_gf']:.2f}득점 안방 강세 우위")
        elif dom_counter_win:
            d_fm = f"({dom_p['fm_display']}) " if dom_p["fm_display"] else ""
            o_fm = f"({opp_p['fm_display']}) " if opp_p["fm_display"] else ""
            clauses.append(f"{opp_nm} {o_fm}전진 지공 비효율을 역이용하는 {dom_nm} {d_fm}밀집 블록 후 후반 직선 역습 타격 상성")
        elif dom_p["high_urgency"] and not opp_p["high_urgency"]:
            mot_ko = "선두·승격 경쟁" if dom_p["title_promotion_push"] else "잔류 생존 경쟁"
            clauses.append(f"{dom_nm} {mot_ko} 동기부여 우위 속 초반부터 강한 압박 전개")
        elif not dom_p["toothless_attack"] and dom_sot_leads and dom_p["eff_attack_gf"] >= 1.05 and not dom_p["controlled_low_tempo"]:
            box_txt = f"·박스 안 슈팅 {dom_p['inside_for']:.1f}개" if dom_box_leads else ""
            xg_txt = f"(xG {dom_p['xg_for']:.2f})" if dom_p["xg_backed_attack"] and dom_p["xg_for"] is not None else ""
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점{xg_txt} 및 유효슈팅 {dom_p['sot_for']:.1f}개{box_txt}의 공격 창출 우위")
        elif (dom_p["controlled_low_tempo"] or dom_p["eff_def_ga"] + 0.12 < opp_p["eff_def_ga"] or dom_p["solid_defense"]) and dom_p["v_ga"] <= 1.20:
            clauses.append(f"{dom_nm} {venue_word} 경기당 {dom_p['v_ga']:.2f}실점 저템포 수비 제어력 및 실속 운영 우위")
        else:
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['eff_attack_gf']:.2f}득점 중심의 실전 경기 주도권 우위")

        if mk == "totals" and sd == "under" and synth.get("short_rest_vs_shell_cap"):
            d_rst = f"{dom_p['rest_days']:.1f}일" if dom_p["rest_days"] is not None else "단기"
            o_rst = f"{opp_p['rest_days']:.1f}일" if opp_p["rest_days"] is not None else "충분한"
            o_shift = f"·{opp_p['tactical_shift_note']}" if opp_p["tactical_shift_note"] else (f"·{opp_p['fm_display']} 수비블록" if opp_p["fm_display"] else "·밀집 수비블록")
            clauses.append(f"단 {dom_nm} {d_rst} 단기 휴식 부담과 {opp_nm} {o_rst} 휴식 우위{o_shift} 전환이 맞물려 과도한 다득점 폭주는 제한")
        else:
            if dom_p["rotation_context"] == "CONTINENTAL_SQUAD_SPLIT":
                clauses.append(f"{dom_nm} 대륙컵 주력 외국인·공격진 정상 가동")
            elif (dom_p["ace_confirmed_active"] or dom_p["hot_ace_active"]) and dom_p["ace_name"]:
                pm_add = f"·특급 도우미({dom_p['top_playmaker_name']} {dom_p['top_playmaker_assists']}도움)" if (dom_p["top_playmaker_name"] and not dom_p["top_playmaker_missing"] and dom_p["top_playmaker_assists"] >= 4 and dom_p["top_playmaker_name"] != dom_p["ace_name"]) else ""
                clauses.append(f"{dom_nm} 핵심 주포({dom_p['ace_name']}){pm_add} 화력 가동")
            elif dom_p["exp_xi_rating"] is not None and opp_p["exp_xi_rating"] is not None and (dom_p["exp_xi_rating"] - opp_p["exp_xi_rating"]) >= 0.18:
                kp_add = f"·경기당 키패스 {dom_p['exp_xi_kp_pg']:.1f}개" if dom_p["exp_xi_kp_pg"] is not None else ""
                clauses.append(f"{dom_nm} 선발진 실전 평점({dom_p['exp_xi_rating']:.2f} vs {opp_p['exp_xi_rating']:.2f}){kp_add} 찬스 품질 우위")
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
            elif dom_p["formation_matchup_proven_edge"] and dom_p["fm_matchup_note_ko"]:
                clauses.append(f"{dom_nm} 상대 포메이션 공략 상성 우위({dom_p['fm_matchup_note_ko']})")
            elif synth.get("fresh_h2h") and h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
                clauses.append(f"직전 맞대결({h2h['last_score_for_current_pair']}) 상성 우위 지속")

            if opp_p["heavy_rotation"] or opp_p["moderate_rotation"]:
                r_why = f"({opp_p['rotation_reason_ko']})" if opp_p["rotation_reason_ko"] else ""
                clauses.append(f"{opp_nm} 선발 {opp_p['rotation_count']}명 교체{r_why}에 따른 수비 조직력 균열")
            elif opp_p["fresh_gk_loss"] or opp_p["fresh_def_spine_loss"]:
                clauses.append(f"{opp_nm} 골키퍼·핵심 수비진 이탈에 따른 후방 척추 라인 균열")
            elif not opp_p["confirmed_xi"] and opp_p["key_suspended_count"] >= 1 and opp_p["suspended_names"]:
                clauses.append(f"{opp_nm} 주축 징계 결장({', '.join(opp_p['suspended_names'][:2])})에 따른 예상 베스트11 균열")
            elif not opp_p["confirmed_xi"] and opp_p["predicted_xi_weakened"] and opp_p["expected_core_starters_active"] is not None:
                clauses.append(f"{opp_nm} 예상 베스트11 주전 {opp_p['expected_missing_core_cnt']}명 이탈(주전 {opp_p['expected_core_starters_active']}/11명 가동) 전력 누수")
            elif not opp_p["confirmed_xi"] and opp_p["lineup_firepower_drained"]:
                clauses.append(f"{opp_nm} 주력 득점원 결장 공백(최근 {opp_p['missing_rec_goals']}골 이탈) 노출")
            elif opp_p["keeper_siege_stressed"] and dom_div_mismatch:
                clauses.append(f"{opp_nm} 하위리그 표본 속 박스 슈팅 다량 허용·선방 과부하 노출")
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
            elif (opp_p["resists_multi_goal_loss"] or opp_p["solid_defense"]) and abs(hg_s - ag_s) == 1:
                clauses.append(f"{opp_nm} 대량 실점을 억제하는 수비 저항력이 살아 있어 정확히 1골 차 실속 승부 형성")
            elif opp_p["scoring_resistance"] and opp_exp_goals >= 1:
                if abs(hg_s - ag_s) >= 2:
                    clauses.append(f"{opp_nm} 만회골 저항 여지가 있으나 {dom_nm} 박스 타격 화력이 수비벽을 {abs(hg_s - ag_s)}골 차로 압도")
                else:
                    clauses.append(f"{opp_nm} 역시 평균 {opp_p['eff_attack_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 맞불 구도")
            elif opp_exp_goals == 0 and dom_p["solid_defense"]:
                clauses.append(f"{dom_nm} 단단한 수비 억제력으로 {opp_nm} 반격을 무실점 제어")

        if not synth.get("ov_split_team_conflict"):
            if mk == "handicap" and sd == "draw" and ((ln < 0 and ov["ov_eh_m1_draw_backed"]) or (ln > 0 and ov["ov_eh_p1_draw_backed"])):
                clauses.append("해외 유러피언 3택 핸디캡 흐름도 정확히 1골 차 핸디무 구간 지지")
            elif ov["ah_line_deepened_side"] == dom_side:
                clauses.append(f"해외 아시안 핸디캡 기준점도 {dom_nm} 우세 방향으로 강화 일치")
            elif dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"]:
                clauses.append(f"해외 배당·핸디캡 흐름에서도 {dom_nm} 방향 하락 지지 동반")

        if mk == "totals":
            if sd == "under":
                if synth.get("short_rest_vs_shell_cap") and ln >= 3.5:
                    clauses.append(f"2~3골 차 승리부터 저득점 시나리오({aligned_score} 결 포함)를 모두 포괄하는 주 기준점 [{lbl} ({odd_txt})] 정석 직결")
                elif ln >= 3.25 and synth.get("high_total_line_inflated_bubble"):
                    clauses.append(f"높은 기준점({ln:g}) 대비 실전 라인업·수비 제어상 {aligned_score} 범위로 수렴하는 [{lbl} ({odd_txt})] 정석 직결")
                else:
                    clauses.append(f"1골 변수(무승부·신승)까지 가장 넓게 방어하는 {aligned_score} 저득점 결 [{lbl} ({odd_txt})] 정석 직결")
            else:
                clauses.append(f"양 팀 득점력과 수비 뒷공간 개방이 맞부딪혀 승패 변수를 모두 포괄하는 {aligned_score} 결 [{lbl} ({odd_txt})] 정석 직결")
        elif mk == "handicap" and sd == "draw":
            clauses.append(f"{dom_nm} 실속 승리 주도권과 {opp_nm} 멀티실점 억제 방패가 정확히 {abs(hg_s - ag_s)}골 차({aligned_score})로 수렴하는 [{lbl} ({odd_txt})] 고배당 승부처 직격")
        elif is_manager and mk == "handicap" and ((sd == "home" and ln > 0) or (sd == "away" and ln < 0)):
            clauses.append(f"깊은 마핸 대승 거품을 역이용해 {aligned_score} 1골 차 이내 수렴을 타격하는 [{lbl} ({odd_txt})] 승부처 직격")
        elif grain == "BLOWOUT_ROUT":
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 정석 단통을 넘어 핸디캡 기준점과 창·방패 격차가 일치하는 {aligned_score} 대승 결 [{lbl} ({odd_txt})] 승부처 직격")
            else:
                clauses.append(f"확실한 {aligned_score} 대승 결에서 1~2골 변수까지 모두 포괄하는 가장 쉬운 [{lbl} ({odd_txt})] 정석 직결")
        elif grain in ("CLEAN_2GOAL_WIN", "FIREPOWER_2GOAL_WIN"):
            if is_manager and mk == "handicap":
                clauses.append(f"프로토 일반 단통을 넘어 창·방패 격차로 2골 차 이상 벌리는 {aligned_score} 완승 결 [{lbl} ({odd_txt})] 승부처 직결")
            elif not is_manager and mk == "handicap":
                if abs(ln) >= 1.8:
                    clauses.append(f"실전 우세({aligned_score} 결)와 무승부는 물론 상대 1골 차 승리 변수까지 모두 방어하는 [{lbl} ({odd_txt})] 정석 직결")
                else:
                    clauses.append(f"실전 완승 우세({aligned_score} 결)와 무승부까지 동시 방어하는 [{lbl} ({odd_txt})] 정석 직결")
            elif is_manager and mk == "1x2":
                clauses.append(f"프로토 방어선을 넘어 창·방패 격차가 그대로 꽂히는 {aligned_score} 완승 결 [{lbl} ({odd_txt})] 승부처 직결")
            else:
                clauses.append(f"안정적인 {aligned_score} 완승 결에서 1골 변수까지 포괄하는 [{lbl} ({odd_txt})] 정석 직결")
        else:
            if not is_manager and mk == "handicap":
                if abs(ln) >= 1.8:
                    sh_nm_w = home if sd == "home" else away
                    opp_sh_w = away if sd == "home" else home
                    clauses.append(f"{sh_nm_w} 승·무승부는 물론 {opp_sh_w}의 1골 차 신승({aligned_score} 결 포함)까지 모두 방어하는 [{lbl} ({odd_txt})] 정석 직결")
                else:
                    clauses.append(f"접전 우세({aligned_score} 결)와 무승부까지 동시 방어하는 정석 방어 길 [{lbl} ({odd_txt})] 직결")
            elif is_manager and mk == "1x2":
                clauses.append(f"무리한 마핸 위험 없이 실전 공수·체력 상성 우위가 직결되는 {aligned_score} 결 [{lbl} ({odd_txt})] 승부처 직결")
            else:
                clauses.append(f"1골 차 승부({aligned_score} 결)에서도 마핸 위험 없이 가장 안전하게 적중하는 [{lbl} ({odd_txt})] 정석 직결")

    return _join_clean_clauses(clauses)


# ---------------------------------------------------------------------------
# 5. Open-Board Manager Conviction Selector (with `±핸디무` Open!), Today's TOP 3 & Toto 14
# ---------------------------------------------------------------------------
def _opt_exact_handicap_draw(
    options: Sequence[Dict[str, Any]],
    hg: int,
    ag: int,
) -> Optional[Dict[str, Any]]:
    """Find open 3-way Euro Handicap Draw (`홈 -1 핸디무`, `홈 +1 핸디무`, `홈 -2 핸디무`, `홈 +2 핸디무`) winning on `(hg, ag)`."""
    cands = [
        o for o in options
        if o.get("market_key") == "handicap"
        and o.get("selection_side") == "draw"
        and _fn(o.get("decimal_odds"), 0.0) > 1.0
        and _option_wins_on_score(o, hg, ag)
    ]
    if not cands:
        return None
    cands.sort(key=lambda x: _fn(x.get("decimal_odds"), 0.0), reverse=True)
    return cands[0]


def _opt_deep_bubble_counter_handicap(
    options: Sequence[Dict[str, Any]],
    hg: int,
    ag: int,
    fav_side: str,
) -> Optional[Dict[str, Any]]:
    """On a `-2`-only / `-2`-favored giant board where our causal analysis caps `fav_side` to `<= 1` goal (`1:0 / 2:1`),
    find the underdog's `+2` counter-strike (`홈 -2 핸디패` / `홈 +2 핸디승`) when it carries genuine underdog strike value."""
    if fav_side not in ("home", "away"):
        return None
    dog_side = _opp_side(fav_side)
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != dog_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        od = _fn(o.get("decimal_odds"), 0.0)
        if od <= 1.0 or abs(ln) < 1.8 or not _option_wins_on_score(o, hg, ag):
            continue
        fav_m_od = _counterpart_handicap_odd(options, ln, fav_side)
        if fav_m_od > 1.0 and od >= fav_m_od:
            cands.append(o)
    if not cands:
        return None
    cands.sort(key=lambda x: abs(_fn(x.get("line"), 0.0)))
    return cands[0]


def _opt_minus_handicap(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    hg: int,
    ag: int,
    *,
    prefer_deep: bool,
    synth: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Select minus-handicap option winning on `(hg, ag)` whose depth matches board & overseas spread design."""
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
                if not (m2_fav or ah_2_ok or (is_giant and synth.get("has_deep_only_minus")) or (synth.get("home_division_mismatch" if team_side == "home" else "away_division_mismatch"))):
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


def _select_manager_conviction_target(
    synth: Dict[str, Any],
    options: Sequence[Dict[str, Any]],
    proto_opt: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], str, int]:
    """Step 5-B (`관리자 투자픽`): Evaluate ALL open decisive Betman options winning on `(hg, ag)` — ZERO arbitrary bans!

    All non-totals decisive strikes winning on `(hg, ag)` are open and compared logically:
    - `일반 승·패` (contested standalone win & verified `일반 역배` 단통)
    - `일반 무` (converged low-block deadlock or bilateral shootout equilibrium draw)
    - `-1 / -2 / -3.5 마핸` (proven 2+ / 3+ goal sword-vs-shield routs)
    - `±1 / ±2 핸디무` (`홈 -1 핸디무`, `홈 +1 핸디무`, `홈 -2 핸디무`, `홈 +2 핸디무`) when causal margin-cap convergence (`exact_1goal_margin_fit` / `exact_2goal_margin_fit`) holds and straight `일반 승·패` is already used by `프로토 LIVE` or compressed on a heavy-favorite board!
    - Deep-bubble `+2` counter-handicap (`홈 -2 핸디패` / `홈 +2 핸디승`) when a `-2`-favored giant is causally capped to `<= 1` goal and `±1 핸디무` is not open!
    """
    exp_score = synth["summary"]["expected_score"]
    hg, ag = [int(x) for x in exp_score.split(":")]
    exp_margin = abs(hg - ag)
    dom_side = synth["dom_side"]
    fav_side = synth["fav_side"]
    grain = synth["score_grain"]
    hp = synth["hp"]
    ap = synth["ap"]

    proto_raw = str(proto_opt.get("raw_pick") or "")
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
                role = "수비블록·저템포 상쇄 무승부 승부처"
            else:
                role = "공수 상성 백중세 무승부 승부처"
            return draw_opt, role, 3
        return None, "", 0

    if dom_side not in ("home", "away"):
        return None, "", 0

    dom_p = hp if dom_side == "home" else ap
    opp_p = ap if dom_side == "home" else hp
    if not dom_p["identity_resolved"]:
        return None, "", 0

    w_opt = _opt_1x2(options, dom_side)
    d_opt_chk = _opt_1x2(options, "draw")
    o_opt_chk = _opt_1x2(options, _opp_side(dom_side))
    w_odd = _fn(w_opt.get("decimal_odds"), 0.0) if w_opt is not None else 0.0
    d_odd_chk = _fn(d_opt_chk.get("decimal_odds"), 0.0) if d_opt_chk is not None else 0.0
    o_odd_chk = _fn(o_opt_chk.get("decimal_odds"), 0.0) if o_opt_chk is not None else 0.0
    one_way_1x2_chalk = bool(
        w_odd > 1.0
        and d_odd_chk > 1.0
        and o_odd_chk > 1.0
        and (1.0 / w_odd) >= 2.2 * ((1.0 / d_odd_chk) + (1.0 / o_odd_chk))
    )
    # Straight `일반 승·패` has standalone decisive value whenever it wasn't already used in `프로토 LIVE`
    # and the market has NOT already compressed it into a `-1 / -2` heavy-favorite chalk board (ZERO `w_odd > compressed_board_chalk` cliff!)
    w_has_standalone_value = bool(
        w_opt is not None
        and w_opt.get("raw_pick") != proto_raw
        and _option_wins_on_score(w_opt, hg, ag)
        and not synth.get("is_overwhelming_giant")
        and not synth.get("has_deep_only_minus")
        and not one_way_1x2_chalk
        and (dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET" or not synth.get("minus1_favored_on_board"))
    )

    hdraw_opt = _opt_exact_handicap_draw(options, hg, ag)
    if hdraw_opt is not None and hdraw_opt.get("raw_pick") == proto_raw:
        hdraw_opt = None

    # 2) 3+ Goal Pure Rout (`3:0, 4:0, 4:1, 5:0, 0:3, 1:4`)
    if exp_margin >= 3:
        if w_has_standalone_value and dom_is_1x2_underdog:
            return w_opt, "정배 균열·화력 폭발 역배 단통", 1
        deep_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=True, synth=synth)
        if deep_hcap is not None and deep_hcap.get("raw_pick") != proto_raw:
            ln_abs = abs(_fn(deep_hcap.get("line"), 0.0))
            role = "다중 마핸 기준점 일치 다득점 대승 마핸" if ln_abs >= 1.8 else "체급·화력 압도 다득점 마핸"
            return deep_hcap, role, 2
        if w_has_standalone_value:
            return w_opt, "화력 압도·단통 승부처", 1
        return None, "", 0

    # 3) 2-Goal Pure Win (`2:0, 3:1, 4:2, 0:2, 1:3`)
    if exp_margin == 2:
        if w_has_standalone_value:
            if dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET":
                return w_opt, "정배 균열·후반 역습 타격 역배 단통", 1
            return w_opt, "경합 판 실전 주도·단통 승부처", 1

        m1_hcap = _opt_minus_handicap(options, dom_side, hg, ag, prefer_deep=False, synth=synth)
        if m1_hcap is not None and m1_hcap.get("raw_pick") != proto_raw:
            m2_fav_od, p2_opp_od = _inspect_board_minus2_polarity(options, dom_side)
            minus2_already_board_fav = bool(m2_fav_od is not None and p2_opp_od is not None and m2_fav_od <= p2_opp_od)
            if not (minus2_already_board_fav and abs(_fn(m1_hcap.get("line"), 0.0)) <= 1.5):
                role = "화력·박스 타격 2골차 완승 마핸" if min(hg, ag) >= 1 else "무실점 제어 2골차 완승 마핸"
                return m1_hcap, role, 2

        # On a `-2`-only / `-2`-favored heavy favorite board where margin is causally capped at 2 goals (`2:0 / 3:1`, e.g. short rest vs low block), `±2 핸디무` is the exact high-odds strike!
        if hdraw_opt is not None and synth.get("exact_2goal_margin_fit"):
            return hdraw_opt, "단기휴식·밀집블록 상한 2골차 수렴 핸디무 승부처", 4
        return None, "", 0

    # 4) 1-Goal Pure Win (`1:0, 2:1, 3:2, 0:1, 1:2, 2:3`) — Equal Open-Board Comparison (`일반 역배` vs `±1 핸디무` vs `경합 일반 승·패`)
    proto_odd = _fn(proto_opt.get("decimal_odds"), 0.0)
    ov = synth["ov"]
    scen_scores: List[Tuple[int, int]] = list(synth.get("scenario_scores") or [(hg, ag)])
    has_2plus_win_in_envelope = any(
        ((sh - sa) >= 2 if dom_side == "home" else (sa - sh) >= 2)
        for sh, sa in scen_scores
    )
    blowout_uncapped = bool(
        (dom_p["explosive_firepower"] and (opp_p["leaking_defense"] or opp_p["severe_def_collapse"]))
        or (dom_p["dominant_firepower"] and opp_p["severe_def_collapse"])
    )
    ov_exact_1g_backed = bool(
        (dom_side == "home" and (ov["ov_eh_m1_draw_backed"] or ov["ov_home_shallow_ah_caution"]))
        or (dom_side == "away" and (ov["ov_eh_p1_draw_backed"] or ov["ov_away_shallow_ah_caution"]))
    )
    opp_holds_1goal_shield = bool(
        not opp_p["leaking_defense"]
        and not opp_p["severe_def_collapse"]
        and (opp_p["eff_def_ga"] <= 1.15 or (opp_p["xg_against"] is not None and opp_p["xg_against"] <= 1.15))
    )
    # Caution: do NOT lock onto exact 1-goal `±1 핸디무` when the favorite itself is missing its starting GK / core defensive spine under heavy siege (high multi-goal chaos variance!)
    dom_backline_chaos = bool((dom_p["fresh_gk_loss"] or dom_p["fresh_def_spine_loss"]) and dom_p["keeper_siege_stressed"])
    strong_1goal_margin_cap = bool(
        synth.get("exact_1goal_margin_fit")
        and not blowout_uncapped
        and not dom_backline_chaos
        and not has_2plus_win_in_envelope
        and (
            opp_p["resists_multi_goal_loss"]
            or opp_p["solid_defense"]
            or opp_p["box_fortress"]
            or opp_holds_1goal_shield
            or dom_p["narrow_grinder_habit"]
            or dom_p["defensive_shift_grinder"]
            or dom_p["controlled_low_tempo"]
            or ov_exact_1g_backed
        )
    )
    # Prevent role inversion where `관리자픽` picks a compressed favorite `일반 승·패` at LOWER odds than `프로토 LIVE` (e.g., Proto `2.5 오버 1.75` vs Manager `일반 패 1.65`)
    w_role_inverted_vs_proto = bool(proto_odd > 1.0 and w_odd > 1.0 and w_odd <= proto_odd)

    # A) Verified 1-Goal Upset Underdog (`일반 역배`): straight `일반 승·패` already commands high upset value AND covers 1, 2, 3+ goal margins!
    if (dom_is_1x2_underdog or grain == "FAV_BUBBLE_DIRECT_UPSET") and w_has_standalone_value:
        return w_opt, "정배 균열·후반 역습 타격 역배 단통", 1

    # B) Exact 1-Goal Margin Convergence (`홈 -1 핸디무` / `홈 +1 핸디무`) — Open & Equal Competition!
    # Wins over favorite `일반 승·패` whenever:
    # - `일반 승·패` is unavailable / compressed / lower-odds than `프로토 LIVE` (`w_role_inverted_vs_proto`), OR
    # - `strong_1goal_margin_cap` is proven (opponent resists multi-goal losses & our scenario envelope has ZERO 2+ goal margin)!
    if hdraw_opt is not None and synth.get("exact_1goal_margin_fit") and not blowout_uncapped:
        if (not w_has_standalone_value) or w_role_inverted_vs_proto or strong_1goal_margin_cap:
            hdraw_role = (
                "상대 멀티실점 억제·1골차 수렴 핸디무 승부처"
                if (opp_p["resists_multi_goal_loss"] or opp_p["solid_defense"])
                else "정배 실속 주도·1골차 핀포인트 핸디무 승부처"
            )
            return hdraw_opt, hdraw_role, 4

    # C) Contested Standalone `일반 승·패` (when `일반 승·패` out-values `프로토 LIVE` or multi-goal upside remains open)
    if w_has_standalone_value and (not w_role_inverted_vs_proto or hdraw_opt is None):
        return w_opt, "경합 판 실전 주도·단통 승부처", 1

    # D) Fallback to `±1 핸디무` if open and valid on `(hg, ag)` when `일반 승·패` was filtered out
    if hdraw_opt is not None and not blowout_uncapped and (synth.get("exact_1goal_margin_fit") or not opp_p["severe_def_collapse"]):
        return hdraw_opt, "정배 실속 주도·1골차 수렴 핸디무 승부처", 4

    # E) Deep-bubble `+2` counter-strike (`홈 -2 핸디패` / `홈 +2 핸디승`) on `-2`-only / `-2`-favored giant boards capped to 1 goal
    if dom_side == fav_side and (synth.get("has_deep_only_minus") or synth.get("minus2_favored_on_board")) and not blowout_uncapped:
        bubble_p2 = _opt_deep_bubble_counter_handicap(options, hg, ag, fav_side)
        if bubble_p2 is not None and bubble_p2.get("raw_pick") != proto_raw:
            return bubble_p2, "다중 마핸 거품 제어·1골차 이내 저항 승부처", 4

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
            "board": {}, "synth": {}, "reasoning_trace": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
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
            "board": board, "synth": {}, "reasoning_trace": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
        }

    if not board.get("has_1x2") or not options:
        return {
            "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
            "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
            "lineup_badge": lu_badge, "gate_state": "MARKET_WAIT",
            "gate_reason": "베트맨 일반 승·무·패 본체 배당 오픈 대기 중입니다 (본체 배당 누락 상태 픽 산출 차단).",
            "board": board, "synth": {}, "reasoning_trace": {}, "proto_pick": None, "manager_candidate": None, "top3_candidate": None,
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

    # 1) Proto LIVE Pick (`proto_opt`) via open-board resilience comparison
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

    # 2) Manager Investment Pick (`mgr_candidate`) — ZERO arbitrary `±핸디무` deletion!
    mgr_opt, mgr_role_ko, mgr_pillar = _select_manager_conviction_target(
        synth,
        options,
        proto_opt,
    )

    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        if mgr_opt is not None and mgr_opt.get("raw_pick") == proto_opt.get("raw_pick"):
            mgr_opt = None
        if mgr_opt is not None and not _option_wins_on_score(mgr_opt, hg_pure, ag_pure):
            mgr_opt = None

    # Record Step-5 full option comparison & final decision trace
    comp_joined = " / ".join(synth.get("proto_option_comparisons") or [])
    mgr_summary_txt = (
        f"{mgr_opt['raw_pick']}({mgr_opt['decimal_odds']}배·{mgr_role_ko})"
        if mgr_opt is not None
        else "해당없음(프로토 단독 최적 또는 무리한 억지 타점 배제)"
    )
    step5_trace = (
        f"[5단계 열린선택지비교→최종픽] 스코어({pure_score}) 적중 후보 [{comp_joined}] "
        f"-> 프로토LIVE={proto_opt['raw_pick']}({proto_opt['decimal_odds']}배) | 관리자픽={mgr_summary_txt}"
    ).replace(_PCT_CHAR, "할")
    synth["reasoning_trace"]["step5_decision_ko"] = step5_trace
    synth["reasoning_lines_ko"].append(step5_trace)

    mgr_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None and (kts is None or float(kts) > ref_now):
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        h2h_dom_for_side = bool(synth.get("h2h_home_dom") if dom_side == "home" else synth.get("h2h_away_dom"))
        h2h_2plus_for_side = bool((synth.get("h2h_h2p", 0) >= 2) if dom_side == "home" else (synth.get("h2h_a2p", 0) >= 2))
        dom_table_edge = bool(synth.get("home_table_edge") if dom_side == "home" else synth.get("away_table_edge"))
        dom_surv_edge = bool(synth.get("home_survival_edge") if dom_side == "home" else synth.get("away_survival_edge"))
        dom_div_edge = bool(synth.get("home_division_mismatch") if dom_side == "home" else synth.get("away_division_mismatch"))
        dom_counter_win = bool(
            (dom_side == "home" and synth.get("home_counter_ambush"))
            or (dom_side == "away" and synth.get("away_counter_ambush"))
        )

        is_1x2_draw_pick = bool(mgr_opt.get("market_key") == "1x2" and mgr_opt.get("selection_side") == "draw")
        is_hcap_draw_or_cap = bool(mgr_pillar == 4)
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

        if is_1x2_draw_pick:
            d1_context = bool(
                synth.get("h2h_draw_habit")
                or synth.get("bad_weather")
                or (synth.get("bilateral_firepower_clash") and not synth.get("home_has_unanswered_edge") and not synth.get("away_has_unanswered_edge"))
                or (synth.get("h2h_low_scoring") and abs(hp["opp_adj_gd"] - ap["opp_adj_gd"]) <= 0.25)
            )
            d2_tactics = bool(
                ((hp["is_compact_block_shape"] or hp["style_low_block"] or hp["controlled_low_tempo"]) and (ap["is_compact_block_shape"] or ap["style_low_block"] or ap["controlled_low_tempo"]))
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
        elif is_hcap_draw_or_cap:
            # Causal convergence evaluation for `±1 / ±2 핸디무` & `-2` bubble-cap strikes!
            d1_context = bool(
                dom_table_edge
                or dom_p["season_home_fortress"]
                or dom_p["venue_stronghold"]
                or dom_p["controlled_low_tempo"]
                or dom_p["narrow_grinder_habit"]
                or dom_p["defensive_shift_grinder"]
                or synth.get("short_rest_vs_shell_cap")
                or abs(synth.get("rest_gap_home_minus_away", 0.0)) >= 2.0
            )
            opp_holds_1g_tactics = bool(
                not opp_p["leaking_defense"]
                and not opp_p["severe_def_collapse"]
                and (opp_p["eff_def_ga"] <= 1.15 or (opp_p["xg_against"] is not None and opp_p["xg_against"] <= 1.15))
            )
            d2_tactics = bool(
                opp_p["resists_multi_goal_loss"]
                or opp_p["solid_defense"]
                or opp_p["box_fortress"]
                or opp_p["style_low_block"]
                or opp_p["is_compact_block_shape"]
                or opp_holds_1g_tactics
                or dom_p["defensive_shift_grinder"]
            )
            d3_sword_shield = bool(
                both_shots_ok
                and not dom_p["explosive_firepower"]
                and not opp_p["severe_def_collapse"]
                and (dom_p["solid_defense"] or opp_p["toothless_attack"] or opp_p["resists_multi_goal_loss"] or opp_holds_1g_tactics)
            )
            d4_overseas_sharp = bool(
                (eh_picked_line < 0 and (ov["ov_eh_m1_draw_backed"] or ov["ov_eh_m2_draw_backed"] or ov["ov_home_shallow_ah_caution"]))
                or (eh_picked_line > 0 and (ov["ov_eh_p1_draw_backed"] or ov["ov_eh_p2_draw_backed"] or ov["ov_away_shallow_ah_caution"]))
                or (ov["ah_line"] is not None and 0.25 <= abs(ov["ah_line"]) <= 0.75)
                or ov["tot_steam"] == "under"
                or ov["ov_25_fav_dir"] == "under"
                or synth["bm_tot"]["bm_under_favored"]
            )
            no_conflict = bool(
                not dom_p["lineup_compromised"]
                and not dom_p["toothless_attack"]
                and not opp_p["heavy_rotation"]
                and not opp_p["severe_def_collapse"]
                and dom_side not in ov["reverse_sides"]
            )
            board_intent_aligned = bool(d2_tactics and (d1_context or d4_overseas_sharp))
            clean_margin_proof = bool(d2_tactics and d3_sword_shield)
        else:
            dom_is_dog = _is_board_1x2_underdog(options, dom_side)
            opp_has_elite_vol = bool(synth.get("a_elite_chance_vol") if dom_side == "home" else synth.get("h_elite_chance_vol"))
            dom_tier_lead_m = synth["tier_gap"] if dom_side == "home" else -synth["tier_gap"]
            d1_context = bool(
                dom_div_edge
                or dom_table_edge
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
                or dom_div_edge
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
                or (dom_p["dominant_firepower"] and (opp_p["style_inefficient_pos"] or opp_p["box_collapse_exposed"] or opp_p["leaking_defense"] or opp_p["keeper_siege_stressed"]))
                or (dom_p["solid_defense"] and (opp_p["style_inefficient_pos"] or opp_p["sterile_perimeter_shooting"] or opp_p["toothless_attack"] or opp_p["post_continental_hangover"]))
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
                    dom_div_edge
                    or (sot_leads and box_leads)
                    or xg_dominance
                    or dom_p["clinical_box_finisher"]
                    or dom_p["xg_backed_attack"]
                    or dom_p["dominant_firepower"]
                    or (dom_p["sot_rising"] and sot_leads)
                    or (dom_p["solid_defense"] and dom_p["eff_def_ga"] + 0.20 <= opp_p["eff_def_ga"])
                )
                and (
                    dom_div_edge
                    or opp_p["leaking_defense"]
                    or opp_p["keeper_siege_stressed"]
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
                    or (not ov["available"] and (dom_side in synth.get("bm_steam_sides", []) or synth.get("minus1_favored_on_board") or synth.get("minus2_favored_on_board")))
                )
            )
            no_conflict = bool(
                not dom_p["lineup_compromised"]
                and not dom_p["toothless_attack"]
                and not dom_p["attack_severely_depleted"]
                and dom_side not in ov["reverse_sides"]
                and (not synth["trap_signals"] or dom_is_dog)
                and not (dom_is_dog and not synth["trap_signals"] and not dom_counter_win and not dom_surv_edge)
                and not (dom_is_dog and dom_side == "away" and not d4_overseas_sharp and not opp_p["heavy_rotation"] and not dom_counter_win)
                and not (mgr_pillar == 2 and opp_has_elite_vol and not opp_p["heavy_rotation"])
            )
            board_regime = str(board.get("regime") or "")
            board_intent_aligned = bool(
                (mgr_pillar == 2 and ("DEEP_" in board_regime or "MODERATE_" in board_regime or dom_margin_line_ok or synth.get("minus1_favored_on_board") or synth.get("minus2_favored_on_board")))
                or (mgr_pillar == 1 and dom_is_dog and (bool(synth["trap_signals"]) or dom_counter_win))
                or (mgr_pillar == 1 and not dom_is_dog and board.get("board_fav") in (dom_side, "neutral"))
            )
            clean_margin_proof = bool(
                (min(hg_pure, ag_pure) == 0 and (dom_p["solid_defense"] or opp_p["toothless_attack"] or opp_p["attack_severely_depleted"] or dom_div_edge))
                or (abs(hg_pure - ag_pure) >= 2 and not opp_has_elite_vol and (dom_p["dominant_firepower"] or opp_p["leaking_defense"] or opp_p["away_travel_dropoff"] or dom_div_edge))
                or (dom_counter_win and bool(synth["trap_signals"]))
            )

        domain_hits = int(d1_context) + int(d2_tactics) + int(d3_sword_shield) + int(d4_overseas_sharp)
        convergence_tier = (4 - domain_hits) if no_conflict else (5 - min(domain_hits, 2))

        xi_rank = 0 if synth.get("lineup_confirmed_all") else (1 if synth.get("partial_lineup_confirmed") else 2)
        deep_dos_rk = 0 if synth.get("deep_dossier_verified") else 1
        # Prioritize standalone `일반 승·패 / 역배` (0) ahead of `-마핸 / 무 / ±핸무` (1) on equal convergence so TOP 10 is never spammed with handicaps!
        pillar_prio = 0 if mgr_pillar == 1 else 1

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

    # 3) Today's TOP 3 Candidate — Ranked by Full Scenario + Single/Multi-Goal Perturbation Resilience & 5-Step Harmony!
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
        scen_list_t3: List[Tuple[int, int]] = list(synth.get("scenario_scores") or [(hg_pure, ag_pure)])
        t3_full_envelope_covered = bool(
            scen_list_t3 and _envelope_win_count(proto_opt, scen_list_t3) == len(scen_list_t3)
        )
        surv_1g_t3, tot_1g_t3, _, surv_2g_t3 = _perturbation_survival_stats(proto_opt, hg_pure, ag_pure, synth)
        t3_survives_all_1goal_swings = bool(tot_1g_t3 > 0 and surv_1g_t3 == tot_1g_t3)
        t3_unanswered_multi_goal_lock = bool(
            _has_pitch_multi_goal_dominance(synth)
            and proto_opt.get("market_key") == "1x2"
            and surv_2g_t3
        )
        opp_has_elite_threat = bool(
            (synth.get("a_elite_chance_vol") if dom_side == "home" else synth.get("h_elite_chance_vol"))
            or synth.get("bilateral_firepower_clash")
        )
        t3_sot_box_dom = bool(
            dom_side in ("home", "away")
            and full_stats_ready
            and (
                (synth.get("home_division_mismatch") if dom_side == "home" else synth.get("away_division_mismatch"))
                or (
                    (dom_p_t3["sot_for"] or 0.0) > (opp_p_t3["sot_for"] or 0.0)
                    and (dom_p_t3["inside_for"] or 0.0) > (opp_p_t3["inside_for"] or 0.0)
                    and (dom_p_t3["xg_for"] is None or opp_p_t3["xg_for"] is None or dom_p_t3["xg_for"] >= opp_p_t3["xg_for"])
                )
            )
        )
        p_mk = proto_opt.get("market_key")
        p_sd = proto_opt.get("selection_side")
        t3_market_harmony = bool(
            not synth.get("ov_split_team_conflict")
            and (
                (p_mk == "totals" and p_sd == "under" and ov["tot_steam"] != "over" and synth["bm_tot"]["bm_tot_steam"] != "over")
                or (p_mk == "totals" and p_sd == "over" and ov["tot_steam"] != "under" and synth["bm_tot"]["bm_tot_steam"] != "under" and not ov["ov_low_totals_line_open"])
                or (p_mk in ("1x2", "handicap") and p_sd in ("home", "away") and p_sd not in ov["reverse_sides"])
                or (p_mk == "1x2" and p_sd == "draw" and "draw" not in ov["reverse_sides"])
            )
        )
        xi_hit = 0 if synth.get("partial_lineup_confirmed") else 1

        t3_clean_orthodox = bool(not synth["trap_signals"] and grain not in ("FAV_BUBBLE_DIRECT_UPSET", "FAV_BUBBLE_PLUS_SHIELD"))
        top3_candidate = {
            "match_id": mid,
            "_sort_key": (
                0 if full_stats_ready else 1,
                0 if t3_clean_orthodox else 1,
                0 if (t3_full_envelope_covered and t3_survives_all_1goal_swings) else (1 if t3_full_envelope_covered else 2),
                0 if t3_unanswered_multi_goal_lock else 1,
                0 if (not opp_has_elite_threat and t3_market_harmony) else 1,
                0 if t3_sot_box_dom else 1,
                -(surv_1g_t3),
                xi_hit,
                float(kts or 0.0),
            ),
        }

    return {
        "match_id": mid, "fixture_id": fid, "home": home, "away": away, "league": league,
        "match_time": match_time, "kickoff_ts": kts, "home_logo": h_logo, "away_logo": a_logo,
        "lineup_badge": lu_badge, "gate_state": gate_state, "gate_reason": "",
        "board": board, "synth": synth, "reasoning_trace": synth["reasoning_trace"],
        "proto_pick": proto_pick_obj,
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

# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football Causal Engine (`logic_brain.py`).

Complete Clean-Slate Unified Engine (`DJ_PURE_CAUSAL_V3` — 8-Domain Full API Evidence & All-Option Open Edition):
- Connects 100-pct of collected API-SPORTS data across all 8 domains:
  1) Fought records, opponent strata (`TOUGH/PEER/WEAK`), venue extremes & multi-goal/1-goal margin habits
  2) Bilateral Spear-vs-Shield box penetration, SOT trend, xG/xGA, clinical conversion & GK saves + blocks
  3) 1H clean-sheet lock vs early 15m blitz & 2H surge vs 76m+ collapse
  4) Post-shift tactical records (without erasing structural season defense), new-manager bounce & 5-style/backline clash
  5) Fresh (<=16d) absences/suspensions/rotations strictly separated from adapted (25d+) long-term injuries, plus XI ratings, playmaker, duels & dribbles
  6) Short-rest fatigue, tight next-match lookahead & table point-gap motivation (`TITLE_PROMOTION`, `SURVIVAL`, `DEAD_RUBBER`, `LOW`)
  7) Same-venue H2H, 14-day immediate rematch, strict referee/PK/discipline & bad weather tempo drag
  8) Stage-4 isolated overseas opening->latest movement across 1X2, Asian Handicap, European 3-way Handicap, Totals & RLM
- ZERO league/club-name tier multipliers, ZERO pct symbols or probability/EV math, ZERO 100-pair averaging compression,
  and ZERO pre-bans on `±핸디무`, `±플핸`, `-마핸`, or multi-line `언더/오버`.
"""
from __future__ import annotations

import math
import re
import statistics
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V3"
_PCT_CHAR: str = chr(37)


# ---------------------------------------------------------------------------
# 1. Safe Raw Value Readers (Zero Fake Defaults, Zero Float Literals, Zero pct)
# ---------------------------------------------------------------------------
def _f(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _i(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _round_goals(val: float) -> int:
    """Standard half-up integer rounding for non-negative goal counts (no upper cap, no artificial lock)."""
    if val <= 0:
        return 0
    whole = int(val)
    return whole + 1 if (val - float(whole)) >= (1 / 2) else whole


def _clean_text(clauses: Sequence[str]) -> str:
    out: List[str] = []
    seen: List[str] = []
    for raw in clauses:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip().rstrip(".")
        if not txt:
            continue
        txt = txt.replace(_PCT_CHAR, "할")
        norm = re.sub(r"[^가-힣a-z0-9]", "", txt.casefold())
        if not norm or any(norm == prev for prev in seen):
            continue
        seen.append(norm)
        out.append(txt)
    return ", ".join(out)


def _norm_line_dict(raw_map: Any) -> Dict[float, Dict[str, float]]:
    """Normalize JSON string/float line keys (`'-1.0'` or `-1.0`) into clean `Dict[float, Dict[str, float]]`."""
    if not isinstance(raw_map, dict):
        return {}
    out: Dict[float, Dict[str, float]] = {}
    for k_ln, v_sub in raw_map.items():
        ln = _f(k_ln)
        if ln is None or not isinstance(v_sub, dict):
            continue
        inner: Dict[str, float] = {}
        for sk, sv in v_sub.items():
            if sk == "line":
                continue
            fv = _f(sv)
            if fv is not None:
                inner[str(sk).lower()] = fv
        if inner:
            out[round(ln, 2)] = inner
    return out


# ---------------------------------------------------------------------------
# 2. Part 1: 100-Pct Lossless Raw Data Unpacker (All 264 Team Keys + H2H + Env)
# ---------------------------------------------------------------------------
def _extract_raw_team_record(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Unpack all 264 collected raw team metrics without altering or weighting any value."""
    p = raw_prof if isinstance(raw_prof, dict) else {}

    team_id = _i(p.get("team_id"), 0)
    raw_name = str(p.get("name") or "").strip()
    team_nm = team_ko or raw_name or "팀"
    identity_resolved = bool(team_id > 0 or raw_name)

    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 0)
    points = _f(p.get("points"))
    goals_diff = _f(p.get("goals_diff"))
    table_played = _i(p.get("table_played"), 0)
    cur_ppg = (float(points) / float(table_played)) if (points is not None and table_played > 0) else None
    cur_gd_pg = (float(goals_diff) / float(table_played)) if (goals_diff is not None and table_played > 0) else None

    return {
        "side": side,
        "team_id": team_id,
        "team": team_nm,
        "identity_resolved": identity_resolved,
        "comp_cat": str(p.get("comp_category") or "DOMESTIC_LEAGUE").upper(),
        "last_comp_cat": str(p.get("last_match_comp_category") or p.get("comp_category") or "DOMESTIC_LEAGUE").upper(),
        "matches_n": _i(p.get("matches_collected"), 0),
        "stat_n": _i(p.get("stat_matches_collected"), 0),
        "form_str": str(p.get("form_str") or "").upper(),
        "table": {
            "rank": rank,
            "total_teams": total_teams,
            "points": points,
            "goals_diff": goals_diff,
            "table_played": table_played,
            "pts_to_top_zone": _f(p.get("pts_to_top_zone")),
            "pts_above_danger_zone": _f(p.get("pts_above_danger_zone")),
            "motivation": str(p.get("motivation") or "NORMAL").upper(),
            "season_played": _i(p.get("season_played"), 0),
            "season_gf_pg": _f(p.get("season_gf_pg")),
            "season_ga_pg": _f(p.get("season_ga_pg")),
            "cur_ppg": cur_ppg,
            "cur_gd_pg": cur_gd_pg,
            "prev_rank": _i(p.get("prev_season_rank"), 0),
            "prev_total": _i(p.get("prev_season_total_teams"), 0),
            "prev_ppg": _f(p.get("prev_season_ppg")),
            "prev_gd_pg": _f(p.get("prev_season_gd_pg")),
        },
        "recent": {
            "gf3": _f(p.get("gf3")),
            "ga3": _f(p.get("ga3")),
            "gd3": (_f(p.get("gf3")) - _f(p.get("ga3"))) if (_f(p.get("gf3")) is not None and _f(p.get("ga3")) is not None) else None,
            "ppg3": _f(p.get("ppg3")),
            "gf5": _f(p.get("gf5")),
            "ga5": _f(p.get("ga5")),
            "gd5": (_f(p.get("gf5")) - _f(p.get("ga5"))) if (_f(p.get("gf5")) is not None and _f(p.get("ga5")) is not None) else None,
            "ppg5": _f(p.get("ppg5")),
            "avg_tot_5": _f(p.get("avg_total_goals_5")),
            "gf10": _f(p.get("gf10")),
            "ga10": _f(p.get("ga10")),
            "gd10": (_f(p.get("gf10")) - _f(p.get("ga10"))) if (_f(p.get("gf10")) is not None and _f(p.get("ga10")) is not None) else None,
            "ppg10": _f(p.get("ppg10")),
            "form_momentum": _f(p.get("form_momentum")),
            "tough_cnt5": _i(p.get("tough_opp_count5"), 0),
            "tough_cnt10": _i(p.get("tough_opp_count10"), 0),
            "weak_cnt5": _i(p.get("weak_opp_count5"), 0),
            "weak_cnt10": _i(p.get("weak_opp_count10"), 0),
        },
        "venue": {
            "sv_n": _i(p.get("season_venue_played"), 0),
            "sv_w": _i(p.get("season_venue_wins"), 0),
            "sv_d": _i(p.get("season_venue_draws"), 0),
            "sv_l": _i(p.get("season_venue_losses"), 0),
            "sv_gf": _f(p.get("season_venue_gf_pg")),
            "sv_ga": _f(p.get("season_venue_ga_pg")),
            "sv_ppg": _f(p.get("season_venue_ppg")),
            "sv_win_r": _f(p.get("season_venue_win_rate")),
            "sv_unb_r": _f(p.get("season_venue_unbeaten_rate")),
            "rv_n": _i(p.get("venue_matches"), 0),
            "rv_w": _i(p.get("venue_wins"), 0),
            "rv_d": _i(p.get("venue_draws"), 0),
            "rv_l": _i(p.get("venue_losses"), 0),
            "rv_gf": _f(p.get("venue_gf_pg")),
            "rv_ga": _f(p.get("venue_ga_pg")),
            "rv_ppg": _f(p.get("venue_ppg")),
            "rv_sc_r": _f(p.get("venue_scored_rate")),
            "rv_sc2_r": _f(p.get("venue_scored_2plus_rate")),
            "rv_cs_r": _f(p.get("venue_clean_sheet_rate")),
            "rv_con2_r": _f(p.get("venue_conceded_2plus_rate")),
            "rv_win_r": _f(p.get("venue_win_rate")),
            "rv_unb_r": _f(p.get("venue_unbeaten_rate")),
            "vst_n": _i(p.get("venue_stat_matches"), 0),
            "vst_sot_f": _f(p.get("venue_sot_for_pg")),
            "vst_sot_a": _f(p.get("venue_sot_against_pg")),
            "vst_in_f": _f(p.get("venue_insidebox_for_pg")),
            "vst_xg_f": _f(p.get("venue_xg_for_pg")),
            "vst_xg_a": _f(p.get("venue_xg_against_pg")),
        },
        "strata": {
            "TOUGH": {
                "matches": _i(p.get("vs_tough_matches"), 0),
                "gf_pg": _f(p.get("vs_tough_gf_pg")),
                "ga_pg": _f(p.get("vs_tough_ga_pg")),
                "ppg": _f(p.get("vs_tough_ppg")),
                "sot_for_pg": _f(p.get("vs_tough_sot_for_pg")),
                "sot_against_pg": _f(p.get("vs_tough_sot_against_pg")),
                "xg_for_pg": _f(p.get("vs_tough_xg_for_pg")),
                "xg_against_pg": _f(p.get("vs_tough_xg_against_pg")),
            },
            "PEER": {
                "matches": _i(p.get("vs_peer_matches"), 0),
                "wins": _i(p.get("vs_peer_wins"), 0),
                "draws": _i(p.get("vs_peer_draws"), 0),
                "losses": _i(p.get("vs_peer_losses"), 0),
                "gf_pg": _f(p.get("vs_peer_gf_pg")),
                "ga_pg": _f(p.get("vs_peer_ga_pg")),
                "ppg": _f(p.get("vs_peer_ppg")),
                "sot_for_pg": _f(p.get("vs_peer_sot_for_pg")),
                "sot_against_pg": _f(p.get("vs_peer_sot_against_pg")),
                "xg_for_pg": _f(p.get("vs_peer_xg_for_pg")),
                "xg_against_pg": _f(p.get("vs_peer_xg_against_pg")),
            },
            "WEAK": {
                "matches": _i(p.get("vs_weak_matches"), 0),
                "wins": _i(p.get("vs_weak_wins"), 0),
                "gf_pg": _f(p.get("vs_weak_gf_pg")),
                "ga_pg": _f(p.get("vs_weak_ga_pg")),
                "ppg": _f(p.get("vs_weak_ppg")),
            },
            "NON_ELITE": {
                "matches": _i(p.get("non_elite_matches"), 0),
                "gf_pg": _f(p.get("non_elite_gf_pg")),
                "ga_pg": _f(p.get("non_elite_ga_pg")),
                "ppg": _f(p.get("non_elite_ppg")),
                "sot_for_pg": _f(p.get("non_elite_sot_for_pg")),
                "sot_against_pg": _f(p.get("non_elite_sot_against_pg")),
                "xg_for_pg": _f(p.get("non_elite_xg_for_pg")),
                "xg_against_pg": _f(p.get("non_elite_xg_against_pg")),
            },
        },
        "habits": {
            "scored_streak": _i(p.get("scored_streak"), 0),
            "conceded_streak": _i(p.get("conceded_streak"), 0),
            "scored_rate": _f(p.get("scored_rate")),
            "clean_sheet_rate": _f(p.get("clean_sheet_rate")),
            "failed_to_score_rate": _f(p.get("failed_to_score_rate")),
            "scored_2plus_rate": _f(p.get("scored_2plus_rate")),
            "conceded_2plus_rate": _f(p.get("conceded_2plus_rate")),
            "scored_3plus_rate": _f(p.get("scored_3plus_rate")),
            "conceded_3plus_rate": _f(p.get("conceded_3plus_rate")),
            "btts_rate": _f(p.get("btts_rate")),
            "win_2plus_rate": _f(p.get("win_2plus_rate")),
            "loss_2plus_rate": _f(p.get("loss_2plus_rate")),
            "one_goal_margin_rate": _f(p.get("one_goal_margin_rate")),
        },
        "shooting": {
            "sot_for_pg": _f(p.get("sot_for_pg")),
            "sot_against_pg": _f(p.get("sot_against_pg")),
            "insidebox_for_pg": _f(p.get("insidebox_for_pg")),
            "insidebox_against_pg": _f(p.get("insidebox_against_pg")),
            "outsidebox_for_pg": _f(p.get("outsidebox_for_pg")),
            "outsidebox_against_pg": _f(p.get("outsidebox_against_pg")),
            "shots_for_pg": _f(p.get("shots_for_pg")),
            "shots_against_pg": _f(p.get("shots_against_pg")),
            "xg_for_pg": _f(p.get("xg_for_pg")),
            "xg_against_pg": _f(p.get("xg_against_pg")),
            "possession_avg": _f(p.get("possession_avg")),
            "pass_acc_pct": _f(p.get("pass_acc_pct")),
            "corners_for_pg": _f(p.get("corners_for_pg")),
            "corners_against_pg": _f(p.get("corners_against_pg")),
            "saves_pg": _f(p.get("saves_pg")),
            "blocked_shots_pg": _f(p.get("blocked_shots_pg")),
            "fouls_pg": _f(p.get("fouls_pg")),
            "yellow_cards_pg": _f(p.get("yellow_cards_pg")),
            "offsides_pg": _f(p.get("offsides_pg")),
            "red_cards_recent": _i(p.get("red_cards_recent"), 0),
            "sot_trend_delta": _f(p.get("sot_trend_delta")),
            "conversion_rate": _f(p.get("conversion_rate")),
            "penalties_scored": _i(p.get("season_penalties_scored"), 0),
            "penalties_missed": _i(p.get("season_penalties_missed"), 0),
        },
        "halves": {
            "ht_matches": _i(p.get("ht_matches"), 0),
            "fh_gf_pg": _f(p.get("first_half_gf_pg")),
            "fh_ga_pg": _f(p.get("first_half_ga_pg")),
            "sh_gf_pg": _f(p.get("second_half_gf_pg")),
            "sh_ga_pg": _f(p.get("second_half_ga_pg")),
            "ht_clean_sheet_rate": _f(p.get("ht_clean_sheet_rate")),
            "sh_surge_cnt": _i(p.get("second_half_surge_cnt"), 0),
            "sh_collapse_cnt": _i(p.get("second_half_collapse_cnt"), 0),
            "half_stat_matches": _i(p.get("half_stat_matches"), 0),
            "fh_sot_for_pg": _f(p.get("fh_sot_for_pg")),
            "sh_sot_for_pg": _f(p.get("sh_sot_for_pg")),
            "fh_sot_against_pg": _f(p.get("fh_sot_against_pg")),
            "sh_sot_against_pg": _f(p.get("sh_sot_against_pg")),
            "fh_xg_for_pg": _f(p.get("fh_xg_for_pg")),
            "sh_xg_for_pg": _f(p.get("sh_xg_for_pg")),
            "fh_xg_against_pg": _f(p.get("fh_xg_against_pg")),
            "sh_xg_against_pg": _f(p.get("sh_xg_against_pg")),
            "early_15_gf_share": _f(p.get("early_15_gf_share")),
            "early_15_ga_share": _f(p.get("early_15_ga_share")),
            "late_76_gf_share": _f(p.get("late_76_gf_share")),
            "late_76_ga_share": _f(p.get("late_76_ga_share")),
            "season_sh_gf_share": _f(p.get("season_sh_gf_share")),
            "season_sh_ga_share": _f(p.get("season_sh_ga_share")),
        },
        "tactics": {
            "primary_formation": str(p.get("primary_formation") or "").strip(),
            "recent_formation": str(p.get("recent_formation") or "").strip(),
            "expected_formation": str(p.get("expected_formation") or "").strip(),
            "season_main_formation": str(p.get("season_main_formation") or "").strip(),
            "backline_type": str(p.get("backline_type") or "").strip(),
            "tactical_style": str(p.get("tactical_style") or "").strip(),
            "formation_changed": bool(p.get("formation_changed")),
            "tactical_shift_note": str(p.get("tactical_shift_note") or "").strip(),
            "shift_gf_delta": _f(p.get("shift_gf_delta")),
            "shift_ga_delta": _f(p.get("shift_ga_delta")),
            "post_shift_matches": _i(p.get("post_shift_matches"), 0),
            "post_shift_gf_pg": _f(p.get("post_shift_gf_pg")),
            "post_shift_ga_pg": _f(p.get("post_shift_ga_pg")),
            "post_shift_sot_pg": _f(p.get("post_shift_sot_pg")),
            "is_new_manager": bool(p.get("is_new_manager")),
            "vs_opp_fm_target": str(p.get("vs_opp_fm_target") or "").strip(),
            "vs_opp_fm_family": str(p.get("vs_opp_fm_family") or "UNKNOWN").strip(),
            "vs_exact_fm": {
                "matches": _i(p.get("vs_exact_fm_matches"), 0),
                "wins": _i(p.get("vs_exact_fm_wins"), 0),
                "draws": _i(p.get("vs_exact_fm_draws"), 0),
                "losses": _i(p.get("vs_exact_fm_losses"), 0),
                "ppg": ((float(_i(p.get("vs_exact_fm_wins"), 0)) * 3.0 + float(_i(p.get("vs_exact_fm_draws"), 0))) / float(_i(p.get("vs_exact_fm_matches"), 0))) if _i(p.get("vs_exact_fm_matches"), 0) > 0 else None,
                "gf_pg": _f(p.get("vs_exact_fm_gf_pg")),
                "ga_pg": _f(p.get("vs_exact_fm_ga_pg")),
            },
            "pair_shape": {
                "matches": _i(p.get("pair_shape_matches"), 0),
                "wins": _i(p.get("pair_shape_wins"), 0),
                "draws": _i(p.get("pair_shape_draws"), 0),
                "losses": _i(p.get("pair_shape_losses"), 0),
                "ppg": _f(p.get("pair_shape_ppg")),
                "gf_pg": _f(p.get("pair_shape_gf_pg")),
                "ga_pg": _f(p.get("pair_shape_ga_pg")),
            },
            "vs_opp_shape": {
                "matches": _i(p.get("vs_opp_shape_matches"), 0),
                "wins": _i(p.get("vs_opp_shape_wins"), 0),
                "draws": _i(p.get("vs_opp_shape_draws"), 0),
                "losses": _i(p.get("vs_opp_shape_losses"), 0),
                "ppg": _f(p.get("vs_opp_shape_ppg")),
                "gf_pg": _f(p.get("vs_opp_shape_gf_pg")),
                "ga_pg": _f(p.get("vs_opp_shape_ga_pg")),
                "sot_for_pg": _f(p.get("vs_opp_shape_sot_for_pg")),
                "sot_against_pg": _f(p.get("vs_opp_shape_sot_against_pg")),
            },
        },
        "lineup": {
            "confirmed_xi": bool(p.get("confirmed_xi")),
            "predicted_xi_ready": bool(p.get("predicted_xi_ready")),
            "core_11_ready": bool(p.get("core_11_ready")),
            "expected_xi_names": [str(x).strip() for x in (p.get("expected_xi_names") or []) if str(x).strip()],
            "expected_core_starters_active": _f(p.get("expected_core_starters_active")),
            "expected_missing_core_count": _i(p.get("expected_missing_core_count"), 0),
            "untested_backup_starters_count": _i(p.get("untested_backup_starters_count"), 0),
            "expected_xi_questionable_count": _i(p.get("expected_xi_questionable_count"), 0),
            "rotation_count": _i(p.get("rotation_count"), 0),
            "raw_lineup_diff": _i(p.get("raw_lineup_diff"), 0),
            "moderate_rotation": bool(p.get("moderate_rotation")),
            "heavy_rotation": bool(p.get("heavy_rotation")),
            "rotation_context": str(p.get("rotation_context") or "PREDICTED_XI"),
            "rotation_reason_ko": str(p.get("rotation_reason_ko") or ""),
            "rotation_reason_short": str(p.get("rotation_reason_short") or ""),
            "injuries_count": _i(p.get("injuries_count"), 0),
            "questionable_count": _i(p.get("questionable_count"), 0),
            "key_injuries_count": _i(p.get("key_injuries_count"), 0),
            "fresh_key_missing_count": _i(p.get("fresh_key_missing_count"), 0),
            "long_term_absent_count": _i(p.get("long_term_absent_count"), 0),
            "fresh_missing_names": [str(x).strip() for x in (p.get("fresh_missing_names") or []) if str(x).strip()],
            "long_term_missing_names": [str(x).strip() for x in (p.get("long_term_missing_names") or []) if str(x).strip()],
            "missing_names": [str(x).strip() for x in (p.get("missing_names") or []) if str(x).strip()],
            "questionable_names": [str(x).strip() for x in (p.get("questionable_names") or []) if str(x).strip()],
            "suspended_count": _i(p.get("suspended_count"), 0),
            "key_suspended_count": _i(p.get("key_suspended_count"), 0),
            "suspended_names": [str(x).strip() for x in (p.get("suspended_names") or []) if str(x).strip()],
            "yellow_trouble_starters_count": _i(p.get("yellow_trouble_starters_count"), 0),
            "yellow_trouble_names": [str(x).strip() for x in (p.get("yellow_trouble_names") or []) if str(x).strip()],
            "gk_key_missing": bool(p.get("gk_key_missing")),
            "def_key_missing_count": _i(p.get("def_key_missing_count"), 0),
            "att_key_missing_count": _i(p.get("att_key_missing_count"), 0),
            "ace_name": str(p.get("ace_name") or "").strip(),
            "ace_missing": bool(p.get("ace_missing")),
            "ace_starting": bool(p.get("ace_starting")),
            "ace_recent_goals": _i(p.get("ace_recent_goals"), 0),
            "ace_season_goals": _i(p.get("ace_season_goals"), 0),
            "ace_goal_share": _f(p.get("ace_goal_share")),
            "distinct_scorers_recent": _i(p.get("distinct_scorers_recent"), 0),
            "one_man_scoring_dependency": bool(p.get("one_man_scoring_dependency")),
            "top_playmaker_name": str(p.get("top_playmaker_name") or "").strip(),
            "top_playmaker_assists": _i(p.get("top_playmaker_assists"), 0),
            "top_playmaker_missing": bool(p.get("top_playmaker_missing")),
            "expected_xi_recent_goals": _i(p.get("expected_xi_recent_goals"), 0),
            "missing_recent_goals": _i(p.get("missing_recent_goals"), 0),
            "expected_xi_season_goals": _i(p.get("expected_xi_season_goals"), 0),
            "missing_season_goals": _i(p.get("missing_season_goals"), 0),
            "player_stat_matches": _i(p.get("player_stat_matches"), 0),
            "expected_xi_avg_rating": _f(p.get("expected_xi_avg_rating")),
            "missing_key_avg_rating": _f(p.get("missing_key_avg_rating")),
            "expected_xi_key_passes_pg": _f(p.get("expected_xi_key_passes_pg")),
            "missing_key_passes_pg": _f(p.get("missing_key_passes_pg")),
            "expected_xi_def_actions_pg": _f(p.get("expected_xi_def_actions_pg")),
            "missing_def_actions_pg": _f(p.get("missing_def_actions_pg")),
            "team_duel_win_rate": _f(p.get("team_duel_win_rate")),
            "dribbles_won_pg": _f(p.get("dribbles_won_pg")),
        },
        "schedule": {
            "rest_days": _f(p.get("rest_days")),
            "short_rest_fatigue": bool(p.get("short_rest_fatigue")),
            "days_until_next": _f(p.get("days_until_next")),
            "tight_next_schedule": bool(p.get("tight_next_schedule")),
            "next_is_cup_or_intl": bool(p.get("next_is_cup_or_intl")),
            "next_league_name": str(p.get("next_league_name") or "").strip(),
            "next_comp_category": str(p.get("next_comp_category") or "").strip(),
        },
    }


def _locate_opponent_stratum(own: Dict[str, Any], opp: Dict[str, Any], is_cup_intl: bool) -> str:
    """Match today's opponent to `TOUGH / PEER / WEAK` strictly from fought records & standings (zero league-name tier table)."""
    ot, mt = opp["table"], own["table"]
    if not is_cup_intl and ot["rank"] > 0 and ot["total_teams"] > 0 and ot["total_teams"] == mt["total_teams"]:
        rk, tot = ot["rank"], ot["total_teams"]
        if (ot["pts_to_top_zone"] is not None and ot["pts_to_top_zone"] <= 0) or (rk * 3 <= tot):
            return "TOUGH"
        if (ot["pts_above_danger_zone"] is not None and ot["pts_above_danger_zone"] <= 0) or ((tot - rk + 1) * 3 <= tot):
            return "WEAK"
        return "PEER"

    o_sched = opp["recent"]["tough_cnt10"] - opp["recent"]["weak_cnt10"]
    m_sched = own["recent"]["tough_cnt10"] - own["recent"]["weak_cnt10"]
    o_cont = (opp["last_comp_cat"] == "CONTINENTAL") or (opp["schedule"]["next_comp_category"] == "CONTINENTAL")
    m_cont = (own["last_comp_cat"] == "CONTINENTAL") or (own["schedule"]["next_comp_category"] == "CONTINENTAL")
    if o_cont and not m_cont and o_sched >= m_sched:
        return "TOUGH"
    if m_cont and not o_cont and m_sched >= o_sched:
        return "WEAK"
    if o_sched != m_sched:
        o_box, m_box = opp["shooting"]["insidebox_for_pg"], own["shooting"]["insidebox_for_pg"]
        if o_sched > m_sched and (o_box is None or m_box is None or o_box >= m_box):
            return "TOUGH"
        if o_sched < m_sched and (o_box is None or m_box is None or o_box <= m_box):
            return "WEAK"

    o_rt, m_rt = opp["lineup"]["expected_xi_avg_rating"], own["lineup"]["expected_xi_avg_rating"]
    o_ppg = opp["venue"]["sv_ppg"] if opp["venue"]["sv_n"] > 0 else (ot["cur_ppg"] or opp["recent"]["ppg10"])
    m_ppg = own["venue"]["sv_ppg"] if own["venue"]["sv_n"] > 0 else (mt["cur_ppg"] or own["recent"]["ppg10"])
    if o_rt is not None and m_rt is not None and o_rt != m_rt:
        if o_rt > m_rt and (o_ppg is None or m_ppg is None or o_ppg >= m_ppg):
            return "TOUGH"
        if o_rt < m_rt and (o_ppg is None or m_ppg is None or o_ppg <= m_ppg):
            return "WEAK"

    if o_ppg is not None and m_ppg is not None and o_ppg != m_ppg:
        o_gd = opp["recent"]["gd10"] if opp["recent"]["gd10"] is not None else 0.0
        m_gd = own["recent"]["gd10"] if own["recent"]["gd10"] is not None else 0.0
        if o_ppg > m_ppg and o_gd > m_gd:
            return "TOUGH"
        if o_ppg < m_ppg and o_gd < m_gd:
            return "WEAK"
    return "PEER"


def _select_active_formation_matchup(tac: Dict[str, Any]) -> Dict[str, Any]:
    sh = tac["vs_opp_shape"]
    sot_f = sh.get("sot_for_pg") if sh["matches"] > 0 else None
    sot_a = sh.get("sot_against_pg") if sh["matches"] > 0 else None
    if tac["vs_exact_fm"]["matches"] > 0:
        return {"scope": f"vs{tac['vs_opp_fm_target']}", **tac["vs_exact_fm"], "sot_for_pg": sot_f, "sot_against_pg": sot_a}
    if tac["pair_shape"]["matches"] > 0:
        return {"scope": f"맞포메이션({tac['vs_opp_fm_family']})", **tac["pair_shape"], "sot_for_pg": sot_f, "sot_against_pg": sot_a}
    if sh["matches"] > 0:
        return {"scope": f"상대계열({tac['vs_opp_fm_family']})", **sh}
    return {"scope": "표본없음", "matches": 0, "wins": 0, "draws": 0, "losses": 0, "gf_pg": None, "ga_pg": None, "ppg": None, "sot_for_pg": None, "sot_against_pg": None}


def _extract_overseas_reference_only(ov_raw: Any) -> Dict[str, Any]:
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    return {
        "available": bool(ov.get("available")),
        "bookmaker_count": _i(ov.get("bookmaker_count"), 0),
        "odds_1x2": {str(k).lower(): _f(v) for k, v in (ov.get("odds_1x2") or {}).items() if _f(v) is not None},
        "opening_1x2": {str(k).lower(): _f(v) for k, v in (ov.get("opening_1x2") or {}).items() if _f(v) is not None},
        "fair_1x2": {str(k).lower(): _f(v) for k, v in (ov.get("fair_1x2") or {}).items() if _f(v) is not None},
        "drop_pct_1x2": {str(k).lower(): _f(v) for k, v in (ov.get("drop_pct_1x2") or {}).items() if _f(v) is not None},
        "steam_sides": [str(x).lower() for x in (ov.get("steam_sides") or []) if str(x).strip()],
        "reverse_drift_sides": [str(x).lower() for x in (ov.get("reverse_drift_sides") or []) if str(x).strip()],
        "main_asian_line": _f(ov.get("main_asian_line")),
        "opening_main_asian_line": _f(ov.get("opening_main_asian_line")),
        "ah_line_shift_home": _f(ov.get("ah_line_shift_home")),
        "ah_drop_pct": {str(k).lower(): _f(v) for k, v in (ov.get("ah_drop_pct") or {}).items() if _f(v) is not None},
        "ah_steam_sides": [str(x).lower() for x in (ov.get("ah_steam_sides") or []) if str(x).strip()],
        "asian_handicap_by_line": _norm_line_dict(ov.get("asian_handicap_by_line")),
        "fair_asian_hcap": _norm_line_dict(ov.get("fair_asian_hcap")),
        "euro_handicap_by_line": _norm_line_dict(ov.get("euro_handicap_by_line")),
        "fair_euro_hcap": _norm_line_dict(ov.get("fair_euro_hcap")),
        "eh_drop_pct": _norm_line_dict(ov.get("eh_drop_pct")),
        "main_totals_line": _f(ov.get("main_totals_line")),
        "opening_main_totals_line": _f(ov.get("opening_main_totals_line")),
        "totals_line_shift": _f(ov.get("totals_line_shift")),
        "totals_by_line": _norm_line_dict(ov.get("totals_by_line")),
        "fair_totals": _norm_line_dict(ov.get("fair_totals")),
        "totals_drop_pct": {str(k).lower(): _f(v) for k, v in (ov.get("totals_drop_pct") or {}).items() if _f(v) is not None},
        "totals_drop_by_line": _norm_line_dict(ov.get("totals_drop_by_line")),
        "reverse_line_movement": bool(ov.get("reverse_line_movement")),
    }


def _build_bilateral_raw_confrontation(home: str, away: str, league: str, dossier: Dict[str, Any]) -> Dict[str, Any]:
    dos = dossier if isinstance(dossier, dict) else {}
    hr = _extract_raw_team_record("home", home, dos.get("home") or {})
    ar = _extract_raw_team_record("away", away, dos.get("away") or {})
    is_cup_intl = bool(dos.get("is_cup_or_intl"))
    h_stratum = _locate_opponent_stratum(hr, ar, is_cup_intl)
    a_stratum = _locate_opponent_stratum(ar, hr, is_cup_intl)

    h_matched = hr["strata"][h_stratum]
    if h_matched["matches"] == 0 and h_stratum != "TOUGH":
        h_matched = hr["strata"]["NON_ELITE"]
    a_matched = ar["strata"][a_stratum]
    if a_matched["matches"] == 0 and a_stratum != "TOUGH":
        a_matched = ar["strata"]["NON_ELITE"]

    raw_h2h = dos.get("h2h") if isinstance(dos.get("h2h"), dict) else {}
    h2h = {
        "available": bool(raw_h2h.get("available")),
        "total": _i(raw_h2h.get("total"), 0),
        "home_wins": _i(raw_h2h.get("home_wins"), 0),
        "draws": _i(raw_h2h.get("draws"), 0),
        "away_wins": _i(raw_h2h.get("away_wins"), 0),
        "home_2plus_wins": _i(raw_h2h.get("home_2plus_wins"), 0),
        "away_2plus_wins": _i(raw_h2h.get("away_2plus_wins"), 0),
        "recent_total": _i(raw_h2h.get("recent_total"), 0),
        "recent_home_wins": _i(raw_h2h.get("recent_home_wins"), 0),
        "recent_draws": _i(raw_h2h.get("recent_draws"), 0),
        "recent_away_wins": _i(raw_h2h.get("recent_away_wins"), 0),
        "same_venue_total": _i(raw_h2h.get("same_venue_total"), 0),
        "same_venue_home_wins": _i(raw_h2h.get("same_venue_home_wins"), 0),
        "same_venue_draws": _i(raw_h2h.get("same_venue_draws"), 0),
        "same_venue_away_wins": _i(raw_h2h.get("same_venue_away_wins"), 0),
        "same_venue_home_gf_pg": _f(raw_h2h.get("same_venue_home_gf_pg")),
        "same_venue_away_gf_pg": _f(raw_h2h.get("same_venue_away_gf_pg")),
        "avg_goals": _f(raw_h2h.get("avg_goals")),
        "btts_rate": _f(raw_h2h.get("btts_rate")),
        "under25_rate": _f(raw_h2h.get("under25_rate")),
        "over25_rate": _f(raw_h2h.get("over25_rate")),
        "home_clean_sheet_rate": _f(raw_h2h.get("home_clean_sheet_rate")),
        "away_clean_sheet_rate": _f(raw_h2h.get("away_clean_sheet_rate")),
        "last_score_for_current_pair": str(raw_h2h.get("last_score_for_current_pair") or ""),
        "days_since_last_h2h": _f(raw_h2h.get("days_since_last_h2h")),
        "immediate_rematch": bool(raw_h2h.get("immediate_rematch")),
    }

    raw_env = dos.get("environment") if isinstance(dos.get("environment"), dict) else {}
    env = {
        "referee": str(raw_env.get("referee") or "").strip(),
        "strict_referee": bool(raw_env.get("strict_referee")),
        "venue": str(raw_env.get("venue") or "").strip(),
        "weather": str(raw_env.get("weather") or "").strip(),
        "bad_weather": bool(raw_env.get("bad_weather")),
    }

    meta = {
        "fixture_id": dos.get("fixture_id"),
        "match_id": str(dos.get("match_id") or ""),
        "home_ko": str(dos.get("home_ko") or home),
        "away_ko": str(dos.get("away_ko") or away),
        "league_ko": str(dos.get("league_ko") or league),
        "api_league_name": str(dos.get("api_league_name") or ""),
        "league_id": dos.get("league_id"),
        "comp_category": str(dos.get("comp_category") or hr["comp_cat"]),
        "season": dos.get("season"),
        "is_cup_or_intl": is_cup_intl,
        "kickoff_ts": dos.get("kickoff_ts"),
        "home_logo": dos.get("home_logo"),
        "away_logo": dos.get("away_logo"),
        "both_shots_observed": bool(dos.get("both_shots_observed")),
        "lineup_confirmed": bool(dos.get("lineup_confirmed")),
        "partial_lineup_confirmed": bool(dos.get("partial_lineup_confirmed")),
        "lineup_badge": str(dos.get("lineup_badge") or ""),
        "data_state": str(dos.get("data_state") or "READY"),
        "data_reason": str(dos.get("data_reason") or ""),
        "domains_applicable": _i(dos.get("domains_applicable"), 0),
        "domains_collected": _i(dos.get("domains_collected"), 0),
        "domain_checklist": dict(dos.get("domain_checklist") or {}),
    }

    return {
        "meta": meta,
        "home": hr,
        "away": ar,
        "home_vs_opp_stratum": h_stratum,
        "away_vs_opp_stratum": a_stratum,
        "home_matched_stratum_rec": h_matched,
        "away_matched_stratum_rec": a_matched,
        "home_fm_matchup": _select_active_formation_matchup(hr["tactics"]),
        "away_fm_matchup": _select_active_formation_matchup(ar["tactics"]),
        "h2h": h2h,
        "env": env,
        "overseas_ref_only": _extract_overseas_reference_only(dos.get("overseas")),
    }


# ---------------------------------------------------------------------------
# 3. Domains 1~7 Full-Evidence Ground Score Engine (Zero Averaging Compression, Zero Tier Bias)
# ---------------------------------------------------------------------------
_HIGH_MOTIVATION_SET = {
    "TITLE_PROMOTION", "SURVIVAL", "TITLE_RACE", "PROMOTION_RACE", "UCL_RACE", "TOP_RACE", "RELEGATION_FIGHT",
}
_LOW_MOTIVATION_SET = {"DEAD_RUBBER", "LOW"}


def _compare_pair(h_val: Optional[float], a_val: Optional[float], *, higher_is_better: bool = True) -> str:
    if h_val is None or a_val is None:
        return "missing"
    if h_val == a_val:
        return "even"
    if higher_is_better:
        return "home" if h_val > a_val else "away"
    return "home" if h_val < a_val else "away"


def _compute_raw_squad_shares(team: Dict[str, Any]) -> Dict[str, Any]:
    """Domain 5: Separate 25d+ adapted absences from <=16d fresh absences/suspensions/rotations & connect XI quality."""
    lu, tb = team["lineup"], team["table"]
    is_main_return = lu["rotation_context"] in ("CONTINENTAL_SQUAD_SPLIT", "MAIN_XI_RETURN", "MAIN_XI_ACTIVE")
    xi_size = len(lu["expected_xi_names"]) if lu["expected_xi_names"] else 11
    tracked_core_total = (
        float(lu["expected_core_starters_active"]) + float(lu["expected_missing_core_count"])
        if (lu["expected_core_starters_active"] is not None and (float(lu["expected_core_starters_active"]) + float(lu["expected_missing_core_count"])) > 0)
        else float(xi_size)
    )

    long_n = lu["long_term_absent_count"]
    fresh_n = lu["fresh_key_missing_count"]
    susp_key_n = max(lu["key_suspended_count"], 1 if (lu["suspended_count"] > 0 and lu["key_suspended_count"] == 0 and lu["expected_missing_core_count"] > 0) else 0)
    rot_drop_n = lu["rotation_count"] if (lu["confirmed_xi"] and not is_main_return) else 0
    unadapted_n = fresh_n + susp_key_n + rot_drop_n

    if unadapted_n <= 0 and long_n > 0:
        unadapted_frac = 0.0
    elif long_n > 0 and (unadapted_n + long_n) > 0:
        unadapted_frac = float(unadapted_n) / float(unadapted_n + long_n)
    else:
        unadapted_frac = 1.0

    att_shares: List[float] = []
    def_shares: List[float] = []

    if unadapted_frac > 0.0:
        if lu["confirmed_xi"] and not is_main_return and rot_drop_n > 0:
            denom = float(max(1, xi_size))
            active_cnt = max(1.0, denom - float(rot_drop_n))
            att_shares.append(active_cnt / denom)
            def_shares.append(active_cnt / denom)
        elif tracked_core_total > 0 and lu["expected_core_starters_active"] is not None:
            eff_miss_core = float(lu["expected_missing_core_count"]) * unadapted_frac
            eff_untested = float(lu["untested_backup_starters_count"]) * unadapted_frac
            eff_def_out = (float(lu["def_key_missing_count"]) + (1.0 if lu["gk_key_missing"] else 0.0)) * unadapted_frac
            eff_att_out = float(lu["att_key_missing_count"]) * unadapted_frac
            def_active = max(1.0, tracked_core_total - max(eff_def_out, eff_miss_core - eff_att_out) - eff_untested)
            att_active = max(1.0, tracked_core_total - max(eff_att_out, eff_miss_core - eff_def_out))
            def_shares.append(min(1.0, def_active / tracked_core_total))
            att_shares.append(min(1.0, att_active / tracked_core_total))

        rec_tot = lu["expected_xi_recent_goals"] + lu["missing_recent_goals"]
        if rec_tot > 0 and lu["missing_recent_goals"] > 0:
            att_shares.append(float(lu["expected_xi_recent_goals"]) / float(rec_tot))

        eff_miss_sea_g = float(lu["missing_season_goals"]) * unadapted_frac
        sea_tot = float(lu["expected_xi_season_goals"]) + eff_miss_sea_g
        if sea_tot > 0 and eff_miss_sea_g > 0:
            att_shares.append(float(lu["expected_xi_season_goals"]) / sea_tot)

        xi_kp = lu["expected_xi_key_passes_pg"]
        eff_miss_kp = float(lu["missing_key_passes_pg"] or 0.0) * unadapted_frac
        if xi_kp is not None and (xi_kp + eff_miss_kp) > 0:
            att_shares.append(float(xi_kp) / float(xi_kp + eff_miss_kp))

        if lu["top_playmaker_missing"]:
            pm_ast = float(lu["top_playmaker_assists"])
            sea_gf_tot = (
                float(tb["season_gf_pg"]) * float(tb["season_played"])
                if (tb["season_gf_pg"] is not None and tb["season_played"] > 0)
                else float(max(lu["expected_xi_season_goals"] + lu["missing_season_goals"], 1))
            )
            if pm_ast > 0 and sea_gf_tot > 0:
                pm_share = min(pm_ast / max(sea_gf_tot, pm_ast + 1.0), 1.0) * unadapted_frac
                att_shares.append(max(0.0, 1.0 - pm_share))

        ace_is_fresh = bool(lu["ace_recent_goals"] > 0 or unadapted_frac > 0.0)
        if lu["ace_missing"] and ace_is_fresh and lu["ace_goal_share"] is not None:
            eff_ace_sh = float(lu["ace_goal_share"]) * (1.0 if lu["ace_recent_goals"] > 0 else unadapted_frac)
            rem_ace = max(0.0, 1.0 - eff_ace_sh)
            att_shares.append(rem_ace)
            if lu["one_man_scoring_dependency"] or (0 < lu["distinct_scorers_recent"] <= 2):
                att_shares.append(rem_ace)

        xi_da = lu["expected_xi_def_actions_pg"]
        eff_miss_da = float(lu["missing_def_actions_pg"] or 0.0) * unadapted_frac
        if xi_da is not None and (xi_da + eff_miss_da) > 0:
            def_shares.append(float(xi_da) / float(xi_da + eff_miss_da))

        if lu["gk_key_missing"] and tracked_core_total > 0:
            def_shares.append(max(1.0, tracked_core_total - 1.0) / tracked_core_total)

        xi_rt, miss_rt = lu["expected_xi_avg_rating"], lu["missing_key_avg_rating"]
        if xi_rt is not None and miss_rt is not None and miss_rt > xi_rt > 0 and tracked_core_total > 0:
            miss_w = min(1.0, float(unadapted_n) / tracked_core_total)
            rt_r = (1.0 - miss_w) + miss_w * (xi_rt / miss_rt)
            att_shares.append(rt_r)
            def_shares.append(rt_r)

    if not lu["confirmed_xi"] and lu["expected_xi_questionable_count"] > 0 and tracked_core_total > 0:
        q_keep = max(1.0, tracked_core_total - float(lu["expected_xi_questionable_count"]) * 0.5) / tracked_core_total
        att_shares.append(q_keep)
        def_shares.append(q_keep)

    min_floor = 1.0 / float(max(1, int(round(tracked_core_total))))
    att_share = max(min_floor, float(statistics.median(att_shares))) if att_shares else 1.0
    def_share = max(min_floor, float(statistics.median(def_shares))) if def_shares else 1.0
    discipline_risk_cnt = lu["yellow_trouble_starters_count"] + team["shooting"]["red_cards_recent"]

    bits: List[str] = []
    if lu["confirmed_xi"]:
        bits.append("확정선발11명")
        if lu["rotation_reason_short"]:
            bits.append(lu["rotation_reason_short"])
        elif rot_drop_n > 0:
            bits.append(f"로테이션 {rot_drop_n}명")
    elif lu["predicted_xi_ready"] or lu["expected_core_starters_active"] is not None:
        bits.append(f"예상선발 코어 {_i(lu['expected_core_starters_active'], 11)}명")
    if lu["expected_xi_avg_rating"] is not None:
        bits.append(f"평점 {lu['expected_xi_avg_rating']:.2f}")
    if lu["ace_missing"]:
        bits.append(f"주포({lu['ace_name'] or '핵심'}) 결장")
    elif lu["ace_starting"] and lu["ace_name"]:
        bits.append(f"주포({lu['ace_name']}) 출격")
    if lu["top_playmaker_missing"]:
        bits.append(f"찬스메이커({lu['top_playmaker_name'] or '핵심'}) 결장")
    if lu["gk_key_missing"]:
        bits.append("주전GK 결장")
    if unadapted_frac > 0.0 and lu["def_key_missing_count"] > 0:
        bits.append(f"수비이탈 {lu['def_key_missing_count']}명")
    if lu["fresh_missing_names"]:
        bits.append("신규이탈 " + ",".join(lu["fresh_missing_names"][:3]))
    if lu["suspended_names"]:
        bits.append("징계 " + ",".join(lu["suspended_names"][:3]))
    if long_n > 0 and unadapted_n == 0:
        bits.append(f"장기부상 {long_n}명 기적응")
    elif long_n > 0 and unadapted_n > 0:
        bits.append(f"장기결장 {long_n}명 분리제외")
    if lu["yellow_trouble_starters_count"] > 0:
        bits.append(f"경고위험선발 {lu['yellow_trouble_starters_count']}명")

    return {
        "att_share": att_share,
        "def_share": def_share,
        "unadapted_n": unadapted_n,
        "unadapted_frac": unadapted_frac,
        "long_term_adapted_n": long_n,
        "is_main_return": is_main_return,
        "xi_rating": lu["expected_xi_avg_rating"],
        "duel_win_rate": lu["team_duel_win_rate"],
        "dribbles_won_pg": lu["dribbles_won_pg"],
        "xi_key_passes_pg": lu["expected_xi_key_passes_pg"],
        "xi_def_actions_pg": lu["expected_xi_def_actions_pg"],
        "discipline_risk_cnt": discipline_risk_cnt,
        "note_ko": f"{team['team']}(" + ("·".join(bits) if bits else "주전유지") + ")",
    }


def _classify_style_tags(team: Dict[str, Any]) -> Dict[str, Any]:
    st_txt = team["tactics"]["tactical_style"]
    bk_txt = team["tactics"]["backline_type"]
    fm_txt = (
        team["tactics"]["expected_formation"]
        or team["tactics"]["recent_formation"]
        or team["tactics"]["primary_formation"]
        or team["tactics"]["season_main_formation"]
    )
    sh = team["shooting"]
    in_f, out_f = sh["insidebox_for_pg"], sh["outsidebox_for_pg"]
    return {
        "formation": fm_txt,
        "style_ko": st_txt,
        "is_back3": bool("3" in bk_txt or "5" in bk_txt or fm_txt.startswith(("3-", "5-"))),
        "is_back4": bool("4" in bk_txt or fm_txt.startswith("4-")),
        "is_sterile_poss": bool("점유비효율" in st_txt or (out_f is not None and in_f is not None and out_f >= in_f and (sh["possession_avg"] or 0.0) > 50.0)),
        "is_dominant_poss": bool("화력압도" in st_txt),
        "is_direct_counter": bool("직선역습" in st_txt),
        "is_low_block": bool("수비블록" in st_txt or "잠그기" in st_txt),
        "is_open_shootout": bool("맞불" in st_txt or "공격개방" in st_txt),
    }


def _evaluate_motivation_state(team: Dict[str, Any]) -> Dict[str, Any]:
    tb = team["table"]
    mot = tb["motivation"]
    pts_top, pts_dng = tb["pts_to_top_zone"], tb["pts_above_danger_zone"]
    is_high = bool(
        mot in _HIGH_MOTIVATION_SET
        or (pts_top is not None and 0.0 <= pts_top <= 3.0 and mot not in _LOW_MOTIVATION_SET)
        or (pts_dng is not None and pts_dng <= 3.0 and mot not in _LOW_MOTIVATION_SET)
    )
    is_low = bool(mot in _LOW_MOTIVATION_SET and not is_high)
    if mot in ("TITLE_PROMOTION", "TITLE_RACE", "PROMOTION_RACE", "UCL_RACE", "TOP_RACE"):
        lbl = "우승·진출권사투"
    elif mot in ("SURVIVAL", "RELEGATION_FIGHT") or (pts_dng is not None and pts_dng <= 3.0 and is_high):
        lbl = "강등권생존사투"
    elif mot == "DEAD_RUBBER":
        lbl = "동기소멸"
    elif mot == "LOW":
        lbl = "무욕안배"
    else:
        lbl = "일반경쟁"
    return {"code": mot, "is_high": is_high, "is_low": is_low, "rank_val": (2 if is_high else (0 if is_low else 1)), "label_ko": lbl}


def _evaluate_tactical_and_schedule_dynamics(conf: Dict[str, Any], h_sq: Dict[str, Any], a_sq: Dict[str, Any]) -> Dict[str, Any]:
    hr, ar = conf["home"], conf["away"]
    h_st, a_st = _classify_style_tags(hr), _classify_style_tags(ar)
    h_mot, a_mot = _evaluate_motivation_state(hr), _evaluate_motivation_state(ar)
    hsch, asch = hr["schedule"], ar["schedule"]
    hsh, ash = hr["shooting"], ar["shooting"]

    h_box = hr["venue"]["vst_in_f"] if (hr["venue"]["vst_n"] > 0 and hr["venue"]["vst_in_f"] is not None) else hsh["insidebox_for_pg"]
    a_box = ar["venue"]["vst_in_f"] if (ar["venue"]["vst_n"] > 0 and ar["venue"]["vst_in_f"] is not None) else ash["insidebox_for_pg"]
    h_sot = hr["venue"]["vst_sot_f"] if (hr["venue"]["vst_n"] > 0 and hr["venue"]["vst_sot_f"] is not None) else hsh["sot_for_pg"]
    a_sot = ar["venue"]["vst_sot_f"] if (ar["venue"]["vst_n"] > 0 and ar["venue"]["vst_sot_f"] is not None) else ash["sot_for_pg"]

    sterile_side: Optional[str] = None
    counter_punch_side: Optional[str] = None
    if h_st["is_sterile_poss"] and (a_st["is_direct_counter"] or a_st["is_low_block"] or a_st["is_back3"]):
        sterile_side, counter_punch_side = "home", "away"
    elif a_st["is_sterile_poss"] and (h_st["is_direct_counter"] or h_st["is_low_block"] or h_st["is_back3"]):
        sterile_side, counter_punch_side = "away", "home"
    elif hsh["possession_avg"] is not None and ash["possession_avg"] is not None and h_box is not None and a_box is not None and h_sot is not None and a_sot is not None:
        if hsh["possession_avg"] > ash["possession_avg"] and (h_box * h_sq["att_share"]) < (a_box * a_sq["att_share"]) and (h_sot * h_sq["att_share"]) <= (a_sot * a_sq["att_share"]):
            sterile_side, counter_punch_side = "home", "away"
        elif ash["possession_avg"] > hsh["possession_avg"] and (a_box * a_sq["att_share"]) < (h_box * h_sq["att_share"]) and (a_sot * a_sq["att_share"]) <= (h_sot * h_sq["att_share"]):
            sterile_side, counter_punch_side = "away", "home"

    mutual_low_block = bool((h_st["is_low_block"] and a_st["is_low_block"]) or (h_st["is_back3"] and a_st["is_back3"] and not h_st["is_open_shootout"] and not a_st["is_open_shootout"]))
    mutual_open_attack = bool((h_st["is_open_shootout"] and a_st["is_open_shootout"]) or (h_st["is_open_shootout"] and a_st["is_dominant_poss"]) or (h_st["is_dominant_poss"] and a_st["is_open_shootout"]))

    h_fatigued = bool(hsch["short_rest_fatigue"] and (not asch["short_rest_fatigue"] or ((asch["rest_days"] or 0.0) > (hsch["rest_days"] or 0.0))))
    a_fatigued = bool(asch["short_rest_fatigue"] and (not hsch["short_rest_fatigue"] or ((hsch["rest_days"] or 0.0) > (asch["rest_days"] or 0.0))))
    h_conserve = bool(hsch["tight_next_schedule"] and hsch["next_comp_category"] in ("CONTINENTAL", "DOMESTIC_CUP") and not h_mot["is_high"])
    a_conserve = bool(asch["tight_next_schedule"] and asch["next_comp_category"] in ("CONTINENTAL", "DOMESTIC_CUP") and not a_mot["is_high"])

    t_notes: List[str] = []
    if h_st["formation"] or a_st["formation"] or h_st["style_ko"] or a_st["style_ko"]:
        t_notes.append(f"전술 {hr['team']}({h_st['formation'] or '기본'}·{h_st['style_ko'] or '실전'}) vs {ar['team']}({a_st['formation'] or '기본'}·{a_st['style_ko'] or '실전'})")
    if sterile_side == "home":
        t_notes.append(f"{hr['team']} 외곽지공 대비 {ar['team']} 역습타격 상성")
    elif sterile_side == "away":
        t_notes.append(f"{ar['team']} 외곽지공 대비 {hr['team']} 역습타격 상성")
    if mutual_low_block:
        t_notes.append("양팀 수비블록 잠그기 맞물림")
    elif mutual_open_attack:
        t_notes.append("양팀 맞불 공격개방 상성")

    return {
        "home_style": h_st,
        "away_style": a_st,
        "home_motivation": h_mot,
        "away_motivation": a_mot,
        "sterile_side": sterile_side,
        "counter_punch_side": counter_punch_side,
        "mutual_low_block": mutual_low_block,
        "mutual_open_attack": mutual_open_attack,
        "home_fatigued": h_fatigued,
        "away_fatigued": a_fatigued,
        "home_lookahead_conserve": h_conserve,
        "away_lookahead_conserve": a_conserve,
        "tactical_note_ko": _clean_text(t_notes),
    }


def _compare_all_raw_domains_1to1(
    conf: Dict[str, Any],
    h_sq: Dict[str, Any],
    a_sq: Dict[str, Any],
    tac_sched: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ts = tac_sched if isinstance(tac_sched, dict) else _evaluate_tactical_and_schedule_dynamics(conf, h_sq, a_sq)
    hr, ar = conf["home"], conf["away"]
    ht, at = hr["table"], ar["table"]
    hrec, arec = hr["recent"], ar["recent"]
    hv, av = hr["venue"], ar["venue"]
    hsh, ash = hr["shooting"], ar["shooting"]
    hh, ah = hr["halves"], ar["halves"]
    htc, atc = hr["tactics"], ar["tactics"]
    hsch, asch = hr["schedule"], ar["schedule"]
    hhab, ahab = hr["habits"], ar["habits"]
    hm_rec, am_rec = conf["home_matched_stratum_rec"], conf["away_matched_stratum_rec"]
    hfm, afm = conf["home_fm_matchup"], conf["away_fm_matchup"]
    h2h, env = conf["h2h"], conf["env"]
    hmot, amot = ts["home_motivation"], ts["away_motivation"]

    same_table = bool(not conf["meta"]["is_cup_or_intl"] and ht["total_teams"] > 0 and ht["total_teams"] == at["total_teams"])
    domain_edges: Dict[str, str] = {}
    domain_edges["table_ppg"] = (
        _compare_pair(ht["cur_ppg"] if ht["cur_ppg"] is not None else ht["prev_ppg"], at["cur_ppg"] if at["cur_ppg"] is not None else at["prev_ppg"])
        if same_table
        else _compare_pair(float(hrec["tough_cnt10"] - hrec["weak_cnt10"]), float(arec["tough_cnt10"] - arec["weak_cnt10"]))
    )
    domain_edges["table_gd"] = _compare_pair(ht["cur_gd_pg"] if ht["cur_gd_pg"] is not None else ht["prev_gd_pg"], at["cur_gd_pg"] if at["cur_gd_pg"] is not None else at["prev_gd_pg"]) if same_table else "missing"
    domain_edges["motivation"] = _compare_pair(float(hmot["rank_val"]), float(amot["rank_val"]))
    domain_edges["venue_ppg"] = _compare_pair(hv["sv_ppg"] if hv["sv_n"] > 0 else hv["rv_ppg"], av["sv_ppg"] if av["sv_n"] > 0 else av["rv_ppg"])
    domain_edges["venue_unbeaten"] = _compare_pair(hv["sv_unb_r"] if hv["sv_n"] > 0 else hv["rv_unb_r"], av["sv_unb_r"] if av["sv_n"] > 0 else av["rv_unb_r"])
    domain_edges["recent_ppg5"] = _compare_pair(hrec["ppg5"], arec["ppg5"])
    domain_edges["raw_gd10"] = _compare_pair(hrec["gd10"] if hrec["gd10"] is not None else hrec["gd5"], arec["gd10"] if arec["gd10"] is not None else arec["gd5"])
    domain_edges["momentum"] = _compare_pair(hrec["form_momentum"], arec["form_momentum"])
    domain_edges["matched_stratum_ppg"] = _compare_pair(hm_rec.get("ppg"), am_rec.get("ppg"))
    domain_edges["matched_stratum_gf"] = _compare_pair(hm_rec.get("gf_pg"), am_rec.get("gf_pg"))
    domain_edges["multi_goal_margin"] = _compare_pair(
        (hhab["win_2plus_rate"] - hhab["loss_2plus_rate"]) if (hhab["win_2plus_rate"] is not None and hhab["loss_2plus_rate"] is not None) else None,
        (ahab["win_2plus_rate"] - ahab["loss_2plus_rate"]) if (ahab["win_2plus_rate"] is not None and ahab["loss_2plus_rate"] is not None) else None,
    )

    h_box = hv["vst_in_f"] if (hv["vst_n"] > 0 and hv["vst_in_f"] is not None) else hsh["insidebox_for_pg"]
    a_box = av["vst_in_f"] if (av["vst_n"] > 0 and av["vst_in_f"] is not None) else ash["insidebox_for_pg"]
    h_sot = hv["vst_sot_f"] if (hv["vst_n"] > 0 and hv["vst_sot_f"] is not None) else hsh["sot_for_pg"]
    a_sot = av["vst_sot_f"] if (av["vst_n"] > 0 and av["vst_sot_f"] is not None) else ash["sot_for_pg"]
    domain_edges["inside_box_attack"] = _compare_pair((h_box * h_sq["att_share"]) if h_box is not None else None, (a_box * a_sq["att_share"]) if a_box is not None else None)
    domain_edges["sot_creation"] = _compare_pair(
        ((h_sot + (hsh["sot_trend_delta"] or 0.0) * 0.5) * h_sq["att_share"]) if h_sot is not None else None,
        ((a_sot + (ash["sot_trend_delta"] or 0.0) * 0.5) * a_sq["att_share"]) if a_sot is not None else None,
    )
    domain_edges["conversion_clinical"] = _compare_pair(hsh["conversion_rate"], ash["conversion_rate"])
    domain_edges["xg_balance"] = _compare_pair(
        (hsh["xg_for_pg"] * h_sq["att_share"] - hsh["xg_against_pg"] / h_sq["def_share"]) if (hsh["xg_for_pg"] is not None and hsh["xg_against_pg"] is not None) else None,
        (ash["xg_for_pg"] * a_sq["att_share"] - ash["xg_against_pg"] / a_sq["def_share"]) if (ash["xg_for_pg"] is not None and ash["xg_against_pg"] is not None) else None,
    )
    h_stop = ((hsh["saves_pg"] or 0.0) + (hsh["blocked_shots_pg"] or 0.0)) * h_sq["def_share"] if (hsh["saves_pg"] is not None or hsh["blocked_shots_pg"] is not None) else None
    a_stop = ((ash["saves_pg"] or 0.0) + (ash["blocked_shots_pg"] or 0.0)) * a_sq["def_share"] if (ash["saves_pg"] is not None or ash["blocked_shots_pg"] is not None) else None
    domain_edges["shot_stopping_blocks"] = _compare_pair(h_stop, a_stop)
    domain_edges["corners_pressure"] = _compare_pair(
        (hsh["corners_for_pg"] - (hsh["corners_against_pg"] or 0.0)) if hsh["corners_for_pg"] is not None else None,
        (ash["corners_for_pg"] - (ash["corners_against_pg"] or 0.0)) if ash["corners_for_pg"] is not None else None,
    )

    h_fm_net = (float(hfm["gf_pg"]) - float(hfm.get("ga_pg") or 0.0)) if (hfm["matches"] > 0 and hfm.get("gf_pg") is not None) else None
    a_fm_net = (float(afm["gf_pg"]) - float(afm.get("ga_pg") or 0.0)) if (afm["matches"] > 0 and afm.get("gf_pg") is not None) else None
    domain_edges["formation_matchup"] = _compare_pair(h_fm_net, a_fm_net)
    domain_edges["tactical_style_clash"] = ts["counter_punch_side"] if ts["counter_punch_side"] in ("home", "away") else "missing"

    domain_edges["squad_retention"] = _compare_pair(h_sq["att_share"] + h_sq["def_share"], a_sq["att_share"] + a_sq["def_share"])
    domain_edges["xi_rating"] = _compare_pair(h_sq["xi_rating"], a_sq["xi_rating"])
    domain_edges["key_pass_creation"] = _compare_pair(
        (h_sq["xi_key_passes_pg"] * h_sq["att_share"]) if h_sq["xi_key_passes_pg"] is not None else None,
        (a_sq["xi_key_passes_pg"] * a_sq["att_share"]) if a_sq["xi_key_passes_pg"] is not None else None,
    )
    domain_edges["duel_win_rate"] = _compare_pair(h_sq["duel_win_rate"], a_sq["duel_win_rate"])
    domain_edges["dribbles_won"] = _compare_pair(h_sq["dribbles_won_pg"], a_sq["dribbles_won_pg"])
    domain_edges["first_half_lock"] = _compare_pair(hh["ht_clean_sheet_rate"], ah["ht_clean_sheet_rate"])
    domain_edges["second_half_net"] = _compare_pair(
        (hh["sh_gf_pg"] - hh["sh_ga_pg"]) if (hh["sh_gf_pg"] is not None and hh["sh_ga_pg"] is not None) else None,
        (ah["sh_gf_pg"] - ah["sh_ga_pg"]) if (ah["sh_gf_pg"] is not None and ah["sh_ga_pg"] is not None) else None,
    )
    domain_edges["late_76_net"] = _compare_pair(
        (hh["late_76_gf_share"] - hh["late_76_ga_share"]) if (hh["late_76_gf_share"] is not None and hh["late_76_ga_share"] is not None) else None,
        (ah["late_76_gf_share"] - ah["late_76_ga_share"]) if (ah["late_76_gf_share"] is not None and ah["late_76_ga_share"] is not None) else None,
    )
    domain_edges["rest_stamina"] = _compare_pair(hsch["rest_days"], asch["rest_days"])
    domain_edges["scoring_consistency"] = _compare_pair(hhab["scored_rate"], ahab["scored_rate"])
    domain_edges["defensive_clean_sheet"] = _compare_pair(hhab["clean_sheet_rate"], ahab["clean_sheet_rate"])
    if h2h["available"] and h2h["same_venue_total"] > 0:
        domain_edges["h2h_wins"] = _compare_pair(float(h2h["same_venue_home_wins"]), float(h2h["same_venue_away_wins"]))
    elif h2h["available"] and h2h["total"] > 0:
        domain_edges["h2h_wins"] = _compare_pair(float(h2h["home_wins"]), float(h2h["away_wins"]))
    else:
        domain_edges["h2h_wins"] = "missing"

    home_edges = [k for k, v in domain_edges.items() if v == "home"]
    away_edges = [k for k, v in domain_edges.items() if v == "away"]
    even_domains = [k for k, v in domain_edges.items() if v == "even"]

    context_notes: List[str] = []
    if conf["meta"]["is_cup_or_intl"]:
        h_snet, a_snet = hrec["tough_cnt10"] - hrec["weak_cnt10"], arec["tough_cnt10"] - arec["weak_cnt10"]
        if h_snet != a_snet:
            context_notes.append(f"컵·토너먼트 대진밀도({hr['team'] if h_snet > a_snet else ar['team']} 강팀상대경험 우위)")
    if ht["rank"] > 0 and at["rank"] > 0:
        context_notes.append(f"순위 {hr['team']} {ht['rank']}/{ht['total_teams']}위({hmot['label_ko']}) vs {ar['team']} {at['rank']}/{at['total_teams']}위({amot['label_ko']})")
    elif hmot["is_high"] or amot["is_high"] or hmot["is_low"] or amot["is_low"]:
        context_notes.append(f"동기 {hr['team']}({hmot['label_ko']}) vs {ar['team']}({amot['label_ko']})")
    if (hv["sv_w"] + hv["sv_d"] + hv["sv_l"]) > 0 or (av["sv_w"] + av["sv_d"] + av["sv_l"]) > 0:
        context_notes.append(f"구장 {hr['team']}(홈 {hv['sv_w']}승{hv['sv_d']}무{hv['sv_l']}패) vs {ar['team']}(원정 {av['sv_w']}승{av['sv_d']}무{av['sv_l']}패)")
    elif (hv["rv_w"] + hv["rv_d"] + hv["rv_l"]) > 0 or (av["rv_w"] + av["rv_d"] + av["rv_l"]) > 0:
        context_notes.append(f"최근구장 {hr['team']}(홈 {hv['rv_w']}승{hv['rv_d']}무{hv['rv_l']}패) vs {ar['team']}(원정 {av['rv_w']}승{av['rv_d']}무{av['rv_l']}패)")
    if hsch["rest_days"] is not None and asch["rest_days"] is not None:
        context_notes.append(f"휴식 {hr['team']} {hsch['rest_days']:.1f}일{'·단기피로' if ts['home_fatigued'] else ''} vs {ar['team']} {asch['rest_days']:.1f}일{'·단기피로' if ts['away_fatigued'] else ''}")
    if hsch["tight_next_schedule"] and hsch["next_league_name"]:
        context_notes.append(f"{hr['team']} 차기일정({hsch['next_league_name']}) 분배")
    if asch["tight_next_schedule"] and asch["next_league_name"]:
        context_notes.append(f"{ar['team']} 차기일정({asch['next_league_name']}) 분배")
    context_notes.extend([h_sq["note_ko"], a_sq["note_ko"]])
    if htc["is_new_manager"]:
        context_notes.append(f"{hr['team']} 신임감독 반등체제")
    if atc["is_new_manager"]:
        context_notes.append(f"{ar['team']} 신임감독 반등체제")
    if htc["formation_changed"] and htc["tactical_shift_note"]:
        context_notes.append(f"{hr['team']} {htc['tactical_shift_note']}")
    if atc["formation_changed"] and atc["tactical_shift_note"]:
        context_notes.append(f"{ar['team']} {atc['tactical_shift_note']}")
    if ts["tactical_note_ko"]:
        context_notes.append(ts["tactical_note_ko"])
    if env["strict_referee"]:
        context_notes.append(f"엄격주심({env['referee'] or '배정'})")
    if env["bad_weather"]:
        context_notes.append(f"악천후({env['weather'] or '우천·강풍'})")

    return {
        "domain_edges": domain_edges,
        "home_edges": home_edges,
        "away_edges": away_edges,
        "even_domains": even_domains,
        "sterile_side": ts["sterile_side"],
        "tactics_schedule": ts,
        "summary_ko": _clean_text(context_notes),
    }


def _sample_weighted_rate(items: Sequence[Tuple[Optional[float], int]]) -> Optional[float]:
    num = 0.0
    den = 0
    for val, n_cnt in items:
        if val is not None and n_cnt > 0 and math.isfinite(val):
            capped_n = min(12, int(n_cnt))
            num += float(val) * float(capped_n)
            den += capped_n
    return (num / float(den)) if den > 0 else None


def _observed_env_goal_rate(att: Dict[str, Any], dfn: Dict[str, Any]) -> float:
    rates: List[float] = []
    for tm in (att, dfn):
        tb, rc, vn, sh = tm["table"], tm["recent"], tm["venue"], tm["shooting"]
        if tb["season_gf_pg"] is not None and tb["season_ga_pg"] is not None:
            rates.append((tb["season_gf_pg"] + tb["season_ga_pg"]) / 2.0)
        if rc["gf10"] is not None and rc["ga10"] is not None:
            rates.append((rc["gf10"] + rc["ga10"]) / 2.0)
        if rc["avg_tot_5"] is not None and rc["avg_tot_5"] > 0:
            rates.append(rc["avg_tot_5"] / 2.0)
        if vn["sv_n"] > 0 and vn["sv_gf"] is not None and vn["sv_ga"] is not None:
            rates.append((vn["sv_gf"] + vn["sv_ga"]) / 2.0)
        if sh["xg_for_pg"] is not None and sh["xg_against_pg"] is not None:
            rates.append((sh["xg_for_pg"] + sh["xg_against_pg"]) / 2.0)
    if not rates:
        return 1.25
    med = float(statistics.median(rates))
    return med if med > 0.5 else 0.5


def _compound_spear_vs_shield(spear: float, shield_allow: float, env_avg: float) -> float:
    if spear <= 0.0 or shield_allow <= 0.0:
        return 0.0
    return (spear * shield_allow) / max(env_avg, (spear + shield_allow) / 3.5)


def _compute_gauntlet_and_pitch_factors(
    att: Dict[str, Any],
    dfn: Dict[str, Any],
    att_sq: Dict[str, Any],
    dfn_sq: Dict[str, Any],
    is_cup_intl: bool,
) -> Tuple[float, float, float, float]:
    """Translate both sides onto a single shared competition benchmark (never squaring the class gap!).

    Returns `(att_gen_mult, att_strat_mult, dfn_gen_mult, dfn_strat_mult)`:
    - General records (`gf/ga`, `sot`, `xg`) are translated to the higher-gauntlet team's stage ONCE.
    - Already stratum-matched records (`vs_weak_gf`, `vs_tough_ga`) only take squad-retention & subtle 1v1 ball edge.
    """
    an, dn = max(1, att["matches_n"]), max(1, dfn["matches_n"])
    a_cont = 2 if (att["last_comp_cat"] == "CONTINENTAL" or att["schedule"]["next_comp_category"] == "CONTINENTAL") else 0
    d_cont = 2 if (dfn["last_comp_cat"] == "CONTINENTAL" or dfn["schedule"]["next_comp_category"] == "CONTINENTAL") else 0
    a_gnt = max(0.55, float(an + att["recent"]["tough_cnt10"] + a_cont - att["recent"]["weak_cnt10"]) / float(an))
    d_gnt = max(0.55, float(dn + dfn["recent"]["tough_cnt10"] + d_cont - dfn["recent"]["weak_cnt10"]) / float(dn))

    # Stage translation to the stronger competition reference frame (applied ONLY to the lower-gauntlet side!)
    if is_cup_intl and a_gnt != d_gnt:
        if a_gnt > d_gnt:
            stage_att = 1.0
            stage_dfn = min(1.85, a_gnt / d_gnt)  # weaker-stage defense concedes more when facing stronger-stage attack
        else:
            stage_att = max(0.52, a_gnt / d_gnt)  # weaker-stage attack scores less when facing stronger-stage defense
            stage_dfn = 1.0
    else:
        g_rel = a_gnt / d_gnt
        stage_att = (3.0 + g_rel) / 4.0 if g_rel < 1.0 else 1.0
        stage_dfn = (3.0 + g_rel) / 4.0 if g_rel > 1.0 else 1.0

    # 1v1 On-Pitch Ball & Player Quality Edge (dampened around 1.0 so it refines rather than duplicates goal/xG stats)
    pitch_ratios: List[float] = []
    if att_sq["xi_rating"] is not None and dfn_sq["xi_rating"] is not None:
        pitch_ratios.append((att_sq["xi_rating"] - 4.0) / max(1.5, dfn_sq["xi_rating"] - 4.0))
    if att_sq["duel_win_rate"] and dfn_sq["duel_win_rate"] and dfn_sq["duel_win_rate"] > 0:
        pitch_ratios.append(att_sq["duel_win_rate"] / dfn_sq["duel_win_rate"])
    if att_sq["xi_key_passes_pg"] is not None and dfn_sq["xi_key_passes_pg"] is not None:
        akp, dkp = att_sq["xi_key_passes_pg"] * att_sq["att_share"], dfn_sq["xi_key_passes_pg"] * dfn_sq["att_share"]
        if (akp + dkp) > 0:
            pitch_ratios.append((akp + (akp + dkp) / 2.0) / (akp + dkp))
    if att_sq["dribbles_won_pg"] is not None and dfn_sq["dribbles_won_pg"] is not None:
        adr, ddr = att_sq["dribbles_won_pg"] * att_sq["att_share"], dfn_sq["dribbles_won_pg"] * dfn_sq["att_share"]
        if (adr + ddr) > 0:
            pitch_ratios.append((adr + (adr + ddr) / 2.0) / (adr + ddr))

    raw_pitch = float(statistics.median(pitch_ratios)) if pitch_ratios else 1.0
    pitch_refine = (1.0 + raw_pitch) / 2.0

    att_share = float(att_sq["att_share"])
    dfn_share = float(dfn_sq["def_share"])
    return (
        att_share * stage_att * pitch_refine,
        att_share * ((1.0 + pitch_refine) / 2.0),
        stage_dfn / dfn_share,
        1.0 / dfn_share,
    )


def _confront_spear_vs_shield(
    att: Dict[str, Any],
    dfn: Dict[str, Any],
    *,
    att_sq: Dict[str, Any],
    dfn_sq: Dict[str, Any],
    att_matched: Dict[str, Any],
    dfn_matched: Dict[str, Any],
    att_fm: Dict[str, Any],
    dfn_fm: Dict[str, Any],
    tac_sched: Dict[str, Any],
    h2h: Dict[str, Any],
    env: Dict[str, Any],
    is_cup_intl: bool,
) -> Dict[str, Any]:
    is_home_att = (att["side"] == "home")
    att_share, dfn_share = float(att_sq["att_share"]), float(dfn_sq["def_share"])
    ar, dr = att["recent"], dfn["recent"]
    av, dv = att["venue"], dfn["venue"]
    ash, dsh = att["shooting"], dfn["shooting"]
    ah, dh = att["halves"], dfn["halves"]
    atc, dtc = att["tactics"], dfn["tactics"]
    ahab, dhab = att["habits"], dfn["habits"]
    atb, dtb = att["table"], dfn["table"]

    env_avg = _observed_env_goal_rate(att, dfn)
    att_mult, att_strat_mult, dfn_mult, dfn_strat_mult = _compute_gauntlet_and_pitch_factors(att, dfn, att_sq, dfn_sq, is_cup_intl)

    att_mot = tac_sched["home_motivation"] if is_home_att else tac_sched["away_motivation"]
    dfn_mot = tac_sched["away_motivation"] if is_home_att else tac_sched["home_motivation"]
    att_fatigued = tac_sched["home_fatigued"] if is_home_att else tac_sched["away_fatigued"]
    dfn_fatigued = tac_sched["away_fatigued"] if is_home_att else tac_sched["home_fatigued"]
    att_conserve = tac_sched["home_lookahead_conserve"] if is_home_att else tac_sched["away_lookahead_conserve"]
    dfn_conserve = tac_sched["away_lookahead_conserve"] if is_home_att else tac_sched["home_lookahead_conserve"]

    att_shift_n = atc["post_shift_matches"] if (atc["formation_changed"] and atc["post_shift_gf_pg"] is not None) else 0
    dfn_shift_n = dtc["post_shift_matches"] if (dtc["formation_changed"] and dtc["post_shift_ga_pg"] is not None) else 0

    # Channel 1: Sample-weighted fought goal records (stratum-matched records are NOT double-scaled by stage!)
    spear_rec = _sample_weighted_rate([
        ((att_matched["gf_pg"] * att_strat_mult) if att_matched.get("gf_pg") is not None else None, att_matched["matches"] * 2),
        ((atc["post_shift_gf_pg"] * att_mult) if atc["post_shift_gf_pg"] is not None else None, att_shift_n * 2),
        ((av["sv_gf"] * att_mult) if av["sv_gf"] is not None else None, av["sv_n"]),
        ((av["rv_gf"] * att_mult) if av["rv_gf"] is not None else None, av["rv_n"] * 2),
        ((ar["gf3"] * att_mult) if ar["gf3"] is not None else None, 6 if atc["is_new_manager"] else 3),
        ((ar["gf5"] * att_mult) if ar["gf5"] is not None else None, 5),
        ((ar["gf10"] * att_mult) if ar["gf10"] is not None else None, min(8, att["matches_n"])),
        ((atb["season_gf_pg"] * att_mult) if atb["season_gf_pg"] is not None else None, min(8, atb["season_played"])),
        ((att_fm["gf_pg"] * att_mult) if att_fm.get("gf_pg") is not None else None, att_fm["matches"] * 2),
    ])
    shield_allow = _sample_weighted_rate([
        ((dfn_matched["ga_pg"] * dfn_strat_mult) if dfn_matched.get("ga_pg") is not None else None, dfn_matched["matches"] * 2),
        ((dtc["post_shift_ga_pg"] * dfn_mult) if dtc["post_shift_ga_pg"] is not None else None, dfn_shift_n * 2),
        ((dv["sv_ga"] * dfn_mult) if dv["sv_ga"] is not None else None, dv["sv_n"]),
        ((dv["rv_ga"] * dfn_mult) if dv["rv_ga"] is not None else None, dv["rv_n"] * 2),
        ((dr["ga3"] * dfn_mult) if dr["ga3"] is not None else None, 6 if dtc["is_new_manager"] else 3),
        ((dr["ga5"] * dfn_mult) if dr["ga5"] is not None else None, 5),
        ((dr["ga10"] * dfn_mult) if dr["ga10"] is not None else None, min(8, dfn["matches_n"])),
        ((dtb["season_ga_pg"] * dfn_mult) if dtb["season_ga_pg"] is not None else None, min(8, dtb["season_played"])),
        ((dfn_fm["ga_pg"] * dfn_mult) if dfn_fm.get("ga_pg") is not None else None, dfn_fm["matches"] * 2),
    ])

    if spear_rec is None:
        spear_rec = env_avg * att_mult
    if shield_allow is None:
        shield_allow = env_avg * dfn_mult
    ch_record = _compound_spear_vs_shield(spear_rec, shield_allow, env_avg)

    # Channel 2: Box Penetration, SOT Trend, xG (no double box-scaling on xG!), Conversion vs Saves + Blocks
    sot_f_eff = _sample_weighted_rate([
        ((atc["post_shift_sot_pg"] * att_mult) if atc["post_shift_sot_pg"] is not None else None, att_shift_n * 2),
        ((av["vst_sot_f"] * att_mult) if av["vst_sot_f"] is not None else None, av["vst_n"] * 2),
        ((att_matched["sot_for_pg"] * att_strat_mult) if att_matched.get("sot_for_pg") is not None else None, att_matched["matches"] * 2),
        ((att_fm["sot_for_pg"] * att_mult) if att_fm.get("sot_for_pg") is not None else None, att_fm["matches"]),
        ((ash["sot_for_pg"] * att_mult) if ash["sot_for_pg"] is not None else None, max(1, att["stat_n"])),
    ])
    if sot_f_eff is not None and ash["sot_trend_delta"] is not None:
        sot_f_eff = max(0.0, sot_f_eff + (ash["sot_trend_delta"] * att_share) / 2.0)

    sot_a_eff = _sample_weighted_rate([
        ((dv["vst_sot_a"] * dfn_mult) if dv["vst_sot_a"] is not None else None, dv["vst_n"] * 2),
        ((dfn_matched["sot_against_pg"] * dfn_strat_mult) if dfn_matched.get("sot_against_pg") is not None else None, dfn_matched["matches"] * 2),
        ((dfn_fm["sot_against_pg"] * dfn_mult) if dfn_fm.get("sot_against_pg") is not None else None, dfn_fm["matches"]),
        ((dsh["sot_against_pg"] * dfn_mult) if dsh["sot_against_pg"] is not None else None, max(1, dfn["stat_n"])),
    ])

    in_f = av["vst_in_f"] if (av["vst_n"] > 0 and av["vst_in_f"] is not None) else ash["insidebox_for_pg"]
    out_f, in_a, out_a = ash["outsidebox_for_pg"], dsh["insidebox_against_pg"], dsh["outsidebox_against_pg"]
    box_ratio = 1.0
    if in_f is not None and out_f is not None and (in_f + out_f) > 0:
        att_box_sh = in_f / (in_f + out_f)
        dfn_box_sh = (in_a / (in_a + out_a)) if (in_a is not None and out_a is not None and (in_a + out_a) > 0) else att_box_sh
        box_ratio = (2.0 + att_box_sh + dfn_box_sh) / 3.0

    xg_f_eff = _sample_weighted_rate([
        ((av["vst_xg_f"] * att_mult) if av["vst_xg_f"] is not None else None, av["vst_n"] * 2),
        ((att_matched["xg_for_pg"] * att_strat_mult) if att_matched.get("xg_for_pg") is not None else None, att_matched["matches"] * 2),
        ((ash["xg_for_pg"] * att_mult) if ash["xg_for_pg"] is not None else None, max(1, att["stat_n"])),
    ])
    xg_a_eff = _sample_weighted_rate([
        ((dv["vst_xg_a"] * dfn_mult) if dv["vst_xg_a"] is not None else None, dv["vst_n"] * 2),
        ((dfn_matched["xg_against_pg"] * dfn_strat_mult) if dfn_matched.get("xg_against_pg") is not None else None, dfn_matched["matches"] * 2),
        ((dsh["xg_against_pg"] * dfn_mult) if dsh["xg_against_pg"] is not None else None, max(1, dfn["stat_n"])),
    ])

    shot_channels: List[Tuple[str, float]] = []
    if xg_f_eff is not None and xg_a_eff is not None:
        shot_channels.append(("실전xG대xGA", _compound_spear_vs_shield(xg_f_eff, xg_a_eff, env_avg)))
    elif xg_f_eff is not None:
        shot_channels.append(("실전xG타격", xg_f_eff))

    if sot_f_eff is not None:
        raw_sot_env = ((ash["sot_for_pg"] or sot_f_eff) + (dsh["sot_against_pg"] or sot_f_eff)) / 2.0
        live_sot = _compound_spear_vs_shield(sot_f_eff, sot_a_eff, max(1.5, raw_sot_env)) if (sot_a_eff is not None and sot_a_eff > 0) else sot_f_eff
        raw_ga_ref = dtb["season_ga_pg"] if (dtb["season_ga_pg"] is not None and dtb["season_ga_pg"] > 0) else (dr["ga10"] or env_avg)
        eff_saves = (0.0 if dfn["lineup"]["gk_key_missing"] else (dsh["saves_pg"] or 0.0)) * dfn_share
        eff_blocks = (dsh["blocked_shots_pg"] or 0.0) * dfn_share
        wall_denom = raw_ga_ref + eff_saves + (eff_blocks / 4.0)
        wall_leak = (raw_ga_ref / wall_denom) if wall_denom > 0 else (1.0 / 3.0)
        conv_rate = ash["conversion_rate"] if ash["conversion_rate"] is not None else wall_leak
        finish_rate = ((conv_rate + wall_leak) / 2.0) * box_ratio
        corner_goals = 0.0
        if ash["corners_for_pg"] is not None and dsh["corners_against_pg"] is not None:
            c_for = (ash["corners_for_pg"] + dsh["corners_against_pg"]) / 2.0
            c_agn = ((ash["corners_against_pg"] or c_for) + (dsh["corners_for_pg"] or c_for)) / 2.0
            if c_for > c_agn and (c_for + c_agn) > 0:
                corner_goals = ((c_for - c_agn) / (c_for + c_agn)) * env_avg * 0.4 * att_share
        shot_channels.append(("박스·유효슈팅대선방블록", max(0.0, live_sot * finish_rate + corner_goals)))

    ch_shot = float(statistics.mean([v for _, v in shot_channels])) if shot_channels else None

    # Channel 3: 1H Lock vs Early 15m Blitz + 2H Surge vs 76m+ Collapse & Schedule Energy
    ch_halves: Optional[float] = None
    if ah["fh_gf_pg"] is not None and ah["sh_gf_pg"] is not None and dh["fh_ga_pg"] is not None and dh["sh_ga_pg"] is not None:
        fh_sp = (_sample_weighted_rate([(ah["fh_gf_pg"], ah["ht_matches"]), (ah["fh_xg_for_pg"], ah["half_stat_matches"])]) or ah["fh_gf_pg"]) * att_mult
        fh_sh = (_sample_weighted_rate([(dh["fh_ga_pg"], dh["ht_matches"]), (dh["fh_xg_against_pg"], dh["half_stat_matches"])]) or dh["fh_ga_pg"]) * dfn_mult
        sh_sp = (_sample_weighted_rate([(ah["sh_gf_pg"], ah["ht_matches"]), (ah["sh_xg_for_pg"], ah["half_stat_matches"])]) or ah["sh_gf_pg"]) * att_mult
        sh_sh = (_sample_weighted_rate([(dh["sh_ga_pg"], dh["ht_matches"]), (dh["sh_xg_against_pg"], dh["half_stat_matches"])]) or dh["sh_ga_pg"]) * dfn_mult
        fh_base = _compound_spear_vs_shield(fh_sp, fh_sh, max(0.4, env_avg / 2.0))
        sh_base = _compound_spear_vs_shield(sh_sp, sh_sh, max(0.4, env_avg / 2.0))
        if dh["ht_clean_sheet_rate"] is not None:
            early_push = ((ah["early_15_gf_share"] or 0.0) + (dh["early_15_ga_share"] or 0.0)) / 2.0
            fh_base *= max(0.55, 1.0 - (dh["ht_clean_sheet_rate"] * dfn_share - early_push) / 3.0)
        surge_sh = float(ah["sh_surge_cnt"]) / float(max(1, ah["ht_matches"]))
        coll_sh = float(dh["sh_collapse_cnt"]) / float(max(1, dh["ht_matches"]))
        late_sh = ((ah["late_76_gf_share"] or 0.0) + (dh["late_76_ga_share"] or 0.0)) / 2.0
        sh_mult = 1.0 + (surge_sh + coll_sh) / 3.5 + (late_sh / 5.0 if (surge_sh > 0 or coll_sh > 0 or dfn_fatigued) else 0.0)
        if dfn_fatigued and not att_fatigued:
            sh_mult += 1.0 / 7.0
        elif att_fatigued and not dfn_fatigued:
            sh_mult -= 1.0 / 8.0
        if att_mot["is_high"] and not dfn_mot["is_high"]:
            sh_mult += 1.0 / 9.0
        elif att_mot["is_low"] and dfn_mot["is_high"]:
            sh_mult -= 1.0 / 8.0
        if att_conserve and not dfn_conserve:
            sh_mult -= 1.0 / 8.0
        elif dfn_conserve and not att_conserve:
            sh_mult += 1.0 / 10.0
        ch_halves = max(0.0, fh_base + sh_base * max(0.55, sh_mult))

    core_goals = _sample_weighted_rate([
        (ch_shot, max(4, att["stat_n"]) if ch_shot is not None else 0),
        (ch_record, max(4, att["matches_n"])),
        (ch_halves, max(3, ah["ht_matches"]) if ch_halves is not None else 0),
    ])
    if core_goals is None:
        core_goals = ch_record

    h2h_items: List[Tuple[Optional[float], int]] = []
    if h2h["available"] and h2h["total"] > 0:
        sv_key = "same_venue_home_gf_pg" if is_home_att else "same_venue_away_gf_pg"
        if h2h["same_venue_total"] > 0 and h2h.get(sv_key) is not None:
            h2h_items.append((float(h2h[sv_key]) * att_share / dfn_share, min(3, h2h["same_venue_total"])))
        if h2h["immediate_rematch"] and h2h["last_score_for_current_pair"]:
            m_sc = re.match(r"^\s*(\d+)\s*[:\-]\s*(\d+)\s*$", h2h["last_score_for_current_pair"])
            if m_sc:
                lg_v = float(m_sc.group(1) if is_home_att else m_sc.group(2))
                h2h_items.append((lg_v * att_share / dfn_share, 2))
        dfn_h2h_cs = h2h["away_clean_sheet_rate"] if is_home_att else h2h["home_clean_sheet_rate"]
        if h2h["avg_goals"] is not None and h2h["total"] >= 2:
            w_cnt = h2h["home_wins"] if is_home_att else h2h["away_wins"]
            side_sh = (float(w_cnt) + float(h2h["draws"]) / 2.0) / float(h2h["total"])
            cs_damp = (1.0 - float(dfn_h2h_cs) / 3.0) if dfn_h2h_cs is not None else 1.0
            h2h_items.append((h2h["avg_goals"] * side_sh * cs_damp, 1))

    h2h_ref = _sample_weighted_rate(h2h_items)
    if h2h_ref is not None:
        h2h_wt = min(3, h2h["same_venue_total"] + (2 if h2h["immediate_rematch"] else 1))
        base_wt = max(6, att["matches_n"])
        core_goals = (core_goals * float(base_wt) + h2h_ref * float(h2h_wt)) / float(base_wt + h2h_wt)

    tac_mult = 1.0
    if tac_sched["sterile_side"] == att["side"]:
        tac_mult -= 1.0 / 8.0
    elif tac_sched["counter_punch_side"] == att["side"]:
        tac_mult += 1.0 / 9.0
    if tac_sched["mutual_low_block"]:
        tac_mult -= 1.0 / 9.0
    elif tac_sched["mutual_open_attack"]:
        tac_mult += 1.0 / 9.0

    multi_habit = (
        (ahab["win_2plus_rate"] or 0.0) + (ahab["scored_2plus_rate"] or 0.0) + (ahab["scored_3plus_rate"] or 0.0)
        + (dhab["loss_2plus_rate"] or 0.0) + (dhab["conceded_2plus_rate"] or 0.0) + (dhab["conceded_3plus_rate"] or 0.0)
    ) / 6.0
    lock_habit = (
        (ahab["failed_to_score_rate"] or 0.0)
        + (1.0 - (av["rv_sc_r"] if av["rv_sc_r"] is not None else (ahab["scored_rate"] if ahab["scored_rate"] is not None else 1.0)))
        + (dhab["clean_sheet_rate"] or 0.0)
        + (dv["rv_cs_r"] if dv["rv_cs_r"] is not None else (dhab["clean_sheet_rate"] or 0.0))
    ) / 4.0
    if core_goals > env_avg and multi_habit > lock_habit:
        tac_mult += (multi_habit - lock_habit) / 4.0
    elif core_goals < env_avg and lock_habit > multi_habit:
        tac_mult -= (lock_habit - multi_habit) / 4.0
    if ahab["scored_streak"] >= 4 and dhab["conceded_streak"] >= 4:
        tac_mult += 1.0 / 18.0
    core_goals *= max(0.5, tac_mult)

    if env["strict_referee"] or dfn_sq["discipline_risk_cnt"] >= 2:
        sea_p = float(max(1, atb["season_played"] or att["matches_n"]))
        pen_pg = max(0.0, float(ash["penalties_scored"]) - float(ash["penalties_missed"]) / 2.0) / sea_p
        foul_r = (dsh["fouls_pg"] / ash["fouls_pg"]) if (dsh["fouls_pg"] and ash["fouls_pg"] and ash["fouls_pg"] > 0) else 1.0
        disc_add = (float(dfn_sq["discipline_risk_cnt"]) / float(max(10, dfn["matches_n"]))) * (env_avg / 4.0)
        core_goals += pen_pg * foul_r + (disc_add if env["strict_referee"] else disc_add / 2.0)

    if env["bad_weather"]:
        pass_share = (ash["pass_acc_pct"] / 100.0) if (ash["pass_acc_pct"] is not None and ash["pass_acc_pct"] > 0) else (3.0 / 4.0)
        core_goals *= (1.0 - pass_share / 7.0)

    center_g = max(0.0, core_goals)
    zero_spear = (_round_goals(spear_rec) == 0 and (ch_shot is None or _round_goals(ch_shot) == 0))
    zero_shield_locked = (_round_goals(shield_allow) == 0 and _round_goals(center_g) == 0)

    obs_components: List[Tuple[str, float]] = [("실전전적·구장결", round(ch_record, 2))]
    if ch_shot is not None:
        obs_components.append(("박스·슈팅·xG대선방블록", round(ch_shot, 2)))
    if ch_halves is not None:
        obs_components.append(("전후반·76분+체력결", round(ch_halves, 2)))
    if h2h_ref is not None:
        obs_components.append(("맞대결구장·리턴결", round(h2h_ref, 2)))

    comp_vals = [v for _, v in obs_components] + [round(center_g, 2)]
    mode_tag = "무득점빈공" if zero_spear else ("상대방패무실점제어" if zero_shield_locked else ("화력압도·방패붕괴" if _round_goals(center_g) >= 3 else "창방정면대조"))

    return {
        "att_obs": obs_components,
        "dfn_obs": [("상대방패실전허용", round(shield_allow, 2))],
        "direct_obs": shot_channels,
        "med_att": round(spear_rec, 2),
        "med_dfn": round(shield_allow, 2),
        "center_goals": round(center_g, 2),
        "q1_goals": round(min(comp_vals), 2),
        "q3_goals": round(max(comp_vals), 2),
        "rounded_goals": _round_goals(center_g),
        "zero_spear": zero_spear,
        "zero_shield_locked": zero_shield_locked,
        "one_goal_habit": ahab["one_goal_margin_rate"],
        "mode_tag": mode_tag,
    }


def _derive_causal_ground_score(home: str, away: str, league: str, dossier: Dict[str, Any]) -> Dict[str, Any]:
    """Master Stage 1~3 Ground Score Derivation (100-pct odds-blind, zero club-name tier table, zero artificial cap)."""
    conf = _build_bilateral_raw_confrontation(home, away, league, dossier)
    hr, ar = conf["home"], conf["away"]
    is_cup_intl = bool(conf["meta"]["is_cup_or_intl"])

    h_sq = _compute_raw_squad_shares(hr)
    a_sq = _compute_raw_squad_shares(ar)
    tac_sched = _evaluate_tactical_and_schedule_dynamics(conf, h_sq, a_sq)
    dom_cmp = _compare_all_raw_domains_1to1(conf, h_sq, a_sq, tac_sched)

    h_ev = _confront_spear_vs_shield(
        hr, ar, att_sq=h_sq, dfn_sq=a_sq,
        att_matched=conf["home_matched_stratum_rec"], dfn_matched=conf["away_matched_stratum_rec"],
        att_fm=conf["home_fm_matchup"], dfn_fm=conf["away_fm_matchup"],
        tac_sched=tac_sched, h2h=conf["h2h"], env=conf["env"], is_cup_intl=is_cup_intl,
    )
    a_ev = _confront_spear_vs_shield(
        ar, hr, att_sq=a_sq, dfn_sq=h_sq,
        att_matched=conf["away_matched_stratum_rec"], dfn_matched=conf["home_matched_stratum_rec"],
        att_fm=conf["away_fm_matchup"], dfn_fm=conf["home_fm_matchup"],
        tac_sched=tac_sched, h2h=conf["h2h"], env=conf["env"], is_cup_intl=is_cup_intl,
    )

    ch, ca = h_ev["center_goals"], a_ev["center_goals"]
    hg, ag = h_ev["rounded_goals"], a_ev["rounded_goals"]

    if hg == ag and _round_goals(abs(ch - ca)) >= 1:
        if ch > ca:
            up_err = abs(float(hg + 1) - ch) + abs(float(ag) - ca)
            dn_err = (abs(float(hg) - ch) + abs(float(ag - 1) - ca)) if ag > 0 else up_err + 1.0
            hg, ag = (hg + 1, ag) if up_err <= dn_err else (hg, ag - 1)
        else:
            up_err = abs(float(hg) - ch) + abs(float(ag + 1) - ca)
            dn_err = (abs(float(hg - 1) - ch) + abs(float(ag) - ca)) if hg > 0 else up_err + 1.0
            hg, ag = (hg, ag + 1) if up_err <= dn_err else (hg - 1, ag)

    neighbors: List[Tuple[float, Tuple[int, int]]] = []
    for dh_i, da_i in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        sh, sa = hg + dh_i, ag + da_i
        if sh < 0 or sa < 0:
            continue
        if dh_i > 0 and (h_ev["zero_spear"] or h_ev["zero_shield_locked"]):
            continue
        if da_i > 0 and (a_ev["zero_spear"] or a_ev["zero_shield_locked"]):
            continue
        neighbors.append((round(abs(float(sh) - ch) + abs(float(sa) - ca), 4), (sh, sa)))
    if (hg, ag) == (1, 1) and (ch + ca) <= 2.0:
        neighbors.append((round(ch + ca, 4), (0, 0)))
    elif (hg, ag) == (0, 0) and (ch + ca) >= 1.0:
        neighbors.append((round(abs(1.0 - ch) + abs(1.0 - ca), 4), (1, 1)))
    neighbors.sort(key=lambda x: x[0])

    trace_ko = (
        f"{hr['team']}(창 {h_ev['med_att']:.2f}·방패허용 {h_ev['med_dfn']:.2f} -> {ch:.2f}골[{h_ev['mode_tag']}]) vs "
        f"{ar['team']}(창 {a_ev['med_att']:.2f}·방패허용 {a_ev['med_dfn']:.2f} -> {ca:.2f}골[{a_ev['mode_tag']}]) "
        f"-> 예상 스코어 {hg}:{ag}"
    )

    return {
        "confrontation": conf,
        "home_squad": h_sq,
        "away_squad": a_sq,
        "tactics_schedule": tac_sched,
        "domain_comparison": dom_cmp,
        "home_eval": h_ev,
        "away_eval": a_ev,
        "hg": hg,
        "ag": ag,
        "scenario_scores": [(hg, ag)] + [sc for _, sc in neighbors],
        "trace_ko": trace_ko,
    }


_DOMAIN_KO_LABELS: Dict[str, str] = {
    "table_ppg": "시즌승점우위",
    "table_gd": "시즌득실우위",
    "motivation": "동기부여절실",
    "venue_ppg": "구장승점우위",
    "venue_unbeaten": "구장무패강세",
    "recent_ppg5": "최근흐름우위",
    "raw_gd10": "실전득실차우위",
    "momentum": "최근상승세",
    "matched_stratum_ppg": "동일급수전적우위",
    "matched_stratum_gf": "동일급수화력우위",
    "multi_goal_margin": "다득점완승결우위",
    "inside_box_attack": "박스침투우위",
    "sot_creation": "유효슈팅우위",
    "conversion_clinical": "골결정력우위",
    "xg_balance": "기대득실우위",
    "shot_stopping_blocks": "선방·블록우위",
    "corners_pressure": "세트피스압박우위",
    "formation_matchup": "맞포메이션상성우위",
    "tactical_style_clash": "전술스타일상성우위",
    "squad_retention": "선발전력유지우위",
    "xi_rating": "선발평점우위",
    "key_pass_creation": "찬스메이킹우위",
    "duel_win_rate": "경합승률우위",
    "dribbles_won": "돌파창출우위",
    "first_half_lock": "전반잠그기안정",
    "second_half_net": "후반전뒷심우위",
    "late_76_net": "막판집중력우위",
    "rest_stamina": "휴식일체력우위",
    "scoring_consistency": "꾸준한득점력",
    "defensive_clean_sheet": "무실점수비력",
    "h2h_wins": "맞대결전적우위",
}


def _option_hits_score(opt: Dict[str, Any], sh: int, sa: int) -> bool:
    """Exact Betman 90-minute regulation grading rule (100-pct identical to `collector.grade_pick_label`)."""
    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    ln = opt.get("line")
    if mk == "1x2":
        if sd == "home":
            return sh > sa
        if sd == "draw":
            return sh == sa
        return sh < sa
    if mk == "handicap" and ln is not None:
        if opt.get("is_two_way"):
            diff = float(sh) + float(ln) - float(sa)
            return (diff > 0) if sd == "home" else (diff < 0)
        idiff = sh + _i(ln) - sa
        if sd == "home":
            return idiff > 0
        if sd == "draw":
            return idiff == 0
        return idiff < 0
    if mk == "totals" and ln is not None:
        tot = float(sh + sa)
        fline = float(ln)
        if tot == fline:
            return False
        return (tot < fline) if sd == "under" else (tot > fline)
    return False


def _is_strict_hit_subset(opt_narrow: Dict[str, Any], opt_wide: Dict[str, Any], max_goal: int) -> bool:
    """Return True if every scoreline where `opt_narrow` wins is also won by `opt_wide`, plus at least one extra scoreline."""
    strictly_wider = False
    for sh in range(max_goal + 1):
        for sa in range(max_goal + 1):
            h_n = _option_hits_score(opt_narrow, sh, sa)
            h_w = _option_hits_score(opt_wide, sh, sa)
            if h_n and not h_w:
                return False
            if h_w and not h_n:
                strictly_wider = True
    return strictly_wider


def _build_local_score_neighborhood(
    hg: int,
    ag: int,
    ch: float,
    ca: float,
    h_ev: Dict[str, Any],
    a_ev: Dict[str, Any],
) -> List[Tuple[int, int]]:
    """Build realistic nearby score neighborhood around `(hg, ag)` & `(ch, ca)` including +2 dominant surge & diagonal variations."""
    cands: List[Tuple[float, Tuple[int, int]]] = []
    seen_sc: set[Tuple[int, int]] = {(hg, ag)}

    h_hi = hg + (2 if (ch > float(hg) + 0.15 or (hg - ag) >= 2) else 1)
    a_hi = ag + (2 if (ca > float(ag) + 0.15 or (ag - hg) >= 2) else 1)

    for sh in range(max(0, hg - 1), h_hi + 1):
        for sa in range(max(0, ag - 1), a_hi + 1):
            if (sh, sa) in seen_sc:
                continue
            if abs(sh - hg) + abs(sa - ag) > 2:
                continue
            if sh > hg and (h_ev["zero_spear"] or h_ev["zero_shield_locked"]):
                continue
            if sa > ag and (a_ev["zero_spear"] or a_ev["zero_shield_locked"]):
                continue
            seen_sc.add((sh, sa))
            dist = abs(float(sh) - ch) + abs(float(sa) - ca)
            cands.append((round(dist, 4), (sh, sa)))

    cands.sort(key=lambda x: x[0])
    return [(hg, ag)] + [sc for _, sc in cands[:6]]


def _build_domain_badges(dom_cmp: Dict[str, Any], hg: int, ag: int) -> Tuple[List[str], int, int]:
    h_edges = dom_cmp["home_edges"]
    a_edges = dom_cmp["away_edges"]
    ev_doms = dom_cmp["even_domains"]

    if hg > ag:
        aligned_keys = h_edges
        opp_cnt = len(a_edges)
    elif ag > hg:
        aligned_keys = a_edges
        opp_cnt = len(h_edges)
    else:
        aligned_keys = ev_doms
        opp_cnt = abs(len(h_edges) - len(a_edges))

    badges = [_DOMAIN_KO_LABELS.get(k, k) for k in aligned_keys[:5]]
    if hg == ag and not badges:
        badges = ["공수기록균형"]
    return badges, len(aligned_keys), opp_cnt


def _check_market_flow_reference(
    opt: Dict[str, Any],
    board: Dict[str, Any],
    ov_ref: Dict[str, Any],
    hg: int,
    ag: int,
) -> Tuple[int, str]:
    """Domain 8: Cross-verify Betman & ALL 26 Overseas indicators (1X2, Asian/Euro Handicap, Totals, RLM) without altering Stage 1~3 score."""
    align_delta = 0
    notes: List[str] = []

    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "").lower()
    ln = _f(opt.get("line"))
    ln_k = round(ln, 2) if ln is not None else None
    dec_odd = _f(opt.get("decimal_odds")) or 0.0
    board_fav = str(board.get("board_fav") or "").lower()

    # 1) Domestic Betman opening -> latest movement
    if opt.get("betman_steam_drop"):
        align_delta += 1
        notes.append(f"베트맨 {opt['raw_pick']} 배당하락 지지({opt.get('opening_odds')}->{opt['decimal_odds']})")
    elif opt.get("betman_reverse_rise"):
        align_delta -= 1
        notes.append(f"베트맨 {opt['raw_pick']} 배당상승 변동({opt.get('opening_odds')}->{opt['decimal_odds']})")

    # 2) Full Overseas Bookmaker Flow (1X2 + Asian 2-Way + European 3-Way + Totals + RLM + Domestic Honey Price)
    if ov_ref.get("available"):
        bk_n = ov_ref.get("bookmaker_count") or 0
        st_1x2 = ov_ref.get("steam_sides") or []
        rv_1x2 = ov_ref.get("reverse_drift_sides") or []
        drop_1x2 = ov_ref.get("drop_pct_1x2") or {}
        odds_1x2 = ov_ref.get("odds_1x2") or {}
        open_1x2 = ov_ref.get("opening_1x2") or {}
        fair_1x2 = ov_ref.get("fair_1x2") or {}

        main_ah = ov_ref.get("main_asian_line")
        open_ah = ov_ref.get("opening_main_asian_line")
        ah_shift = ov_ref.get("ah_line_shift_home")
        ah_steam = ov_ref.get("ah_steam_sides") or []
        ah_drop = ov_ref.get("ah_drop_pct") or {}
        ah_by_ln = ov_ref.get("asian_handicap_by_line") or {}
        fair_ah = ov_ref.get("fair_asian_hcap") or {}

        eh_by_ln = ov_ref.get("euro_handicap_by_line") or {}
        fair_eh = ov_ref.get("fair_euro_hcap") or {}
        eh_drop_ln = ov_ref.get("eh_drop_pct") or {}

        main_tot = ov_ref.get("main_totals_line")
        open_tot = ov_ref.get("opening_main_totals_line")
        tot_shift = ov_ref.get("totals_line_shift")
        tot_by_ln = ov_ref.get("totals_by_line") or {}
        fair_tot = ov_ref.get("fair_totals") or {}
        tot_drop = ov_ref.get("totals_drop_pct") or {}
        tot_drop_ln = ov_ref.get("totals_drop_by_line") or {}
        has_rlm = bool(ov_ref.get("reverse_line_movement"))

        ah_deepened_home = bool((open_ah is not None and main_ah is not None and main_ah < open_ah) or (ah_shift is not None and ah_shift < 0))
        ah_softened_away = bool((open_ah is not None and main_ah is not None and main_ah > open_ah) or (ah_shift is not None and ah_shift > 0))

        if mk == "1x2":
            op_o, cu_o, fr_o = open_1x2.get(sd), odds_1x2.get(sd), fair_1x2.get(sd)
            if sd in st_1x2 or (op_o is not None and cu_o is not None and cu_o < op_o and (drop_1x2.get(sd) or 0.0) > 0):
                align_delta += 1
                if op_o is not None and cu_o is not None and cu_o < op_o:
                    notes.append(f"해외 1X2 오프닝 대비 배당하락 지지({op_o:.2f}->{cu_o:.2f})")
                else:
                    notes.append("해외 1X2 동방향 배당하락 지지")
            elif sd in rv_1x2:
                align_delta -= 1
                notes.append("해외 1X2 배당상승 역주행 경고")

            if sd == "home" and (ah_deepened_home or "home" in ah_steam):
                align_delta += 1
                if open_ah is not None and main_ah is not None and main_ah != open_ah:
                    notes.append(f"해외 아시안핸디 홈기준점 강화({open_ah:g}->{main_ah:g})")
                else:
                    notes.append("해외 아시안핸디 홈자금 유입")
            elif sd == "away" and (ah_softened_away or "away" in ah_steam):
                align_delta += 1
                if open_ah is not None and main_ah is not None and main_ah != open_ah:
                    notes.append(f"해외 아시안핸디 원정지지 이동({open_ah:g}->{main_ah:g})")
                else:
                    notes.append("해외 아시안핸디 원정자금 유입")
            elif sd == "draw" and main_ah is not None and abs(main_ah) <= 0.25:
                align_delta += 1
                notes.append(f"해외 아시안 주력기준점({main_ah:g}) 백중세 무승부 결 부합")

            if has_rlm:
                if board_fav == sd:
                    align_delta -= 1
                    notes.append("해외 정배 역주행(RLM) 과열 경고")
                else:
                    align_delta += 1
                    notes.append("해외 정배 역주행(RLM) 역배·무승부 균열 포착")

            ref_ov = cu_o if cu_o is not None else fr_o
            if ref_ov is not None and dec_odd >= ref_ov and dec_odd > 1.0:
                align_delta += 1
                notes.append(f"국내배당 해외시세({ref_ov:.2f}) 상회 가치 구간")

        elif mk == "handicap" and ln_k is not None:
            eh_row = eh_by_ln.get(ln_k) or {}
            eh_fr_row = fair_eh.get(ln_k) or {}
            eh_dr_row = eh_drop_ln.get(ln_k) or {}
            ah_row = ah_by_ln.get(ln_k) or {}
            ah_fr_row = fair_ah.get(ln_k) or {}

            if sd in ("home", "away"):
                eh_d_val = eh_dr_row.get(sd)
                if (eh_d_val is not None and eh_d_val > 0) or (sd in ah_steam) or ((ah_drop.get(sd) or 0.0) > 0 and ((sd == "home" and ln_k < 0) or (sd == "away" and ln_k > 0))):
                    align_delta += 1
                    notes.append(f"해외 핸디캡({ln_k:g}) 동방향 배당하락 지지")
                if sd == "home" and ah_deepened_home:
                    align_delta += 1
                    if open_ah is not None and main_ah is not None and main_ah != open_ah:
                        notes.append(f"해외 아시안 주력핸디 홈강화({open_ah:g}->{main_ah:g})")
                elif sd == "away" and ah_softened_away:
                    align_delta += 1
                    if open_ah is not None and main_ah is not None and main_ah != open_ah:
                        notes.append(f"해외 아시안 주력핸디 원정저항 이동({open_ah:g}->{main_ah:g})")

                # Opposing deep favorite minus line (e.g. `홈 -2 핸디패` on `1:0 / 2:1`) backed by favorite RLM/drift
                if sd == "away" and ln_k <= -2.0 and (has_rlm or "home" in rv_1x2 or ah_softened_away):
                    align_delta += 1
                    notes.append("해외 대승정배 거품약화·플핸저항 일치")
                elif sd == "home" and ln_k >= 2.0 and (has_rlm or "away" in rv_1x2 or ah_deepened_home):
                    align_delta += 1
                    notes.append("해외 원정대승 거품약화·홈플핸저항 일치")

                ref_hc_ov = eh_row.get(sd) or ah_row.get(sd) or eh_fr_row.get(sd) or ah_fr_row.get(sd)
                if ref_hc_ov is not None and dec_odd >= ref_hc_ov:
                    align_delta += 1
                    notes.append(f"국내 핸디배당 해외시세({ref_hc_ov:.2f}) 상회 가치")

            elif sd == "draw":
                # `±핸디무`: check European 3-way draw drop + Asian main line exact-margin pin!
                eh_draw_drop = eh_dr_row.get("draw")
                if eh_draw_drop is not None and eh_draw_drop > 0:
                    align_delta += 1
                    notes.append(f"해외 유러피언 3택({ln_k:g}) 핸디무 배당하락 지지")
                if main_ah is not None and abs(main_ah - ln_k) <= 0.5:
                    align_delta += 1
                    notes.append(f"해외 아시안 주력기준점({main_ah:g})과 정확히 {abs(hg - ag)}골차 격차 일치")
                if (ln_k < 0 and ("home" in rv_1x2 or ah_softened_away)) or (ln_k > 0 and ("away" in rv_1x2 or ah_deepened_home)):
                    align_delta += 1
                    notes.append("해외 다득점 마핸 저항 유입(1~2골차 접전 지지)")
                ref_eh_d = eh_row.get("draw") or eh_fr_row.get("draw")
                if ref_eh_d is not None and dec_odd >= ref_eh_d:
                    align_delta += 1
                    notes.append(f"국내 핸디무 배당 해외시세({ref_eh_d:.2f}) 상회 가치")

        elif mk == "totals" and ln_k is not None:
            t_row = tot_by_ln.get(ln_k) or {}
            t_fr_row = fair_tot.get(ln_k) or {}
            t_dr_row = tot_drop_ln.get(ln_k) or {}
            opp_sd = "under" if sd == "over" else "over"

            if sd == "over" and ((open_tot is not None and main_tot is not None and main_tot > open_tot) or (tot_shift is not None and tot_shift > 0)):
                align_delta += 1
                notes.append(f"해외 언오버 주력기준점 상향 오버지지({open_tot if open_tot is not None else ln_k:g}->{main_tot if main_tot is not None else ln_k:g})")
            elif sd == "under" and ((open_tot is not None and main_tot is not None and main_tot < open_tot) or (tot_shift is not None and tot_shift < 0)):
                align_delta += 1
                notes.append(f"해외 언오버 주력기준점 하향 언더지지({open_tot if open_tot is not None else ln_k:g}->{main_tot if main_tot is not None else ln_k:g})")

            line_dr = t_dr_row.get(sd) if t_dr_row.get(sd) is not None else tot_drop.get(sd)
            opp_dr = t_dr_row.get(opp_sd) if t_dr_row.get(opp_sd) is not None else tot_drop.get(opp_sd)
            if line_dr is not None and line_dr > 0:
                align_delta += 1
                notes.append(f"해외 {ln_k:g} {'오버' if sd == 'over' else '언더'} 배당하락 지지")
            elif opp_dr is not None and opp_dr > 0 and (line_dr is not None and line_dr < 0):
                align_delta -= 1
                notes.append("해외 언오버 역방향 배당흐름 참고")

            if main_tot is not None and ((sd == "over" and float(hg + ag) > main_tot) or (sd == "under" and float(hg + ag) < main_tot)):
                notes.append(f"해외 주력기준점({main_tot:g}{f'·북메이커{bk_n}개사' if bk_n > 0 else ''}) 부합")

            ref_tot_ov = t_row.get(sd) or t_fr_row.get(sd)
            if ref_tot_ov is not None and dec_odd >= ref_tot_ov:
                align_delta += 1
                notes.append(f"국내 언오버배당 해외시세({ref_tot_ov:.2f}) 상회 가치")

    if not notes and board.get("intent_ko"):
        notes.append(str(board["intent_ko"]))
    return align_delta, _clean_text(notes)


def _is_lopsided_formality_1x2_chalk(opt: Dict[str, Any], offered: Sequence[Dict[str, Any]]) -> bool:
    """Detect non-competitive 1X2 formality chalk (e.g. `1.08 vs 9.90` where opposite 1X2 price is >= 6x picked 1X2 price)."""
    if str(opt.get("market_key") or "") != "1x2":
        return False
    sd = str(opt.get("selection_side") or "")
    if sd not in ("home", "away"):
        return False
    my_odd = _f(opt.get("decimal_odds"))
    if my_odd is None or my_odd <= 0:
        return True
    opp_sd = "away" if sd == "home" else "home"
    opp_odds = [
        float(o["decimal_odds"])
        for o in offered
        if o.get("market_key") == "1x2" and o.get("selection_side") == opp_sd and _f(o.get("decimal_odds"))
    ]
    if not opp_odds:
        return False
    return (opp_odds[0] / my_odd) >= 6.0


def _analyze_single_proto_match(
    mid: str,
    pm: Dict[str, Any],
    dos: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Run Stages 1~3 causal score derivation, then connect Stage 4~5 Proto LIVE & Manager options with ALL options open."""
    ref_now = int(now_ts) if now_ts is not None else int(time.time())
    home_nm = str(pm.get("home") or dos.get("home_ko") or "홈팀").strip()
    away_nm = str(pm.get("away") or dos.get("away_ko") or "원정팀").strip()
    league_nm = str(pm.get("league") or dos.get("league_ko") or "축구").strip()
    mtime = str(pm.get("match_time") or pm.get("time") or "").strip()
    kts = dos.get("kickoff_ts") if dos.get("kickoff_ts") is not None else parse_kst_timestamp(mtime)
    fid = dos.get("fixture_id") or pm.get("fixture_id") or pm.get("api_fixture_id")

    board = analyze_betman_board(pm)
    offered = board.get("offered_options") if isinstance(board.get("offered_options"), list) else build_offered_options(pm)

    ground = _derive_causal_ground_score(home_nm, away_nm, league_nm, dos)
    conf = ground["confrontation"]
    hr, ar = conf["home"], conf["away"]
    dom_cmp = ground["domain_comparison"]
    hev, aev = ground["home_eval"], ground["away_eval"]
    hg, ag = ground["hg"], ground["ag"]
    ch, ca = hev["center_goals"], aev["center_goals"]
    exp_score_str = f"{hg}:{ag}"

    local_grid = _build_local_score_neighborhood(hg, ag, ch, ca, hev, aev)
    badges, aligned_cnt, opp_cnt = _build_domain_badges(dom_cmp, hg, ag)
    net_domain_edge = aligned_cnt - opp_cnt

    synth_block = {
        "score_grain": exp_score_str,
        "lambda_home": ch,
        "mu_away": ca,
        "domain_badges": badges,
        "summary": {"expected_score": exp_score_str},
        "scenario_scores": [f"{sh}:{sa}" for sh, sa in local_grid],
        "trace_ko": ground["trace_ko"],
        "context_ko": dom_cmp["summary_ko"],
    }

    if pm.get("sale_blocked"):
        return {
            "match_id": mid,
            "fixture_id": fid,
            "home": home_nm,
            "away": away_nm,
            "league": league_nm,
            "match_time": mtime,
            "kickoff_ts": kts,
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "lineup_badge": conf["meta"]["lineup_badge"],
            "gate_state": "SALE_BLOCKED",
            "gate_reason": "베트맨 발매차단/중지 상품 제외",
            "board": board,
            "synth": synth_block,
            "proto_pick": None,
            "manager_candidate": None,
            "_proto_rank_tuple": None,
        }

    data_state = conf["meta"]["data_state"].upper()
    if data_state == "DATA_PENDING" or (not hr["identity_resolved"] and not ar["identity_resolved"]):
        return {
            "match_id": mid,
            "fixture_id": fid,
            "home": home_nm,
            "away": away_nm,
            "league": league_nm,
            "match_time": mtime,
            "kickoff_ts": kts,
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "lineup_badge": conf["meta"]["lineup_badge"],
            "gate_state": "DATA_PENDING",
            "gate_reason": conf["meta"]["data_reason"] or "팀 원시 데이터 수집 대기 중",
            "board": board,
            "synth": synth_block,
            "proto_pick": None,
            "manager_candidate": None,
            "_proto_rank_tuple": None,
        }

    if not board.get("has_1x2") or not offered:
        return {
            "match_id": mid,
            "fixture_id": fid,
            "home": home_nm,
            "away": away_nm,
            "league": league_nm,
            "match_time": mtime,
            "kickoff_ts": kts,
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "lineup_badge": conf["meta"]["lineup_badge"],
            "gate_state": "MARKET_WAIT",
            "gate_reason": "베트맨 일반 승·무·패 본체 배당 개설 대기 중",
            "board": board,
            "synth": synth_block,
            "proto_pick": None,
            "manager_candidate": None,
            "_proto_rank_tuple": None,
        }

    only_1x2_pre_open = bool(
        not board.get("has_handicap")
        and not board.get("has_totals")
        and kts is not None
        and int(kts) > (ref_now + 3 * 3600)
    )
    gate_state = "T3H_1X2_ONLY" if only_1x2_pre_open else "READY"
    max_g = max(6, hg + 2, ag + 2)

    # -----------------------------------------------------------------------
    # 1) Proto LIVE & Today's TOP 3 Selection (Odds-Blind Widest & Safest Coherent Path):
    # - Opens ALL offered lines (`일반 승·무·패`, all `±핸디승·무·패`, all `언더/오버` lines — no main-line-only totals ban!)
    # - Enforces unidirectional coherence with `(hg, ag)` & `(ch, ca)` so `예상 3:0` never pairs with `-4.5 핸디패` or `3.5 언더`,
    #   while narrow `1:0` / `2:1` scrapes freely evaluate `-2 핸디패`, `+1 핸디승`, `일반 승`, `2.5 언더`, `3.5 언더`!
    # -----------------------------------------------------------------------
    proto_cands: List[Dict[str, Any]] = []
    for o in offered:
        if not _option_hits_score(o, hg, ag):
            continue
        mk_o = o["market_key"]
        sd_o = o["selection_side"]
        ln_o = _f(o.get("line"))
        if mk_o == "handicap":
            # Never bet against a team we ourselves forecast to win by >= 2 goals (`2:0 / 3:0 / 4:0 / 5:0`)
            if (hg - ag) >= 2 and sd_o == "away":
                continue
            if (ag - hg) >= 2 and sd_o == "home":
                continue
        elif mk_o == "totals" and ln_o is not None:
            # Unidirectional totals coherence: Under requires genuine cushion below line; Over requires continuous sum above line
            if sd_o == "under" and not ((float(hg + ag) < ln_o) and ((ch + ca) + 0.45 <= ln_o or (hg == ag and float(hg + ag) < ln_o and (ch + ca) <= ln_o))):
                continue
            if sd_o == "over" and not ((float(hg + ag) > ln_o) and ((ch + ca) >= ln_o - 0.15)):
                continue
        proto_cands.append(o)

    if not proto_cands:
        proto_cands = [o for o in offered if _option_hits_score(o, hg, ag)] or list(offered)

    non_dominated = [
        o for o in proto_cands
        if not any(o2["option_id"] != o["option_id"] and _is_strict_hit_subset(o, o2, max_g) for o2 in proto_cands)
    ] or proto_cands

    def _proto_sort_key(o: Dict[str, Any]) -> Tuple[int, float, int]:
        hits = [sc for sc in local_grid if _option_hits_score(o, sc[0], sc[1])]
        prox_cover = sum(1.0 / (1.0 + abs(float(sh) - ch) + abs(float(sa) - ca)) for sh, sa in hits)
        draw_sym = 1 if (hg == ag and o["market_key"] == "totals") else 0
        return (len(hits), round(prox_cover, 4), draw_sym)

    non_dominated.sort(key=_proto_sort_key, reverse=True)
    p_opt = non_dominated[0]
    p_step_hits = [f"{sh}:{sa}" for sh, sa in local_grid if _option_hits_score(p_opt, sh, sa)]
    p_align_delta, p_mkt_note = _check_market_flow_reference(p_opt, board, conf["overseas_ref_only"], hg, ag)

    stat_badge = f"예상 {exp_score_str} · 항목우위 {aligned_cnt}대{opp_cnt}"
    proto_reason = _clean_text([
        dom_cmp["summary_ko"],
        ground["trace_ko"],
        f"열린 전 선택지 중 {p_opt['raw_pick']}이 예상 스코어·인접 변수({', '.join(p_step_hits)})를 가장 넓고 안전하게 포괄",
        p_mkt_note,
    ])

    proto_pick = {
        "raw_pick": p_opt["raw_pick"],
        "market_key": p_opt["market_key"],
        "selection_side": p_opt["selection_side"],
        "line": p_opt.get("line"),
        "decimal_odds": p_opt["decimal_odds"],
        "score_grain": exp_score_str,
        "expected_score": exp_score_str,
        "stat_badge": stat_badge,
        "reason_ko": proto_reason,
        "domain_badges": badges,
        "board_intent_ko": str(board.get("intent_ko") or ""),
        "lambda_home": ch,
        "mu_away": ca,
    }

    # -----------------------------------------------------------------------
    # 2) Manager Pick Selection (100-Pct Open Across `1X2` + ALL `±핸디승·무·패` Lines — Zero Pre-Ban!):
    # - Excludes ONLY `totals` (menu identity) and non-competitive formality 1X2 chalk (`1.08배` when no handicap strike hits)
    # - Opens `일반 승·무·패`, `-1/-2/-3/-4.5 마핸`, `±핸디무` (`홈 -1 핸디무`, `홈 -2 핸디무`, `홈 +1 핸디무`),
    #   and opposing plus-side high-value handicap (`홈 -2 핸디패` on `1:0 / 2:1`) on 100-pct equal footing!
    # - Ranks every hitting option by `(net_return) * (continuous_neighborhood_proximity) * (market_flow_support)`
    #   so exact-margin squeezes strike `±핸디무` / `-2 핸디패` while surging multi-goal edges strike `-1/-2/-3/-4.5 마핸` or `역배 단통`!
    # -----------------------------------------------------------------------
    mgr_pool = [
        o for o in offered
        if o.get("market_key") != "totals"
        and _option_hits_score(o, hg, ag)
        and not _is_lopsided_formality_1x2_chalk(o, offered)
    ]
    # Also do not let an extreme tail opposite handicap (e.g. `홈 -4.5 핸디패 1.18배` on `3:0`) enter when we forecast >=2-goal win for the leader
    mgr_pool = [
        o for o in mgr_pool
        if not (
            o.get("market_key") == "handicap"
            and (((hg - ag) >= 2 and o.get("selection_side") == "away") or ((ag - hg) >= 2 and o.get("selection_side") == "home"))
        )
    ]

    mgr_candidate: Optional[Dict[str, Any]] = None
    if gate_state == "READY" and mgr_pool:
        scored_mgr: List[Tuple[float, float, int, str, Dict[str, Any]]] = []
        one_goal_bonus = ((hev.get("one_goal_habit") or 0.0) + (aev.get("one_goal_habit") or 0.0)) / 2.0

        for cand_o in mgr_pool:
            m_al, m_nt = _check_market_flow_reference(cand_o, board, conf["overseas_ref_only"], hg, ag)
            prox_sum = sum(
                1.0 / (1.0 + abs(float(sh) - ch) + abs(float(sa) - ca))
                for sh, sa in local_grid
                if _option_hits_score(cand_o, sh, sa)
            )
            # When teams exhibit strong 1-goal close-game habit and continuous margin sits within 1-goal band, reinforce exact `±핸디무` fit
            if cand_o.get("market_key") == "handicap" and cand_o.get("selection_side") == "draw":
                t_diff = -float(_f(cand_o.get("line")) or 0.0)
                if abs((ch - ca) - t_diff) <= 0.30 and abs(t_diff) == 1.0 and one_goal_bonus > 0:
                    prox_sum *= (1.0 + one_goal_bonus / 3.0)

            net_ret = max(0.0, float(cand_o["decimal_odds"]) - 1.0)
            mkt_support = max(0.55, 1.0 + 0.15 * float(m_al))
            strike_val = net_ret * prox_sum * mkt_support
            scored_mgr.append((round(strike_val, 4), float(cand_o["decimal_odds"]), m_al, m_nt, cand_o))

        scored_mgr.sort(key=lambda x: (x[0], x[1]), reverse=True)
        best_strike_val, _, m_align_delta, m_mkt_note, m_opt = scored_mgr[0]

        winner_side = "home" if hg > ag else ("away" if ag > hg else "draw")
        m_mk = str(m_opt.get("market_key") or "")
        m_sd = str(m_opt.get("selection_side") or "")
        m_ln = _f(m_opt.get("line"))

        if m_mk == "handicap" and m_sd == "draw":
            role_ko = f"정밀 {abs(hg - ag)}골차 핸디무 고배당 직격"
        elif m_mk == "handicap" and ((m_sd == "away" and (m_ln or 0.0) < 0) or (m_sd == "home" and (m_ln or 0.0) > 0)):
            role_ko = "정배 대승거품 역이용 플핸 승부처"
        elif m_mk == "handicap":
            role_ko = "다득점 깊은 마핸 직격" if abs(m_ln or 1.0) >= 2.0 else "완승 마핸 승부처"
        elif m_sd == "draw":
            role_ko = "공수상쇄 무승부 직격"
        elif board.get("board_fav") not in (winner_side, "neutral"):
            role_ko = "정배균열 역배 단통"
        else:
            role_ko = "단통 주력 승부처"

        # Transparent TOP 10 ordering combining domain superiority, Stage-4 market flow, and strike value
        conviction_val = round(float(net_domain_edge + m_align_delta) + best_strike_val, 2)

        mgr_reason = _clean_text([
            dom_cmp["summary_ko"],
            ground["trace_ko"],
            f"열린 전 선택지(일반·±핸디승무패) 대조 결과 예상 스코어 {exp_score_str} 최적 가치 타점 {m_opt['raw_pick']}({m_opt['decimal_odds']:.2f}배·{role_ko}) 정면 선택",
            m_mkt_note,
        ])

        mgr_candidate = {
            "match_id": mid,
            "fixture_id": fid,
            "home": home_nm,
            "away": away_nm,
            "league": league_nm,
            "match_time": mtime,
            "kickoff_ts": kts,
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "market_key": m_opt["market_key"],
            "raw_pick": m_opt["raw_pick"],
            "selection_side": m_opt["selection_side"],
            "line": m_opt.get("line"),
            "decimal_odds": m_opt["decimal_odds"],
            "score_grain": exp_score_str,
            "expected_score": exp_score_str,
            "conviction_score": conviction_val,
            "role_ko": role_ko,
            "triggers": badges,
            "stat_badge": stat_badge,
            "reason_ko": mgr_reason,
        }

    proto_rank_tuple = (len(p_step_hits), net_domain_edge + p_align_delta, aligned_cnt) if gate_state == "READY" else None

    return {
        "match_id": mid,
        "fixture_id": fid,
        "home": home_nm,
        "away": away_nm,
        "league": league_nm,
        "match_time": mtime,
        "kickoff_ts": kts,
        "home_logo": dos.get("home_logo"),
        "away_logo": dos.get("away_logo"),
        "lineup_badge": conf["meta"]["lineup_badge"],
        "gate_state": gate_state,
        "gate_reason": "전 마켓 개설 대기(1X2 우선 표출)" if gate_state == "T3H_1X2_ONLY" else "",
        "board": board,
        "synth": synth_block,
        "proto_pick": proto_pick,
        "manager_candidate": mgr_candidate,
        "_proto_rank_tuple": proto_rank_tuple,
    }


def _mark_from_score(sh: int, sa: int) -> str:
    return "승" if sh > sa else ("무" if sh == sa else "패")


def _order_toto_marks(marks: Sequence[str]) -> List[str]:
    order = {"승": 0, "무": 1, "패": 2}
    return sorted({m for m in marks if m in order}, key=lambda x: order[x])


def _build_toto14_slate(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Soccer Toto matches purely from causal Spear-vs-Shield scores (ZERO public `vote`)."""
    if not toto_matches:
        return []

    provisional: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[float, int, int, str]] = []

    for idx, tm in enumerate(toto_matches, start=1):
        if not isinstance(tm, dict):
            continue
        tid = str(tm.get("id") or "").strip()
        t_dos = (toto_dossiers.get(tid) if isinstance(toto_dossiers, dict) else None) or {}
        home_nm = str(tm.get("home") or t_dos.get("home_ko") or "홈팀").strip()
        away_nm = str(tm.get("away") or t_dos.get("away_ko") or "원정팀").strip()
        league_nm = str(tm.get("league") or t_dos.get("league_ko") or "축구").strip()

        ground = _derive_causal_ground_score(home_nm, away_nm, league_nm, t_dos)
        conf = ground["confrontation"]
        hr, ar = conf["home"], conf["away"]
        dom_cmp = ground["domain_comparison"]
        hev, aev = ground["home_eval"], ground["away_eval"]
        hg, ag = ground["hg"], ground["ag"]
        ch, ca = hev["center_goals"], aev["center_goals"]
        data_pending = bool(
            conf["meta"]["data_state"].upper() == "DATA_PENDING"
            or (not hr["identity_resolved"] and not ar["identity_resolved"])
        )

        if data_pending:
            provisional.append({
                **tm,
                "fixture_id": t_dos.get("fixture_id"),
                "home_logo": t_dos.get("home_logo"),
                "away_logo": t_dos.get("away_logo"),
                "lineup_badge": conf["meta"]["lineup_badge"],
                "primary_mark": None,
                "is_pillar": False,
                "swing_rank": 0,
                "candidate_multi_marks": [],
                "candidate_multi_label": "",
                "ticket_marks": [],
                "pick": None,
                "multi_pick_label": "",
                "expected_score": "-",
                "stat_badge": "데이터 수집 대기",
                "reason_ko": conf["meta"]["data_reason"] or "원시 경기 자료 수집 대기 중",
            })
            continue

        prim_mark = _mark_from_score(hg, ag)
        local_grid = _build_local_score_neighborhood(hg, ag, ch, ca, hev, aev)
        sec_mark: Optional[str] = None
        for sh, sa in local_grid[1:]:
            cand_m = _mark_from_score(sh, sa)
            if cand_m != prim_mark:
                sec_mark = cand_m
                break
        if sec_mark is None:
            sec_mark = "무" if prim_mark != "무" else ("승" if ch >= ca else "패")

        _, aligned_cnt, opp_cnt = _build_domain_badges(dom_cmp, hg, ag)
        raw_gap = round(abs(ch - ca), 4)
        net_edge_abs = abs(len(dom_cmp["home_edges"]) - len(dom_cmp["away_edges"]))
        swing_candidates.append((raw_gap, net_edge_abs, idx - 1, sec_mark))

        reason_ko = _clean_text([
            dom_cmp["summary_ko"],
            ground["trace_ko"],
            f"승무패 주력 {prim_mark} 직결",
        ])

        provisional.append({
            **tm,
            "fixture_id": t_dos.get("fixture_id"),
            "home_logo": t_dos.get("home_logo"),
            "away_logo": t_dos.get("away_logo"),
            "lineup_badge": conf["meta"]["lineup_badge"],
            "primary_mark": prim_mark,
            "is_pillar": True,
            "swing_rank": 0,
            "candidate_multi_marks": [prim_mark],
            "candidate_multi_label": prim_mark,
            "ticket_marks": [prim_mark],
            "pick": f"일반 {prim_mark}",
            "multi_pick_label": prim_mark,
            "expected_score": f"{hg}:{ag}",
            "stat_badge": f"예상 {hg}:{ag} · 항목 {aligned_cnt}대{opp_cnt}",
            "reason_ko": reason_ko,
        })

    swing_candidates.sort(key=lambda x: (x[0], x[1]))
    for srk, (_, _, row_idx, sec_m) in enumerate(swing_candidates[:3], start=1):
        row = provisional[row_idx]
        prim_m = str(row["primary_mark"])
        multi_marks = _order_toto_marks([prim_m, sec_m])
        multi_lbl = "+".join(multi_marks)
        row["is_pillar"] = False
        row["swing_rank"] = srk
        row["candidate_multi_marks"] = multi_marks
        row["candidate_multi_label"] = multi_lbl
        if srk <= 2:
            row["ticket_marks"] = multi_marks
            row["multi_pick_label"] = multi_lbl
        else:
            row["ticket_marks"] = [prim_m]
            row["multi_pick_label"] = prim_m

    return provisional


def analyze_full_round(
    proto_matches: Sequence[Dict[str, Any]],
    proto_dossiers: Dict[str, Dict[str, Any]],
    *,
    toto_matches: Optional[Sequence[Dict[str, Any]]] = None,
    toto_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Master entrypoint called by `collector.py` (`proto_results`, `proto_top3`, `owner_private_slate`, `toto14_slate`)."""
    p_dossiers = proto_dossiers if isinstance(proto_dossiers, dict) else {}
    t_dossiers = toto_dossiers if isinstance(toto_dossiers, dict) else {}

    proto_results: List[Dict[str, Any]] = []
    top3_pool: List[Tuple[Tuple[int, float, int], str]] = []
    mgr_pool: List[Dict[str, Any]] = []

    for pm in (proto_matches or []):
        if not isinstance(pm, dict):
            continue
        mid = str(pm.get("id") or "").strip()
        if not mid:
            continue
        dos = p_dossiers.get(mid) or {}
        res = _analyze_single_proto_match(mid, pm, dos, now_ts=now_ts)
        rk_tup = res.pop("_proto_rank_tuple", None)
        if rk_tup is not None and res.get("proto_pick"):
            top3_pool.append((rk_tup, mid))
        if isinstance(res.get("manager_candidate"), dict):
            mgr_pool.append(dict(res["manager_candidate"]))
        proto_results.append(res)

    top3_pool.sort(key=lambda x: x[0], reverse=True)
    proto_top3 = [
        {"match_id": mid_t3, "top_rank": idx_t3}
        for idx_t3, (_, mid_t3) in enumerate(top3_pool[:3], start=1)
    ]

    mgr_pool.sort(
        key=lambda m: (
            -float(m.get("conviction_score") or 0.0),
            -float(m.get("decimal_odds") or 0.0),
            int(m.get("kickoff_ts") or 0),
        )
    )
    owner_private_slate: List[Dict[str, Any]] = []
    for idx_m, m_item in enumerate(mgr_pool[:10], start=1):
        m_copy = dict(m_item)
        m_copy["owner_rank"] = idx_m
        m_copy["member_rank"] = idx_m
        owner_private_slate.append(m_copy)

    toto14_slate = _build_toto14_slate(toto_matches or [], t_dossiers)

    return {
        "engine_version": ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_private_slate,
        "toto14_slate": toto14_slate,
    }

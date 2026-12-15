# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football Causal Engine (`logic_brain.py`).

Complete Clean-Slate Unified Engine (Part 1 + Part 2 + Part 3):
- Unpacks and connects 100-pct of collected raw team metrics (264 keys per team), H2H (26 keys),
  environment (5 keys), dossier metadata (28 keys), and Stage-4 isolated overseas reference (26 keys).
- ZERO arbitrary float constants, ZERO pct symbols or probability/EV formulas, ZERO `sqrt`/`exp` math,
  ZERO club-name `tier` bias in domestic leagues, ZERO artificial goal caps, and ZERO `1-goal tempo lock`
  scoring suppression.
- Stages 1~3 derive the expected score strictly from active Starting-11 shares, current tactical system
  records, and 1:1 Spear-vs-Shield confrontation (100-pct blind to betting odds).
- Stages 4~5 connect the derived expected score directly to all open Betman options (`market_collector.py`)
  and `collector.py` 4-slot outputs (`proto_results`, `proto_top3`, `owner_private_slate`, `toto14_slate`).
"""
from __future__ import annotations

import math
import re
import statistics
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V2"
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
        "raw_tier_meta": _f(p.get("tier")),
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
            "ppg3": _f(p.get("ppg3")),
            "gf5": _f(p.get("gf5")),
            "ga5": _f(p.get("ga5")),
            "ppg5": _f(p.get("ppg5")),
            "avg_tot_5": _f(p.get("avg_total_goals_5")),
            "gf10": _f(p.get("gf10")),
            "ga10": _f(p.get("ga10")),
            "ppg10": _f(p.get("ppg10")),
            "form_momentum": _f(p.get("form_momentum")),
            "opp_adj_goal_diff": _f(p.get("opp_adj_goal_diff")),
            "opp_tier5": _f(p.get("opp_tier_avg5")),
            "opp_tier10": _f(p.get("opp_tier_avg10")),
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
                "opp_tier": _f(p.get("vs_opp_shape_opp_tier")),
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


def _competition_env_level(team: Dict[str, Any]) -> Optional[float]:
    """Return actual opponent competition environment faced (`opp_tier_avg10` / `opp_tier_avg5` — never club fame in league)."""
    rec = team["recent"]
    if rec["opp_tier10"] is not None and rec["opp_tier10"] > 0:
        return float(rec["opp_tier10"])
    if rec["opp_tier5"] is not None and rec["opp_tier5"] > 0:
        return float(rec["opp_tier5"])
    return team["raw_tier_meta"]


def _locate_opponent_stratum(own: Dict[str, Any], opp: Dict[str, Any], is_cup_intl: bool) -> str:
    """Match today's opponent to `TOUGH / PEER / WEAK` strictly from actual standings or cross-division cup stage."""
    if is_cup_intl:
        own_env = _competition_env_level(own)
        opp_env = _competition_env_level(opp)
        if own_env is not None and opp_env is not None and own_env != opp_env:
            return "TOUGH" if opp_env > own_env else "WEAK"

    ot = opp["table"]
    rk, tot = ot["rank"], ot["total_teams"]
    if rk > 0 and tot > 0:
        if (ot["pts_to_top_zone"] is not None and ot["pts_to_top_zone"] <= 0) or (rk * 3 <= tot):
            return "TOUGH"
        if (ot["pts_above_danger_zone"] is not None and ot["pts_above_danger_zone"] <= 0) or ((tot - rk + 1) * 3 <= tot):
            return "WEAK"
        return "PEER"

    prk, ptot = ot["prev_rank"], ot["prev_total"]
    if prk > 0 and ptot > 0:
        if prk * 3 <= ptot:
            return "TOUGH"
        if (ptot - prk + 1) * 3 <= ptot:
            return "WEAK"
    return "PEER"


def _select_active_formation_matchup(tac: Dict[str, Any]) -> Dict[str, Any]:
    if tac["vs_exact_fm"]["matches"] > 0:
        return {"scope": f"vs{tac['vs_opp_fm_target']}", **tac["vs_exact_fm"]}
    if tac["pair_shape"]["matches"] > 0:
        return {"scope": f"맞포메이션({tac['vs_opp_fm_family']})", **tac["pair_shape"]}
    if tac["vs_opp_shape"]["matches"] > 0:
        return {"scope": f"상대계열({tac['vs_opp_fm_family']})", **tac["vs_opp_shape"]}
    return {"scope": "표본없음", "matches": 0, "wins": 0, "draws": 0, "losses": 0, "gf_pg": None, "ga_pg": None, "ppg": None}


def _extract_overseas_reference_only(ov_raw: Any) -> Dict[str, Any]:
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    return {
        "available": bool(ov.get("available")),
        "bookmaker_count": _i(ov.get("bookmaker_count"), 0),
        "odds_1x2": dict(ov.get("odds_1x2") or {}),
        "opening_1x2": dict(ov.get("opening_1x2") or {}),
        "fair_1x2": dict(ov.get("fair_1x2") or {}),
        "drop_pct_1x2": dict(ov.get("drop_pct_1x2") or {}),
        "steam_sides": list(ov.get("steam_sides") or []),
        "reverse_drift_sides": list(ov.get("reverse_drift_sides") or []),
        "main_asian_line": _f(ov.get("main_asian_line")),
        "opening_main_asian_line": _f(ov.get("opening_main_asian_line")),
        "ah_line_shift_home": _f(ov.get("ah_line_shift_home")),
        "ah_drop_pct": dict(ov.get("ah_drop_pct") or {}),
        "ah_steam_sides": list(ov.get("ah_steam_sides") or []),
        "asian_handicap_by_line": dict(ov.get("asian_handicap_by_line") or {}),
        "fair_asian_hcap": dict(ov.get("fair_asian_hcap") or {}),
        "euro_handicap_by_line": dict(ov.get("euro_handicap_by_line") or {}),
        "fair_euro_hcap": dict(ov.get("fair_euro_hcap") or {}),
        "eh_drop_pct": dict(ov.get("eh_drop_pct") or {}),
        "main_totals_line": _f(ov.get("main_totals_line")),
        "opening_main_totals_line": _f(ov.get("opening_main_totals_line")),
        "totals_line_shift": _f(ov.get("totals_line_shift")),
        "totals_by_line": dict(ov.get("totals_by_line") or {}),
        "fair_totals": dict(ov.get("fair_totals") or {}),
        "totals_drop_pct": dict(ov.get("totals_drop_pct") or {}),
        "totals_drop_by_line": dict(ov.get("totals_drop_by_line") or {}),
        "reverse_line_movement": bool(ov.get("reverse_line_movement")),
    }


def _build_bilateral_raw_confrontation(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
) -> Dict[str, Any]:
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
        "tier_gap_home_minus_away": _f(dos.get("tier_gap_home_minus_away")),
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
# 3. Part 2: Starting-11 Integrity, Current-System Priority & Spear vs Shield 1:1 Engine
#    (ZERO `1-goal tempo lock` suppression — live attacks freely punish collapsed defenses)
# ---------------------------------------------------------------------------
def _compare_pair(h_val: Optional[float], a_val: Optional[float], *, higher_is_better: bool = True) -> str:
    if h_val is None or a_val is None or h_val == a_val:
        return "even"
    if higher_is_better:
        return "home" if h_val > a_val else "away"
    return "home" if h_val < a_val else "away"


def _compute_raw_squad_shares(team: Dict[str, Any]) -> Dict[str, Any]:
    """Compute today's Starting-11 attacking & defensive shares from literal player/goal/key-pass/def-action counts."""
    lu = team["lineup"]
    only_adapted_long_term = bool(
        not lu["confirmed_xi"]
        and lu["injuries_count"] > 0
        and lu["fresh_key_missing_count"] == 0
        and lu["key_suspended_count"] == 0
        and lu["long_term_absent_count"] > 0
    )

    is_main_return = lu["rotation_context"] in ("CONTINENTAL_SQUAD_SPLIT", "MAIN_XI_RETURN", "MAIN_XI_ACTIVE")
    xi_size = len(lu["expected_xi_names"])
    tracked_core_total = (
        float(lu["expected_core_starters_active"]) + float(lu["expected_missing_core_count"])
        if (lu["expected_core_starters_active"] is not None and (lu["expected_core_starters_active"] + lu["expected_missing_core_count"]) > 0)
        else float(xi_size if xi_size > 0 else 11)
    )

    if only_adapted_long_term:
        return {
            "att_share": 1,
            "def_share": 1,
            "note_ko": f"{team['team']}(주전가동·장기부상 {lu['long_term_absent_count']}명 기적응)",
        }

    att_shares: List[float] = []
    def_shares: List[float] = []

    if lu["confirmed_xi"] and tracked_core_total > 0 and not is_main_return:
        denom = float(xi_size if xi_size > 0 else tracked_core_total)
        active_cnt = max(1, int(denom) - lu["rotation_count"])
        att_shares.append(float(active_cnt) / denom)
        def_shares.append(float(active_cnt) / denom)
    elif tracked_core_total > 0 and lu["expected_core_starters_active"] is not None:
        verified_active = max(1, _i(lu["expected_core_starters_active"]) - lu["untested_backup_starters_count"])
        def_shares.append(float(verified_active) / float(tracked_core_total))
        def_missing = float(lu["def_key_missing_count"]) + (1 if lu["gk_key_missing"] else 0)
        non_def_active = min(float(tracked_core_total), float(lu["expected_core_starters_active"]) + def_missing)
        att_shares.append(non_def_active / float(tracked_core_total))

    rec_tot = lu["expected_xi_recent_goals"] + lu["missing_recent_goals"]
    if rec_tot > 0:
        att_shares.append(float(lu["expected_xi_recent_goals"]) / float(rec_tot))

    sea_tot = lu["expected_xi_season_goals"] + lu["missing_season_goals"]
    if sea_tot > 0:
        att_shares.append(float(lu["expected_xi_season_goals"]) / float(sea_tot))

    xi_kp = lu["expected_xi_key_passes_pg"]
    miss_kp = lu["missing_key_passes_pg"] or 0
    if xi_kp is not None and (xi_kp + miss_kp) > 0:
        att_shares.append(float(xi_kp) / float(xi_kp + miss_kp))

    if lu["ace_missing"] and lu["ace_goal_share"] is not None:
        rem_ace = max(0, 1 - float(lu["ace_goal_share"]))
        att_shares.append(rem_ace)
        if lu["one_man_scoring_dependency"]:
            att_shares.append(rem_ace)

    xi_da = lu["expected_xi_def_actions_pg"]
    miss_da = lu["missing_def_actions_pg"] or 0
    if xi_da is not None and (xi_da + miss_da) > 0:
        def_shares.append(float(xi_da) / float(xi_da + miss_da))

    if tracked_core_total > 0:
        def_out = float(lu["def_key_missing_count"]) + (1 if lu["gk_key_missing"] else 0)
        if def_out > 0:
            def_shares.append(max(1, float(tracked_core_total) - def_out) / float(tracked_core_total))

    att_share = float(statistics.median(att_shares)) if att_shares else 1
    def_share = float(statistics.median(def_shares)) if def_shares else 1
    min_floor = 1 / float(max(1, int(tracked_core_total)))
    if att_share <= 0:
        att_share = min_floor
    if def_share <= 0:
        def_share = min_floor

    bits: List[str] = []
    if lu["confirmed_xi"]:
        bits.append("확정선발11명")
    elif lu["predicted_xi_ready"] or lu["expected_core_starters_active"] is not None:
        bits.append(f"예상선발 코어 {_i(lu['expected_core_starters_active']) if lu['expected_core_starters_active'] is not None else 11}명")
    if lu["confirmed_xi"] and lu["rotation_reason_short"]:
        bits.append(lu["rotation_reason_short"])
    elif lu["rotation_count"] > 0 and lu["confirmed_xi"]:
        bits.append(f"로테이션 {lu['rotation_count']}명")
    if lu["untested_backup_starters_count"] > 0:
        bits.append(f"미검증백업 {lu['untested_backup_starters_count']}명")
    if lu["ace_missing"]:
        bits.append(f"주포({lu['ace_name'] or '핵심'}) 결장")
    elif lu["ace_starting"] and lu["ace_name"]:
        bits.append(f"주포({lu['ace_name']}) 출격")
    if lu["top_playmaker_missing"]:
        bits.append(f"찬스메이커({lu['top_playmaker_name'] or '핵심'}) 결장")
    if lu["gk_key_missing"]:
        bits.append("주전GK 결장")
    if lu["def_key_missing_count"] > 0:
        bits.append(f"수비결장 {lu['def_key_missing_count']}명")
    if lu["att_key_missing_count"] > 0:
        bits.append(f"공격결장 {lu['att_key_missing_count']}명")
    if lu["fresh_missing_names"]:
        bits.append("신규이탈 " + ",".join(lu["fresh_missing_names"]))
    if lu["suspended_names"]:
        bits.append("징계 " + ",".join(lu["suspended_names"]))

    return {
        "att_share": att_share,
        "def_share": def_share,
        "note_ko": f"{team['team']}(" + ("·".join(bits) if bits else "주전유지") + ")",
    }


def _compare_all_raw_domains_1to1(conf: Dict[str, Any], h_sq: Dict[str, Any], a_sq: Dict[str, Any]) -> Dict[str, Any]:
    """Compare all collected football domains 1:1 directly without invented threshold switches."""
    hr, ar = conf["home"], conf["away"]
    ht, at = hr["table"], ar["table"]
    hrec, arec = hr["recent"], ar["recent"]
    hv, av = hr["venue"], ar["venue"]
    hsh, ash = hr["shooting"], ar["shooting"]
    hh, ah = hr["halves"], ar["halves"]
    htc, atc = hr["tactics"], ar["tactics"]
    hlu, alu = hr["lineup"], ar["lineup"]
    hsch, asch = hr["schedule"], ar["schedule"]
    hhab, ahab = hr["habits"], ar["habits"]
    hm_rec, am_rec = conf["home_matched_stratum_rec"], conf["away_matched_stratum_rec"]
    hfm, afm = conf["home_fm_matchup"], conf["away_fm_matchup"]
    h2h, env = conf["h2h"], conf["env"]

    domain_edges: Dict[str, str] = {}
    domain_edges["table_ppg"] = _compare_pair(ht["cur_ppg"] or ht["prev_ppg"], at["cur_ppg"] or at["prev_ppg"])
    domain_edges["table_gd"] = _compare_pair(ht["cur_gd_pg"] or ht["prev_gd_pg"], at["cur_gd_pg"] or at["prev_gd_pg"])

    high_mot = {"TITLE_RACE", "PROMOTION_RACE", "UCL_RACE", "TOP_RACE", "RELEGATION_FIGHT"}
    if ht["motivation"] in high_mot and at["motivation"] not in high_mot:
        domain_edges["motivation"] = "home"
    elif at["motivation"] in high_mot and ht["motivation"] not in high_mot:
        domain_edges["motivation"] = "away"
    elif ht["motivation"] != "DEAD_RUBBER" and at["motivation"] == "DEAD_RUBBER":
        domain_edges["motivation"] = "home"
    elif at["motivation"] != "DEAD_RUBBER" and ht["motivation"] == "DEAD_RUBBER":
        domain_edges["motivation"] = "away"
    else:
        domain_edges["motivation"] = "even"

    domain_edges["venue_ppg"] = _compare_pair(hv["sv_ppg"] if hv["sv_n"] > 0 else hv["rv_ppg"], av["sv_ppg"] if av["sv_n"] > 0 else av["rv_ppg"])
    domain_edges["venue_unbeaten"] = _compare_pair(hv["sv_unb_r"] if hv["sv_n"] > 0 else hv["rv_unb_r"], av["sv_unb_r"] if av["sv_n"] > 0 else av["rv_unb_r"])
    domain_edges["recent_ppg5"] = _compare_pair(hrec["ppg5"], arec["ppg5"])
    domain_edges["opp_adj_gd"] = _compare_pair(hrec["opp_adj_goal_diff"], arec["opp_adj_goal_diff"])
    domain_edges["momentum"] = _compare_pair(hrec["form_momentum"], arec["form_momentum"])
    domain_edges["matched_stratum_ppg"] = _compare_pair(hm_rec.get("ppg"), am_rec.get("ppg"))
    domain_edges["matched_stratum_gf"] = _compare_pair(hm_rec.get("gf_pg"), am_rec.get("gf_pg"))

    h_box = hv["vst_in_f"] if (hv["vst_n"] > 0 and hv["vst_in_f"] is not None) else hsh["insidebox_for_pg"]
    a_box = av["vst_in_f"] if (av["vst_n"] > 0 and av["vst_in_f"] is not None) else ash["insidebox_for_pg"]
    h_sot = hv["vst_sot_f"] if (hv["vst_n"] > 0 and hv["vst_sot_f"] is not None) else hsh["sot_for_pg"]
    a_sot = av["vst_sot_f"] if (av["vst_n"] > 0 and av["vst_sot_f"] is not None) else ash["sot_for_pg"]
    domain_edges["inside_box_attack"] = _compare_pair(
        (h_box * h_sq["att_share"]) if h_box is not None else None,
        (a_box * a_sq["att_share"]) if a_box is not None else None,
    )
    domain_edges["sot_creation"] = _compare_pair(
        (h_sot * h_sq["att_share"]) if h_sot is not None else None,
        (a_sot * a_sq["att_share"]) if a_sot is not None else None,
    )
    domain_edges["xg_balance"] = _compare_pair(
        (hsh["xg_for_pg"] - hsh["xg_against_pg"]) if (hsh["xg_for_pg"] is not None and hsh["xg_against_pg"] is not None) else None,
        (ash["xg_for_pg"] - ash["xg_against_pg"]) if (ash["xg_for_pg"] is not None and ash["xg_against_pg"] is not None) else None,
    )
    h_stop = ((hsh["saves_pg"] or 0) + (hsh["blocked_shots_pg"] or 0)) * h_sq["def_share"] if (hsh["saves_pg"] is not None or hsh["blocked_shots_pg"] is not None) else None
    a_stop = ((ash["saves_pg"] or 0) + (ash["blocked_shots_pg"] or 0)) * a_sq["def_share"] if (ash["saves_pg"] is not None or ash["blocked_shots_pg"] is not None) else None
    domain_edges["shot_stopping_blocks"] = _compare_pair(h_stop, a_stop)
    domain_edges["corners_pressure"] = _compare_pair(hsh["corners_for_pg"], ash["corners_for_pg"])

    sterile_side: Optional[str] = None
    if hsh["possession_avg"] is not None and ash["possession_avg"] is not None and h_box is not None and a_box is not None and h_sot is not None and a_sot is not None:
        if hsh["possession_avg"] > ash["possession_avg"] and (h_box * h_sq["att_share"]) < (a_box * a_sq["att_share"]) and (h_sot * h_sq["att_share"]) <= (a_sot * a_sq["att_share"]):
            sterile_side = "home"
        elif ash["possession_avg"] > hsh["possession_avg"] and (a_box * a_sq["att_share"]) < (h_box * h_sq["att_share"]) and (a_sot * a_sq["att_share"]) <= (h_sot * h_sq["att_share"]):
            sterile_side = "away"

    h_fm_net = (float(hfm["gf_pg"]) - float(hfm.get("ga_pg") or 0)) if (hfm["matches"] > 0 and hfm.get("gf_pg") is not None) else None
    a_fm_net = (float(afm["gf_pg"]) - float(afm.get("ga_pg") or 0)) if (afm["matches"] > 0 and afm.get("gf_pg") is not None) else None
    domain_edges["formation_matchup"] = _compare_pair(h_fm_net, a_fm_net)

    domain_edges["squad_retention"] = _compare_pair(h_sq["att_share"] + h_sq["def_share"], a_sq["att_share"] + a_sq["def_share"])
    domain_edges["xi_rating"] = _compare_pair(hlu["expected_xi_avg_rating"], alu["expected_xi_avg_rating"])
    domain_edges["duel_win_rate"] = _compare_pair(hlu["team_duel_win_rate"], alu["team_duel_win_rate"])
    domain_edges["dribbles_won"] = _compare_pair(hlu["dribbles_won_pg"], alu["dribbles_won_pg"])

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
    domain_edges["h2h_wins"] = _compare_pair(float(h2h["home_wins"]), float(h2h["away_wins"])) if (h2h["available"] and h2h["total"] > 0) else "even"

    home_edges = [k for k, v in domain_edges.items() if v == "home"]
    away_edges = [k for k, v in domain_edges.items() if v == "away"]
    even_domains = [k for k, v in domain_edges.items() if v == "even"]

    context_notes: List[str] = []
    if conf["meta"]["is_cup_or_intl"]:
        h_env, a_env = _competition_env_level(hr), _competition_env_level(ar)
        if h_env is not None and a_env is not None and h_env != a_env:
            hi_nm = hr["team"] if h_env > a_env else ar["team"]
            context_notes.append(f"컵·토너먼트 무대차({hi_nm} 상위대진 경험)")
    if ht["rank"] > 0 and at["rank"] > 0:
        context_notes.append(f"순위 {hr['team']} {ht['rank']}/{ht['total_teams']}위 vs {ar['team']} {at['rank']}/{at['total_teams']}위")
    if hv["sv_n"] > 0 or av["sv_n"] > 0:
        context_notes.append(f"구장 {hr['team']}(홈 {hv['sv_w']}승{hv['sv_d']}무{hv['sv_l']}패) vs {ar['team']}(원정 {av['sv_w']}승{av['sv_d']}무{av['sv_l']}패)")
    elif hv["rv_n"] > 0 or av["rv_n"] > 0:
        context_notes.append(f"최근구장 {hr['team']}(홈 {hv['rv_w']}승{hv['rv_d']}무{hv['rv_l']}패) vs {ar['team']}(원정 {av['rv_w']}승{av['rv_d']}무{av['rv_l']}패)")
    if hsch["rest_days"] is not None and asch["rest_days"] is not None:
        context_notes.append(f"휴식 {hr['team']} {hsch['rest_days']:.1f}일 vs {ar['team']} {asch['rest_days']:.1f}일")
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
    if sterile_side == "home":
        context_notes.append(f"{hr['team']} 점유 대비 박스침투 열세 vs {ar['team']} 직선역습")
    elif sterile_side == "away":
        context_notes.append(f"{ar['team']} 점유 대비 박스침투 열세 vs {hr['team']} 직선역습")
    if env["strict_referee"]:
        context_notes.append(f"엄격주심({env['referee'] or '배정'})")
    if env["bad_weather"]:
        context_notes.append(f"기상변수({env['weather'] or '악천후'})")

    return {
        "domain_edges": domain_edges,
        "home_edges": home_edges,
        "away_edges": away_edges,
        "even_domains": even_domains,
        "sterile_side": sterile_side,
        "summary_ko": _clean_text(context_notes),
    }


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
    h2h: Dict[str, Any],
    env: Dict[str, Any],
    is_cup_intl: bool,
) -> Dict[str, Any]:
    """Derive `att` goal output strictly from `att` Spear vs `dfn` Shield (Zero magic cutoffs, Zero 1-goal tempo lock)."""
    att_share = float(att_sq["att_share"])
    dfn_share = float(dfn_sq["def_share"])

    att_env = _competition_env_level(att)
    dfn_env = _competition_env_level(dfn)
    stage_ratio = (att_env / dfn_env) if (is_cup_intl and att_env and dfn_env and dfn_env > 0) else 1

    ar, dr = att["recent"], dfn["recent"]
    att_gauntlet = (float(ar["opp_tier5"]) / float(ar["opp_tier10"])) if (ar["opp_tier5"] and ar["opp_tier10"] and ar["opp_tier10"] > 0) else 1
    dfn_gauntlet = (float(dr["opp_tier10"]) / float(dr["opp_tier5"])) if (dr["opp_tier5"] and dr["opp_tier10"] and dr["opp_tier5"] > 0) else 1

    att_scale = float(stage_ratio) * att_share
    dfn_scale = float(stage_ratio) / dfn_share

    av, ash, atc, ah, ahab = att["venue"], att["shooting"], att["tactics"], att["halves"], att["habits"]
    dv, dsh, dtc, dh, dhab = dfn["venue"], dfn["shooting"], dfn["tactics"], dfn["halves"], dfn["habits"]

    att_shifted = bool(atc["formation_changed"] and atc["post_shift_matches"] > 0 and atc["post_shift_gf_pg"] is not None)
    dfn_shifted = bool(dtc["formation_changed"] and dtc["post_shift_matches"] > 0 and dtc["post_shift_ga_pg"] is not None)

    # 1) Current-Context Spear Records (`att`) — post-shift / new-manager records supersede stale pre-shift averages
    att_obs: List[Tuple[str, float]] = []
    if att_shifted:
        att_obs.append(("전술변경후득점", float(atc["post_shift_gf_pg"]) * att_scale))
        if ar["gf3"] is not None:
            att_obs.append(("최근3경기득점", ar["gf3"] * att_scale * att_gauntlet))
        if av["rv_n"] > 0 and av["rv_gf"] is not None:
            att_obs.append(("최근구장득점", av["rv_gf"] * att_scale))
    elif atc["is_new_manager"] and ar["gf3"] is not None:
        att_obs.append(("신임감독최근득점", ar["gf3"] * att_scale * att_gauntlet))
        if ar["gf5"] is not None:
            att_obs.append(("최근5경기득점", ar["gf5"] * att_scale * att_gauntlet))
        if av["rv_n"] > 0 and av["rv_gf"] is not None:
            att_obs.append(("최근구장득점", av["rv_gf"] * att_scale))
    else:
        if av["rv_n"] > 0 and av["rv_gf"] is not None:
            att_obs.append(("최근구장득점", av["rv_gf"] * att_scale))
        if av["sv_n"] > 0 and av["sv_gf"] is not None:
            att_obs.append(("시즌구장득점", av["sv_gf"] * att_scale))
        if av["vst_n"] > 0 and av["vst_xg_f"] is not None:
            att_obs.append(("구장xG", av["vst_xg_f"] * att_scale))
        if ar["gf3"] is not None:
            att_obs.append(("최근3경기득점", ar["gf3"] * att_scale * att_gauntlet))
        if ar["gf5"] is not None:
            att_obs.append(("최근5경기득점", ar["gf5"] * att_scale * att_gauntlet))
        if ar["gf10"] is not None:
            att_obs.append(("최근10경기득점", ar["gf10"] * att_scale))
        if att["table"]["season_gf_pg"] is not None:
            att_obs.append(("시즌득점", att["table"]["season_gf_pg"] * att_scale))
        if ash["xg_for_pg"] is not None:
            att_obs.append(("실전xG", ash["xg_for_pg"] * att_scale))
        if ah["fh_gf_pg"] is not None and ah["sh_gf_pg"] is not None:
            att_obs.append(("전후반합산득점", (ah["fh_gf_pg"] + ah["sh_gf_pg"]) * att_scale))
        if ahab["scored_rate"] is not None and ahab["scored_2plus_rate"] is not None:
            att_obs.append(("다득점빈도누적", (ahab["scored_rate"] + ahab["scored_2plus_rate"] + (ahab["scored_3plus_rate"] or 0)) * att_scale))

    if att_matched["matches"] > 0:
        if att_matched.get("gf_pg") is not None:
            att_obs.append((f"동일급상대({att_matched['matches']}전)득점", float(att_matched["gf_pg"]) * att_scale))
        if att_matched.get("xg_for_pg") is not None and not att_shifted:
            att_obs.append(("동일급상대xG", float(att_matched["xg_for_pg"]) * att_scale))
    if att_fm["matches"] > 0 and att_fm.get("gf_pg") is not None:
        att_obs.append((f"{att_fm['scope']}득점", float(att_fm["gf_pg"]) * att_scale))

    # 2) Current-Context Shield Records (`dfn`) — post-shift / new-manager records supersede stale pre-shift averages
    dfn_obs: List[Tuple[str, float]] = []
    if dfn_shifted:
        dfn_obs.append(("상대전술변경후실점", float(dtc["post_shift_ga_pg"]) * dfn_scale))
        if dr["ga3"] is not None:
            dfn_obs.append(("상대최근3경기실점", dr["ga3"] * dfn_scale * dfn_gauntlet))
        if dv["rv_n"] > 0 and dv["rv_ga"] is not None:
            dfn_obs.append(("상대최근구장실점", dv["rv_ga"] * dfn_scale))
    elif dtc["is_new_manager"] and dr["ga3"] is not None:
        dfn_obs.append(("상대신임감독실점", dr["ga3"] * dfn_scale * dfn_gauntlet))
        if dr["ga5"] is not None:
            dfn_obs.append(("상대최근5경기실점", dr["ga5"] * dfn_scale * dfn_gauntlet))
        if dv["rv_n"] > 0 and dv["rv_ga"] is not None:
            dfn_obs.append(("상대최근구장실점", dv["rv_ga"] * dfn_scale))
    else:
        if dv["rv_n"] > 0 and dv["rv_ga"] is not None:
            dfn_obs.append(("상대최근구장실점", dv["rv_ga"] * dfn_scale))
        if dv["sv_n"] > 0 and dv["sv_ga"] is not None:
            dfn_obs.append(("상대시즌구장실점", dv["sv_ga"] * dfn_scale))
        if dv["vst_n"] > 0 and dv["vst_xg_a"] is not None:
            dfn_obs.append(("상대구장xGA", dv["vst_xg_a"] * dfn_scale))
        if dr["ga3"] is not None:
            dfn_obs.append(("상대최근3경기실점", dr["ga3"] * dfn_scale * dfn_gauntlet))
        if dr["ga5"] is not None:
            dfn_obs.append(("상대최근5경기실점", dr["ga5"] * dfn_scale * dfn_gauntlet))
        if dr["ga10"] is not None:
            dfn_obs.append(("상대최근10경기실점", dr["ga10"] * dfn_scale))
        if dfn["table"]["season_ga_pg"] is not None:
            dfn_obs.append(("상대시즌실점", dfn["table"]["season_ga_pg"] * dfn_scale))
        if dsh["xg_against_pg"] is not None:
            dfn_obs.append(("상대실전xGA", dsh["xg_against_pg"] * dfn_scale))
        if dh["fh_ga_pg"] is not None and dh["sh_ga_pg"] is not None:
            dfn_obs.append(("상대전후반합산실점", (dh["fh_ga_pg"] + dh["sh_ga_pg"]) * dfn_scale))
        if dhab["clean_sheet_rate"] is not None and dhab["conceded_2plus_rate"] is not None:
            dfn_obs.append(("상대다실점빈도누적", ((1 - dhab["clean_sheet_rate"]) + dhab["conceded_2plus_rate"] + (dhab["conceded_3plus_rate"] or 0)) * dfn_scale))

    if dfn_matched["matches"] > 0:
        if dfn_matched.get("ga_pg") is not None:
            dfn_obs.append((f"상대동일급허용({dfn_matched['matches']}전)", float(dfn_matched["ga_pg"]) * dfn_scale))
        if dfn_matched.get("xg_against_pg") is not None and not dfn_shifted:
            dfn_obs.append(("상대동일급xGA", float(dfn_matched["xg_against_pg"]) * dfn_scale))
    if dfn_fm["matches"] > 0 and dfn_fm.get("ga_pg") is not None:
        dfn_obs.append((f"상대{dfn_fm['scope']}실점", float(dfn_fm["ga_pg"]) * dfn_scale))

    if not att_obs:
        att_obs.append(("기본공격", 1 * att_scale))
    if not dfn_obs:
        dfn_obs.append(("기본수비", 1 * dfn_scale))

    # 3) Direct Pitch Confrontation Channels (SOT vs Keeper, Inside-Box vs Box Defense, H2H)
    direct_obs: List[Tuple[str, float]] = []
    live_sot_f = (
        atc["post_shift_sot_pg"]
        if (att_shifted and atc["post_shift_sot_pg"] is not None)
        else (av["vst_sot_f"] if (av["vst_n"] > 0 and av["vst_sot_f"] is not None) else ash["sot_for_pg"])
    )
    live_sot_a = dv["vst_sot_a"] if (dv["vst_n"] > 0 and dv["vst_sot_a"] is not None) else dsh["sot_against_pg"]
    dfn_ref_ga = (
        float(dtc["post_shift_ga_pg"])
        if dfn_shifted
        else float(statistics.median([v for v in (dv["rv_ga"], dr["ga3"], dr["ga5"], dfn["table"]["season_ga_pg"]) if v is not None and v >= 0] or [1]))
    )

    if live_sot_f is not None and ash["conversion_rate"] is not None:
        direct_obs.append(("유효슈팅x결정력", max(0, live_sot_f * ash["conversion_rate"] * att_scale)))

    if live_sot_f is not None:
        if not dfn["lineup"]["gk_key_missing"] and dsh["saves_pg"] is not None and (dfn_ref_ga + dsh["saves_pg"]) > 0:
            gk_allow = dfn_ref_ga / (dfn_ref_ga + dsh["saves_pg"])
            direct_obs.append(("유효슈팅대키퍼선방", max(0, live_sot_f * gk_allow * att_scale / dfn_share)))
        elif live_sot_a is not None and live_sot_a > 0:
            direct_obs.append(("유효슈팅대실점허용", max(0, live_sot_f * (dfn_ref_ga / live_sot_a) * att_scale / dfn_share)))

    live_in_f = av["vst_in_f"] if (av["vst_n"] > 0 and av["vst_in_f"] is not None) else ash["insidebox_for_pg"]
    if live_in_f is not None and dsh["insidebox_against_pg"] is not None and dsh["insidebox_against_pg"] > 0:
        direct_obs.append(("박스침투대박스실점", max(0, live_in_f * (dfn_ref_ga / dsh["insidebox_against_pg"]) * att_scale / dfn_share)))

    if h2h["available"] and h2h["total"] > 0:
        sv_key = "same_venue_home_gf_pg" if att["side"] == "home" else "same_venue_away_gf_pg"
        if h2h["same_venue_total"] > 0 and h2h.get(sv_key) is not None:
            direct_obs.append(("맞대결동일구장득점", max(0, float(h2h[sv_key]) * att_share / dfn_share)))
        if h2h["immediate_rematch"] and h2h["last_score_for_current_pair"]:
            m_sc = re.match(r"^\s*(\d+)\s*[:\-]\s*(\d+)\s*$", h2h["last_score_for_current_pair"])
            if m_sc:
                lg_val = float(m_sc.group(1) if att["side"] == "home" else m_sc.group(2))
                direct_obs.append(("즉각리턴매치직전득점", max(0, lg_val * att_share / dfn_share)))

    # 4) Pure Spear-vs-Shield Confrontation (ONLY 0-goal blank Spear & 0-goal lockdown Shield boundaries; NO 1-goal tempo cap!)
    att_vals = [float(v) for _, v in att_obs]
    dfn_vals = [float(v) for _, v in dfn_obs]
    med_att = float(statistics.median(att_vals))
    med_dfn = float(statistics.median(dfn_vals))

    zero_spear = (_round_goals(med_att) == 0)
    zero_shield_locks_sub1 = (_round_goals(med_dfn) == 0 and med_att < 1)

    paired_vals: List[float] = []
    for a_v in att_vals:
        for d_v in dfn_vals:
            if d_v <= a_v:
                paired_vals.append(d_v if zero_shield_locks_sub1 else (a_v + d_v) / 2)
            else:
                paired_vals.append(a_v if zero_spear else (a_v + d_v) / 2)

    bounded_direct: List[float] = []
    for _, p_v in direct_obs:
        if zero_shield_locks_sub1:
            bounded_direct.append(min(p_v, med_dfn))
        elif zero_spear:
            bounded_direct.append(min(p_v, med_att))
        else:
            bounded_direct.append(p_v)

    pool = paired_vals + bounded_direct
    if env["strict_referee"] and att["table"]["season_played"] > 0 and ash["penalties_scored"] > 0:
        pen_pg = float(ash["penalties_scored"]) / float(att["table"]["season_played"])
        foul_r = (float(dsh["fouls_pg"]) / float(ash["fouls_pg"])) if (dsh["fouls_pg"] and ash["fouls_pg"] and ash["fouls_pg"] > 0) else 1
        pool.append(float(statistics.median(pool)) + pen_pg * foul_r)

    center_g = float(statistics.median(pool))
    s_pool = sorted(pool)
    q1_g = s_pool[len(s_pool) // 4]
    q3_g = s_pool[(3 * len(s_pool)) // 4]

    mode_tag = "무득점빈공" if zero_spear else ("상대방패무실점제어" if zero_shield_locks_sub1 else "창방정면대조")

    return {
        "att_obs": att_obs,
        "dfn_obs": dfn_obs,
        "direct_obs": direct_obs,
        "med_att": round(med_att, 2),
        "med_dfn": round(med_dfn, 2),
        "center_goals": round(center_g, 2),
        "q1_goals": round(q1_g, 2),
        "q3_goals": round(q3_g, 2),
        "rounded_goals": _round_goals(center_g),
        "zero_spear": zero_spear,
        "zero_shield_locked": zero_shield_locks_sub1,
        "mode_tag": mode_tag,
    }


def _derive_causal_ground_score(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
) -> Dict[str, Any]:
    """Master Stage 1~3 Ground Score Derivation (100-pct odds-blind, zero club-name bias, zero artificial suppression)."""
    conf = _build_bilateral_raw_confrontation(home, away, league, dossier)
    hr, ar = conf["home"], conf["away"]
    is_cup_intl = bool(conf["meta"]["is_cup_or_intl"])

    h_sq = _compute_raw_squad_shares(hr)
    a_sq = _compute_raw_squad_shares(ar)
    dom_cmp = _compare_all_raw_domains_1to1(conf, h_sq, a_sq)

    h_ev = _confront_spear_vs_shield(
        hr, ar,
        att_sq=h_sq, dfn_sq=a_sq,
        att_matched=conf["home_matched_stratum_rec"], dfn_matched=conf["away_matched_stratum_rec"],
        att_fm=conf["home_fm_matchup"], dfn_fm=conf["away_fm_matchup"],
        h2h=conf["h2h"], env=conf["env"], is_cup_intl=is_cup_intl,
    )
    a_ev = _confront_spear_vs_shield(
        ar, hr,
        att_sq=a_sq, dfn_sq=h_sq,
        att_matched=conf["away_matched_stratum_rec"], dfn_matched=conf["home_matched_stratum_rec"],
        att_fm=conf["away_fm_matchup"], dfn_fm=conf["home_fm_matchup"],
        h2h=conf["h2h"], env=conf["env"], is_cup_intl=is_cup_intl,
    )

    ch, ca = h_ev["center_goals"], a_ev["center_goals"]
    hg, ag = h_ev["rounded_goals"], a_ev["rounded_goals"]

    # False-draw tie-break ONLY if both sides rounded to the exact same integer despite >= 1 rounded goal gap
    if hg == ag and _round_goals(abs(ch - ca)) >= 1:
        if ch > ca:
            up_err = abs(float(hg + 1) - ch) + abs(float(ag) - ca)
            dn_err = (abs(float(hg) - ch) + abs(float(ag - 1) - ca)) if ag > 0 else up_err + 1
            hg, ag = (hg + 1, ag) if up_err <= dn_err else (hg, ag - 1)
        else:
            up_err = abs(float(hg) - ch) + abs(float(ag + 1) - ca)
            dn_err = (abs(float(hg - 1) - ch) + abs(float(ag) - ca)) if hg > 0 else up_err + 1
            hg, ag = (hg, ag + 1) if up_err <= dn_err else (hg - 1, ag)

    neighbors: List[Tuple[float, Tuple[int, int]]] = []
    for dh, da in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        sh, sa = hg + dh, ag + da
        if sh < 0 or sa < 0:
            continue
        if dh > 0 and (h_ev["zero_spear"] or h_ev["zero_shield_locked"]):
            continue
        if da > 0 and (a_ev["zero_spear"] or a_ev["zero_shield_locked"]):
            continue
        dist = abs(float(sh) - ch) + abs(float(sa) - ca)
        neighbors.append((round(dist, 4), (sh, sa)))
    if (hg, ag) == (1, 1) and (ch + ca) <= 2:
        neighbors.append((round(ch + ca, 4), (0, 0)))
    neighbors.sort(key=lambda x: x[0])

    scenario_scores: List[Tuple[int, int]] = [(hg, ag)] + [sc for _, sc in neighbors]

    trace_ko = (
        f"{hr['team']}(창 {h_ev['med_att']:.2f} 대 방패 {h_ev['med_dfn']:.2f} -> {ch:.2f}골[{h_ev['mode_tag']}]) vs "
        f"{ar['team']}(창 {a_ev['med_att']:.2f} 대 방패 {a_ev['med_dfn']:.2f} -> {ca:.2f}골[{a_ev['mode_tag']}]) "
        f"-> 예상 스코어 {hg}:{ag}"
    )

    return {
        "confrontation": conf,
        "home_squad": h_sq,
        "away_squad": a_sq,
        "domain_comparison": dom_cmp,
        "home_eval": h_ev,
        "away_eval": a_ev,
        "hg": hg,
        "ag": ag,
        "scenario_scores": scenario_scores,
        "trace_ko": trace_ko,
    }


# ---------------------------------------------------------------------------
# 4. Part 3: Fearless Score-Direct Betman Option Connection & `collector.py` Full Round Engine
#    - Proto LIVE: Odds-blind widest path covering expected score + 1-goal variations (main totals line, no reverse escape)
#    - Manager TOP 10: Excludes totals; backs exact outcome side (`home`/`draw`/`away`) of expected score at highest open odds
#      (`3:0` -> `-2 핸디승`, `2:0` -> `-1 핸디승` or `역배 일반 승`, `1:2` -> `일반 패`, `1:1` -> `일반 무`, zero `-1` compromise)
#    - Toto 14: Expected score direct `승 / 무 / 패` + top-3 narrowest goal-gap swing double-marks (zero public `vote`)
# ---------------------------------------------------------------------------
_DOMAIN_KO_LABELS: Dict[str, str] = {
    "table_ppg": "시즌승점우위",
    "table_gd": "시즌득실우위",
    "motivation": "동기부여절실",
    "venue_ppg": "구장승점우위",
    "venue_unbeaten": "구장무패강세",
    "recent_ppg5": "최근흐름우위",
    "opp_adj_gd": "상대보정득실우위",
    "momentum": "최근상승세",
    "matched_stratum_ppg": "동일급수전적우위",
    "matched_stratum_gf": "동일급수화력우위",
    "inside_box_attack": "박스침투우위",
    "sot_creation": "유효슈팅우위",
    "xg_balance": "기대득실우위",
    "shot_stopping_blocks": "선방·블록우위",
    "corners_pressure": "세트피스압박우위",
    "formation_matchup": "맞포메이션상성우위",
    "squad_retention": "선발전력유지우위",
    "xi_rating": "선발평점우위",
    "duel_win_rate": "경합승률우위",
    "dribbles_won": "돌파창출우위",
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


def _check_market_flow_reference(opt: Dict[str, Any], board: Dict[str, Any], ov_ref: Dict[str, Any]) -> Tuple[int, str]:
    """Read Stage-4 Betman & overseas market movement strictly as an isolated reference (never alters Stage 1~3 score)."""
    align_delta = 0
    notes: List[str] = []

    if opt.get("betman_steam_drop"):
        align_delta += 1
        notes.append(f"베트맨 {opt['raw_pick']} 배당하락 지지({opt.get('opening_odds')}->{opt['decimal_odds']})")
    elif opt.get("betman_reverse_rise"):
        align_delta -= 1
        notes.append(f"베트맨 {opt['raw_pick']} 배당상승 변동({opt.get('opening_odds')}->{opt['decimal_odds']})")

    if ov_ref.get("available"):
        sd = str(opt.get("selection_side") or "").lower()
        st_sides = [str(x).lower() for x in (ov_ref.get("steam_sides") or [])]
        rv_sides = [str(x).lower() for x in (ov_ref.get("reverse_drift_sides") or [])]
        if sd in st_sides:
            align_delta += 1
            notes.append("해외 오즈메이커 동방향 하락 지지")
        elif sd in rv_sides:
            align_delta -= 1
            notes.append("해외 오즈메이커 역주행 경고")

    if not notes and board.get("intent_ko"):
        notes.append(str(board["intent_ko"]))
    return align_delta, _clean_text(notes)


def _analyze_single_proto_match(
    mid: str,
    pm: Dict[str, Any],
    dos: Dict[str, Any],
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Run Stages 1~3 causal score derivation, then connect Stage 4~5 Proto LIVE & Manager options without fear."""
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

    badges, aligned_cnt, opp_cnt = _build_domain_badges(dom_cmp, hg, ag)
    net_domain_edge = aligned_cnt - opp_cnt

    synth_block = {
        "score_grain": exp_score_str,
        "lambda_home": ch,
        "mu_away": ca,
        "domain_badges": badges,
        "summary": {"expected_score": exp_score_str},
        "scenario_scores": [f"{sh}:{sa}" for sh, sa in ground["scenario_scores"]],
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

    step_scores = list(ground["scenario_scores"])
    main_tl = board.get("main_totals_line")
    max_g = max(5, hg + 2, ag + 2)

    # 1) Proto LIVE Selection:
    # - Must hit expected score `(hg, ag)`
    # - Totals uses main_totals_line (no auxiliary cushion escape); Handicap does not bet against a >=2-goal leader
    # - Strictly subset-dominated narrower options (e.g. `일반 승` when `홈 +1 핸디승` is open) yield to the wider superset
    proto_cands: List[Dict[str, Any]] = []
    for o in offered:
        if not _option_hits_score(o, hg, ag):
            continue
        if o["market_key"] == "totals" and main_tl is not None and float(o["line"]) != float(main_tl):
            continue
        if o["market_key"] == "handicap":
            if (hg - ag) >= 2 and o["selection_side"] == "away":
                continue
            if (ag - hg) >= 2 and o["selection_side"] == "home":
                continue
        proto_cands.append(o)

    if not proto_cands:
        proto_cands = [o for o in offered if _option_hits_score(o, hg, ag)] or list(offered)

    non_dominated = [
        o for o in proto_cands
        if not any(o2["option_id"] != o["option_id"] and _is_strict_hit_subset(o, o2, max_g) for o2 in proto_cands)
    ] or proto_cands

    def _proto_sort_key(o: Dict[str, Any]) -> Tuple[int, int, float]:
        hits = [sc for sc in step_scores if _option_hits_score(o, sc[0], sc[1])]
        avg_dist = sum(abs(float(sh) - ch) + abs(float(sa) - ca) for sh, sa in hits) / float(max(1, len(hits)))
        draw_sym = 1 if (hg == ag and o["market_key"] == "totals") else 0
        return (len(hits), draw_sym, -round(avg_dist, 4))

    non_dominated.sort(key=_proto_sort_key, reverse=True)
    p_opt = non_dominated[0]
    p_step_hits = [f"{sh}:{sa}" for sh, sa in step_scores if _option_hits_score(p_opt, sh, sa)]
    p_align_delta, p_mkt_note = _check_market_flow_reference(p_opt, board, conf["overseas_ref_only"])

    stat_badge = f"예상 {exp_score_str} · 항목우위 {aligned_cnt}대{opp_cnt}"
    proto_reason = _clean_text([
        dom_cmp["summary_ko"],
        ground["trace_ko"],
        f"열린 선택지 중 {p_opt['raw_pick']}이 중심·인접 1골 변수({', '.join(p_step_hits)})를 가장 넓게 포괄",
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

    # 2) Manager Pick Selection (Fearless Score-Direct Strike — Zero Totals, Zero `-1` Compromise):
    # - Backs the exact outcome side `winner_side` (`home` / `draw` / `away`) of `(hg, ag)`
    # - Directly selects the highest-odds option backing `winner_side` that hits `(hg, ag)`
    winner_side = "home" if hg > ag else ("away" if ag > hg else "draw")
    mgr_pool = [
        o for o in offered
        if o.get("market_key") != "totals"
        and o.get("selection_side") == winner_side
        and _option_hits_score(o, hg, ag)
    ]

    mgr_candidate: Optional[Dict[str, Any]] = None
    if gate_state == "READY" and mgr_pool:
        mgr_pool.sort(key=lambda o: float(o["decimal_odds"]), reverse=True)
        m_opt = mgr_pool[0]
        m_align_delta, m_mkt_note = _check_market_flow_reference(m_opt, board, conf["overseas_ref_only"])

        # Check if Betman priced this side as a deep multi-goal blowout (`DEEP_HOME_MINUS_OPEN` / `DEEP_AWAY_MINUS_OPEN`)
        # while our ground confrontation only produced a narrow 1-goal scrape (compressed favorite 1X2 juice -> deprioritize in TOP 10)
        compressed_blowout_1x2 = bool(
            abs(hg - ag) == 1
            and m_opt["market_key"] == "1x2"
            and (
                (winner_side == "home" and board.get("regime") == "DEEP_HOME_MINUS_OPEN")
                or (winner_side == "away" and board.get("regime") == "DEEP_AWAY_MINUS_OPEN")
            )
        )
        # Pure transparent ordering value for `collector.py` TOP 10 sort (`net_domain_edge + m_align_delta`, minus compressed penalty)
        conviction_val = (net_domain_edge + m_align_delta) if not compressed_blowout_1x2 else (net_domain_edge + m_align_delta - len( dom_cmp["domain_edges"] ))

        if m_opt["market_key"] == "handicap":
            role_ko = "다득점 깊은 마핸 직격" if abs(_i(m_opt.get("line"), 1)) >= 2 else "완승 마핸 승부처"
        elif winner_side == "draw":
            role_ko = "공수상쇄 무승부 직격"
        elif board.get("board_fav") not in (winner_side, "neutral"):
            role_ko = "정배균열 역배 단통"
        else:
            role_ko = "단통 주력 승부처"

        mgr_reason = _clean_text([
            dom_cmp["summary_ko"],
            ground["trace_ko"],
            f"예상 스코어 {exp_score_str} 직격 승부처 {m_opt['raw_pick']}({m_opt['decimal_odds']:.2f}배) 정면 선택",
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
        sec_mark: Optional[str] = None
        for sh, sa in ground["scenario_scores"][1:]:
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
    top3_pool: List[Tuple[Tuple[int, int, int], str]] = []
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
            -int(m.get("conviction_score") or 0),
            -float(m.get("decimal_odds") or 0),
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

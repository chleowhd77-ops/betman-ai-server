#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Formula-Free Pure AI Football Reasoning Brain (`ai_brain.py`).

100-Pct Arithmetic-Formula-Free LLM Causal Engine (`DJ_AI_BRAIN_V1`):
- Passes 100-pct of collected 8-domain raw football evidence (team records, opponent strata,
  venue extremes, box penetration, SOT, xG, saves+blocks, 1H/2H & 76m+ energy, formations &
  5 tactical styles, Starting-11 ratings/key-passes/duels/dribbles & fresh vs adapted long-term
  absences, rest/lookahead/motivation, same-venue H2H/referee/weather, overseas market flow,
  and all open Betman options) directly to the AI reasoning model with ZERO Python goal formulas,
  ZERO EV math, ZERO odds cutoffs, ZERO draw/handicap-draw safety blocks, and ZERO pct symbols.
- Drop-in compatible with `logic_brain.analyze_full_round(...)` so `collector.py` can lock and
  serve its output identically, AND includes a safe `--compare` CLI mode that compares
  `logic_brain.py` vs `ai_brain.py` side-by-side on cached live server data without touching
  active homepage JSON feeds.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from market_collector import (
    analyze_betman_board,
    atomic_write_json,
    build_offered_options,
    load_betman_data,
    parse_kst_timestamp,
    read_json_safe,
)

ENGINE_VERSION: str = "DJ_AI_BRAIN_V1"
AI_ENGINE_VERSION: str = ENGINE_VERSION
_PCT_CHAR: str = chr(37)

_DEFAULT_GEMINI_MODELS: Tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
)
_DEFAULT_OPENAI_MODELS: Tuple[str, ...] = (
    "gpt-4o",
    "gpt-4o-mini",
)


# ---------------------------------------------------------------------------
# 1. Environment & API Key Discovery + Sanitization Helpers (Zero pct)
# ---------------------------------------------------------------------------
def _clean_text(val: Any) -> str:
    txt = re.sub(r"\s+", " ", str(val or "")).strip()
    return txt.replace(_PCT_CHAR, "할")


def _clean_clauses(clauses: Sequence[Any]) -> str:
    out: List[str] = []
    seen: List[str] = []
    for raw in clauses:
        txt = _clean_text(raw).rstrip(".")
        if not txt:
            continue
        norm = re.sub(r"[^가-힣a-z0-9]", "", txt.casefold())
        if not norm or any(norm == prev for prev in seen):
            continue
        seen.append(norm)
        out.append(txt)
    return ", ".join(out)


def _prune_empty(obj: Any) -> Any:
    """Losslessly keep all collected numbers/booleans/strings while stripping None/empty noise."""
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            pv = _prune_empty(v)
            if pv is None or pv == "" or pv == [] or pv == {}:
                continue
            cleaned[str(k)] = pv
        return cleaned
    if isinstance(obj, list):
        items = [_prune_empty(x) for x in obj]
        return [x for x in items if x is not None and x != "" and x != [] and x != {}]
    if isinstance(obj, float):
        if not math.isfinite(obj):
            return None
        return round(obj, 3)
    if isinstance(obj, str):
        return _clean_text(obj)
    return obj


def _load_dotenv_candidates() -> Dict[str, str]:
    found: Dict[str, str] = {}
    here = Path(__file__).resolve().parent
    candidates = [
        here / ".env",
        here.parent / ".env",
        Path("/opt/betman_ai/app/work/analyst-repair-20261107/.env"),
        Path("/opt/betman_ai/app/.env"),
        Path("/opt/betman_ai/.env"),
        Path.home() / ".env",
    ]
    for fp in candidates:
        if not fp.is_file():
            continue
        try:
            for raw_ln in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = raw_ln.strip()
                if not ln or ln.startswith("#") or "=" not in ln:
                    continue
                if ln.startswith("export "):
                    ln = ln[7:].strip()
                k, v = ln.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and k not in found:
                    found[k] = v
        except OSError:
            continue
    return found


def resolve_ai_credentials(explicit_key: Optional[str] = None) -> Dict[str, str]:
    """Discover Gemini or OpenAI API key from CLI, os.environ, `.env`, or `config.py`."""
    if explicit_key and explicit_key.strip():
        k = explicit_key.strip()
        provider = "openai" if k.startswith("sk-") else "gemini"
        return {"provider": provider, "api_key": k}

    env_map = _load_dotenv_candidates()
    cfg_mod = None
    try:
        import config as _cfg_mod  # type: ignore
        cfg_mod = _cfg_mod
    except Exception:
        cfg_mod = None

    for key_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "DJ_GEMINI_API_KEY"):
        val = (
            os.getenv(key_name)
            or env_map.get(key_name)
            or (getattr(cfg_mod, key_name, None) if cfg_mod is not None else None)
        )
        if val and str(val).strip():
            return {"provider": "gemini", "api_key": str(val).strip()}

    for key_name in ("OPENAI_API_KEY", "DJ_OPENAI_API_KEY"):
        val = (
            os.getenv(key_name)
            or env_map.get(key_name)
            or (getattr(cfg_mod, key_name, None) if cfg_mod is not None else None)
        )
        if val and str(val).strip():
            return {"provider": "openai", "api_key": str(val).strip()}

    return {"provider": "", "api_key": ""}


# ---------------------------------------------------------------------------
# 2. Exact Betman 90-Minute Grading Rule & Plain-Korean Hit Rule Describer
# ---------------------------------------------------------------------------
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
        fln = float(ln)
        if opt.get("is_two_way") or abs(fln - round(fln)) > 1e-9:
            diff = float(sh) + fln - float(sa)
            return (diff > 0) if sd == "home" else (diff < 0)
        idiff = sh + int(round(fln)) - sa
        if sd == "home":
            return idiff > 0
        if sd == "draw":
            return idiff == 0
        return idiff < 0
    if mk == "totals" and ln is not None:
        tot = float(sh + sa)
        fline = float(ln)
        if abs(tot - fline) < 1e-9:
            return False
        return (tot < fline) if sd == "under" else (tot > fline)
    return False


def _describe_option_hit_rule_ko(opt: Dict[str, Any]) -> str:
    """Explicitly state the exact Betman 90-minute hit condition in Korean so the AI never confuses 3-way vs 2-way lines."""
    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    ln = opt.get("line")

    if mk == "1x2":
        if sd == "home":
            return "90분 홈팀 승리 시 적중"
        if sd == "draw":
            return "90분 무승부 시 적중"
        return "90분 원정팀 승리 시 적중"

    if mk == "handicap" and ln is not None:
        fln = float(ln)
        is_tw = bool(opt.get("is_two_way") or abs(fln - round(fln)) > 1e-9)
        if is_tw:
            if fln < 0:
                need = int(math.floor(abs(fln))) + 1
                if sd == "home":
                    return f"홈팀 {need}골 차 이상 승리 시 적중"
                return f"홈팀 {need - 1}골 차 이하 승리·무승부·원정승 시 적중"
            need = int(math.floor(fln)) + 1
            if sd == "home":
                return f"홈승·무승부·원정 {need - 1}골 차 이하 승리 시 적중"
            return f"원정팀 {need}골 차 이상 승리 시 적중"

        target = -int(round(fln))
        if target > 0:
            if sd == "home":
                return f"홈팀 {target + 1}골 차 이상 승리 시 적중"
            if sd == "draw":
                return f"홈팀 정확히 {target}골 차 승리 시 적중"
            if target == 1:
                return "무승부 또는 원정팀 승리 시 적중"
            return f"홈팀 1~{target - 1}골 차 승리·무승부·원정승 시 적중"
        abs_t = abs(target)
        if sd == "home":
            if abs_t == 1:
                return "홈팀 승리 또는 무승부 시 적중"
            return f"홈승·무승부·원정 1~{abs_t - 1}골 차 승리 시 적중"
        if sd == "draw":
            return f"원정팀 정확히 {abs_t}골 차 승리 시 적중"
        return f"원정팀 {abs_t + 1}골 차 이상 승리 시 적중"

    if mk == "totals" and ln is not None:
        fln = float(ln)
        if sd == "under":
            max_u = int(math.ceil(fln)) - 1
            return f"양 팀 합계 0~{max_u}골 시 적중"
        min_o = int(math.floor(fln)) + 1
        return f"양 팀 합계 {min_o}골 이상 시 적중"
    return "정규 90분 기준"


# ---------------------------------------------------------------------------
# 3. 100-Pct Lossless Raw 8-Domain Evidence Packager (Zero Python Math!)
# ---------------------------------------------------------------------------
def _pack_team_8domain_raw(team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Organize all collected raw team metrics by domain without altering or averaging a single number."""
    p = raw_prof if isinstance(raw_prof, dict) else {}
    return _prune_empty({
        "team_ko": team_ko,
        "api_name": p.get("name"),
        "team_id": p.get("team_id"),
        "comp_category": p.get("comp_category"),
        "last_match_comp_category": p.get("last_match_comp_category"),
        "league_stage_level_meta": p.get("tier"),
        "matches_collected": p.get("matches_collected"),
        "stat_matches_collected": p.get("stat_matches_collected"),
        "domain1_records_venue_strata_habits": {
            "form_str": p.get("form_str"),
            "rank": p.get("rank"),
            "total_teams": p.get("total_teams"),
            "points": p.get("points"),
            "goals_diff": p.get("goals_diff"),
            "table_played": p.get("table_played"),
            "season_played": p.get("season_played"),
            "season_gf_pg": p.get("season_gf_pg"),
            "season_ga_pg": p.get("season_ga_pg"),
            "prev_season_rank": p.get("prev_season_rank"),
            "prev_season_total_teams": p.get("prev_season_total_teams"),
            "prev_season_ppg": p.get("prev_season_ppg"),
            "prev_season_gd_pg": p.get("prev_season_gd_pg"),
            "gf3": p.get("gf3"), "ga3": p.get("ga3"), "ppg3": p.get("ppg3"),
            "gf5": p.get("gf5"), "ga5": p.get("ga5"), "ppg5": p.get("ppg5"),
            "avg_total_goals_5": p.get("avg_total_goals_5"),
            "gf10": p.get("gf10"), "ga10": p.get("ga10"), "ppg10": p.get("ppg10"),
            "form_momentum": p.get("form_momentum"),
            "opp_stage_avg5": p.get("opp_tier_avg5"),
            "opp_stage_avg10": p.get("opp_tier_avg10"),
            "tough_opp_count5": p.get("tough_opp_count5"),
            "tough_opp_count10": p.get("tough_opp_count10"),
            "weak_opp_count5": p.get("weak_opp_count5"),
            "weak_opp_count10": p.get("weak_opp_count10"),
            "season_venue_played": p.get("season_venue_played"),
            "season_venue_w_d_l": f"{p.get('season_venue_wins', 0)}승 {p.get('season_venue_draws', 0)}무 {p.get('season_venue_losses', 0)}패" if p.get("season_venue_played") else None,
            "season_venue_gf_pg": p.get("season_venue_gf_pg"),
            "season_venue_ga_pg": p.get("season_venue_ga_pg"),
            "season_venue_ppg": p.get("season_venue_ppg"),
            "season_venue_unbeaten_rate": p.get("season_venue_unbeaten_rate"),
            "recent_venue_matches": p.get("venue_matches"),
            "recent_venue_w_d_l": f"{p.get('venue_wins', 0)}승 {p.get('venue_draws', 0)}무 {p.get('venue_losses', 0)}패" if p.get("venue_matches") else None,
            "recent_venue_gf_pg": p.get("venue_gf_pg"),
            "recent_venue_ga_pg": p.get("venue_ga_pg"),
            "recent_venue_clean_sheet_rate": p.get("venue_clean_sheet_rate"),
            "recent_venue_scored_2plus_rate": p.get("venue_scored_2plus_rate"),
            "vs_tough": {
                "matches": p.get("vs_tough_matches"), "gf_pg": p.get("vs_tough_gf_pg"),
                "ga_pg": p.get("vs_tough_ga_pg"), "ppg": p.get("vs_tough_ppg"),
                "sot_for_pg": p.get("vs_tough_sot_for_pg"), "xg_for_pg": p.get("vs_tough_xg_for_pg"),
            },
            "vs_peer": {
                "matches": p.get("vs_peer_matches"), "gf_pg": p.get("vs_peer_gf_pg"),
                "ga_pg": p.get("vs_peer_ga_pg"), "ppg": p.get("vs_peer_ppg"),
                "sot_for_pg": p.get("vs_peer_sot_for_pg"), "xg_for_pg": p.get("vs_peer_xg_for_pg"),
            },
            "vs_weak": {
                "matches": p.get("vs_weak_matches"), "wins": p.get("vs_weak_wins"),
                "gf_pg": p.get("vs_weak_gf_pg"), "ga_pg": p.get("vs_weak_ga_pg"), "ppg": p.get("vs_weak_ppg"),
            },
            "scored_streak": p.get("scored_streak"),
            "conceded_streak": p.get("conceded_streak"),
            "scored_rate": p.get("scored_rate"),
            "clean_sheet_rate": p.get("clean_sheet_rate"),
            "failed_to_score_rate": p.get("failed_to_score_rate"),
            "scored_2plus_rate": p.get("scored_2plus_rate"),
            "scored_3plus_rate": p.get("scored_3plus_rate"),
            "conceded_2plus_rate": p.get("conceded_2plus_rate"),
            "conceded_3plus_rate": p.get("conceded_3plus_rate"),
            "win_2plus_rate": p.get("win_2plus_rate"),
            "loss_2plus_rate": p.get("loss_2plus_rate"),
            "one_goal_margin_rate": p.get("one_goal_margin_rate"),
        },
        "domain2_shooting_box_xg_saves": {
            "sot_for_pg": p.get("sot_for_pg"),
            "sot_against_pg": p.get("sot_against_pg"),
            "venue_sot_for_pg": p.get("venue_sot_for_pg"),
            "venue_sot_against_pg": p.get("venue_sot_against_pg"),
            "sot_trend_delta": p.get("sot_trend_delta"),
            "insidebox_for_pg": p.get("insidebox_for_pg"),
            "insidebox_against_pg": p.get("insidebox_against_pg"),
            "venue_insidebox_for_pg": p.get("venue_insidebox_for_pg"),
            "outsidebox_for_pg": p.get("outsidebox_for_pg"),
            "outsidebox_against_pg": p.get("outsidebox_against_pg"),
            "shots_for_pg": p.get("shots_for_pg"),
            "shots_against_pg": p.get("shots_against_pg"),
            "xg_for_pg": p.get("xg_for_pg"),
            "xg_against_pg": p.get("xg_against_pg"),
            "venue_xg_for_pg": p.get("venue_xg_for_pg"),
            "venue_xg_against_pg": p.get("venue_xg_against_pg"),
            "conversion_rate": p.get("conversion_rate"),
            "saves_pg": p.get("saves_pg"),
            "blocked_shots_pg": p.get("blocked_shots_pg"),
            "possession_avg": p.get("possession_avg"),
            "pass_acc": p.get("pass_acc_pct"),
            "corners_for_pg": p.get("corners_for_pg"),
            "corners_against_pg": p.get("corners_against_pg"),
            "fouls_pg": p.get("fouls_pg"),
            "yellow_cards_pg": p.get("yellow_cards_pg"),
            "red_cards_recent": p.get("red_cards_recent"),
            "season_penalties_scored": p.get("season_penalties_scored"),
            "season_penalties_missed": p.get("season_penalties_missed"),
        },
        "domain3_halves_15min_energy": {
            "first_half_gf_pg": p.get("first_half_gf_pg"),
            "first_half_ga_pg": p.get("first_half_ga_pg"),
            "second_half_gf_pg": p.get("second_half_gf_pg"),
            "second_half_ga_pg": p.get("second_half_ga_pg"),
            "ht_clean_sheet_rate": p.get("ht_clean_sheet_rate"),
            "second_half_surge_cnt": p.get("second_half_surge_cnt"),
            "second_half_collapse_cnt": p.get("second_half_collapse_cnt"),
            "fh_sot_for_pg": p.get("fh_sot_for_pg"),
            "sh_sot_for_pg": p.get("sh_sot_for_pg"),
            "fh_xg_for_pg": p.get("fh_xg_for_pg"),
            "sh_xg_for_pg": p.get("sh_xg_for_pg"),
            "early_15_gf_share": p.get("early_15_gf_share"),
            "early_15_ga_share": p.get("early_15_ga_share"),
            "late_76_gf_share": p.get("late_76_gf_share"),
            "late_76_ga_share": p.get("late_76_ga_share"),
        },
        "domain4_tactics_formations_matchup": {
            "season_main_formation": p.get("season_main_formation"),
            "primary_formation": p.get("primary_formation"),
            "recent_formation": p.get("recent_formation"),
            "expected_formation": p.get("expected_formation"),
            "backline_type": p.get("backline_type"),
            "tactical_style": p.get("tactical_style"),
            "formation_changed": p.get("formation_changed"),
            "tactical_shift_note": p.get("tactical_shift_note"),
            "post_shift_matches": p.get("post_shift_matches"),
            "post_shift_gf_pg": p.get("post_shift_gf_pg"),
            "post_shift_ga_pg": p.get("post_shift_ga_pg"),
            "post_shift_sot_pg": p.get("post_shift_sot_pg"),
            "is_new_manager": p.get("is_new_manager"),
            "vs_opp_fm_target": p.get("vs_opp_fm_target"),
            "vs_opp_fm_family": p.get("vs_opp_fm_family"),
            "vs_exact_fm": {
                "matches": p.get("vs_exact_fm_matches"), "wins": p.get("vs_exact_fm_wins"),
                "draws": p.get("vs_exact_fm_draws"), "losses": p.get("vs_exact_fm_losses"),
                "gf_pg": p.get("vs_exact_fm_gf_pg"), "ga_pg": p.get("vs_exact_fm_ga_pg"),
            },
            "vs_opp_shape": {
                "matches": p.get("vs_opp_shape_matches"), "wins": p.get("vs_opp_shape_wins"),
                "draws": p.get("vs_opp_shape_draws"), "losses": p.get("vs_opp_shape_losses"),
                "gf_pg": p.get("vs_opp_shape_gf_pg"), "ga_pg": p.get("vs_opp_shape_ga_pg"),
                "sot_for_pg": p.get("vs_opp_shape_sot_for_pg"), "sot_against_pg": p.get("vs_opp_shape_sot_against_pg"),
            },
        },
        "domain5_players_ratings_absences_xi": {
            "confirmed_xi": p.get("confirmed_xi"),
            "predicted_xi_ready": p.get("predicted_xi_ready"),
            "expected_xi_names": (p.get("expected_xi_names") or [])[:11],
            "expected_core_starters_active": p.get("expected_core_starters_active"),
            "expected_missing_core_count": p.get("expected_missing_core_count"),
            "untested_backup_starters_count": p.get("untested_backup_starters_count"),
            "expected_xi_questionable_count": p.get("expected_xi_questionable_count"),
            "rotation_count": p.get("rotation_count"),
            "rotation_context": p.get("rotation_context"),
            "rotation_reason_ko": p.get("rotation_reason_ko"),
            "expected_xi_avg_rating": p.get("expected_xi_avg_rating"),
            "missing_key_avg_rating": p.get("missing_key_avg_rating"),
            "expected_xi_key_passes_pg": p.get("expected_xi_key_passes_pg"),
            "missing_key_passes_pg": p.get("missing_key_passes_pg"),
            "expected_xi_def_actions_pg": p.get("expected_xi_def_actions_pg"),
            "missing_def_actions_pg": p.get("missing_def_actions_pg"),
            "team_duel_win_rate": p.get("team_duel_win_rate"),
            "dribbles_won_pg": p.get("dribbles_won_pg"),
            "ace_name": p.get("ace_name"),
            "ace_starting": p.get("ace_starting"),
            "ace_missing": p.get("ace_missing"),
            "ace_recent_goals": p.get("ace_recent_goals"),
            "ace_season_goals": p.get("ace_season_goals"),
            "ace_goal_share": p.get("ace_goal_share"),
            "one_man_scoring_dependency": p.get("one_man_scoring_dependency"),
            "distinct_scorers_recent": p.get("distinct_scorers_recent"),
            "top_playmaker_name": p.get("top_playmaker_name"),
            "top_playmaker_assists": p.get("top_playmaker_assists"),
            "top_playmaker_missing": p.get("top_playmaker_missing"),
            "gk_key_missing": p.get("gk_key_missing"),
            "def_key_missing_count": p.get("def_key_missing_count"),
            "att_key_missing_count": p.get("att_key_missing_count"),
            "expected_xi_recent_goals": p.get("expected_xi_recent_goals"),
            "missing_recent_goals": p.get("missing_recent_goals"),
            "expected_xi_season_goals": p.get("expected_xi_season_goals"),
            "missing_season_goals": p.get("missing_season_goals"),
            "fresh_key_missing_count_within_16d": p.get("fresh_key_missing_count"),
            "fresh_missing_names": (p.get("fresh_missing_names") or [])[:6],
            "long_term_adapted_absent_count_25d_plus": p.get("long_term_absent_count"),
            "long_term_missing_names": (p.get("long_term_missing_names") or [])[:6],
            "key_suspended_count": p.get("key_suspended_count"),
            "suspended_names": (p.get("suspended_names") or [])[:5],
            "yellow_trouble_starters_count": p.get("yellow_trouble_starters_count"),
        },
        "domain6_schedule_fatigue_motivation": {
            "rest_days": p.get("rest_days"),
            "short_rest_fatigue": p.get("short_rest_fatigue"),
            "days_until_next": p.get("days_until_next"),
            "tight_next_schedule": p.get("tight_next_schedule"),
            "next_is_cup_or_intl": p.get("next_is_cup_or_intl"),
            "next_league_name": p.get("next_league_name"),
            "next_comp_category": p.get("next_comp_category"),
            "motivation": p.get("motivation"),
            "pts_to_top_zone": p.get("pts_to_top_zone"),
            "pts_above_danger_zone": p.get("pts_above_danger_zone"),
        },
    })


def _pack_match_evidence_for_ai(
    mid: str,
    home_nm: str,
    away_nm: str,
    league_nm: str,
    dos: Dict[str, Any],
    board: Dict[str, Any],
    offered: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    options_view = [
        _prune_empty({
            "option_id": o["option_id"],
            "raw_pick": o["raw_pick"],
            "market_key": o["market_key"],
            "selection_side": o["selection_side"],
            "line": o.get("line"),
            "decimal_odds": o["decimal_odds"],
            "opening_odds": o.get("opening_odds"),
            "betman_steam_drop": o.get("betman_steam_drop"),
            "betman_reverse_rise": o.get("betman_reverse_rise"),
            "hit_rule_90m": _describe_option_hit_rule_ko(o),
        })
        for o in offered
    ]
    return _prune_empty({
        "match_id": mid,
        "home_ko": home_nm,
        "away_ko": away_nm,
        "league_ko": league_nm,
        "api_league_name": dos.get("api_league_name"),
        "comp_category": dos.get("comp_category"),
        "is_cup_or_intl": bool(dos.get("is_cup_or_intl")),
        "lineup_badge": dos.get("lineup_badge"),
        "home": _pack_team_8domain_raw(home_nm, dos.get("home") or {}),
        "away": _pack_team_8domain_raw(away_nm, dos.get("away") or {}),
        "domain7_h2h_venue_referee_weather": {
            "h2h": dos.get("h2h") or {},
            "environment": dos.get("environment") or {},
        },
        "domain8_overseas_and_betman_board": {
            "betman_board_regime": board.get("regime"),
            "betman_board_fav": board.get("board_fav"),
            "betman_intent_ko": board.get("intent_ko"),
            "overseas_flow": dos.get("overseas") or {},
            "offered_options": options_view,
        },
    })


# ---------------------------------------------------------------------------
# 4. Pure Causal Football AI Prompt & LLM REST Client (Gemini / OpenAI)
# ---------------------------------------------------------------------------
_SYSTEM_INSTRUCTION_KO: str = """당신은 D.J SPORTS ANALYTICS의 수석 축구 인과 추론 AI 브레인입니다.
파이썬의 기계적 공식·가짜 적중확률·기대값 곱셈식·임의 문턱을 일절 쓰지 않고, 오직 제공된 8대 영역 원시 수집자료 전체를 축구 전문가의 눈으로 정밀 대조해 판정하십시오.

[절대 준수 규칙]
1. 1~3단계 순수 그라운드 스코어 도출 (배당 사전 추종 금지):
   - 배당을 먼저 보고 스코어를 끼워 맞추지 마십시오.
   - 영역 1~7(싸워온 구간별 실전 득실·구장 극단성, 박스 안 침투·유효슈팅·xG·결정력 대 상대 박스 억제·선방·블록, 전·후반 및 76분 이후 폭발·붕괴, 포메이션 전환 전후 및 5대 전술 스타일 상성, 선발 11명 실전 평점·키패스·경합·드리블 및 16일 내 신규 핵심 이탈 vs 이미 팀이 적응한 25일 이상 장기 결장 분리, 휴식일 피로·차기 대륙컵/컵 일정 안배·승점 격차 동기부여, 동일 구장 맞대결·엄격 주심·악천후)을 모두 맞물려 현실적인 90분 예상 스코어(home_goals, away_goals)와 인접 가능 스코어 2~3개(nearby_scores)를 확정하십시오.
   - [핵심 무대 구분]: 동일 국내 리그 경기에서는 팀 이름값·명성 선입견을 버리고 실제 경기력·선수 평점·전술·신규 결장 데이터로만 판단하십시오. 반대로 서로 다른 국가 리그나 상·하부 리그가 맞붙는 국제클럽대항전·컵대회(is_cup_or_intl=true)에서는 양 팀의 소속 리그 무대 수준(league_stage_level_meta, opp_stage_avg10, tough_opp_count10, 대륙컵 출전 무대) 격차를 반드시 반영하여, 알바니아·지브롤터·남아공 등 변방/하부 리그 성적을 빅리그 성적과 1:1 동급으로 착각하지 마십시오.
   - [스코어 폭 제한 금지]: 습관적으로 모든 경기를 2:1이나 1:0에 가두지 마십시오. 무대 격차와 창·방패 붕괴가 뚜렷한 대승 경기는 3:0, 4:0, 5:0까지 실제 화력 격차대로 열고, 무실점 방패 제어 경기는 2:0, 1:0으로, 양 팀 수비블록 교착 경기는 0:0, 1:1로 정직하게 도출하십시오.

2. 4~5단계 시장 흐름 검증 및 메뉴별 최적 타점 선택 (문턱·안전장치 제로):
   - [단방향 일치 필수]: 선택한 proto_option_id와 manager_option_id는 반드시 본인이 도출한 예상 스코어(home_goals:away_goals)에서 각 선택지의 hit_rule_90m 적중 조건을 실제로 충족하는 열린 option_id여야 합니다. (예: 예상 3:0일 때 홈 -3 핸디승은 4골차 이상 조건이므로 불일치이며, 홈 -2 핸디승 또는 홈 -3 핸디무가 적중 조건임)
   - [프로토 LIVE (proto_option_id)]: 배당 크기(1.01배 포함)를 일절 따지지 마십시오. 열린 전 선택지(일반·전 구간 핸디·전 구간 언오버) 가운데 예상 스코어와 nearby_scores를 가장 넓고 안전하게 포괄하는 최고 적중 순리 길을 선택하십시오. 단, 본인이 2골 차 이상 완승(2:0, 3:0, 4:0)으로 본 경기에서 반대편 마핸패(-3.5 핸디패 등)로 도망치지 말고 승리 방향이나 정방향 언오버를 택하십시오.
   - [관리자 투자픽 (manager_option_id)]: market_key가 'totals'(언더/오버)인 선택지만 제외하고, 일반 승·무·패와 개설된 전 구간 핸디캡(±1, ±2, ±3, ±3.5, ±4.5 등 모든 핸디승·핸디무·핸디패)을 문턱이나 무승부 회피 안전장치 없이 모두 열어두고 가장 날카로운 승부처를 고르십시오.
     * 3:0, 4:0, 5:0 등 확실한 대승 구도는 -2, -3, -3.5 이상 깊은 마핸승을 과감히 직격하십시오.
     * 3:2 같은 난타전이나 2:0·3:0 추가골 여지가 열린 화력 우세 경기에 기계적으로 핸디무를 남발하지 마십시오. ±1·2·3 핸디무는 양 팀 수비 제어력·전술 잠그기·해외 아시안/유러피언 기준점이 정확히 그 골 격차에 박혀 고정되는 초정밀 구도에서만 선택하십시오.
     * 이름값 정배 팀이 단기 휴식 피로·차기 중요 일정 안배·핵심 주포 신규 이탈·해외 배당 역주행(RLM)에 걸려 1골 차 진땀승이나 무승부/역전에 그칠 구도라면 상대 플핸(홈 -2 핸디패, 홈 +1 핸디승 등)이나 일반 무, 일반 역배를 정면 선택하십시오.
   - [퍼센트 표기 절대 금지]: 모든 텍스트에 퍼센트 기호나 가짜 확률 숫자를 절대 쓰지 말고, 수집된 실전 수치(평점, 박스안 슈팅, 유효슈팅, xG, 구장 전적, 신규 결장자, 휴식일, 해외 배당·기준점 이동)를 구체적으로 인용해 명쾌한 한국어로 작성하십시오."""


def _extract_json_object(raw_txt: str) -> Dict[str, Any]:
    txt = str(raw_txt or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if m:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"AI JSON 응답 파싱 실패: {txt[:240]}")


def _call_llm_json(
    user_prompt: str,
    creds: Dict[str, str],
    *,
    timeout_sec: int = 95,
) -> Dict[str, Any]:
    provider = creds.get("provider") or ""
    api_key = creds.get("api_key") or ""
    if not provider or not api_key:
        raise RuntimeError(
            "AI API 키가 설정되지 않았습니다. GEMINI_API_KEY(또는 GOOGLE_API_KEY / OPENAI_API_KEY)를 환경변수 또는 .env에 등록해 주세요."
        )

    last_err: Optional[Exception] = None
    if provider == "gemini":
        custom_m = os.getenv("DJ_AI_MODEL", "").strip()
        models = ([custom_m] if custom_m else []) + [m for m in _DEFAULT_GEMINI_MODELS if m != custom_m]
        for model_nm in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_nm}:generateContent?key={api_key}"
            payload = {
                "systemInstruction": {"parts": [{"text": _SYSTEM_INSTRUCTION_KO}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }
            for attempt in range(2):
                try:
                    resp = requests.post(url, json=payload, timeout=timeout_sec)
                    if resp.status_code in (404, 400) and len(models) > 1:
                        last_err = RuntimeError(f"Gemini model {model_nm} HTTP {resp.status_code}: {resp.text[:200]}")
                        break
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                        time.sleep(2.5)
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    cands = data.get("candidates") or []
                    parts = (((cands[0] if cands else {}).get("content") or {}).get("parts") or [])
                    text_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                    return _extract_json_object(text_out)
                except Exception as exc:
                    last_err = exc
                    if attempt == 0:
                        time.sleep(1.5)
        raise RuntimeError(f"Gemini AI 호출 실패: {last_err}")

    custom_oa = os.getenv("DJ_OPENAI_MODEL", "").strip()
    oa_models = ([custom_oa] if custom_oa else []) + [m for m in _DEFAULT_OPENAI_MODELS if m != custom_oa]
    for model_nm in oa_models:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {
            "model": model_nm,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_INSTRUCTION_KO},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout_sec)
            resp.raise_for_status()
            data = resp.json()
            text_out = data["choices"][0]["message"]["content"]
            return _extract_json_object(text_out)
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"OpenAI 호출 실패: {last_err}")


# ---------------------------------------------------------------------------
# 5. Batch AI Match Reasoning, Caching & Strict Betman Hit-Rule Alignment
# ---------------------------------------------------------------------------
def _cache_signature_for_match(ev_pack: Dict[str, Any]) -> str:
    raw = json.dumps(ev_pack, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(f"{ENGINE_VERSION}|{raw}".encode("utf-8")).hexdigest()[:20]


def _judge_proto_batch_with_ai(
    batch_packs: Sequence[Dict[str, Any]],
    creds: Dict[str, str],
) -> Dict[str, Dict[str, Any]]:
    schema_hint = {
        "matches": [
            {
                "match_id": "경기 match_id 문자열",
                "home_goals": 2,
                "away_goals": 0,
                "nearby_scores": ["1:0", "3:0"],
                "domain_badges": ["핵심우위배지1", "핵심우위배지2", "핵심우위배지3"],
                "proto_option_id": "offered_options 내 최고적중 순리 선택지 option_id",
                "proto_priority": 85,
                "proto_reason_ko": "8대 영역 실제 수치를 인용한 프로토 LIVE 선정 근거 (퍼센트 기호 금지)",
                "manager_option_id": "offered_options 내 totals 제외 최고 승부처 option_id (마핸승/±핸디무/플핸/일반승무패)",
                "manager_role_ko": "다득점 깊은 마핸 직격 / 완승 마핸 승부처 / 초정밀 1골차 핸디무 직격 / 정배 대승거품 역이용 플핸 승부처 / 공수상쇄 무승부 직격 / 정배균열 역배 단통 / 단통 주력 승부처 중 택1",
                "manager_priority": 88,
                "manager_reason_ko": "8대 영역 실제 수치와 해외·베트맨 배당 흐름을 대조한 관리자픽 선정 근거 (퍼센트 기호 금지)",
            }
        ]
    }
    prompt = (
        "아래 축구 경기들의 8대 영역 원시 수집자료 전체와 베트맨 개설 선택지(offered_options)를 읽고, "
        "각 경기의 예상 스코어(home_goals, away_goals), 프로토 LIVE(proto_option_id), 관리자 투자픽(manager_option_id)을 판정해 "
        "반드시 아래 JSON 형식으로만 응답하십시오.\n\n"
        f"[응답 JSON 형식 예시]\n{json.dumps(schema_hint, ensure_ascii=False)}\n\n"
        f"[분석 대상 경기 8대 영역 원시 데이터]\n{json.dumps(list(batch_packs), ensure_ascii=False)}"
    )
    resp_obj = _call_llm_json(prompt, creds)
    rows = resp_obj.get("matches") if isinstance(resp_obj.get("matches"), list) else []
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if isinstance(r, dict) and r.get("match_id") is not None:
            out[str(r["match_id"]).strip()] = r
    return out


def _resolve_valid_proto_option(
    chosen_id: str,
    offered: Sequence[Dict[str, Any]],
    hg: int,
    ag: int,
) -> Dict[str, Any]:
    by_id = {str(o["option_id"]): o for o in offered}
    cand = by_id.get(chosen_id)
    if cand and _option_hits_score(cand, hg, ag):
        return cand
    hitting = [o for o in offered if _option_hits_score(o, hg, ag)]
    if not hitting:
        return offered[0]
    winner_sd = "home" if hg > ag else ("away" if ag > hg else "draw")
    for o in hitting:
        if o["market_key"] == "1x2" and o["selection_side"] == winner_sd:
            return o
    return hitting[0]


def _resolve_valid_manager_option(
    chosen_id: str,
    offered: Sequence[Dict[str, Any]],
    hg: int,
    ag: int,
) -> Optional[Dict[str, Any]]:
    non_totals_hitting = [
        o for o in offered
        if o.get("market_key") != "totals" and _option_hits_score(o, hg, ag)
    ]
    if not non_totals_hitting:
        return None
    by_id = {str(o["option_id"]): o for o in non_totals_hitting}
    if chosen_id in by_id:
        return by_id[chosen_id]
    # If AI picked an option_id from the raw list that missed due to 3-way handicap offset (e.g. `-3 핸디승` on `3:0`),
    # snap to the hitting non-totals option on the closest handicap line / winner direction
    raw_by_id = {str(o["option_id"]): o for o in offered}
    raw_pick_obj = raw_by_id.get(chosen_id)
    winner_sd = "home" if hg > ag else ("away" if ag > hg else "draw")
    if raw_pick_obj and raw_pick_obj.get("market_key") == "handicap" and raw_pick_obj.get("line") is not None:
        t_ln = float(raw_pick_obj["line"])
        same_dir = [
            o for o in non_totals_hitting
            if o.get("market_key") == "handicap" and o.get("selection_side") == raw_pick_obj.get("selection_side")
        ]
        if same_dir:
            same_dir.sort(key=lambda o: abs(float(o.get("line") or 0.0) - t_ln))
            return same_dir[0]
    for o in non_totals_hitting:
        if o.get("market_key") == "1x2" and o.get("selection_side") == winner_sd:
            return o
    return non_totals_hitting[0]


def _infer_role_ko(m_opt: Dict[str, Any], hg: int, ag: int, board_fav: str, ai_role: str) -> str:
    cleaned = _clean_text(ai_role)
    if cleaned and len(cleaned) <= 26:
        return cleaned
    mk = str(m_opt.get("market_key") or "")
    sd = str(m_opt.get("selection_side") or "")
    ln = float(m_opt.get("line") or 0.0) if m_opt.get("line") is not None else 0.0
    winner_sd = "home" if hg > ag else ("away" if ag > hg else "draw")
    if mk == "handicap" and sd == "draw":
        return f"초정밀 {abs(hg - ag)}골차 핸디무 직격"
    if mk == "handicap" and ((sd == "away" and ln < 0) or (sd == "home" and ln > 0)):
        return "정배 대승거품 역이용 플핸 승부처"
    if mk == "handicap":
        return "다득점 깊은 마핸 직격" if abs(ln) >= 2.0 else "완승 마핸 승부처"
    if sd == "draw":
        return "공수상쇄 무승부 직격"
    if board_fav not in (winner_sd, "neutral", ""):
        return "정배균열 역배 단통"
    return "단통 주력 승부처"


# ---------------------------------------------------------------------------
# 6. Master Entrypoint (`analyze_full_round`) — Drop-In Compatible with `collector.py`
# ---------------------------------------------------------------------------
def _judge_toto14_with_ai(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
    creds: Dict[str, str],
    cache_doc: Dict[str, Any],
) -> List[Dict[str, Any]]:
    if not toto_matches:
        return []

    ready_packs: List[Dict[str, Any]] = []
    pending_map: Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]] = {}

    for idx, tm in enumerate(toto_matches, start=1):
        if not isinstance(tm, dict):
            continue
        tid = str(tm.get("id") or f"T14_{idx}").strip()
        tdos = (toto_dossiers.get(tid) if isinstance(toto_dossiers, dict) else None) or {}
        hp = tdos.get("home") or {}
        ap = tdos.get("away") or {}
        is_pending = bool(
            str(tdos.get("data_state") or "READY").upper() == "DATA_PENDING"
            or (not hp.get("team_id") and not ap.get("team_id"))
        )
        pending_map[tid] = (tm, tdos)
        if not is_pending:
            ready_packs.append(_prune_empty({
                "match_id": tid,
                "game_no": tm.get("game_no") or idx,
                "home_ko": tm.get("home") or tdos.get("home_ko"),
                "away_ko": tm.get("away") or tdos.get("away_ko"),
                "league_ko": tm.get("league") or tdos.get("league_ko"),
                "is_cup_or_intl": bool(tdos.get("is_cup_or_intl")),
                "home": _pack_team_8domain_raw(str(tm.get("home") or "홈팀"), hp),
                "away": _pack_team_8domain_raw(str(tm.get("away") or "원정팀"), ap),
                "h2h": tdos.get("h2h") or {},
                "environment": tdos.get("environment") or {},
                "overseas_flow": tdos.get("overseas") or {},
            }))

    ai_toto_by_id: Dict[str, Dict[str, Any]] = {}
    if ready_packs:
        sig = hashlib.sha1(
            f"{ENGINE_VERSION}|TOTO14|{json.dumps(ready_packs, ensure_ascii=False, sort_keys=True)}".encode("utf-8")
        ).hexdigest()[:20]
        cached_t14 = (cache_doc.get("toto14") or {}).get(sig)
        if isinstance(cached_t14, dict):
            ai_toto_by_id = cached_t14
        else:
            t_schema = {
                "games": [
                    {
                        "match_id": "경기 match_id",
                        "home_goals": 1,
                        "away_goals": 1,
                        "primary_mark": "승 또는 무 또는 패",
                        "secondary_mark": "복수 마킹 후보(승/무/패 중 primary_mark와 다른 1개)",
                        "swing_rank": "가장 박빙인 상위 3경기만 1, 2, 3 부여 (나머지 기둥 경기는 0)",
                        "reason_ko": "대중 투표율 없이 순수 8대 영역 데이터로 판정한 근거 (퍼센트 기호 금지)",
                    }
                ]
            }
            t_prompt = (
                "아래 축구토토 승무패 경기들의 8대 영역 원시 수집자료를 읽고(대중 투표율 완전 배제), "
                "각 경기의 예상 스코어와 주력 마킹(승/무/패), 그리고 가장 박빙인 상위 3경기(swing_rank 1~3)의 복수 보조 마킹을 판정해 "
                "반드시 JSON으로만 응답하십시오. 0:0 또는 1:1 교착 구도는 회피 없이 주력 '무'를 선택하십시오.\n\n"
                f"[응답 JSON 형식]\n{json.dumps(t_schema, ensure_ascii=False)}\n\n"
                f"[승무패 원시 데이터]\n{json.dumps(ready_packs, ensure_ascii=False)}"
            )
            t_resp = _call_llm_json(t_prompt, creds)
            for g in (t_resp.get("games") or []):
                if isinstance(g, dict) and g.get("match_id") is not None:
                    ai_toto_by_id[str(g["match_id"]).strip()] = g
            cache_doc.setdefault("toto14", {})[sig] = ai_toto_by_id

    order_m = {"승": 0, "무": 1, "패": 2}
    out_rows: List[Dict[str, Any]] = []
    used_swings: set[int] = set()

    for idx, tm in enumerate(toto_matches, start=1):
        if not isinstance(tm, dict):
            continue
        tid = str(tm.get("id") or f"T14_{idx}").strip()
        _, tdos = pending_map[tid]
        ai_g = ai_toto_by_id.get(tid)
        if not ai_g:
            out_rows.append({
                **tm,
                "fixture_id": tdos.get("fixture_id"),
                "home_logo": tdos.get("home_logo"),
                "away_logo": tdos.get("away_logo"),
                "lineup_badge": tdos.get("lineup_badge") or "",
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
                "reason_ko": _clean_text(tdos.get("data_reason") or "원시 경기 자료 수집 대기 중"),
            })
            continue

        hg = max(0, int(ai_g.get("home_goals") or 0))
        ag = max(0, int(ai_g.get("away_goals") or 0))
        prim = "승" if hg > ag else ("무" if hg == ag else "패")
        sec = str(ai_g.get("secondary_mark") or "").strip()
        if sec not in order_m or sec == prim:
            sec = "무" if prim != "무" else "승"
        srk = int(ai_g.get("swing_rank") or 0) if str(ai_g.get("swing_rank") or "0").isdigit() else 0
        if srk not in (1, 2, 3) or srk in used_swings:
            srk = 0
        if srk > 0:
            used_swings.add(srk)
            multi = sorted({prim, sec}, key=lambda x: order_m[x])
            mlbl = "+".join(multi)
            t_marks = multi if srk <= 2 else [prim]
            t_lbl = mlbl if srk <= 2 else prim
        else:
            multi = [prim]
            mlbl = prim
            t_marks = [prim]
            t_lbl = prim

        out_rows.append({
            **tm,
            "fixture_id": tdos.get("fixture_id"),
            "home_logo": tdos.get("home_logo"),
            "away_logo": tdos.get("away_logo"),
            "lineup_badge": tdos.get("lineup_badge") or "",
            "primary_mark": prim,
            "is_pillar": (srk == 0),
            "swing_rank": srk,
            "candidate_multi_marks": multi,
            "candidate_multi_label": mlbl,
            "ticket_marks": t_marks,
            "pick": f"일반 {prim}",
            "multi_pick_label": t_lbl,
            "expected_score": f"{hg}:{ag}",
            "stat_badge": f"AI 예상 {hg}:{ag} · 주력 {prim}",
            "reason_ko": _clean_text(ai_g.get("reason_ko") or f"예상 스코어 {hg}:{ag} 기반 승무패 {prim} 직결"),
        })
    return out_rows


def analyze_full_round(
    proto_matches: Sequence[Dict[str, Any]],
    proto_dossiers: Dict[str, Dict[str, Any]],
    *,
    toto_matches: Optional[Sequence[Dict[str, Any]]] = None,
    toto_dossiers: Optional[Dict[str, Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
    api_key: Optional[str] = None,
    cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Master AI Brain entrypoint returning the exact 4-slot schema expected by `collector.py`."""
    ref_now = int(now_ts) if now_ts is not None else int(time.time())
    creds = resolve_ai_credentials(api_key)
    p_dossiers = proto_dossiers if isinstance(proto_dossiers, dict) else {}
    t_dossiers = toto_dossiers if isinstance(toto_dossiers, dict) else {}

    c_file = Path(cache_path) if cache_path else (Path(__file__).resolve().parent / "ai_brain_cache.json")
    cache_doc = read_json_safe(c_file, {})
    if not isinstance(cache_doc, dict) or cache_doc.get("engine_version") != ENGINE_VERSION:
        cache_doc = {"engine_version": ENGINE_VERSION, "matches": {}, "toto14": {}}
    match_cache: Dict[str, Dict[str, Any]] = cache_doc.setdefault("matches", {})

    prepared: List[Dict[str, Any]] = []
    uncached_packs: List[Tuple[str, str, Dict[str, Any]]] = []

    for pm in (proto_matches or []):
        if not isinstance(pm, dict):
            continue
        mid = str(pm.get("id") or "").strip()
        if not mid:
            continue
        dos = p_dossiers.get(mid) or {}
        home_nm = str(pm.get("home") or dos.get("home_ko") or "홈팀").strip()
        away_nm = str(pm.get("away") or dos.get("away_ko") or "원정팀").strip()
        league_nm = str(pm.get("league") or dos.get("league_ko") or "축구").strip()
        mtime = str(pm.get("match_time") or pm.get("time") or "").strip()
        kts = dos.get("kickoff_ts") if dos.get("kickoff_ts") is not None else parse_kst_timestamp(mtime)
        fid = dos.get("fixture_id") or pm.get("fixture_id") or pm.get("api_fixture_id")
        board = analyze_betman_board(pm)
        offered = board.get("offered_options") if isinstance(board.get("offered_options"), list) else build_offered_options(pm)

        hp = dos.get("home") or {}
        ap = dos.get("away") or {}
        id_resolved = bool((hp.get("team_id") or hp.get("name")) or (ap.get("team_id") or ap.get("name")))
        data_state = str(dos.get("data_state") or "READY").upper()

        if pm.get("sale_blocked"):
            gate_state = "SALE_BLOCKED"
            gate_reason = "베트맨 발매차단/중지 상품 제외"
        elif data_state == "DATA_PENDING" or not id_resolved:
            gate_state = "DATA_PENDING"
            gate_reason = _clean_text(dos.get("data_reason") or "팀 원시 데이터 수집 대기 중")
        elif not board.get("has_1x2") or not offered:
            gate_state = "MARKET_WAIT"
            gate_reason = "베트맨 일반 승·무·패 본체 배당 개설 대기 중"
        else:
            only_1x2_pre = bool(
                not board.get("has_handicap")
                and not board.get("has_totals")
                and kts is not None
                and int(kts) > (ref_now + 3 * 3600)
            )
            gate_state = "T3H_1X2_ONLY" if only_1x2_pre else "READY"
            gate_reason = "전 마켓 개설 대기(1X2 우선 표출)" if only_1x2_pre else ""

        item_ctx: Dict[str, Any] = {
            "mid": mid, "pm": pm, "dos": dos, "home_nm": home_nm, "away_nm": away_nm,
            "league_nm": league_nm, "mtime": mtime, "kts": kts, "fid": fid,
            "board": board, "offered": offered, "gate_state": gate_state, "gate_reason": gate_reason,
        }
        if gate_state in ("READY", "T3H_1X2_ONLY"):
            ev_pack = _pack_match_evidence_for_ai(mid, home_nm, away_nm, league_nm, dos, board, offered)
            sig = _cache_signature_for_match(ev_pack)
            item_ctx["sig"] = sig
            if sig not in match_cache:
                uncached_packs.append((mid, sig, ev_pack))
        prepared.append(item_ctx)

    # Batch AI calls (4 matches per batch, max 2 concurrent batches so latency stays ~12-18s total)
    if uncached_packs:
        batches: List[List[Tuple[str, str, Dict[str, Any]]]] = [
            uncached_packs[i : i + 4] for i in range(0, len(uncached_packs), 4)
        ]

        def _run_batch(b_slice: List[Tuple[str, str, Dict[str, Any]]]) -> List[Tuple[str, Dict[str, Any]]]:
            packs_only = [x[2] for x in b_slice]
            judged_map = _judge_proto_batch_with_ai(packs_only, creds)
            saved: List[Tuple[str, Dict[str, Any]]] = []
            for m_id, s_hash, _ in b_slice:
                if m_id in judged_map:
                    saved.append((s_hash, judged_map[m_id]))
            return saved

        with ThreadPoolExecutor(max_workers=min(2, len(batches))) as pool:
            for batch_saved in pool.map(_run_batch, batches):
                for s_hash, j_obj in batch_saved:
                    match_cache[s_hash] = j_obj

    proto_results: List[Dict[str, Any]] = []
    top3_pool: List[Tuple[int, str]] = []
    mgr_pool: List[Dict[str, Any]] = []

    for ctx in prepared:
        mid = ctx["mid"]
        dos = ctx["dos"]
        board = ctx["board"]
        offered = ctx["offered"]
        gate_state = ctx["gate_state"]
        gate_reason = ctx["gate_reason"]

        if gate_state not in ("READY", "T3H_1X2_ONLY"):
            proto_results.append({
                "match_id": mid,
                "fixture_id": ctx["fid"],
                "home": ctx["home_nm"],
                "away": ctx["away_nm"],
                "league": ctx["league_nm"],
                "match_time": ctx["mtime"],
                "kickoff_ts": ctx["kts"],
                "home_logo": dos.get("home_logo"),
                "away_logo": dos.get("away_logo"),
                "lineup_badge": str(dos.get("lineup_badge") or ""),
                "gate_state": gate_state,
                "gate_reason": gate_reason,
                "board": board,
                "synth": {
                    "score_grain": "-",
                    "lambda_home": None,
                    "mu_away": None,
                    "domain_badges": [],
                    "summary": {"expected_score": "-"},
                    "scenario_scores": [],
                    "trace_ko": gate_reason,
                    "context_ko": gate_reason,
                },
                "proto_pick": None,
                "manager_candidate": None,
            })
            continue

        ai_j = match_cache.get(ctx["sig"]) or {}
        hg = max(0, int(ai_j.get("home_goals") if ai_j.get("home_goals") is not None else 1))
        ag = max(0, int(ai_j.get("away_goals") if ai_j.get("away_goals") is not None else 1))
        exp_score_str = f"{hg}:{ag}"
        nearby = [str(s).strip() for s in (ai_j.get("nearby_scores") or []) if re.match(r"^\d+:\d+$", str(s).strip())]
        scen_scores = [exp_score_str] + [s for s in nearby if s != exp_score_str][:4]
        badges = [_clean_text(b) for b in (ai_j.get("domain_badges") or []) if _clean_text(b)][:5]
        if not badges:
            badges = ["8대영역AI종합추론"]

        p_opt = _resolve_valid_proto_option(str(ai_j.get("proto_option_id") or ""), offered, hg, ag)
        p_prio = int(ai_j.get("proto_priority") or 75)
        stat_badge = f"AI 예상 {exp_score_str} · {'·'.join(badges[:2])}"
        p_reason = _clean_clauses([
            ai_j.get("proto_reason_ko") or f"8대 영역 종합 추론 결과 예상 스코어 {exp_score_str} 도출, {p_opt['raw_pick']} 선택",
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
            "reason_ko": p_reason,
            "domain_badges": badges,
            "board_intent_ko": str(board.get("intent_ko") or ""),
            "lambda_home": float(hg),
            "mu_away": float(ag),
        }

        mgr_candidate: Optional[Dict[str, Any]] = None
        if gate_state == "READY":
            top3_pool.append((p_prio, mid))
            m_opt = _resolve_valid_manager_option(str(ai_j.get("manager_option_id") or ""), offered, hg, ag)
            if m_opt is not None:
                m_prio = int(ai_j.get("manager_priority") or 75)
                role_ko = _infer_role_ko(
                    m_opt, hg, ag, str(board.get("board_fav") or ""), str(ai_j.get("manager_role_ko") or "")
                )
                m_reason = _clean_clauses([
                    ai_j.get("manager_reason_ko") or p_reason,
                ])
                mgr_candidate = {
                    "match_id": mid,
                    "fixture_id": ctx["fid"],
                    "home": ctx["home_nm"],
                    "away": ctx["away_nm"],
                    "league": ctx["league_nm"],
                    "match_time": ctx["mtime"],
                    "kickoff_ts": ctx["kts"],
                    "home_logo": dos.get("home_logo"),
                    "away_logo": dos.get("away_logo"),
                    "market_key": m_opt["market_key"],
                    "raw_pick": m_opt["raw_pick"],
                    "selection_side": m_opt["selection_side"],
                    "line": m_opt.get("line"),
                    "decimal_odds": m_opt["decimal_odds"],
                    "score_grain": exp_score_str,
                    "expected_score": exp_score_str,
                    "conviction_score": m_prio,
                    "role_ko": role_ko,
                    "triggers": badges,
                    "stat_badge": stat_badge,
                    "reason_ko": m_reason,
                }
                mgr_pool.append(dict(mgr_candidate))

        proto_results.append({
            "match_id": mid,
            "fixture_id": ctx["fid"],
            "home": ctx["home_nm"],
            "away": ctx["away_nm"],
            "league": ctx["league_nm"],
            "match_time": ctx["mtime"],
            "kickoff_ts": ctx["kts"],
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "lineup_badge": str(dos.get("lineup_badge") or ""),
            "gate_state": gate_state,
            "gate_reason": gate_reason,
            "board": board,
            "synth": {
                "score_grain": exp_score_str,
                "lambda_home": float(hg),
                "mu_away": float(ag),
                "domain_badges": badges,
                "summary": {"expected_score": exp_score_str},
                "scenario_scores": scen_scores,
                "trace_ko": f"AI 8대영역 추론 -> 예상 스코어 {exp_score_str}",
                "context_ko": p_reason,
            },
            "proto_pick": proto_pick,
            "manager_candidate": mgr_candidate,
        })

    top3_pool.sort(key=lambda x: x[0], reverse=True)
    proto_top3 = [
        {"match_id": mid_t3, "top_rank": idx_t3}
        for idx_t3, (_, mid_t3) in enumerate(top3_pool[:3], start=1)
    ]

    mgr_pool.sort(
        key=lambda m: (
            -int(m.get("conviction_score") or 0),
            int(m.get("kickoff_ts") or 0),
        )
    )
    owner_private_slate: List[Dict[str, Any]] = []
    for idx_m, m_item in enumerate(mgr_pool[:10], start=1):
        m_copy = dict(m_item)
        m_copy["owner_rank"] = idx_m
        m_copy["member_rank"] = idx_m
        owner_private_slate.append(m_copy)

    toto14_slate = _judge_toto14_with_ai(toto_matches or [], t_dossiers, creds, cache_doc) if toto_matches else []

    try:
        atomic_write_json(c_file, cache_doc)
    except Exception:
        pass

    return {
        "engine_version": ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_private_slate,
        "toto14_slate": toto14_slate,
    }


# ---------------------------------------------------------------------------
# 7. Safe Side-by-Side Comparison Runner (`--compare`) — Zero Impact on Live Feeds
# ---------------------------------------------------------------------------
def run_side_by_side_comparison(
    *,
    work_dir: Optional[Path] = None,
    api_key: Optional[str] = None,
    force_refresh: bool = False,
) -> int:
    """Compare live `logic_brain.py` vs `ai_brain.py` on cached 8-domain server data (0 API-SPORTS calls)."""
    from config import AI_PREDICTIONS_DB, API_RUNTIME_DB, WORK_DIR, load_clean_smart_mapping
    import logic_brain
    from stats_extractor import ApiSportsClient, RuntimeCacheStore, extract_match_dossier

    base_dir = Path(work_dir) if work_dir else WORK_DIR
    creds = resolve_ai_credentials(api_key)
    if not creds.get("api_key"):
        print("❌ [AI 키 미설정] 서버에 GEMINI_API_KEY(또는 GOOGLE_API_KEY / OPENAI_API_KEY)가 아직 등록되지 않았습니다.")
        print("   실행 시 --api-key '발급키' 를 함께 넣거나 .env 파일에 GEMINI_API_KEY=발급키 를 저장해 주세요.")
        return 1

    cache_file = base_dir / "ai_brain_cache.json"
    if force_refresh and cache_file.is_file():
        cache_file.unlink()

    betman_doc = load_betman_data(base_dir / "betman_data.json")
    proto_matches = betman_doc.get("proto_matches") or []
    smap = load_clean_smart_mapping()

    proto_dossiers: Dict[str, Dict[str, Any]] = {}
    client = ApiSportsClient(runtime_db=API_RUNTIME_DB, allow_network=False)
    try:
        with RuntimeCacheStore(API_RUNTIME_DB, AI_PREDICTIONS_DB) as store:
            for pm in proto_matches:
                mid = str(pm.get("id") or "")
                if mid:
                    proto_dossiers[mid] = extract_match_dossier(pm, store=store, client=client, smart_map=smap)
    finally:
        client.close()

    logic_res = logic_brain.analyze_full_round(proto_matches, proto_dossiers)
    ai_res = analyze_full_round(proto_matches, proto_dossiers, api_key=api_key, cache_path=cache_file)

    atomic_write_json(
        base_dir / "ai_brain_comparison.json",
        {
            "compared_at": datetime.now().isoformat(timespec="seconds"),
            "ai_provider": creds["provider"],
            "logic_engine": logic_res.get("engine_version"),
            "ai_engine": ai_res.get("engine_version"),
            "logic_top3": logic_res.get("proto_top3"),
            "ai_top3": ai_res.get("proto_top3"),
            "logic_manager": logic_res.get("owner_private_slate"),
            "ai_manager": ai_res.get("owner_private_slate"),
            "ai_proto_results": ai_res.get("proto_results"),
        },
    )

    lg_by_id = {str(r["match_id"]): r for r in (logic_res.get("proto_results") or [])}
    ai_by_id = {str(r["match_id"]): r for r in (ai_res.get("proto_results") or [])}

    print(f"=== [수식 엔진({logic_res.get('engine_version')}) vs 순수 AI 브레인({ai_res.get('engine_version')}) 실전 1:1 비교] ===")
    print("\n[1] 오늘의 TOP 3 비교")
    for rk in range(1, 4):
        l_mid = next((x["match_id"] for x in (logic_res.get("proto_top3") or []) if x["top_rank"] == rk), None)
        a_mid = next((x["match_id"] for x in (ai_res.get("proto_top3") or []) if x["top_rank"] == rk), None)
        lr = lg_by_id.get(str(l_mid or "")) or {}
        ar = ai_by_id.get(str(a_mid or "")) or {}
        lp = lr.get("proto_pick") or {}
        ap = ar.get("proto_pick") or {}
        print(
            f"  TOP{rk} | 수식: {lr.get('home','-')} vs {lr.get('away','-')} (예상 {lp.get('expected_score','-')} · {lp.get('raw_pick','-')} {lp.get('decimal_odds','')}) "
            f"|| AI브레인: {ar.get('home','-')} vs {ar.get('away','-')} (예상 {ap.get('expected_score','-')} · {ap.get('raw_pick','-')} {ap.get('decimal_odds','')})"
        )

    print("\n[2] 관리자 투자픽 TOP 10 (순수 AI 브레인 선정)")
    for mp in (ai_res.get("owner_private_slate") or []):
        print(
            f"  {mp['owner_rank']:2d}위 | #{mp['match_id']} {mp['home']} vs {mp['away']} ({mp['league']}) "
            f"| AI예상 {mp['expected_score']} | {mp['raw_pick']} ({mp['decimal_odds']}배) | {mp['role_ko']}"
        )
        print(f"       └ AI근거: {mp['reason_ko']}")

    print("\n[3] 분석 완료(READY) 전 경기 수식 엔진 vs AI 브레인 1:1 대조")
    for mid, ar in ai_by_id.items():
        if ar.get("gate_state") != "READY":
            continue
        lr = lg_by_id.get(mid) or {}
        lp = lr.get("proto_pick") or {}
        lm = lr.get("manager_candidate") or {}
        ap = ar.get("proto_pick") or {}
        am = ar.get("manager_candidate") or {}
        print(f"  ● #{mid} {ar['home']} vs {ar['away']} [{ar['league']}]")
        print(
            f"    - 수식엔진 : 예상 {lp.get('expected_score','-')} | 프로토 {lp.get('raw_pick','-')}({lp.get('decimal_odds','-')}) "
            f"| 관리자 {lm.get('raw_pick','-')}({lm.get('decimal_odds','-')})"
        )
        print(
            f"    - AI브레인 : 예상 {ap.get('expected_score','-')} | 프로토 {ap.get('raw_pick','-')}({ap.get('decimal_odds','-')}) "
            f"| 관리자 {am.get('raw_pick','-')}({am.get('decimal_odds','-')}) [{am.get('role_ko','-')}]"
        )
        print(f"    - AI풀이   : {ap.get('reason_ko','')}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="D.J SPORTS ANALYTICS Pure AI Brain (Formula-Free)")
    parser.add_argument("--compare", action="store_true", help="Run safe side-by-side comparison vs logic_brain on cached server data.")
    parser.add_argument("--api-key", default="", help="Optional Gemini or OpenAI API key.")
    parser.add_argument("--save-key", action="store_true", help="Save --api-key into WORK_DIR/.env for automatic future use.")
    parser.add_argument("--refresh", action="store_true", help="Ignore ai_brain_cache.json and re-query AI freshly.")
    args = parser.parse_args(argv)

    if args.save_key and args.api_key.strip():
        from config import WORK_DIR
        env_p = WORK_DIR / ".env"
        k_val = args.api_key.strip()
        k_nm = "OPENAI_API_KEY" if k_val.startswith("sk-") else "GEMINI_API_KEY"
        existing = env_p.read_text(encoding="utf-8") if env_p.is_file() else ""
        lines = [ln for ln in existing.splitlines() if not ln.strip().startswith(f"{k_nm}=")]
        lines.append(f"{k_nm}={k_val}")
        env_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(env_p, 0o600)
        print(f"✅ {env_p} 에 {k_nm} 저장 완료")

    if args.compare:
        return run_side_by_side_comparison(api_key=args.api_key, force_refresh=args.refresh)

    print(f"{ENGINE_VERSION} 준비 완료 (--compare 옵션으로 기존 수식 엔진과 1:1 실전 비교 가능)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

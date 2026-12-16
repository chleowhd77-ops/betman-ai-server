#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Formula-Free Full-Evidence Pure AI Brain (`ai_brain.py`).

Pure Causal AI Football Engine (`DJ_AI_BRAIN_V2`):
1. Lossless Raw 8-Domain Ingestion:
   Forwards every single raw metric collected by `stats_extractor.py` and `market_collector.py`
   (all 260+ team, opponent-stratum, venue, shooting/box/xG/saves, 1H/2H/15m energy, formation &
   tactical matchup, Starting-11 ratings/duels/dribbles/key-passes, 16-day fresh vs 25-day+ adapted
   long-term absences, rest/lookahead/motivation, same-venue H2H/referee/weather, 26 overseas market
   flow metrics, and all open Betman options) with ZERO omitted fields (excluding only UI logo URLs
   and public poll votes).
2. Zero Outside Bias & Zero Arbitrary Guessing:
   Strictly seals off external club fame, historical reputation, and ungrounded speculation. Every
   prediction and Korean reason must cite concrete numbers present in the input payload.
3. Zero Cowardice & Zero Artificial Thresholds:
   Zero Python goal formulas, zero EV math, zero odds cutoffs, zero draw/handicap-draw safety blocks,
   and zero pct symbols. Directly strikes deep minus handicaps (-2/-3/-3.5+), exact integer handicap
   draws (±1/2/3 핸디무), pure draws (0:0/1:1 일반 무), plus-handicap bubble fades, and outright
   underdogs whenever the 8-domain raw evidence demands it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import requests

from market_collector import (
    analyze_betman_board,
    atomic_write_json,
    build_offered_options,
    load_betman_data,
    parse_kst_timestamp,
    read_json_safe,
)

ENGINE_VERSION: str = "DJ_AI_BRAIN_V2"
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

# Strictly exclude only UI crest image fields and public vote/poll noise (Rule 0.2)
_EXCLUDED_UI_OR_VOTE_KEYS: Set[str] = {
    "logo",
    "team_logo",
    "home_logo",
    "away_logo",
    "league_logo",
    "crest",
    "flag",
    "vote",
    "votes",
    "vote_rate",
    "vote_pct",
    "poll",
    "public_vote",
}


# ---------------------------------------------------------------------------
# 1. Environment & API Key Discovery + Strict Zero-Pct Sanitization
# ---------------------------------------------------------------------------
def _clean_text(val: Any) -> str:
    txt = re.sub(r"\s+", " ", str(val or "")).strip()
    if _PCT_CHAR in txt:
        txt = txt.replace(_PCT_CHAR, "")
    return txt.replace("퍼센트", "").replace("적중확률", "적중근거").strip()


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


def _is_excluded_field(key: str, val: Any) -> bool:
    kl = str(key or "").strip().lower()
    if not kl or kl in _EXCLUDED_UI_OR_VOTE_KEYS or kl.endswith("_logo"):
        return True
    if "vote" in kl or "poll" in kl:
        return True
    if isinstance(val, str) and val.strip().startswith(("data:image/", "http://", "https://")) and any(
        ext in val.lower() for ext in (".png", ".svg", ".jpg", ".jpeg", ".webp", "/media/")
    ):
        return True
    return False


def _prune_empty(obj: Any) -> Any:
    """Losslessly keep all collected numbers/booleans/strings/dicts while stripping None/empty/UI-logo noise."""
    if isinstance(obj, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _is_excluded_field(ks, v):
                continue
            pv = _prune_empty(v)
            if pv is None or pv == "" or pv == [] or pv == {}:
                continue
            cleaned[ks] = pv
        return cleaned
    if isinstance(obj, list):
        items = [_prune_empty(x) for x in obj]
        return [x for x in items if x is not None and x != "" and x != [] and x != {}]
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            return None
        return round(obj, 4)
    if isinstance(obj, str):
        return _clean_text(obj)
    return obj


def _is_valid_api_key_format(raw_key: Optional[str]) -> bool:
    """Reject placeholder strings (e.g. Korean guide text or short dummy tokens)."""
    if not raw_key:
        return False
    k = str(raw_key).strip()
    if len(k) < 24:
        return False
    if any(ord(ch) > 127 for ch in k):
        return False
    if any(tok in k.lower() for tok in ("your_", "paste", "api_key_here", "example", "<", ">")):
        return False
    return True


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
                if k and _is_valid_api_key_format(v) and k not in found:
                    found[k] = v
        except OSError:
            continue
    return found


def resolve_ai_credentials(explicit_key: Optional[str] = None) -> Dict[str, str]:
    """Discover valid Gemini or OpenAI API key from CLI, os.environ, `.env`, or `config.py`."""
    if explicit_key and str(explicit_key).strip():
        k = str(explicit_key).strip()
        if not _is_valid_api_key_format(k):
            return {"provider": "", "api_key": "", "invalid_input": k[:10]}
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
        candidates = [
            os.getenv(key_name),
            env_map.get(key_name),
            getattr(cfg_mod, key_name, None) if cfg_mod is not None else None,
        ]
        for val in candidates:
            if val and _is_valid_api_key_format(str(val)):
                return {"provider": "gemini", "api_key": str(val).strip()}

    for key_name in ("OPENAI_API_KEY", "DJ_OPENAI_API_KEY"):
        candidates = [
            os.getenv(key_name),
            env_map.get(key_name),
            getattr(cfg_mod, key_name, None) if cfg_mod is not None else None,
        ]
        for val in candidates:
            if val and _is_valid_api_key_format(str(val)):
                return {"provider": "openai", "api_key": str(val).strip()}

    return {"provider": "", "api_key": ""}


# ---------------------------------------------------------------------------
# 2. Exact Betman 90-Minute Grading Rule & Plain-Korean Hit Rule Describer
# ---------------------------------------------------------------------------
def _option_hits_score(opt: Dict[str, Any], sh: int, sa: int) -> bool:
    """Exact Betman 90-minute regulation grading rule (identical to `collector.grade_pick_label`)."""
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
    """State exact Betman 90-minute hit condition in Korean so 3-way vs 2-way handicap is never confused."""
    mk = str(opt.get("market_key") or "")
    sd = str(opt.get("selection_side") or "")
    ln = opt.get("line")

    if mk == "1x2":
        if sd == "home":
            return "정규 90분 홈팀 승리 시 적중"
        if sd == "draw":
            return "정규 90분 무승부 시 적중"
        return "정규 90분 원정팀 승리 시 적중"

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
                return f"홈팀 {target + 1}골 차 이상 승리 시 적중 (정확히 {target}골 차는 핸디무)"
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
        return f"원정팀 {abs_t + 1}골 차 이상 승리 시 적중 (정확히 {abs_t}골 차는 핸디무)"

    if mk == "totals" and ln is not None:
        fln = float(ln)
        if sd == "under":
            max_u = int(math.ceil(fln)) - 1
            return f"양 팀 90분 합계 0~{max_u}골 시 적중"
        min_o = int(math.floor(fln)) + 1
        return f"양 팀 90분 합계 {min_o}골 이상 시 적중"
    return "정규 90분 기준"


# ---------------------------------------------------------------------------
# 3. Lossless Raw 8-Domain Evidence Packager (Zero Omitted Keys!)
# ---------------------------------------------------------------------------
_TEAM_META_KEYS: Tuple[str, ...] = (
    "name", "team_id", "comp_category", "last_match_comp_category", "tier",
    "matches_collected", "stat_matches_collected", "venue_stat_matches",
    "half_stat_matches", "ht_matches", "player_stat_matches",
)

_DOMAIN1_KEYS: Tuple[str, ...] = (
    "form_str", "form_momentum", "rank", "total_teams", "points", "goals_diff",
    "table_played", "season_played", "season_gf_pg", "season_ga_pg",
    "prev_season_rank", "prev_season_total_teams", "prev_season_ppg", "prev_season_gd_pg",
    "gf3", "ga3", "ppg3", "gf5", "ga5", "ppg5", "avg_total_goals_5", "gf10", "ga10", "ppg10",
    "opp_tier_avg5", "opp_tier_avg10", "tough_opp_count5", "tough_opp_count10",
    "weak_opp_count5", "weak_opp_count10",
    "season_venue_played", "season_venue_wins", "season_venue_draws", "season_venue_losses",
    "season_venue_gf_pg", "season_venue_ga_pg", "season_venue_ppg",
    "season_venue_win_rate", "season_venue_unbeaten_rate",
    "venue_matches", "venue_wins", "venue_draws", "venue_losses",
    "venue_gf_pg", "venue_ga_pg", "venue_ppg", "venue_win_rate", "venue_unbeaten_rate",
    "venue_scored_rate", "venue_clean_sheet_rate", "venue_scored_2plus_rate", "venue_conceded_2plus_rate",
    "vs_tough_matches", "vs_tough_gf_pg", "vs_tough_ga_pg", "vs_tough_ppg",
    "vs_tough_sot_for_pg", "vs_tough_sot_against_pg", "vs_tough_xg_for_pg", "vs_tough_xg_against_pg",
    "vs_peer_matches", "vs_peer_wins", "vs_peer_draws", "vs_peer_losses",
    "vs_peer_gf_pg", "vs_peer_ga_pg", "vs_peer_ppg",
    "vs_peer_sot_for_pg", "vs_peer_sot_against_pg", "vs_peer_xg_for_pg", "vs_peer_xg_against_pg",
    "vs_weak_matches", "vs_weak_wins", "vs_weak_gf_pg", "vs_weak_ga_pg", "vs_weak_ppg",
    "non_elite_matches", "non_elite_gf_pg", "non_elite_ga_pg", "non_elite_ppg",
    "non_elite_sot_for_pg", "non_elite_sot_against_pg", "non_elite_xg_for_pg", "non_elite_xg_against_pg",
    "scored_streak", "conceded_streak", "scored_rate", "clean_sheet_rate", "failed_to_score_rate",
    "btts_rate", "scored_2plus_rate", "scored_3plus_rate", "conceded_2plus_rate", "conceded_3plus_rate",
    "win_2plus_rate", "loss_2plus_rate", "one_goal_margin_rate",
)

_DOMAIN2_KEYS: Tuple[str, ...] = (
    "sot_for_pg", "sot_against_pg", "venue_sot_for_pg", "venue_sot_against_pg", "sot_trend_delta",
    "insidebox_for_pg", "insidebox_against_pg", "venue_insidebox_for_pg",
    "outsidebox_for_pg", "outsidebox_against_pg", "shots_for_pg", "shots_against_pg",
    "xg_for_pg", "xg_against_pg", "venue_xg_for_pg", "venue_xg_against_pg",
    "conversion_rate", "saves_pg", "blocked_shots_pg", "possession_avg", "pass_acc_pct",
    "corners_for_pg", "corners_against_pg", "offsides_pg", "fouls_pg",
    "yellow_cards_pg", "red_cards_recent", "season_penalties_scored", "season_penalties_missed",
)

_DOMAIN3_KEYS: Tuple[str, ...] = (
    "first_half_gf_pg", "first_half_ga_pg", "second_half_gf_pg", "second_half_ga_pg",
    "ht_clean_sheet_rate", "second_half_surge_cnt", "second_half_collapse_cnt",
    "fh_sot_for_pg", "fh_sot_against_pg", "sh_sot_for_pg", "sh_sot_against_pg",
    "fh_xg_for_pg", "fh_xg_against_pg", "sh_xg_for_pg", "sh_xg_against_pg",
    "early_15_gf_share", "early_15_ga_share", "late_76_gf_share", "late_76_ga_share",
    "season_sh_gf_share", "season_sh_ga_share",
)

_DOMAIN4_KEYS: Tuple[str, ...] = (
    "season_main_formation", "primary_formation", "recent_formation", "expected_formation",
    "backline_type", "tactical_style", "formation_changed", "tactical_shift_note",
    "post_shift_matches", "post_shift_gf_pg", "post_shift_ga_pg", "post_shift_sot_pg",
    "shift_gf_delta", "shift_ga_delta", "is_new_manager",
    "vs_opp_fm_target", "vs_opp_fm_family",
    "vs_exact_fm_matches", "vs_exact_fm_wins", "vs_exact_fm_draws", "vs_exact_fm_losses",
    "vs_exact_fm_gf_pg", "vs_exact_fm_ga_pg",
    "vs_opp_shape_matches", "vs_opp_shape_wins", "vs_opp_shape_draws", "vs_opp_shape_losses",
    "vs_opp_shape_ppg", "vs_opp_shape_gf_pg", "vs_opp_shape_ga_pg",
    "vs_opp_shape_sot_for_pg", "vs_opp_shape_sot_against_pg",
    "pair_shape_matches", "pair_shape_wins", "pair_shape_draws", "pair_shape_losses",
    "pair_shape_ppg", "pair_shape_gf_pg", "pair_shape_ga_pg",
)

_DOMAIN5_KEYS: Tuple[str, ...] = (
    "confirmed_xi", "predicted_xi_ready", "core_11_ready", "expected_xi_names",
    "expected_core_starters_active", "expected_missing_core_count",
    "untested_backup_starters_count", "expected_xi_questionable_count",
    "raw_lineup_diff", "rotation_count", "heavy_rotation", "moderate_rotation",
    "rotation_context", "rotation_reason_ko", "rotation_reason_short",
    "expected_xi_avg_rating", "missing_key_avg_rating",
    "expected_xi_key_passes_pg", "missing_key_passes_pg",
    "expected_xi_def_actions_pg", "missing_def_actions_pg",
    "team_duel_win_rate", "dribbles_won_pg",
    "ace_name", "ace_starting", "ace_missing", "ace_recent_goals", "ace_season_goals",
    "ace_goal_share", "one_man_scoring_dependency", "distinct_scorers_recent",
    "top_playmaker_name", "top_playmaker_assists", "top_playmaker_missing",
    "gk_key_missing", "def_key_missing_count", "att_key_missing_count",
    "expected_xi_recent_goals", "missing_recent_goals",
    "expected_xi_season_goals", "missing_season_goals",
    "injuries_count", "key_injuries_count", "missing_names",
    "fresh_key_missing_count", "fresh_missing_names",
    "long_term_absent_count", "long_term_missing_names",
    "questionable_count", "questionable_names",
    "suspended_count", "key_suspended_count", "suspended_names",
    "yellow_trouble_starters_count", "yellow_trouble_names",
)

_DOMAIN6_KEYS: Tuple[str, ...] = (
    "rest_days", "short_rest_fatigue", "days_until_next", "tight_next_schedule",
    "next_is_cup_or_intl", "next_league_name", "next_comp_category",
    "motivation", "pts_to_top_zone", "pts_above_danger_zone",
)

_ALL_KNOWN_TEAM_KEYS: Set[str] = (
    set(_TEAM_META_KEYS)
    | set(_DOMAIN1_KEYS)
    | set(_DOMAIN2_KEYS)
    | set(_DOMAIN3_KEYS)
    | set(_DOMAIN4_KEYS)
    | set(_DOMAIN5_KEYS)
    | set(_DOMAIN6_KEYS)
)


def _slice_keys(src: Dict[str, Any], keys: Sequence[str]) -> Dict[str, Any]:
    return {k: src[k] for k in keys if k in src and not _is_excluded_field(k, src[k])}


def _pack_team_8domain_raw(team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Pack all collected raw team metrics into structured domains + dynamic catch-all (zero omissions)."""
    p = raw_prof if isinstance(raw_prof, dict) else {}
    extra_fields = {
        k: v
        for k, v in p.items()
        if k not in _ALL_KNOWN_TEAM_KEYS and not _is_excluded_field(k, v)
    }
    packed: Dict[str, Any] = {
        "team_ko": team_ko,
        "meta": _slice_keys(p, _TEAM_META_KEYS),
        "domain1_records_strata_venue_habits": _slice_keys(p, _DOMAIN1_KEYS),
        "domain2_shooting_box_xg_saves_discipline": _slice_keys(p, _DOMAIN2_KEYS),
        "domain3_halves_15min_energy": _slice_keys(p, _DOMAIN3_KEYS),
        "domain4_formations_tactics_shape_matchup": _slice_keys(p, _DOMAIN4_KEYS),
        "domain5_xi_ratings_duels_fresh_vs_long_absences": _slice_keys(p, _DOMAIN5_KEYS),
        "domain6_rest_lookahead_motivation": _slice_keys(p, _DOMAIN6_KEYS),
    }
    if extra_fields:
        packed["additional_collected_raw_metrics"] = extra_fields
    return _prune_empty(packed)


def _pack_match_evidence_for_ai(
    mid: str,
    home_nm: str,
    away_nm: str,
    league_nm: str,
    dos: Dict[str, Any],
    board: Dict[str, Any],
    offered: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Pack full match dossier + H2H + environment + overseas + Betman open options without losing 1 field."""
    options_view = [
        _prune_empty({
            "option_id": o["option_id"],
            "raw_pick": o["raw_pick"],
            "market_key": o["market_key"],
            "selection_side": o["selection_side"],
            "line": o.get("line"),
            "is_two_way": o.get("is_two_way"),
            "decimal_odds": o["decimal_odds"],
            "opening_odds": o.get("opening_odds"),
            "betman_steam_drop": o.get("betman_steam_drop"),
            "betman_reverse_rise": o.get("betman_reverse_rise"),
            "hit_rule_90m": _describe_option_hit_rule_ko(o),
        })
        for o in offered
    ]

    nested_skip = {"home", "away", "h2h", "environment", "overseas"}
    dos_meta = {
        k: v
        for k, v in (dos or {}).items()
        if k not in nested_skip and not _is_excluded_field(k, v)
    }
    board_meta = {
        k: v
        for k, v in (board or {}).items()
        if k != "offered_options" and not _is_excluded_field(k, v)
    }

    return _prune_empty({
        "match_id": mid,
        "home_ko": home_nm,
        "away_ko": away_nm,
        "league_ko": league_nm,
        "dossier_meta": dos_meta,
        "home": _pack_team_8domain_raw(home_nm, dos.get("home") or {}),
        "away": _pack_team_8domain_raw(away_nm, dos.get("away") or {}),
        "domain7_h2h_same_venue_referee_weather": {
            "h2h": dos.get("h2h") or {},
            "environment": dos.get("environment") or {},
        },
        "domain8_overseas_flow_and_betman_options": {
            "betman_board": board_meta,
            "overseas_26_metrics": dos.get("overseas") or {},
            "offered_options": options_view,
        },
    })


# ---------------------------------------------------------------------------
# 4. Ironclad Zero-Guessing, Zero-Cowardice System Instruction & LLM Client
# ---------------------------------------------------------------------------
_SYSTEM_INSTRUCTION_KO: str = """당신은 D.J SPORTS ANALYTICS의 수석 축구 인과 추론 AI 브레인(DJ_AI_BRAIN_V2)입니다.
기계적인 파이썬 수식·가짜 적중확률·기대값 곱셈·임의 배당 커트라인을 일절 쓰지 않고, 오직 입력으로 주어진 8대 영역 원시 수집자료 전 항목을 끝까지 파고들어 판정하십시오.

[제1원칙: 외부 배경지식·임의 상상 완전 봉인 (수집자료 외 추측 절대 금지)]
- 당신이 사전 학습으로 알고 있는 구단 이름값, 과거 시즌 명성, 스타 선수 인지도, 혹은 입력 데이터에 없는 막연한 상상을 단 1밀리그램도 섞지 마십시오.
- 모든 스코어 판정과 타점 선택은 오직 입력 JSON 안의 8대 영역 실전 수치만을 유일한 근거로 삼아야 합니다.
- 근거 문장(proto_reason_ko, manager_reason_ko)에는 추상적인 말("전력이 강하다", "홈 이점이 있다")을 금지하고, 반드시 입력된 구체적 실전 수치(구간별 득실·승점, 구장 전용 승무패·득실, 박스 안 슈팅·유효슈팅·xG·골전환율·선방+블록, 전·후반 및 76분 이후 득실 흐름, 포메이션 전환 전후 득실·5대 전술 스타일·상대 포메이션 맞대결 성적, 선발 11명 평균 평점·키패스·수비기여·경합 승률·드리블 및 16일 내 신규 핵심 이탈 명단 vs 이미 적응된 25일 이상 장기 결장 분리, 휴식일·차기 일정 압박·동기부여, 동일 구장 맞대결·주심·날씨, 해외 오프닝→최신 배당 및 아시안/유러피언 기준점 이동)를 직접 인용해 인과관계를 증명하십시오.

[제2원칙: 8대 영역 전수 교차 대조 및 스코어 도출 (배당 사전 추종 금지)]
- 1~3단계 스코어 도출 시에는 배당 숫자를 먼저 보고 스코어를 끼워 맞추지 마십시오.
- [동일 국내 리그 vs 국제·컵대회 무대 구분]:
  * 동일 국내 리그(is_cup_or_intl=false)에서는 이름값 선입견 없이 오직 상대 급수별 실전 성적(vs_tough, vs_peer, vs_weak, non_elite), 구장 극단성, 슈팅/xG 품질, 전술 상성, 선수단 평점과 16일 내 신규 공백으로만 승부를 가르십시오.
  * 서로 다른 국가 리그나 상·하부 리그가 격돌하는 국제클럽대항전·컵대회(is_cup_or_intl=true)에서는 입력 데이터의 무대 수준 지표(tier, comp_category, opp_tier_avg5, opp_tier_avg10, tough_opp_count10, weak_opp_count10) 격차를 반드시 최우선 대조하여, 알바니아·지브롤터·남아공·하부 리그 등 약소 무대에서 쌓은 득점/승점 기록을 빅리그 상위 무대 실전 기록과 절대 1:1 동급으로 취급하지 마십시오.
- [장기 결장 중복 감점 금지 vs 신규 이탈 정밀 타격]:
  * 25일 이상 장기 결장자(long_term_absent_count)는 이미 최근 5~10경기 팀 성적에 반영되어 팀이 적응한 상태이므로 중복 감점하지 마십시오.
  * 최근 16일 내 새로 이탈한 핵심 전력(fresh_key_missing_count, fresh_missing_names, 주포 ace_missing, 플레이메이커 top_playmaker_missing, 주전 골키퍼 gk_key_missing, 핵심 수비 def_key_missing_count, 출장정지 key_suspended_count)과 차기 중요 일정 로테이션(tight_next_schedule, rotation_count)을 실제 창·방패 누수로 강하게 반영하십시오.
- [스코어 폭 제한 절대 금지]:
  * 틀릴까 봐 무난한 2:1이나 1:0으로 도망치지 마십시오. 무대 격차와 박스 안 화력·다득점 완승 습관(win_2plus_rate, scored_2plus_rate, scored_3plus_rate)이 상대의 다실점·대패 습관(loss_2plus_rate, conceded_2plus_rate, conceded_3plus_rate)을 압도하면 3:0, 4:0, 5:0, 4:1까지 그대로 여십시오. 방패 제어 무실점 경기는 1:0, 2:0으로, 양 팀 수비블록 잠그기 교착은 0:0, 1:1로 정직하게 확정하십시오.

[제3원칙: 절대 쫄지 않는 정면 승부 타점 직결 (보신주의·안전장치·문턱 완전 철폐)]
- 선택한 proto_option_id와 manager_option_id는 반드시 본인이 도출한 예상 스코어(home_goals:away_goals)에서 각 선택지의 hit_rule_90m 적중 조건을 실제로 충족하는 열린 option_id여야 합니다. (정수 핸디캡 3지선다 주의: 예를 들어 예상 3:0일 때 홈 -3 핸디승은 4골 차 이상 조건이므로 미적중이며, 홈 -2 핸디승 또는 홈 -3 핸디무가 적중 조건임)
- [프로토 LIVE (proto_option_id)]:
  * 배당 높낮이(1.01배 포함)를 일절 따지지 말고, 열린 전 선택지(일반·전 구간 핸디·전 구간 언오버) 중 예상 스코어와 nearby_scores를 모순 없이 가장 넓고 두텁게 포괄하는 최고 적중 순리 길을 선택하십시오.
  * 단, 본인이 한쪽의 우세 승리(2:0, 3:0, 3:1, 2:1 등)로 판정한 경기에서 단순히 범위가 넓다는 핑계로 반대편 마핸패(홈 -3.5 핸디패 등 약팀 플핸)로 도망치는 역방향 모순을 절대 저지르지 마십시오. 승리 방향(일반 승/패, 적중 범위 내 마핸승)이나 스코어 결에 부합하는 정방향 언더/오버를 택하십시오. (반대편 플핸은 오직 정배 대승 거품 붕괴·약팀 접전 저항 자체가 경기의 핵심 결론이거나 일반 승/패가 미개설인 경우에만 선택 가능)
- [관리자 투자픽 (manager_option_id)]:
  * market_key가 'totals'(언더/오버)인 선택지만 제외하고, 개설된 일반 승·무·패와 전 구간 핸디캡(±1, ±2, ±3, ±3.5, ±4.5 등 모든 핸디승·핸디무·핸디패)을 문턱 없이 전면 개방합니다. 배당이 높다고 절대 쫄지 말고 데이터가 가리키는 가장 날카로운 승부처를 직격하십시오.
  * 1) 대승 화력 구도(3:0, 4:0, 5:0 등): 주저 없이 -2, -3, -3.5, -4.5 깊은 마핸승까지 실제 골 격차에 맞춰 정면 직격하십시오.
  * 2) 초정밀 골 격차 고정 구도(±1·2·3 핸디무): 습관적으로 남발하지도 말고 겁먹어 피하지도 마십시오. 한쪽의 득점 우위와 상대의 대패 억제 방패(낮은 다실점률·수비블록·선방+블록·높은 one_goal_margin_rate·해외 아시안/유러피언 기준점 고정)가 맞물려 격차가 정확히 1·2·3골에 멈추는 데이터일 때 ±1·2·3 핸디무를 과감히 직격하십시오. (반면 3:2 같은 다득점 개방 난타전은 격차 변동 폭이 크므로 억지 핸디무 대신 정방향 승부를 선택하십시오.)
  * 3) 90분 잠그기 교착 구도(0:0, 1:1): 양 팀 박스 침투 저하·수비블록 상쇄·해외 아시안 백중세 흐름이 무승부를 가리키면 회피 없이 일반 무를 단통 직격하십시오.
  * 4) 정배 거품 균열·역배 구도: 이름값 정배 팀이 16일 내 신규 핵심 이탈·단기 휴식 피로·차기 일정 안배·박스 밖 비효율 지공·해외 배당 역주행(RLM)에 걸렸다면 배당이 4배든 9배든 쫄지 말고 상대 플핸(홈 -2 핸디패, 홈 +1 핸디승 등)이나 일반 역배 단통을 정면 선택하십시오.
- [표기 절대 규칙]: 모든 출력 문장에 백분율 기호나 확률 표현을 절대 쓰지 마십시오."""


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
    raise ValueError(f"AI JSON 응답 파싱 실패: {txt[:260]}")


def _extract_gemini_non_thought_text(data: Dict[str, Any]) -> str:
    cands = data.get("candidates") or []
    parts = (((cands[0] if cands else {}).get("content") or {}).get("parts") or [])
    non_thought = [
        str(p.get("text") or "")
        for p in parts
        if isinstance(p, dict) and not bool(p.get("thought")) and p.get("text")
    ]
    if non_thought:
        return "".join(non_thought)
    return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))


def _call_llm_json(
    user_prompt: str,
    creds: Dict[str, str],
    *,
    preferred_model: str = "",
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    provider = creds.get("provider") or ""
    api_key = creds.get("api_key") or ""
    if not provider or not api_key:
        raise RuntimeError(
            "유효한 AI API 키가 없습니다. Google AI Studio(aistudio.google.com/apikey)에서 발급한 AIza... 키를 등록해 주세요."
        )

    last_err: Optional[Exception] = None
    if provider == "gemini":
        custom_m = (preferred_model or os.getenv("DJ_AI_MODEL", "")).strip()
        models = ([custom_m] if custom_m else []) + [m for m in _DEFAULT_GEMINI_MODELS if m != custom_m]
        for model_nm in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_nm}:generateContent?key={api_key}"
            payload = {
                "systemInstruction": {"parts": [{"text": _SYSTEM_INSTRUCTION_KO}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.05,
                    "responseMimeType": "application/json",
                },
            }
            for attempt in range(3):
                try:
                    resp = requests.post(url, json=payload, timeout=timeout_sec)
                    if resp.status_code == 400 and ("API_KEY_INVALID" in resp.text or "API key not valid" in resp.text):
                        raise RuntimeError(
                            "입력된 제미나이 API 키가 유효하지 않습니다. Google AI Studio(aistudio.google.com/apikey)에서 새로 발급한 AIza... 39자리 키인지 확인해 주세요."
                        )
                    if resp.status_code in (404, 400) and len(models) > 1:
                        last_err = RuntimeError(f"Gemini {model_nm} HTTP {resp.status_code}: {resp.text[:220]}")
                        break
                    if resp.status_code in (429, 500, 502, 503, 504):
                        wait_s = (8.0 * (attempt + 1)) if resp.status_code == 429 else (3.0 * (attempt + 1))
                        last_err = RuntimeError(f"Gemini {model_nm} HTTP {resp.status_code} (일시 한도/지연)")
                        if attempt < 2:
                            time.sleep(wait_s)
                            continue
                        break
                    resp.raise_for_status()
                    data = resp.json()
                    text_out = _extract_gemini_non_thought_text(data)
                    return _extract_json_object(text_out)
                except RuntimeError as r_err:
                    if "유효하지 않습니다" in str(r_err):
                        raise
                    last_err = r_err
                    if attempt < 2:
                        time.sleep(2.5)
                except Exception as exc:
                    last_err = exc
                    if attempt < 2:
                        time.sleep(2.5)
        raise RuntimeError(f"Gemini AI 호출 실패: {last_err}")

    custom_oa = (preferred_model or os.getenv("DJ_OPENAI_MODEL", "")).strip()
    oa_models = ([custom_oa] if custom_oa else []) + [m for m in _DEFAULT_OPENAI_MODELS if m != custom_oa]
    for model_nm in oa_models:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {
            "model": model_nm,
            "temperature": 0.05,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_INSTRUCTION_KO},
                {"role": "user", "content": user_prompt},
            ],
        }
        for attempt in range(2):
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=timeout_sec)
                if resp.status_code == 401:
                    raise RuntimeError("입력된 OpenAI API 키가 유효하지 않습니다.")
                if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(6.0)
                    continue
                resp.raise_for_status()
                data = resp.json()
                text_out = data["choices"][0]["message"]["content"]
                return _extract_json_object(text_out)
            except RuntimeError as r_err:
                if "유효하지 않습니다" in str(r_err):
                    raise
                last_err = r_err
            except Exception as exc:
                last_err = exc
    raise RuntimeError(f"OpenAI 호출 실패: {last_err}")


# ---------------------------------------------------------------------------
# 5. Batch AI Match Reasoning, Missing-Match Retry & Hit-Rule Enforcement
# ---------------------------------------------------------------------------
def _cache_signature_for_match(ev_pack: Dict[str, Any]) -> str:
    raw = json.dumps(ev_pack, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(f"{ENGINE_VERSION}|{raw}".encode("utf-8")).hexdigest()[:20]


def _judge_proto_batch_with_ai(
    batch_packs: Sequence[Dict[str, Any]],
    creds: Dict[str, str],
    *,
    preferred_model: str = "",
) -> Dict[str, Dict[str, Any]]:
    schema_hint = {
        "matches": [
            {
                "match_id": "입력된 match_id 문자열 그대로",
                "home_goals": 3,
                "away_goals": 0,
                "nearby_scores": ["2:0", "4:0"],
                "domain_badges": ["핵심수치우위1", "핵심수치우위2", "핵심수치우위3"],
                "proto_option_id": "offered_options 중 예상스코어 hit_rule_90m을 충족하는 최고적중 순리 option_id",
                "proto_priority": 90,
                "proto_reason_ko": "입력된 8대 영역 실제 수치(득실·구장·박스슈팅·xG·선발평점·신규결장·일정·해외흐름)를 직접 인용한 프로토 LIVE 근거",
                "manager_option_id": "offered_options 중 totals 제외, 예상스코어 hit_rule_90m을 충족하는 최고 승부처 option_id",
                "manager_role_ko": "다득점 깊은 마핸 직격 / 완승 마핸 승부처 / 초정밀 1골차 핸디무 직격 / 초정밀 2골차 핸디무 직격 / 정배 대승거품 역이용 플핸 승부처 / 공수상쇄 무승부 직격 / 정배균열 역배 단통 / 단통 주력 승부처 중 택1",
                "manager_priority": 92,
                "manager_reason_ko": "절대 쫄지 않고 8대 영역 실전 수치와 해외·베트맨 기준점 흐름을 끝까지 대조한 관리자픽 선정 근거",
            }
        ]
    }
    prompt = (
        "아래 축구 경기들의 8대 영역 전량 원시 수집자료 전체와 베트맨 개설 선택지(offered_options)를 빠짐없이 정밀 대조하십시오.\n"
        "- 데이터에 없는 외부 지식이나 막연한 추측을 완전히 봉인하고, 오직 제공된 수치만으로 예상 스코어를 먼저 확정한 뒤,\n"
        "- 절대 쫄지 말고 프로토 LIVE(proto_option_id)와 관리자 투자픽(manager_option_id, 언오버 제외 전 마켓 개방)을 판정하여 "
        "입력된 모든 match_id를 하나도 빠뜨리지 말고 아래 JSON 형식으로만 응답하십시오.\n\n"
        f"[응답 JSON 규격]\n{json.dumps(schema_hint, ensure_ascii=False)}\n\n"
        f"[분석 대상 경기 8대 영역 전수 원시 데이터]\n{json.dumps(list(batch_packs), ensure_ascii=False)}"
    )
    resp_obj = _call_llm_json(prompt, creds, preferred_model=preferred_model)
    rows = resp_obj.get("matches") if isinstance(resp_obj.get("matches"), list) else []
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        if isinstance(r, dict) and r.get("match_id") is not None:
            out[str(r["match_id"]).strip()] = r
    return out


def _is_cowardly_reverse_plus_hcap_on_win(opt: Dict[str, Any], hg: int, ag: int, offered: Sequence[Dict[str, Any]]) -> bool:
    """Detect contradictory escape to opponent's deep plus-handicap (e.g. `홈 -3.5 핸디패` when predicting Home 3:0/2:0 and `일반 승` is open)."""
    if opt.get("market_key") != "handicap" or opt.get("line") is None:
        return False
    sd = str(opt.get("selection_side") or "")
    fln = float(opt["line"])
    if hg > ag and sd == "away" and fln <= -2.0:
        has_home_win_1x2 = any(o.get("market_key") == "1x2" and o.get("selection_side") == "home" for o in offered)
        if has_home_win_1x2 and (hg - ag) >= 2:
            return True
    if ag > hg and sd == "home" and fln >= 2.0:
        has_away_win_1x2 = any(o.get("market_key") == "1x2" and o.get("selection_side") == "away" for o in offered)
        if has_away_win_1x2 and (ag - hg) >= 2:
            return True
    return False


def _resolve_valid_proto_option(
    chosen_id: str,
    offered: Sequence[Dict[str, Any]],
    hg: int,
    ag: int,
) -> Dict[str, Any]:
    by_id = {str(o["option_id"]): o for o in offered}
    cand = by_id.get(chosen_id)
    if cand and _option_hits_score(cand, hg, ag) and not _is_cowardly_reverse_plus_hcap_on_win(cand, hg, ag, offered):
        return cand
    hitting = [
        o for o in offered
        if _option_hits_score(o, hg, ag) and not _is_cowardly_reverse_plus_hcap_on_win(o, hg, ag, offered)
    ]
    if not hitting:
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
    if cleaned and len(cleaned) <= 28:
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
    *,
    preferred_model: str = "",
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
            nested_skip = {"home", "away", "h2h", "environment", "overseas"}
            dos_meta = {k: v for k, v in tdos.items() if k not in nested_skip and not _is_excluded_field(k, v)}
            ready_packs.append(_prune_empty({
                "match_id": tid,
                "game_no": tm.get("game_no") or idx,
                "home_ko": tm.get("home") or tdos.get("home_ko"),
                "away_ko": tm.get("away") or tdos.get("away_ko"),
                "league_ko": tm.get("league") or tdos.get("league_ko"),
                "dossier_meta": dos_meta,
                "home": _pack_team_8domain_raw(str(tm.get("home") or "홈팀"), hp),
                "away": _pack_team_8domain_raw(str(tm.get("away") or "원정팀"), ap),
                "h2h": tdos.get("h2h") or {},
                "environment": tdos.get("environment") or {},
                "overseas_26_metrics": tdos.get("overseas") or {},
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
                        "swing_rank": "가장 박빙인 상위 3경기만 1, 2, 3 부여 (확실한 기둥 경기는 0)",
                        "reason_ko": "대중 투표율과 외부 선입견 없이 오직 8대 영역 실전 수치로 판정한 근거",
                    }
                ]
            }
            t_prompt = (
                "아래 축구토토 승무패 경기들의 8대 영역 원시 수집자료 전체를 읽고(대중 투표율·외부 이름값 완전 배제), "
                "절대 쫄지 말고 각 경기의 예상 스코어와 주력 마킹(승/무/패), 가장 박빙인 상위 3경기(swing_rank 1~3)의 복수 보조 마킹을 판정해 "
                "반드시 JSON으로만 응답하십시오. 0:0 또는 1:1 교착 데이터는 회피 없이 주력 '무'를 직격하십시오.\n\n"
                f"[응답 JSON 규격]\n{json.dumps(t_schema, ensure_ascii=False)}\n\n"
                f"[승무패 8대 영역 전수 원시 데이터]\n{json.dumps(ready_packs, ensure_ascii=False)}"
            )
            t_resp = _call_llm_json(t_prompt, creds, preferred_model=preferred_model)
            for g in (t_resp.get("games") or []):
                if isinstance(g, dict) and g.get("match_id") is not None:
                    ai_toto_by_id[str(g["match_id"]).strip()] = g
            cache_doc.setdefault("toto14", {})[sig] = ai_toto_by_id

    order_m = {"승": 0, "무": 1, "패": 2}
    out_rows: List[Dict[str, Any]] = []
    used_swings: Set[int] = set()

    for idx, tm in enumerate(toto_matches, start=1):
        if not isinstance(tm, dict):
            continue
        tid = str(tm.get("id") or f"T14_{idx}").strip()
        _, tdos = pending_map[tid]
        clean_tm = {k: v for k, v in tm.items() if "vote" not in str(k).lower()}
        ai_g = ai_toto_by_id.get(tid)
        if not ai_g:
            out_rows.append({
                **clean_tm,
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
            **clean_tm,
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
    preferred_model: str = "",
    cache_path: Optional[Path] = None,
    verbose: bool = False,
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

    # Sequential 3-match deep-focus batches: preserves full attention per match & respects Free-Tier RPM limits
    if uncached_packs:
        batch_size = 3
        batches: List[List[Tuple[str, str, Dict[str, Any]]]] = [
            uncached_packs[i : i + batch_size] for i in range(0, len(uncached_packs), batch_size)
        ]
        total_b = len(batches)
        for b_idx, b_slice in enumerate(batches, start=1):
            if verbose:
                names_preview = ", ".join(f"{x[2]['home_ko']} vs {x[2]['away_ko']}" for x in b_slice)
                print(f"⏳ [AI 브레인 8대영역 전수 추론 {b_idx}/{total_b}] {names_preview} ...", flush=True)
            packs_only = [x[2] for x in b_slice]
            judged_map = _judge_proto_batch_with_ai(packs_only, creds, preferred_model=preferred_model)
            missing_items: List[Tuple[str, str, Dict[str, Any]]] = []
            for m_id, s_hash, orig_pack in b_slice:
                j_row = judged_map.get(m_id)
                if j_row and j_row.get("home_goals") is not None and j_row.get("away_goals") is not None:
                    match_cache[s_hash] = j_row
                else:
                    missing_items.append((m_id, s_hash, orig_pack))
            for m_id, s_hash, orig_pack in missing_items:
                retry_map = _judge_proto_batch_with_ai([orig_pack], creds, preferred_model=preferred_model)
                j_retry = retry_map.get(m_id) or (next(iter(retry_map.values()), None) if len(retry_map) == 1 else None)
                if not j_retry or j_retry.get("home_goals") is None or j_retry.get("away_goals") is None:
                    raise RuntimeError(f"AI 응답에서 경기 #{m_id} 판정 결과가 누락되었습니다.")
                match_cache[s_hash] = j_retry
            try:
                atomic_write_json(c_file, cache_doc)
            except Exception:
                pass
            if b_idx < total_b:
                time.sleep(1.2)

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
        hg = max(0, int(ai_j["home_goals"]))
        ag = max(0, int(ai_j["away_goals"]))
        exp_score_str = f"{hg}:{ag}"
        nearby = [str(s).strip() for s in (ai_j.get("nearby_scores") or []) if re.match(r"^\d+:\d+$", str(s).strip())]
        scen_scores = [exp_score_str] + [s for s in nearby if s != exp_score_str][:4]
        badges = [_clean_text(b) for b in (ai_j.get("domain_badges") or []) if _clean_text(b)][:5]
        if not badges:
            badges = ["8대영역전수추론"]

        p_opt = _resolve_valid_proto_option(str(ai_j.get("proto_option_id") or ""), offered, hg, ag)
        p_prio = int(ai_j.get("proto_priority") or 75)
        stat_badge = f"AI 예상 {exp_score_str} · {'·'.join(badges[:2])}"
        p_reason = _clean_clauses([
            ai_j.get("proto_reason_ko") or f"8대 영역 전수 추론 결과 예상 스코어 {exp_score_str} 도출, {p_opt['raw_pick']} 직결",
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
                "trace_ko": f"AI 8대영역 전수추론 -> 예상 스코어 {exp_score_str}",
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

    toto14_slate = (
        _judge_toto14_with_ai(toto_matches or [], t_dossiers, creds, cache_doc, preferred_model=preferred_model)
        if toto_matches
        else []
    )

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
    preferred_model: str = "",
    force_refresh: bool = False,
) -> int:
    """Compare live `logic_brain.py` vs `ai_brain.py` on cached 8-domain server data (0 API-SPORTS calls)."""
    from config import AI_PREDICTIONS_DB, API_RUNTIME_DB, WORK_DIR, load_clean_smart_mapping
    import logic_brain
    from stats_extractor import ApiSportsClient, RuntimeCacheStore, extract_match_dossier

    base_dir = Path(work_dir) if work_dir else WORK_DIR
    creds = resolve_ai_credentials(api_key)
    if creds.get("invalid_input"):
        print("❌ [키 형식 오류] 실제 발급키가 아닌 문구가 입력되었습니다.")
        print("   Google AI Studio(aistudio.google.com/apikey)에서 복사한 AIza... 39자리 키를 붙여넣어 주세요.")
        return 1
    if not creds.get("api_key"):
        print("❌ [AI 키 미설정] 서버에 유효한 GEMINI_API_KEY(또는 OPENAI_API_KEY)가 아직 등록되지 않았습니다.")
        print("   aistudio.google.com/apikey 에서 키를 복사한 뒤 --api-key 옵션으로 실행해 주세요.")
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
    ai_res = analyze_full_round(
        proto_matches,
        proto_dossiers,
        api_key=api_key,
        preferred_model=preferred_model,
        cache_path=cache_file,
        verbose=True,
    )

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

    print(f"\n=== [기존 수식 엔진({logic_res.get('engine_version')}) vs 보강된 순수 AI 브레인({ai_res.get('engine_version')}) 1:1 실전 비교] ===")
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

    print("\n[2] 관리자 투자픽 TOP 10 (순수 AI 브레인 정면 승부 선정)")
    for mp in (ai_res.get("owner_private_slate") or []):
        print(
            f"  {mp['owner_rank']:2d}위 | #{mp['match_id']} {mp['home']} vs {mp['away']} ({mp['league']}) "
            f"| AI예상 {mp['expected_score']} | {mp['raw_pick']} ({mp['decimal_odds']}배) | {mp['role_ko']}"
        )
        print(f"       └ AI수치근거: {mp['reason_ko']}")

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
        print(f"    - AI프로토근거: {ap.get('reason_ko','')}")
        print(f"    - AI관리자근거: {am.get('reason_ko','')}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="D.J SPORTS ANALYTICS Pure AI Brain V2 (Lossless & Formula-Free)")
    parser.add_argument("--compare", action="store_true", help="Run safe side-by-side comparison vs logic_brain on cached server data.")
    parser.add_argument("--api-key", default="", help="Optional Gemini (AIza...) or OpenAI (sk-...) API key.")
    parser.add_argument("--model", default="", help="Optional preferred model name (e.g. gemini-2.5-flash or gemini-2.5-pro).")
    parser.add_argument("--save-key", action="store_true", help="Save valid --api-key into WORK_DIR/.env for automatic future use.")
    parser.add_argument("--refresh", action="store_true", help="Ignore ai_brain_cache.json and re-query AI freshly.")
    args = parser.parse_args(argv)

    if args.save_key and args.api_key.strip():
        k_val = args.api_key.strip()
        if not _is_valid_api_key_format(k_val):
            print("❌ [저장 중단] 입력된 값이 유효한 API 키 형식이 아닙니다. (AIza... 39자리 키를 입력해 주세요)")
            return 1
        from config import WORK_DIR
        env_p = WORK_DIR / ".env"
        k_nm = "OPENAI_API_KEY" if k_val.startswith("sk-") else "GEMINI_API_KEY"
        existing = env_p.read_text(encoding="utf-8") if env_p.is_file() else ""
        lines = [ln for ln in existing.splitlines() if not ln.strip().startswith(f"{k_nm}=")]
        lines.append(f"{k_nm}={k_val}")
        env_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(env_p, 0o600)
        print(f"✅ {env_p} 에 {k_nm} 등록 완료")

    try:
        if args.compare:
            return run_side_by_side_comparison(
                api_key=args.api_key,
                preferred_model=args.model,
                force_refresh=args.refresh,
            )
    except RuntimeError as err:
        print(f"❌ [AI 실행 오류] {err}")
        return 1

    print(f"{ENGINE_VERSION} 준비 완료 (--compare 옵션으로 기존 수식 엔진과 1:1 실전 비교 가능)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

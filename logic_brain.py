# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football Causal Reasoning Engine (v23 Zero-Math-Game Core).

Complete ground-up rebuild (`logic_brain.py`):
- ZERO 9x9 Poisson score-grid probability math, ZERO `EV = prob * odds`, ZERO arbitrary numeric score thresholds,
  ZERO `vote` public-popularity fallbacks, ZERO duplicate commentary sentences, ZERO contradictory badges.
- Pure 5-step causal football reasoning:
  1. Stage & Motivation Decoder (competition tier, home fortress vs away silence, title/promotion/relegation urgency, rest/congestion)
  2. Lineup, Rotation & Tactical Matchup (Confirmed XI / injury hits, manager bounce, 3-back vs 4-back shift,
     Inefficient Possession vs Clinical Counter, Dominant Box-Firepower vs Leaking Multi-Goal Defense, Low-Block Lock vs Open Shootout)
  3. Concrete Score-Texture Derivation (`스코어 결`: `1-goal tight win 2:1/1:2`, `clean-sheet 2-goal control 2:0/3:0`,
     `dominant blowout 3:0/3:1/4:0`, `deadlock draw 0:0/1:1`, `favorite trap / upset resistance 1:1 / 0:1 / 1:2`)
  4. Betman Board Intent & Overseas Sharp Odds Cross-Check (exposes single `-1` guard traps, `+1` home bait traps,
     Betman 1st-round vs current reverse-rising odds traps, and confirms genuine sharp steam alignment)
  5. Strict Role-Separated Target Execution:
     - Proto LIVE (`main_pick`): safest, easiest natural path (`일반 승/패` first for any win texture; NEVER jumps to
       minus-handicap on a 1-goal win texture; uses `+1` plus-handicap shield or main-line `2.5` U/O on tight/trap games)
     - Manager Investment TOP 10 (`manager_picks`): strictly EXCLUDES low-odds defensive `+1` plus-handicaps & U/O;
       selects ONLY genuine 1X2 conviction singles, verified upset 1X2 value, proven 2+ goal minus-handicaps (`-1/-2/-3.5`),
       and deadlocked defensive `일반 무` (up to TOP 10)
     - Toto 14 (`toto_14`): pure 5-step causal verdicts with honest `무` singles on deadlocked matches
     - 100% consistent `score_texture_badge` (`유력결`) and directional narrative aligned with the final pick.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options


# ---------------------------------------------------------------------------
# 1. Safe Accessors & Clean Text Helpers (No Math-Game Formulas)
# ---------------------------------------------------------------------------
def _f(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _i(val: Any, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _side_team(side: str, home: str, away: str) -> str:
    return home if side == "home" else (away if side == "away" else "양 팀")


def _opp_side(side: str) -> str:
    return "away" if side == "home" else ("home" if side == "away" else "neutral")


def _fmt_odd(odd: Optional[float]) -> str:
    return f"{odd:.2f}배" if (odd is not None and odd > 1.0) else "배당대기"


def _dedup_clauses(clauses: Sequence[str]) -> str:
    """Join causal clauses while eliminating duplicate phrases or contradictory fragments."""
    seen: List[str] = []
    for raw in clauses:
        c = re.sub(r"\s+", " ", str(raw or "")).strip().rstrip(".")
        if not c:
            continue
        norm = re.sub(r"[^가-힣a-z0-9]", "", c.casefold())
        if not norm:
            continue
        if any(norm == s or (len(norm) >= 12 and norm in s) for s in seen):
            continue
        seen.append(norm)
        yield_c = c
        if "cleaned_list" not in locals():
            cleaned_list: List[str] = []
        cleaned_list.append(yield_c)
    return ", ".join(locals().get("cleaned_list", []))


# ---------------------------------------------------------------------------
# 2. Extract Structured Football Facts per Team (100% Real Match Evidence)
# ---------------------------------------------------------------------------
def _extract_side_profile(side: str, team_name: str, stats: Dict[str, Any]) -> Dict[str, Any]:
    """Read all collected real-world football indicators for home or away without numeric point-scoring."""
    prefix = "home" if side == "home" else "away"
    opp_prefix = "away" if side == "home" else "home"

    # Nested or flat stat compatibility
    block = stats.get(prefix) if isinstance(stats.get(prefix), dict) else {}
    shots = block.get("shots") if isinstance(block.get("shots"), dict) else {}
    form_b = block.get("form") if isinstance(block.get("form"), dict) else {}
    venue_b = block.get("venue") if isinstance(block.get("venue"), dict) else {}
    tact_b = block.get("tactics") if isinstance(block.get("tactics"), dict) else {}
    lineup_b = block.get("lineup") if isinstance(block.get("lineup"), dict) else {}
    mot_b = block.get("motivation") if isinstance(block.get("motivation"), dict) else {}

    def _pick(*keys: str, default: Any = None) -> Any:
        for src in (block, shots, form_b, venue_b, tact_b, lineup_b, mot_b, stats):
            if not isinstance(src, dict):
                continue
            for k in keys:
                if k in src and src[k] not in (None, ""):
                    return src[k]
                pk = f"{prefix}_{k}"
                if pk in src and src[pk] not in (None, ""):
                    return src[pk]
        return default

    tier = _f(_pick("tier", "team_tier", "class_rating", "elo_tier"), 50.0)
    rank = _i(_pick("rank", "league_rank", "standing_rank"), 0)
    total_teams = _i(_pick("total_teams", "league_size"), 20)
    form_str = str(_pick("recent_form", "form_str", "last5_form", default="") or "").upper()
    wins_5 = form_str.count("W") or _i(_pick("recent_wins", "wins_5"), 0)
    draws_5 = form_str.count("D") or _i(_pick("recent_draws", "draws_5"), 0)
    losses_5 = form_str.count("L") or _i(_pick("recent_losses", "losses_5"), 0)

    gf_avg = _f(_pick("gf_avg", "goals_for_avg", "avg_scored"), 1.25)
    ga_avg = _f(_pick("ga_avg", "goals_against_avg", "avg_conceded"), 1.25)
    venue_gf = _f(_pick(f"{prefix}_gf_avg", "venue_gf_avg", "split_gf_avg"), gf_avg)
    venue_ga = _f(_pick(f"{prefix}_ga_avg", "venue_ga_avg", "split_ga_avg"), ga_avg)
    venue_win_rate = _f(_pick(f"{prefix}_win_rate", "venue_win_rate"), 0.0)

    consec_conceded = _i(_pick("consec_conceded", "consecutive_conceded"), 0)
    consec_clean = _i(_pick("consec_clean_sheets", "consecutive_clean_sheets"), 0)
    consec_scoreless = _i(_pick("consec_scoreless", "consecutive_scoreless"), 0)
    multi_goal_wins = _i(_pick("multi_goal_wins", "win_by_2plus_count"), 0)
    multi_goal_losses = _i(_pick("multi_goal_losses", "loss_by_2plus_count"), 0)
    one_goal_games = _i(_pick("one_goal_games", "tight_1goal_count"), 0)

    sot_for = _f(_pick("sot_for", "shots_on_target_for", "avg_sot"), 4.0)
    sot_against = _f(_pick("sot_against", "shots_on_target_against", "avg_sot_allowed"), 4.0)
    box_shots_for = _f(_pick("box_shots_for", "inside_box_for"), 7.0)
    box_shots_against = _f(_pick("box_shots_against", "inside_box_against"), 7.0)
    xg_for = _f(_pick("xg_for", "xg"), gf_avg)
    xga_against = _f(_pick("xga_against", "xga"), ga_avg)
    possession = _f(_pick("possession", "avg_possession"), 50.0)
    gk_saves = _f(_pick("gk_saves", "saves_per_game"), 3.0)
    shot_trend = str(_pick("shot_trend", "attack_trend", default="flat") or "flat").lower()

    formation = str(_pick("formation", "current_formation", default="") or "")
    formation_shift_note = str(_pick("formation_shift_note", "tactical_shift_note", default="") or "")
    new_manager_bounce = bool(_pick("new_manager_bounce", "manager_bounce", default=False))
    style = str(_pick("tactical_style", "style", default="") or "").lower()
    if not style:
        if possession >= 57.0 and sot_for < 4.2 and gf_avg <= 1.35:
            style = "inefficient_possession"
        elif possession <= 46.5 and (sot_for >= 4.2 or xg_for >= 1.35):
            style = "clinical_counter"
        elif sot_against <= 3.3 and xga_against <= 1.05:
            style = "low_block"
        elif (gf_avg + ga_avg) >= 3.0 or (xg_for + xga_against) >= 2.9:
            style = "open_attack"
        else:
            style = "balanced"

    rest_days = _i(_pick("rest_days", "days_rest"), 5)
    next_match_days = _i(_pick("next_match_days", "days_to_next"), 6)
    motivation = str(_pick("motivation_tag", "motivation", default="normal") or "normal").lower()
    missing_key_count = _i(_pick("missing_key_count", "key_injuries_count"), 0)
    top_scorer_out = bool(_pick("top_scorer_out", "striker_out", default=False))
    confirmed_xi = bool(_pick("confirmed_xi", "lineup_confirmed", default=False))
    starter_match_count = _i(_pick("starter_match_count", "best11_match"), 11 if confirmed_xi else 10)
    rotation_count = max(0, 11 - starter_match_count) if confirmed_xi else _i(_pick("rotation_count"), 0)

    h2h_edge = str(stats.get("h2h_edge") or "").lower()
    h2h_btts = bool(stats.get("h2h_btts_high"))
    rematch_note = str(stats.get("rematch_note") or "")
    comp_note = str(stats.get("competition_note") or stats.get("cup_gap_note") or "")
    weather_ref_note = str(stats.get("weather_ref_note") or "")

    # Qualitative football states (booleans & named patterns, never arbitrary composite point totals)
    heavy_rotation_or_depleted = bool(
        rotation_count >= 4 or missing_key_count >= 3 or (top_scorer_out and missing_key_count >= 2)
    )
    fatigue_trap = bool(rest_days <= 3 and next_match_days <= 4)
    high_urgency = motivation in ("title", "promotion", "relegation", "must_win", "derby", "cup_knockout")
    low_urgency = motivation in ("dead_rubber", "safe_midtable", "rotated_cup")

    dominant_firepower = bool(
        (sot_for >= 5.2 or box_shots_for >= 9.0 or xg_for >= 1.75)
        and venue_gf >= 1.65
        and not top_scorer_out
        and rotation_count <= 2
    )
    leaking_defense = bool(
        consec_conceded >= 4
        or multi_goal_losses >= 2
        or venue_ga >= 1.75
        or (sot_against >= 5.3 and xga_against >= 1.65)
    )
    toothless_attack = bool(
        consec_scoreless >= 2
        or (venue_gf <= 0.75 and sot_for <= 3.1 and xg_for <= 0.90)
        or (top_scorer_out and venue_gf <= 1.0)
    )
    solid_resistance = bool(
        not leaking_defense
        and (
            consec_clean >= 2
            or (venue_ga <= 1.05 and sot_against <= 4.1)
            or (gk_saves >= 3.6 and multi_goal_losses == 0)
        )
    )
    scoring_resistance = bool(
        not toothless_attack
        and (venue_gf >= 1.05 or sot_for >= 3.8 or xg_for >= 1.15)
    )

    return {
        "side": side,
        "team": team_name,
        "tier": tier,
        "rank": rank,
        "total_teams": total_teams,
        "form_str": form_str,
        "wins_5": wins_5,
        "draws_5": draws_5,
        "losses_5": losses_5,
        "gf_avg": gf_avg,
        "ga_avg": ga_avg,
        "venue_gf": venue_gf,
        "venue_ga": venue_ga,
        "venue_win_rate": venue_win_rate,
        "consec_conceded": consec_conceded,
        "consec_clean": consec_clean,
        "consec_scoreless": consec_scoreless,
        "multi_goal_wins": multi_goal_wins,
        "multi_goal_losses": multi_goal_losses,
        "one_goal_games": one_goal_games,
        "sot_for": sot_for,
        "sot_against": sot_against,
        "box_shots_for": box_shots_for,
        "box_shots_against": box_shots_against,
        "xg_for": xg_for,
        "xga_against": xga_against,
        "possession": possession,
        "gk_saves": gk_saves,
        "shot_trend": shot_trend,
        "formation": formation,
        "formation_shift_note": formation_shift_note,
        "new_manager_bounce": new_manager_bounce,
        "style": style,
        "rest_days": rest_days,
        "next_match_days": next_match_days,
        "motivation": motivation,
        "missing_key_count": missing_key_count,
        "top_scorer_out": top_scorer_out,
        "confirmed_xi": confirmed_xi,
        "starter_match_count": starter_match_count,
        "rotation_count": rotation_count,
        "h2h_edge": h2h_edge,
        "h2h_btts": h2h_btts,
        "rematch_note": rematch_note,
        "comp_note": comp_note,
        "weather_ref_note": weather_ref_note,
        "heavy_rotation_or_depleted": heavy_rotation_or_depleted,
        "fatigue_trap": fatigue_trap,
        "high_urgency": high_urgency,
        "low_urgency": low_urgency,
        "dominant_firepower": dominant_firepower,
        "leaking_defense": leaking_defense,
        "toothless_attack": toothless_attack,
        "solid_resistance": solid_resistance,
        "scoring_resistance": scoring_resistance,
    }


def _extract_overseas_market(stats: Dict[str, Any]) -> Dict[str, Any]:
    """Read overseas bookmaker opening vs live odds flow (1X2, Asian Handicap, Totals)."""
    ov = stats.get("overseas_odds") if isinstance(stats.get("overseas_odds"), dict) else {}
    if not ov and isinstance(stats.get("odds"), dict):
        ov = stats["odds"]

    cur_h = _f(ov.get("home") or ov.get("live_home") or stats.get("ov_home"), 0.0)
    cur_d = _f(ov.get("draw") or ov.get("live_draw") or stats.get("ov_draw"), 0.0)
    cur_a = _f(ov.get("away") or ov.get("live_away") or stats.get("ov_away"), 0.0)
    op_h = _f(ov.get("open_home") or ov.get("opening_home") or stats.get("ov_open_home"), cur_h)
    op_d = _f(ov.get("open_draw") or ov.get("opening_draw") or stats.get("ov_open_draw"), cur_d)
    op_a = _f(ov.get("open_away") or ov.get("opening_away") or stats.get("ov_open_away"), cur_a)

    drift_h = round(cur_h - op_h, 3) if (cur_h > 1.0 and op_h > 1.0) else 0.0
    drift_d = round(cur_d - op_d, 3) if (cur_d > 1.0 and op_d > 1.0) else 0.0
    drift_a = round(cur_a - op_a, 3) if (cur_a > 1.0 and op_a > 1.0) else 0.0

    ah_line = _f(ov.get("ah_line") or stats.get("ov_ah_line"), 0.0)
    ah_home = _f(ov.get("ah_home") or stats.get("ov_ah_home"), 0.0)
    ah_away = _f(ov.get("ah_away") or stats.get("ov_ah_away"), 0.0)
    ou_line = _f(ov.get("ou_line") or stats.get("ov_ou_line"), 2.5)
    ou_over = _f(ov.get("ou_over") or stats.get("ov_ou_over"), 0.0)
    ou_under = _f(ov.get("ou_under") or stats.get("ov_ou_under"), 0.0)
    ou_open_over = _f(ov.get("open_ou_over") or stats.get("ov_open_ou_over"), ou_over)
    ou_open_under = _f(ov.get("open_ou_under") or stats.get("ov_open_ou_under"), ou_under)

    steam_side = "neutral"
    if drift_h <= -0.06 and drift_h < drift_a - 0.04:
        steam_side = "home"
    elif drift_a <= -0.06 and drift_a < drift_h - 0.04:
        steam_side = "away"
    elif drift_d <= -0.08:
        steam_side = "draw"

    reverse_side = "neutral"
    if drift_h >= 0.08:
        reverse_side = "home"
    elif drift_a >= 0.08:
        reverse_side = "away"

    tot_steam = "neutral"
    if ou_over > 1.0 and ou_open_over > 1.0 and (ou_over - ou_open_over) <= -0.06:
        tot_steam = "over"
    elif ou_under > 1.0 and ou_open_under > 1.0 and (ou_under - ou_open_under) <= -0.06:
        tot_steam = "under"

    return {
        "has_overseas": bool(cur_h > 1.0 and cur_a > 1.0),
        "cur_h": cur_h,
        "cur_d": cur_d,
        "cur_a": cur_a,
        "drift_h": drift_h,
        "drift_d": drift_d,
        "drift_a": drift_a,
        "ah_line": ah_line,
        "ah_home": ah_home,
        "ah_away": ah_away,
        "ou_line": ou_line,
        "ou_over": ou_over,
        "ou_under": ou_under,
        "steam_side": steam_side,
        "reverse_side": reverse_side,
        "tot_steam": tot_steam,
    }


# ---------------------------------------------------------------------------
# 3. 5-Step Causal Football Reasoning & Score-Texture Derivation
# ---------------------------------------------------------------------------
def _reason_match_causally(
    bm: Dict[str, Any],
    stats: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute Steps 1-4 of Pure Football Causal Reasoning and lock a single unambiguous Score Texture."""
    home = str(bm.get("home") or "홈팀").strip()
    away = str(bm.get("away") or "원정팀").strip()
    league = str(bm.get("league") or "축구").strip()

    hp = _extract_side_profile("home", home, stats)
    ap = _extract_side_profile("away", away, stats)
    ov = _extract_overseas_market(stats)

    odds_1x2 = board.get("odds_1x2") or {}
    oh = _f(odds_1x2.get("home"), 0.0)
    od = _f(odds_1x2.get("draw"), 0.0)
    oa = _f(odds_1x2.get("away"), 0.0)
    regime = str(board.get("regime") or "NO_HANDICAP_1X2_ONLY")
    bm_steam_1x2 = board.get("betman_steam_sides_1x2") or []
    bm_rev_1x2 = board.get("betman_reverse_sides_1x2") or []
    plus1_rev = board.get("plus1_shield_reverse_rise") or {}
    minus1_steam = board.get("minus1_win_steam_drop") or {}
    exact1_steam = board.get("exact1_margin_steam_drop") or {}

    # Market favorite side (from Betman 1X2 or overseas 1X2)
    if oh > 1.0 and oa > 1.0 and abs(oh - oa) >= 0.25:
        fav_side = "home" if oh < oa else "away"
    elif ov["has_overseas"] and abs(ov["cur_h"] - ov["cur_a"]) >= 0.25:
        fav_side = "home" if ov["cur_h"] < ov["cur_a"] else "away"
    else:
        fav_side = str(board.get("board_fav") or "neutral")

    dog_side = _opp_side(fav_side) if fav_side in ("home", "away") else "neutral"
    fav_p = hp if fav_side == "home" else (ap if fav_side == "away" else hp)
    dog_p = ap if fav_side == "home" else (hp if fav_side == "away" else ap)
    fav_name = _side_team(fav_side, home, away)
    dog_name = _side_team(dog_side, home, away)

    # Step 1 & 2: Check for Genuine Favorite Trap / Upset & Resistance Scenario
    fav_is_trapped = False
    trap_reasons: List[str] = []
    if fav_side in ("home", "away"):
        if fav_p["heavy_rotation_or_depleted"]:
            fav_is_trapped = True
            if fav_p["confirmed_xi"] and fav_p["rotation_count"] >= 4:
                trap_reasons.append(f"{fav_name} 확정 선발 {fav_p['rotation_count']}명 대거 로테이션으로 주전 조직력 반감")
            elif fav_p["top_scorer_out"]:
                trap_reasons.append(f"{fav_name} 핵심 주포 결장으로 결정력 급감")
            else:
                trap_reasons.append(f"{fav_name} 주축 {fav_p['missing_key_count']}명 이탈 공백")
        if fav_p["fatigue_trap"] and dog_p["rest_days"] >= fav_p["rest_days"] + 2:
            fav_is_trapped = True
            trap_reasons.append(f"{fav_name} {fav_p['rest_days']}일 만의 강행군 체력 부담 vs {dog_name} {dog_p['rest_days']}일 충분한 휴식")
        if fav_p["style"] == "inefficient_possession" and dog_p["style"] == "clinical_counter":
            fav_is_trapped = True
            trap_reasons.append(f"{fav_name} 점유율 대비 박스 안 타격 비효율 vs {dog_name} 수비블록 후 직선 역습 상성")
        if dog_p["new_manager_bounce"] and dog_p["solid_resistance"]:
            fav_is_trapped = True
            trap_reasons.append(f"{dog_name} 신임 감독 부임 반등과 수비 조직력 회복")
        if fav_side in bm_rev_1x2 or ov["reverse_side"] == fav_side:
            fav_is_trapped = True
            trap_reasons.append(f"해외 및 베트맨 시장에서 {fav_name} 배당 역주행 상승(정배 거품 경계)")
        if dog_side in bm_steam_1x2 or ov["steam_side"] == dog_side:
            fav_is_trapped = True
            trap_reasons.append(f"실전 자금이 {dog_name} 쪽 배당 하락으로 유입")
        if fav_side == "home" and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
            fav_is_trapped = True
            trap_reasons.append(f"베트맨이 홈 정배를 주지 않고 {dog_name} 플핸 정배로 방어한 접전 배당판")

    # Step 3 & 4: Determine which team truly controls the match & concrete Score Texture
    # Possible `texture_code`:
    # - "BLOWOUT_WIN"   : 3:0 / 3:1 / 4:0 (dominant firepower + opponent collapse + multi-minus open)
    # - "CLEAN_2GOAL"   : 2:0 / 0:2 (clear control + opponent toothless/leaking -> 2+ goal margin)
    # - "TIGHT_1GOAL"   : 2:1 / 1:2 / 1:0 / 0:1 (winner controls, but opponent resists or single -1 guard)
    # - "UPSET_WIN"     : 0:1 / 1:2 / 1:0 / 2:1 (trapped favorite cracks against sharp underdog)
    # - "UPSET_SHIELD"  : 1:1 / 0:0 (trapped favorite held to draw / 1-goal grind -> +1 plus-handicap shield)
    # - "DEADLOCK_DRAW" : 0:0 / 1:1 (evenly matched low-block / balanced stalemate -> honest Draw)

    # First check balanced / deadlocked matches (`0:0` or `1:1`)
    is_balanced_pair = (
        fav_side == "neutral"
        or bool(board.get("is_tight_1x2_balance"))
        or (oh > 1.0 and oa > 1.0 and abs(oh - oa) <= 0.45 and od > 1.0 and od <= 3.35)
    )

    if is_balanced_pair and not fav_is_trapped:
        # Compare true football edge in balanced match
        home_real_edge = (
            (hp["venue_gf"] - ap["venue_gf"]) >= 0.45
            and (ap["venue_ga"] - hp["venue_ga"]) >= 0.35
            and hp["sot_for"] >= ap["sot_for"] + 0.8
            and not hp["heavy_rotation_or_depleted"]
        )
        away_real_edge = (
            (ap["venue_gf"] - hp["venue_gf"]) >= 0.45
            and (hp["venue_ga"] - ap["venue_ga"]) >= 0.35
            and ap["sot_for"] >= hp["sot_for"] + 0.8
            and not ap["heavy_rotation_or_depleted"]
        )
        if home_real_edge and ("away" not in bm_steam_1x2) and ov["steam_side"] != "away":
            dom_side = "home"
            texture_code = "TIGHT_1GOAL"
            expected_score = "2:1" if (hp["sot_for"] + ap["sot_for"]) >= 8.5 else "1:0"
        elif away_real_edge and ("home" not in bm_steam_1x2) and ov["steam_side"] != "home":
            dom_side = "away"
            texture_code = "TIGHT_1GOAL"
            expected_score = "1:2" if (hp["sot_for"] + ap["sot_for"]) >= 8.5 else "0:1"
        else:
            # True deadlock -> Honest Draw!
            dom_side = "neutral"
            texture_code = "DEADLOCK_DRAW"
            low_scoring = (hp["gf_avg"] + ap["gf_avg"]) <= 2.45 or (hp["style"] == "low_block" and ap["style"] == "low_block")
            expected_score = "0:0" if low_scoring else "1:1"

    elif fav_side in ("home", "away") and fav_is_trapped and len(trap_reasons) >= 1:
        # Check if favorite is genuinely vulnerable (not just minor noise)
        severe_trap = (
            len(trap_reasons) >= 2
            or fav_p["heavy_rotation_or_depleted"]
            or (fav_side in bm_rev_1x2 and ov["reverse_side"] == fav_side)
            or (fav_p["style"] == "inefficient_possession" and dog_p["style"] == "clinical_counter")
        )
        if severe_trap and dog_p["scoring_resistance"] and (fav_p["leaking_defense"] or fav_p["heavy_rotation_or_depleted"] or dog_side in bm_steam_1x2 or ov["steam_side"] == dog_side):
            dom_side = dog_side
            texture_code = "UPSET_WIN"
            expected_score = "1:2" if dog_side == "away" else "2:1"
        elif severe_trap:
            dom_side = dog_side
            texture_code = "UPSET_SHIELD"
            expected_score = "1:1"
        else:
            # Favorite has slight warning (e.g. single trap note) -> still wins, but strictly 1-goal tight win (NO minus handicap!)
            dom_side = fav_side
            texture_code = "TIGHT_1GOAL"
            expected_score = "2:1" if fav_side == "home" else "1:2"

    else:
        # Clear favorite side without trap: decide between BLOWOUT_WIN, CLEAN_2GOAL, or TIGHT_1GOAL
        dom_side = fav_side if fav_side in ("home", "away") else ("home" if hp["tier"] >= ap["tier"] else "away")
        opp_side = _opp_side(dom_side)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp

        multi_minus_open = (
            (dom_side == "home" and regime in ("DEEP_HOME_MINUS_OPEN", "MODERATE_HOME_MULTI_MINUS"))
            or (dom_side == "away" and regime in ("DEEP_AWAY_MINUS_OPEN", "MODERATE_AWAY_MULTI_MINUS"))
        )
        single_minus_guard = (
            (dom_side == "home" and regime == "SINGLE_HOME_MINUS1_GUARD")
            or (dom_side == "away" and regime == "HOME_PLUS1_BAIT_OR_RESIST")
        )
        market_backs_margin = bool(
            minus1_steam.get(dom_side)
            or plus1_rev.get(opp_side)
            or (dom_side in bm_steam_1x2 and ov["steam_side"] == dom_side)
        )
        market_warns_1goal = bool(
            exact1_steam.get(dom_side)
            or (dom_side in bm_rev_1x2)
            or (ov["reverse_side"] == dom_side)
        )

        # Blowout requires: multi-minus board open + dominant firepower + opponent leaking defense + toothless attack + no 1-goal warning
        if (
            multi_minus_open
            and dom_p["dominant_firepower"]
            and opp_p["leaking_defense"]
            and opp_p["toothless_attack"]
            and not market_warns_1goal
        ):
            texture_code = "BLOWOUT_WIN"
            expected_score = "3:0" if dom_side == "home" else "0:3"
        # Clean 2-goal control requires: dominant firepower + (opponent leaking OR toothless) + NOT blocked by opponent scoring resistance unless market backs margin
        elif (
            dom_p["dominant_firepower"]
            and (opp_p["leaking_defense"] or opp_p["toothless_attack"])
            and (not opp_p["scoring_resistance"] or multi_minus_open or market_backs_margin)
            and not market_warns_1goal
            and not (single_minus_guard and opp_p["scoring_resistance"] and not market_backs_margin)
        ):
            texture_code = "CLEAN_2GOAL"
            expected_score = "2:0" if dom_side == "home" else "0:2"
        else:
            # Opponent has scoring resistance OR Betman guarded with single -1 -> strictly 1-goal win texture!
            texture_code = "TIGHT_1GOAL"
            if opp_p["scoring_resistance"] and not opp_p["toothless_attack"]:
                expected_score = "2:1" if dom_side == "home" else "1:2"
            else:
                expected_score = "1:0" if dom_side == "home" else "0:1"

    # Totals tendency (strictly consistent with `expected_score` & `texture_code`)
    score_parts = [int(x) for x in expected_score.split(":")]
    total_exp_goals = sum(score_parts)
    if total_exp_goals >= 3 or board.get("tot_lean") == "over" or ov["tot_steam"] == "over":
        totals_direction = "over" if total_exp_goals >= 3 else "under"
    else:
        totals_direction = "under"

    # Double-check badge vs score consistency (Rule 4.5: NEVER allow `2.5 오버` with `1:0`!)
    if totals_direction == "over" and sum(int(x) for x in expected_score.split(":")) < 3:
        if texture_code == "DEADLOCK_DRAW":
            expected_score = "2:2"
        elif dom_side == "home":
            expected_score = "2:1"
        else:
            expected_score = "1:2"

    return {
        "home": home,
        "away": away,
        "league": league,
        "hp": hp,
        "ap": ap,
        "ov": ov,
        "board": board,
        "fav_side": fav_side,
        "dog_side": dog_side,
        "dom_side": dom_side,
        "texture_code": texture_code,
        "expected_score": expected_score,
        "totals_direction": totals_direction,
        "trap_reasons": trap_reasons,
    }


# ---------------------------------------------------------------------------
# 4. Option Lookups & Strict Role-Separated Target Selection
# ---------------------------------------------------------------------------
def _find_1x2_option(options: Sequence[Dict[str, Any]], side: str) -> Optional[Dict[str, Any]]:
    for o in options:
        if o.get("market_key") == "1x2" and o.get("selection_side") == side:
            return o
    return None


def _find_plus_shield_option(options: Sequence[Dict[str, Any]], team_side: str) -> Optional[Dict[str, Any]]:
    """Find `+1` / `+1.5` plus-handicap shield option for `team_side`."""
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _f(o.get("line"), 0.0)
        # Home gets +1/+1.5 when line > 0; Away gets +1/+1.5 when line < 0
        if (team_side == "home" and 0.5 <= ln <= 1.5) or (team_side == "away" and -1.5 <= ln <= -0.5):
            cands.append(o)
    cands.sort(key=lambda x: (0 if abs(abs(_f(x.get("line"))) - 1.0) < 1e-6 else 1))
    return cands[0] if cands else None


def _find_minus_handicap_option(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    *,
    allow_deep: bool = False,
) -> Optional[Dict[str, Any]]:
    """Find `-1` (or `-2/-2.5` when `allow_deep=True`) minus-handicap option for `team_side`."""
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _f(o.get("line"), 0.0)
        # Home lays minus handicap when line < 0; Away lays minus handicap when line > 0
        if team_side == "home" and ln <= -1.0:
            if not allow_deep and ln < -1.5:
                continue
            cands.append(o)
        elif team_side == "away" and ln >= 1.0:
            if not allow_deep and ln > 1.5:
                continue
            cands.append(o)
    if not cands:
        return None
    if allow_deep:
        # Prefer `-2.0` / `-2.5` on true blowout when offered, else `-1.0` / `-1.5`
        cands.sort(key=lambda x: (0 if 1.5 <= abs(_f(x.get("line"))) <= 2.5 else 1, -abs(_f(x.get("line")))))
    else:
        cands.sort(key=lambda x: abs(_f(x.get("line"))))
    return cands[0]


def _find_main_totals_option(
    options: Sequence[Dict[str, Any]],
    direction: str,
    main_line: float,
) -> Optional[Dict[str, Any]]:
    """Find main-line Under/Over option (never jumps to extreme 4.5 under or 1.5 over traps)."""
    cands = [
        o for o in options
        if o.get("market_key") == "totals"
        and o.get("selection_side") == direction
        and 2.0 <= _f(o.get("line"), 0.0) <= 3.5
    ]
    if not cands:
        cands = [o for o in options if o.get("market_key") == "totals" and o.get("selection_side") == direction]
    if not cands:
        return None
    cands.sort(key=lambda x: (abs(_f(x.get("line"), 2.5) - main_line), abs(_f(x.get("line"), 2.5) - 2.5)))
    return cands[0]


def _build_causal_narrative(
    reasoning: Dict[str, Any],
    picked_opt: Dict[str, Any],
    *,
    is_manager: bool,
) -> str:
    """Build single-direction, non-repetitive Korean causal narrative matching the exact chosen option."""
    home = reasoning["home"]
    away = reasoning["away"]
    hp = reasoning["hp"]
    ap = reasoning["ap"]
    ov = reasoning["ov"]
    board = reasoning["board"]
    dom_side = reasoning["dom_side"]
    texture = reasoning["texture_code"]
    exp_score = reasoning["expected_score"]
    trap_reasons = reasoning["trap_reasons"]

    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    lbl = str(picked_opt.get("raw_pick") or picked_opt.get("label") or "")
    odd = _f(picked_opt.get("decimal_odds"), 0.0)
    odd_s = f"{odd:.2f}배" if odd > 1.0 else ""

    clauses: List[str] = []

    if texture in ("UPSET_WIN", "UPSET_SHIELD") and trap_reasons:
        dog_name = _side_team(dom_side, home, away)
        fav_name = _side_team(_opp_side(dom_side), home, away)
        dog_p = hp if dom_side == "home" else ap
        clauses.append(trap_reasons[0])
        if dog_p["style"] == "clinical_counter":
            clauses.append(f"{dog_name} 수비블록 정리 후 직선 역습 타격 효율(유효슈팅 {dog_p['sot_for']:.1f}개) 우위")
        elif dog_p["solid_resistance"]:
            clauses.append(f"{dog_name} 최근 실점 억제 흐름({dog_p['venue_ga']:.2f}실점)과 반격 저항력 유지")
        if ov["steam_side"] == dom_side or dom_side in (board.get("betman_steam_sides_1x2") or []):
            clauses.append(f"시장 배당 흐름에서도 {dog_name} 방향 하락 지지 확인")
        if texture == "UPSET_SHIELD":
            clauses.append(f"{fav_name} 일방 우세가 성립하기 어려운 {exp_score} 접전 결로 [{lbl} ({odd_s})] 방어 타점 직결")
        else:
            clauses.append(f"{fav_name} 수비 균열을 찌르는 {exp_score} 역습 결로 [{lbl} ({odd_s})] 승부처 직결")

    elif texture == "DEADLOCK_DRAW":
        clauses.append(f"{home}(득점 {hp['venue_gf']:.2f}·실점 {hp['venue_ga']:.2f})과 {away}(득점 {ap['venue_gf']:.2f}·실점 {ap['venue_ga']:.2f})의 공·수 균형 교착")
        if hp["style"] == "low_block" or ap["style"] == "low_block":
            clauses.append("양 팀 모두 수비블록 중심 운영으로 결정적 유효슈팅 창출 제한")
        if ov["steam_side"] == "draw" or "draw" in (board.get("betman_steam_sides_1x2") or []):
            clauses.append("해외·국내 시장 모두 무승부 배당 하락 지지 흐름 동반")
        clauses.append(f"균형이 쉽게 깨지지 않는 {exp_score} 접전 결로 [{lbl} ({odd_s})] 타점 직결")

    elif dom_side in ("home", "away"):
        dom_name = _side_team(dom_side, home, away)
        opp_name = _side_team(_opp_side(dom_side), home, away)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp

        if dom_p["comp_note"]:
            clauses.append(dom_p["comp_note"])
        elif dom_p["high_urgency"] and not opp_p["high_urgency"]:
            clauses.append(f"{dom_name} 순위 경쟁 동기부여 우위 속 경기 주도권 확보")
        elif dom_p["venue_gf"] >= 1.55:
            venue_txt = "안방" if dom_side == "home" else "원정"
            clauses.append(f"{dom_name} {venue_txt} 평균 {dom_p['venue_gf']:.2f}득점과 유효슈팅 {dom_p['sot_for']:.1f}개의 공격 압박 우위")
        else:
            clauses.append(f"{dom_name} 최근 공·수 조직력 및 유효슈팅({dom_p['sot_for']:.1f} vs {opp_p['sot_for']:.1f}) 우위")

        if opp_p["leaking_defense"]:
            if opp_p["consec_conceded"] >= 3:
                clauses.append(f"{opp_name} 최근 {opp_p['consec_conceded']}경기 연속 실점으로 수비 블록 불안 노출")
            else:
                clauses.append(f"{opp_name} 경기당 {opp_p['venue_ga']:.2f}실점 허용으로 뒷공간 제어 취약")
        elif opp_p["toothless_attack"]:
            clauses.append(f"{opp_name} 득점 침묵 흐름({opp_p['venue_gf']:.2f}득점)으로 반격 화력 제한")
        elif opp_p["scoring_resistance"]:
            clauses.append(f"{opp_name} 역시 평균 {opp_p['venue_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 승부 구도")

        if mk == "totals":
            clauses.append(f"{board.get('tot_intent_ko') or '기준점 흐름'}과 맞물린 {exp_score} 결로 [{lbl} ({odd_s})] 직결")
        elif texture == "BLOWOUT_WIN":
            clauses.append(f"베트맨 다중 마핸 개방 및 다득점 대승 {exp_score} 결에 부합해 [{lbl} ({odd_s})] 직격")
        elif texture == "CLEAN_2GOAL":
            clauses.append(f"2골 차 이상 격차가 벌어지는 {exp_score} 완승 결로 [{lbl} ({odd_s})] 직결")
        else:
            if is_manager:
                clauses.append(f"1골 차 접전 가능성을 감안해 무리한 마핸 대신 정직한 [{lbl} ({odd_s})] 단통 직결")
            else:
                clauses.append(f"가장 순리대로 적중하는 {exp_score} 승리 결에 맞춰 [{lbl} ({odd_s})] 정석 직결")

    return _dedup_clauses(clauses)


def evaluate_proto_match(
    bm: Dict[str, Any],
    stats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate a single Proto match with strict role separation between Proto LIVE and Manager TOP 10."""
    st = stats if isinstance(stats, dict) else {}
    board = analyze_betman_board(bm)
    options = board.get("offered_options") or build_offered_options(bm)

    # Rule 1.6: Never fabricate distorted picks if main 1X2 odds are missing
    if not board.get("has_1x2") or not options:
        return {
            **bm,
            "data_ready": False,
            "board_analysis": board,
            "offered_options": options,
            "main_pick": None,
            "pick_label": "배당 수집 대기",
            "pick_odds": None,
            "analysis_reason": "베트맨 일반 승·무·패 본체 배당 수집 대기 중입니다.",
            "score_texture": "대기",
            "manager_candidate": None,
            "top3_eligible": False,
        }

    reasoning = _reason_match_causally(bm, st, board)
    dom_side = reasoning["dom_side"]
    texture = reasoning["texture_code"]
    main_tline = _f(board.get("main_totals_line"), 2.5)
    tot_dir = reasoning["totals_direction"]

    # -----------------------------------------------------------------------
    # A. Proto LIVE Pick (`proto_opt`): Easiest, Safest Natural Path (Rule 5.2)
    # -----------------------------------------------------------------------
    proto_opt: Optional[Dict[str, Any]] = None
    if texture in ("BLOWOUT_WIN", "CLEAN_2GOAL", "TIGHT_1GOAL") and dom_side in ("home", "away"):
        # Rule 5.2: ANY dominant win texture MUST pick easiest 1X2 Win first; NEVER jump to minus handicap on 1-goal win!
        proto_opt = _find_1x2_option(options, dom_side)
        if proto_opt is None and texture in ("BLOWOUT_WIN", "CLEAN_2GOAL"):
            proto_opt = _find_minus_handicap_option(options, dom_side, allow_deep=False)
        if proto_opt is None:
            proto_opt = _find_main_totals_option(options, tot_dir, main_tline)

    elif texture == "UPSET_WIN" and dom_side in ("home", "away"):
        # Proto LIVE favors safe +1 plus-handicap shield if offered, else 1X2 upset
        proto_opt = _find_plus_shield_option(options, dom_side) or _find_1x2_option(options, dom_side)

    elif texture == "UPSET_SHIELD" and dom_side in ("home", "away"):
        proto_opt = _find_plus_shield_option(options, dom_side) or _find_main_totals_option(options, "under", main_tline)

    elif texture == "DEADLOCK_DRAW":
        # Proto LIVE uses easiest main-line Under or +1 home/away shield on deadlock
        proto_opt = _find_main_totals_option(options, "under", main_tline) or _find_1x2_option(options, "draw")

    if proto_opt is None:
        proto_opt = options[0]

    proto_reason = _build_causal_narrative(reasoning, proto_opt, is_manager=False)

    # -----------------------------------------------------------------------
    # B. Manager Investment Pick (`mgr_opt`): High-Conviction Value Only (Rule 5.1)
    #    - Strictly EXCLUDES Totals (`언더/오버`)
    #    - Strictly EXCLUDES low-odds defensive `+1` plus-handicap shields (`+핸승` / `-핸패`)
    #    - Selects ONLY: 1X2 conviction singles, verified upset 1X2, proven 2+ goal minus-handicaps, or deadlock `일반 무`
    # -----------------------------------------------------------------------
    mgr_opt: Optional[Dict[str, Any]] = None
    mgr_priority_tier = 99  # Lower = stronger causal conviction for TOP 10 ordering

    if texture == "BLOWOUT_WIN" and dom_side in ("home", "away"):
        mgr_opt = _find_minus_handicap_option(options, dom_side, allow_deep=True)
        mgr_priority_tier = 1
    elif texture == "CLEAN_2GOAL" and dom_side in ("home", "away"):
        mgr_opt = _find_minus_handicap_option(options, dom_side, allow_deep=False) or _find_1x2_option(options, dom_side)
        mgr_priority_tier = 2
    elif texture == "UPSET_WIN" and dom_side in ("home", "away"):
        # Genuine upset 1X2 value (never low-odds +1 shield)
        cand_upset = _find_1x2_option(options, dom_side)
        if cand_upset is not None and _f(cand_upset.get("decimal_odds"), 0.0) >= 1.85:
            mgr_opt = cand_upset
            mgr_priority_tier = 1
    elif texture == "TIGHT_1GOAL" and dom_side in ("home", "away"):
        # Honest 1X2 single (NEVER forced into minus handicap on 1-goal win!)
        cand_1x2 = _find_1x2_option(options, dom_side)
        if cand_1x2 is not None and _f(cand_1x2.get("decimal_odds"), 0.0) >= 1.48:
            mgr_opt = cand_1x2
            mgr_priority_tier = 3
    elif texture == "DEADLOCK_DRAW":
        # Honest Draw single when defensive deadlock + market draw support align
        ov = reasoning["ov"]
        if ov["steam_side"] == "draw" or "draw" in (board.get("betman_steam_sides_1x2") or []) or (
            reasoning["hp"]["style"] == "low_block" and reasoning["ap"]["style"] == "low_block"
        ):
            mgr_opt = _find_1x2_option(options, "draw")
            mgr_priority_tier = 3

    # Hard Guardrail (Rule 5.1): Manager pick can NEVER be totals or defensive plus-handicap shield
    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap":
            ln_m = _f(mgr_opt.get("line"), 0.0)
            sd_m = mgr_opt.get("selection_side")
            is_plus_shield = (sd_m == "home" and ln_m > 0.0) or (sd_m == "away" and ln_m < 0.0)
            if is_plus_shield:
                mgr_opt = None

    manager_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None:
        mgr_reason = _build_causal_narrative(reasoning, mgr_opt, is_manager=True)
        manager_candidate = {
            **bm,
            "pick_label": mgr_opt["raw_pick"],
            "raw_pick": mgr_opt["raw_pick"],
            "pick_odds": mgr_opt["decimal_odds"],
            "market_key": mgr_opt["market_key"],
            "selection_side": mgr_opt["selection_side"],
            "line": mgr_opt.get("line"),
            "option_id": mgr_opt["option_id"],
            "analysis_reason": mgr_reason,
            "score_texture": reasoning["expected_score"],
            "texture_code": texture,
            "priority_tier": mgr_priority_tier,
            "confirmed_xi": bool(reasoning["hp"]["confirmed_xi"] or reasoning["ap"]["confirmed_xi"]),
        }

    # Verify `score_texture` badge is 100% consistent with `proto_opt`
    badge_score = reasoning["expected_score"]
    if proto_opt.get("market_key") == "totals":
        t_ln = _f(proto_opt.get("line"), 2.5)
        goals_sum = sum(int(x) for x in badge_score.split(":"))
        if proto_opt.get("selection_side") == "over" and goals_sum <= t_ln:
            badge_score = "2:1" if dom_side != "away" else "1:2"
        elif proto_opt.get("selection_side") == "under" and goals_sum > t_ln:
            badge_score = "1:0" if dom_side == "home" else ("0:1" if dom_side == "away" else "1:1")

    top3_eligible = bool(
        board.get("complete_1x2")
        and texture in ("BLOWOUT_WIN", "CLEAN_2GOAL", "TIGHT_1GOAL")
        and proto_opt.get("market_key") == "1x2"
        and not reasoning["trap_reasons"]
    )

    return {
        **bm,
        "data_ready": True,
        "board_analysis": board,
        "offered_options": options,
        "main_pick": proto_opt,
        "pick_label": proto_opt["raw_pick"],
        "raw_pick": proto_opt["raw_pick"],
        "pick_odds": proto_opt["decimal_odds"],
        "market_key": proto_opt["market_key"],
        "selection_side": proto_opt["selection_side"],
        "line": proto_opt.get("line"),
        "analysis_reason": proto_reason,
        "score_texture": badge_score,
        "texture_code": texture,
        "manager_candidate": manager_candidate,
        "top3_eligible": top3_eligible,
    }


def select_today_top3(evaluated_matches: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Select TOP 3 most causally aligned Proto LIVE matches (no arbitrary numeric cutoff)."""
    eligible = [m for m in evaluated_matches if isinstance(m, dict) and m.get("data_ready") and m.get("top3_eligible")]
    if len(eligible) < 3:
        fallback = [
            m for m in evaluated_matches
            if isinstance(m, dict) and m.get("data_ready") and m not in eligible and m.get("market_key") == "1x2"
        ]
        eligible.extend(fallback)

    def _rank_key(m: Dict[str, Any]) -> Tuple[int, int, str]:
        tx = str(m.get("texture_code") or "")
        tx_order = {"BLOWOUT_WIN": 0, "CLEAN_2GOAL": 1, "TIGHT_1GOAL": 2}.get(tx, 3)
        board = m.get("board_analysis") or {}
        steam_bonus = 0 if board.get("betman_steam_sides_1x2") else 1
        return (tx_order, steam_bonus, str(m.get("match_time") or ""))

    return sorted(eligible, key=_rank_key)[:3]


def select_manager_top10(evaluated_matches: Sequence[Dict[str, Any]], max_picks: int = 10) -> List[Dict[str, Any]]:
    """Select up to TOP 10 Manager Investment Picks (strictly NO plus-handicap shields, NO totals)."""
    cands: List[Dict[str, Any]] = []
    for m in evaluated_matches:
        if not isinstance(m, dict) or not m.get("data_ready"):
            continue
        mc = m.get("manager_candidate")
        if not isinstance(mc, dict):
            continue
        # Double-enforce zero plus-handicap shield & zero totals
        if mc.get("market_key") == "totals":
            continue
        if mc.get("market_key") == "handicap":
            ln = _f(mc.get("line"), 0.0)
            sd = mc.get("selection_side")
            if (sd == "home" and ln > 0.0) or (sd == "away" and ln < 0.0):
                continue
        cands.append(mc)

    cands.sort(
        key=lambda c: (
            _i(c.get("priority_tier"), 9),
            0 if c.get("confirmed_xi") else 1,
            str(c.get("match_time") or ""),
        )
    )
    ranked: List[Dict[str, Any]] = []
    for idx, item in enumerate(cands[:max_picks], 1):
        out_item = dict(item)
        out_item["rank"] = idx
        ranked.append(out_item)
    return ranked


# ---------------------------------------------------------------------------
# 5. Soccer Toto 14 Pure Causal Evaluator (Zero `vote` Fallbacks, Honest Draws)
# ---------------------------------------------------------------------------
def evaluate_toto14_matches(
    toto_matches: Sequence[Dict[str, Any]],
    stats_by_match: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Toto matches using pure 5-step football logic (NEVER public `vote` percentages)."""
    stats_map = stats_by_match or {}
    results: List[Dict[str, Any]] = []

    for row in (toto_matches or []):
        if not isinstance(row, dict):
            continue
        clean_row = {k: v for k, v in row.items() if not str(k).startswith("vote")}
        mid = str(clean_row.get("id") or clean_row.get("num") or "")
        st = stats_map.get(mid) or stats_map.get(f"{clean_row.get('home')}_{clean_row.get('away')}") or {}
        board = analyze_betman_board(clean_row)
        reasoning = _reason_match_causally(clean_row, st, board)

        tx = reasoning["texture_code"]
        dom = reasoning["dom_side"]
        hp = reasoning["hp"]
        ap = reasoning["ap"]

        if tx == "DEADLOCK_DRAW":
            mark = "무"
            double_mark = "무/패" if ap["venue_gf"] > hp["venue_gf"] + 0.25 else "승/무"
            summary = f"{clean_row.get('home')} vs {clean_row.get('away')} 공·수 균형 교착({reasoning['expected_score']} 결) — 주력 단통 [무]"
        elif tx == "UPSET_SHIELD":
            mark = "무"
            double_mark = "승/무" if dom == "home" else "무/패"
            summary = f"정배 거품 및 { _side_team(dom, clean_row.get('home','홈'), clean_row.get('away','원정')) } 수비 저항 — 주력 [무] (복수 {double_mark})"
        elif tx == "UPSET_WIN":
            mark = "승" if dom == "home" else "패"
            double_mark = "승/무" if dom == "home" else "무/패"
            summary = f"{reasoning['trap_reasons'][0] if reasoning['trap_reasons'] else '역습 상성 우위'} — 역배 단통 [{mark}]"
        elif dom == "home":
            mark = "승"
            double_mark = "승" if tx in ("BLOWOUT_WIN", "CLEAN_2GOAL") else "승/무"
            summary = f"{clean_row.get('home')} 안방 공격 압박 및 상성 우위({reasoning['expected_score']} 결) — [{mark}]"
        else:
            mark = "패"
            double_mark = "패" if tx in ("BLOWOUT_WIN", "CLEAN_2GOAL") else "무/패"
            summary = f"{clean_row.get('away')} 원정 화력 및 주도권 우위({reasoning['expected_score']} 결) — [{mark}]"

        results.append({
            **clean_row,
            "pick": mark,
            "double_pick": double_mark,
            "score_texture": reasoning["expected_score"],
            "analysis_reason": summary,
        })

    return results

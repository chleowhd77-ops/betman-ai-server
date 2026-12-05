# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Pure Football Causal Reasoning Engine (`logic_brain.py`).

100% Drop-in Compatible with `collector.py` & `stats_extractor.py` (Zero other file edits needed):
- Exports `ENGINE_VERSION` and `analyze_full_round(...)` with exact key/schema parity for `collector.py`.
- ZERO 9x9 Poisson score-grid probability math, ZERO `EV = prob * odds`, ZERO arbitrary numeric score cutoffs,
  ZERO `vote` public-popularity fallbacks, ZERO percent symbols, ZERO duplicate/contradictory commentary.
- Consumes 100% of real match evidence from `stats_extractor.extract_match_dossier()`:
  1. Stage & Motivation Decoder (`tier`, `is_cup_or_intl`, `rank`, `motivation`, `rest_days`, `tight_next_schedule`, `next_is_cup_or_intl`, `environment`)
  2. Lineup, Rotation & Tactical Matchup (`confirmed_xi`, `rotation_count`, `heavy_rotation`, `moderate_rotation`, `ace_missing`, `key_injuries_count`,
     `is_new_manager`, `recent_formation`, `tactical_shift_note`, `tactical_style`, `h2h`)
  3. Shooting Quality vs Opponent Resistance -> Concrete Score Texture (`sot_for_pg`, `sot_against_pg`, `insidebox_for_pg`, `insidebox_against_pg`,
     `xg_for_pg`, `xg_against_pg`, `conversion_rate`, `saves_pg`, `conceded_streak`, `scored_streak`, `win_2plus_rate`, `loss_2plus_rate`,
     `venue_gf_pg`, `venue_ga_pg`, `venue_scored_rate`, `venue_clean_sheet_rate`)
  4. Betman Board Design-Intent & Overseas Sharp Flow Cross-Check (`analyze_betman_board`, `overseas.steam_sides`, `reverse_drift_sides`,
     `ah_line_shift_home`, `ah_steam_sides`, `eh_drop_pct`, `totals_drop_pct`)
  5. Strict Role-Separated Target Execution:
     - Proto LIVE (`proto_pick`): easiest natural path (`일반 승·패` first on ANY dominant win texture; NEVER jumps to minus-handicap on a 1-goal win;
       uses `+1` plus-handicap shield or main-line `2.5` U/O on tight/trap games)
     - Manager Investment TOP 10 (`owner_private_slate`): strictly EXCLUDES Totals (`언더/오버`) & low-odds defensive `+1` plus-handicap shields;
       selects ONLY conviction `일반 승·패`, verified `일반 역배`, proven 2+ goal minus-handicaps (`-1/-2/-3.5`), or deadlocked `일반 무`
     - Today's TOP 3 (`proto_top3`): top 3 upcoming matches with cleanest 5-step causal + market alignment
     - Soccer Toto 14 (`toto14_slate`): pure 5-step causal marks with honest `무` singles on deadlocked matches and tactical double marks on razor-thin swings.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from market_collector import analyze_betman_board, build_offered_options, parse_kst_timestamp

ENGINE_VERSION: str = "DJ_PURE_CAUSAL_V23"


# ---------------------------------------------------------------------------
# 1. Safe Value Readers & Non-Repetitive Text Deduplicator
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
    """Join Korean causal clauses without ever repeating identical or overlapping phrases."""
    out: List[str] = []
    seen_norms: List[str] = []
    for raw in clauses:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip().rstrip(".")
        if not txt:
            continue
        # Strip any accidental '%' symbol per Rule 3.1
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
# 2. Structured Team & Market Evidence Readers (Exact `stats_extractor.py` Keys)
# ---------------------------------------------------------------------------
def _interpret_team_evidence(side: str, team_ko: str, raw_prof: Dict[str, Any]) -> Dict[str, Any]:
    """Read exact keys produced by `stats_extractor.build_team_deep_profile()` into qualitative football states."""
    p = raw_prof if isinstance(raw_prof, dict) else {}

    tier = _fn(p.get("tier"), 0.55)
    matches_n = _i(p.get("matches_collected"), 0)
    stat_n = _i(p.get("stat_matches_collected"), 0)
    form_str = str(p.get("form_str") or "").upper()

    gf5 = _f(p.get("gf5"))
    ga5 = _f(p.get("ga5"))
    gf10 = _f(p.get("gf10"))
    ga10 = _f(p.get("ga10"))
    gf_eff = gf5 if gf5 is not None else (gf10 if gf10 is not None else 1.20)
    ga_eff = ga5 if ga5 is not None else (ga10 if ga10 is not None else 1.20)

    v_matches = _i(p.get("venue_matches"), 0)
    venue_gf = _f(p.get("venue_gf_pg"))
    venue_ga = _f(p.get("venue_ga_pg"))
    v_gf_eff = venue_gf if (venue_gf is not None and v_matches >= 2) else gf_eff
    v_ga_eff = venue_ga if (venue_ga is not None and v_matches >= 2) else ga_eff

    venue_scored_rate = _fn(p.get("venue_scored_rate"), _fn(p.get("scored_rate"), 0.65))
    venue_clean_rate = _fn(p.get("venue_clean_sheet_rate"), _fn(p.get("clean_sheet_rate"), 0.25))
    venue_win_rate = _fn(p.get("venue_win_rate"), 0.35)
    venue_unbeaten_rate = _fn(p.get("venue_unbeaten_rate"), 0.60)

    conceded_streak = _i(p.get("conceded_streak"), 0)
    scored_streak = _i(p.get("scored_streak"), 0)
    failed_score_rate = _fn(p.get("failed_to_score_rate"), 0.25)
    clean_sheet_rate = _fn(p.get("clean_sheet_rate"), 0.25)
    scored_2plus_rate = _fn(p.get("scored_2plus_rate"), 0.30)
    conceded_2plus_rate = _fn(p.get("conceded_2plus_rate"), 0.25)
    win_2plus_rate = _fn(p.get("win_2plus_rate"), 0.15)
    loss_2plus_rate = _fn(p.get("loss_2plus_rate"), 0.15)
    one_goal_rate = _fn(p.get("one_goal_margin_rate"), 0.40)
    opp_adj_gd = _fn(p.get("opp_adj_goal_diff"), gf_eff - ga_eff)
    form_momentum = _fn(p.get("form_momentum"), 0.0)

    sot_for = _f(p.get("sot_for_pg"))
    sot_against = _f(p.get("sot_against_pg"))
    inside_for = _f(p.get("insidebox_for_pg"))
    inside_against = _f(p.get("insidebox_against_pg"))
    xg_for = _f(p.get("xg_for_pg"))
    xg_against = _f(p.get("xg_against_pg"))
    poss = _f(p.get("possession_avg"))
    saves_pg = _f(p.get("saves_pg"))
    conv_rate = _f(p.get("conversion_rate"))
    sot_delta = _fn(p.get("sot_trend_delta"), 0.0)

    recent_formation = str(p.get("recent_formation") or p.get("primary_formation") or "")
    backline_type = str(p.get("backline_type") or "")
    tactical_style = str(p.get("tactical_style") or "일반운영형")
    formation_changed = bool(p.get("formation_changed"))
    tactical_shift_note = str(p.get("tactical_shift_note") or "")
    shift_gf_delta = _fn(p.get("shift_gf_delta"), 0.0)
    is_new_manager = bool(p.get("is_new_manager"))

    rest_days = _f(p.get("rest_days"))
    short_rest = bool(p.get("short_rest_fatigue"))
    days_until_next = _f(p.get("days_until_next"))
    tight_next = bool(p.get("tight_next_schedule"))
    next_cup_intl = bool(p.get("next_is_cup_or_intl"))

    rank = _i(p.get("rank"), 0)
    total_teams = _i(p.get("total_teams"), 20)
    motivation = str(p.get("motivation") or "NORMAL").upper()

    inj_count = _i(p.get("injuries_count"), 0)
    key_inj_count = _i(p.get("key_injuries_count"), 0)
    ace_name = str(p.get("ace_name") or "")
    ace_missing = bool(p.get("ace_missing"))
    confirmed_xi = bool(p.get("confirmed_xi"))
    rotation_count = _i(p.get("rotation_count"), 0)
    moderate_rotation = bool(p.get("moderate_rotation"))
    heavy_rotation = bool(p.get("heavy_rotation"))

    # Pure qualitative football states
    style_inefficient_pos = "점유비효율" in tactical_style or (
        poss is not None and poss >= 56.5 and sot_for is not None and sot_for < 3.8 and gf_eff <= 1.30
    )
    style_clinical_counter = "직선역습" in tactical_style or (
        poss is not None and poss <= 46.0 and ((sot_for is not None and sot_for >= 4.2) or (conv_rate is not None and conv_rate >= 0.33))
    )
    style_low_block = "수비블록" in tactical_style or (
        ga_eff <= 0.90 and gf_eff <= 1.25 and (sot_against is None or sot_against <= 3.6)
    )
    style_open_shootout = "맞불" in tactical_style or ((gf_eff + ga_eff) >= 3.15)

    lineup_compromised = bool(
        heavy_rotation
        or key_inj_count >= 3
        or (ace_missing and (moderate_rotation or key_inj_count >= 2))
    )
    schedule_squeeze = bool(
        (short_rest and tight_next)
        or (tight_next and next_cup_intl and motivation != "TITLE_PROMOTION")
    )
    high_urgency = motivation in ("TITLE_PROMOTION", "SURVIVAL")

    dominant_firepower = bool(
        not lineup_compromised
        and not ace_missing
        and v_gf_eff >= 1.60
        and (
            (sot_for is not None and sot_for >= 5.0)
            or (inside_for is not None and inside_for >= 8.5)
            or (xg_for is not None and xg_for >= 1.65)
            or scored_2plus_rate >= 0.50
        )
    )
    steady_attack = bool(
        not lineup_compromised
        and v_gf_eff >= 1.30
        and (sot_for is None or sot_for >= 4.1)
    )
    toothless_attack = bool(
        failed_score_rate >= 0.45
        or v_gf_eff <= 0.80
        or (sot_for is not None and sot_for <= 2.9 and v_gf_eff <= 1.00)
        or (ace_missing and v_gf_eff <= 1.05)
    )
    leaking_defense = bool(
        conceded_streak >= 4
        or conceded_2plus_rate >= 0.45
        or loss_2plus_rate >= 0.35
        or v_ga_eff >= 1.75
        or (sot_against is not None and sot_against >= 5.2 and v_ga_eff >= 1.50)
        or (xg_against is not None and xg_against >= 1.65)
    )
    solid_defense = bool(
        not leaking_defense
        and (
            clean_sheet_rate >= 0.40
            or venue_clean_rate >= 0.45
            or (v_ga_eff <= 1.00 and (sot_against is None or sot_against <= 3.9))
            or (saves_pg is not None and saves_pg >= 3.6 and loss_2plus_rate <= 0.10)
        )
    )
    scoring_resistance = bool(
        not toothless_attack
        and (
            venue_scored_rate >= 0.70
            or scored_streak >= 3
            or v_gf_eff >= 1.15
            or (sot_for is not None and sot_for >= 3.9)
        )
    )

    return {
        "side": side,
        "team": team_ko,
        "tier": tier,
        "matches_n": matches_n,
        "stat_n": stat_n,
        "form_str": form_str,
        "gf_eff": gf_eff,
        "ga_eff": ga_eff,
        "v_gf": v_gf_eff,
        "v_ga": v_ga_eff,
        "venue_scored_rate": venue_scored_rate,
        "venue_clean_rate": venue_clean_rate,
        "venue_win_rate": venue_win_rate,
        "venue_unbeaten_rate": venue_unbeaten_rate,
        "conceded_streak": conceded_streak,
        "scored_streak": scored_streak,
        "failed_score_rate": failed_score_rate,
        "clean_sheet_rate": clean_sheet_rate,
        "scored_2plus_rate": scored_2plus_rate,
        "conceded_2plus_rate": conceded_2plus_rate,
        "win_2plus_rate": win_2plus_rate,
        "loss_2plus_rate": loss_2plus_rate,
        "one_goal_rate": one_goal_rate,
        "opp_adj_gd": opp_adj_gd,
        "form_momentum": form_momentum,
        "sot_for": sot_for,
        "sot_against": sot_against,
        "inside_for": inside_for,
        "inside_against": inside_against,
        "xg_for": xg_for,
        "xg_against": xg_against,
        "poss": poss,
        "saves_pg": saves_pg,
        "conv_rate": conv_rate,
        "sot_delta": sot_delta,
        "recent_formation": recent_formation,
        "backline_type": backline_type,
        "tactical_style": tactical_style,
        "formation_changed": formation_changed,
        "tactical_shift_note": tactical_shift_note,
        "shift_gf_delta": shift_gf_delta,
        "is_new_manager": is_new_manager,
        "rest_days": rest_days,
        "short_rest": short_rest,
        "days_until_next": days_until_next,
        "tight_next": tight_next,
        "next_cup_intl": next_cup_intl,
        "rank": rank,
        "total_teams": total_teams,
        "motivation": motivation,
        "inj_count": inj_count,
        "key_inj_count": key_inj_count,
        "ace_name": ace_name,
        "ace_missing": ace_missing,
        "confirmed_xi": confirmed_xi,
        "rotation_count": rotation_count,
        "moderate_rotation": moderate_rotation,
        "heavy_rotation": heavy_rotation,
        "style_inefficient_pos": style_inefficient_pos,
        "style_clinical_counter": style_clinical_counter,
        "style_low_block": style_low_block,
        "style_open_shootout": style_open_shootout,
        "lineup_compromised": lineup_compromised,
        "schedule_squeeze": schedule_squeeze,
        "high_urgency": high_urgency,
        "dominant_firepower": dominant_firepower,
        "steady_attack": steady_attack,
        "toothless_attack": toothless_attack,
        "leaking_defense": leaking_defense,
        "solid_defense": solid_defense,
        "scoring_resistance": scoring_resistance,
    }


def _interpret_overseas_evidence(ov_raw: Any) -> Dict[str, Any]:
    """Read exact keys from `stats_extractor.summarize_overseas_market()`."""
    ov = ov_raw if isinstance(ov_raw, dict) else {}
    avail = bool(ov.get("available"))
    w1 = ov.get("odds_1x2") if isinstance(ov.get("odds_1x2"), dict) else {}
    steam_sides = list(ov.get("steam_sides") or [])
    rev_sides = list(ov.get("reverse_drift_sides") or [])
    ah_steam = list(ov.get("ah_steam_sides") or [])
    ah_line = _f(ov.get("main_asian_line"))
    ah_shift_home = _fn(ov.get("ah_line_shift_home"), 0.0)
    eh_drop = ov.get("eh_drop_pct") if isinstance(ov.get("eh_drop_pct"), dict) else {}
    tot_line = _f(ov.get("main_totals_line"))
    tot_drop = ov.get("totals_drop_pct") if isinstance(ov.get("totals_drop_pct"), dict) else {}

    tot_steam = "neutral"
    if _fn(tot_drop.get("over"), 0.0) >= 0.035:
        tot_steam = "over"
    elif _fn(tot_drop.get("under"), 0.0) >= 0.035:
        tot_steam = "under"

    return {
        "available": avail,
        "oh": _fn(w1.get("home"), 0.0),
        "od": _fn(w1.get("draw"), 0.0),
        "oa": _fn(w1.get("away"), 0.0),
        "steam_sides": steam_sides,
        "reverse_sides": rev_sides,
        "ah_steam_sides": ah_steam,
        "ah_line": ah_line,
        "ah_shift_home": ah_shift_home,
        "eh_drop": eh_drop,
        "tot_line": tot_line,
        "tot_steam": tot_steam,
        "rlm": bool(ov.get("reverse_line_movement")),
    }


# ---------------------------------------------------------------------------
# 3. 5-Step Pure Football Causal Synthesis -> Unambiguous Score Grain
# ---------------------------------------------------------------------------
def _synthesize_5step_match(
    home: str,
    away: str,
    league: str,
    dossier: Dict[str, Any],
    board: Dict[str, Any],
) -> Dict[str, Any]:
    """Run Steps 1~4 of Pure Football Logic and lock ONE unambiguous `score_grain` & `expected_score`."""
    hp = _interpret_team_evidence("home", home, dossier.get("home") or {})
    ap = _interpret_team_evidence("away", away, dossier.get("away") or {})
    ov = _interpret_overseas_evidence(dossier.get("overseas"))
    h2h = dossier.get("h2h") if isinstance(dossier.get("h2h"), dict) else {}
    env = dossier.get("environment") if isinstance(dossier.get("environment"), dict) else {}
    is_cup_intl = bool(dossier.get("is_cup_or_intl"))
    tier_gap = _fn(dossier.get("tier_gap_home_minus_away"), hp["tier"] - ap["tier"])

    odds_1x2 = board.get("odds_1x2") or {}
    bm_oh = _fn(odds_1x2.get("home"), 0.0)
    bm_od = _fn(odds_1x2.get("draw"), 0.0)
    bm_oa = _fn(odds_1x2.get("away"), 0.0)
    drift_1x2 = board.get("drift_1x2") or {}
    regime = str(board.get("regime") or "NO_HANDICAP_1X2_ONLY")

    bm_steam_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) <= -0.04]
    bm_rev_sides = [sd for sd, d in drift_1x2.items() if _fn(d, 0.0) >= 0.05]

    # Determine nominal market favorite (if any)
    if bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) >= 0.28:
        fav_side = "home" if bm_oh < bm_oa else "away"
    elif ov["available"] and ov["oh"] > 1.0 and ov["oa"] > 1.0 and abs(ov["oh"] - ov["oa"]) >= 0.28:
        fav_side = "home" if ov["oh"] < ov["oa"] else "away"
    elif abs(tier_gap) >= 0.14:
        fav_side = "home" if tier_gap > 0 else "away"
    else:
        fav_side = str(board.get("board_fav") or "neutral")

    dog_side = _opp_side(fav_side) if fav_side in ("home", "away") else "neutral"
    fav_p = hp if fav_side == "home" else (ap if fav_side == "away" else hp)
    dog_p = ap if fav_side == "home" else (hp if fav_side == "away" else ap)
    fav_nm = _team_label(fav_side, home, away)
    dog_nm = _team_label(dog_side, home, away)

    # Step 1 & 2: Inspect Favorite Vulnerability / Betman Trap Signals
    trap_signals: List[str] = []
    if fav_side in ("home", "away"):
        if fav_p["heavy_rotation"]:
            trap_signals.append(f"{fav_nm} 확정 선발 {fav_p['rotation_count']}명 대거 로테이션 가동으로 주전 조직력 약화")
        elif fav_p["ace_missing"] and (fav_p["moderate_rotation"] or fav_p["key_inj_count"] >= 2):
            trap_signals.append(f"{fav_nm} 핵심 주포 결장 및 주축 이탈로 박스 안 결정력 반감")
        elif fav_p["key_inj_count"] >= 3:
            trap_signals.append(f"{fav_nm} 주전급 {fav_p['key_inj_count']}명 공백 발생")

        if fav_p["schedule_squeeze"] and not dog_p["short_rest"]:
            if fav_p["next_cup_intl"]:
                trap_signals.append(f"{fav_nm} 직후 컵·대륙대회 일정을 앞둔 체력 안배 부담")
            elif fav_p["rest_days"] is not None:
                trap_signals.append(f"{fav_nm} {fav_p['rest_days']:.1f}일 만의 단기 강행군 체력 저하")

        if fav_p["style_inefficient_pos"] and (dog_p["style_clinical_counter"] or dog_p["solid_defense"]):
            trap_signals.append(f"{fav_nm} 점유율 대비 유효슈팅 비효율 지공 vs {dog_nm} 수비블록 역습 상성")

        if dog_p["is_new_manager"] and not dog_p["leaking_defense"]:
            trap_signals.append(f"{dog_nm} 신임 감독 부임 반등 효과 및 수비 집중력 상승")

        if (fav_side in ov["reverse_sides"] and dog_side in ov["steam_sides"]) or (
            fav_side in bm_rev_sides and fav_side in ov["reverse_sides"]
        ):
            trap_signals.append(f"해외·국내 시장에서 {fav_nm} 배당 역주행 상승 및 {dog_nm} 방향 자금 지지")
        elif dog_side in ov["ah_steam_sides"] and fav_side in ov["reverse_sides"]:
            trap_signals.append(f"해외 아시안 핸디캡 기준점이 {dog_nm} 저항 방향으로 이동")

        if fav_side == "home" and regime in ("SINGLE_HOME_MINUS1_DOG_SHIELD", "BALANCED_MULTI_HCAP_DOG_SHIELD"):
            trap_signals.append(f"베트맨 배당판이 홈 대승 대신 {dog_nm} 플핸 방어 우위로 설계")

    # Step 3 & 4: Compare Bilateral Football Edge & Lock Concrete Score Grain
    is_tight_board = (
        fav_side == "neutral"
        or bool(board.get("is_tight_1x2_balance"))
        or (bm_oh > 1.0 and bm_oa > 1.0 and abs(bm_oh - bm_oa) <= 0.45)
    )

    domain_badges: List[str] = []
    if is_cup_intl and abs(tier_gap) >= 0.16:
        hi_nm = home if tier_gap > 0 else away
        domain_badges.append(f"체급우위:{hi_nm}")
    if hp["confirmed_xi"] or ap["confirmed_xi"]:
        domain_badges.append("확정선발반영")
    if hp["tactical_shift_note"]:
        domain_badges.append(hp["tactical_shift_note"])
    elif ap["tactical_shift_note"]:
        domain_badges.append(ap["tactical_shift_note"])
    if ov["steam_sides"]:
        st_s = ov["steam_sides"][0]
        domain_badges.append(f"해외배당지지:{'무승부' if st_s == 'draw' else _team_label(st_s, home, away)}")

    h2h_tot = _i(h2h.get("total"), 0)
    h2h_hw = _i(h2h.get("home_wins"), 0)
    h2h_aw = _i(h2h.get("away_wins"), 0)
    h2h_home_dom = bool(h2h_tot >= 4 and h2h_hw >= h2h_aw + 3)
    h2h_away_dom = bool(h2h_tot >= 4 and h2h_aw >= h2h_hw + 3)

    if h2h_home_dom:
        domain_badges.append(f"맞대결우위:{home}")
    elif h2h_away_dom:
        domain_badges.append(f"맞대결우위:{away}")
    if env.get("strict_referee") or env.get("bad_weather"):
        domain_badges.append("주심·기상변수반영")

    # Case A: Evenly matched / Tight balance match
    if is_tight_board and not trap_signals:
        home_pitch_edge = (
            not hp["lineup_compromised"]
            and (
                (hp["v_gf"] - ap["v_gf"] >= 0.35 and ap["v_ga"] - hp["v_ga"] >= 0.25)
                or (hp["sot_for"] is not None and ap["sot_for"] is not None and hp["sot_for"] - ap["sot_for"] >= 0.9 and hp["opp_adj_gd"] > ap["opp_adj_gd"] + 0.25)
                or ("home" in ov["steam_sides"] and hp["v_gf"] >= ap["v_gf"] and not hp["toothless_attack"])
                or (hp["high_urgency"] and not ap["high_urgency"] and hp["venue_unbeaten_rate"] >= 0.70)
                or (h2h_home_dom and hp["v_gf"] >= ap["v_gf"] and not hp["toothless_attack"])
                or (hp["formation_changed"] and hp["shift_gf_delta"] >= 0.5 and not hp["leaking_defense"])
            )
        )
        away_pitch_edge = (
            not ap["lineup_compromised"]
            and (
                (ap["v_gf"] - hp["v_gf"] >= 0.35 and hp["v_ga"] - ap["v_ga"] >= 0.25)
                or (ap["sot_for"] is not None and hp["sot_for"] is not None and ap["sot_for"] - hp["sot_for"] >= 0.9 and ap["opp_adj_gd"] > hp["opp_adj_gd"] + 0.25)
                or ("away" in ov["steam_sides"] and ap["v_gf"] >= hp["v_gf"] and not ap["toothless_attack"])
                or (ap["high_urgency"] and not hp["high_urgency"] and ap["v_gf"] >= 1.35)
                or (h2h_away_dom and ap["v_gf"] >= hp["v_gf"] and not ap["toothless_attack"])
                or (ap["formation_changed"] and ap["shift_gf_delta"] >= 0.5 and not ap["leaking_defense"])
            )
        )

        if home_pitch_edge and not away_pitch_edge:
            dom_side = "home"
            score_grain = "TIGHT_1GOAL_WIN"
            expected_score = "2:1" if ap["scoring_resistance"] else "1:0"
        elif away_pitch_edge and not home_pitch_edge:
            dom_side = "away"
            score_grain = "TIGHT_1GOAL_WIN"
            expected_score = "1:2" if hp["scoring_resistance"] else "0:1"
        else:
            dom_side = "neutral"
            score_grain = "DEADLOCK_DRAW"
            low_tempo = (
                (hp["style_low_block"] and ap["style_low_block"])
                or ((hp["v_gf"] + ap["v_gf"]) <= 2.25)
                or bool(env.get("bad_weather"))
            )
            expected_score = "0:0" if low_tempo else "1:1"

    # Case B: Nominal Favorite Caught in Confirmed Rotation / Tactical / Reverse-Odds Trap
    elif fav_side in ("home", "away") and trap_signals:
        severe_trap = (
            len(trap_signals) >= 2
            or fav_p["heavy_rotation"]
            or (fav_p["lineup_compromised"] and dog_p["scoring_resistance"])
            or (fav_side in ov["reverse_sides"] and (dog_side in ov["steam_sides"] or dog_side in bm_steam_sides))
            or (fav_p["style_inefficient_pos"] and dog_p["style_clinical_counter"] and not dog_p["leaking_defense"])
        )
        if severe_trap and dog_p["scoring_resistance"] and not dog_p["lineup_compromised"] and (
            fav_p["leaking_defense"]
            or fav_p["lineup_compromised"]
            or dog_side in ov["steam_sides"]
            or dog_side in bm_steam_sides
        ):
            dom_side = dog_side
            score_grain = "UPSET_COUNTER_WIN"
            expected_score = "2:1" if dog_side == "home" else "1:2"
        elif severe_trap:
            dom_side = dog_side
            score_grain = "DOG_PLUS_SHIELD"
            expected_score = "1:1"
        else:
            # Minor single caution -> favorite still wins, but strictly 1-goal grind (NEVER minus handicap!)
            dom_side = fav_side
            score_grain = "TIGHT_1GOAL_WIN"
            expected_score = "2:1" if fav_side == "home" else "1:2"

    # Case C: Uncompromised Favorite / Clear Structural Leader
    else:
        dom_side = fav_side if fav_side in ("home", "away") else ("home" if hp["opp_adj_gd"] >= ap["opp_adj_gd"] else "away")
        opp_side = _opp_side(dom_side)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp

        multi_minus_board = (
            (dom_side == "home" and regime in ("DEEP_HOME_MINUS_OPEN", "MODERATE_HOME_MULTI_MINUS"))
            or (dom_side == "away" and regime in ("DEEP_AWAY_MINUS_OPEN", "MODERATE_AWAY_MULTI_MINUS"))
        )
        single_minus_guard = (
            (dom_side == "home" and regime == "SINGLE_HOME_MINUS1_GUARD")
            or (dom_side == "away" and regime == "HOME_PLUS1_BAIT_OR_RESIST")
        )
        sharp_margin_support = bool(
            dom_side in ov["ah_steam_sides"]
            or (dom_side == "home" and ov["ah_line"] is not None and ov["ah_line"] <= -1.25)
            or (dom_side == "away" and ov["ah_line"] is not None and ov["ah_line"] >= 1.25)
            or (dom_side in ov["steam_sides"] and dom_side in bm_steam_sides)
        )
        cup_tier_crush = bool(is_cup_intl and abs(tier_gap) >= 0.22 and (
            (dom_side == "home" and tier_gap > 0) or (dom_side == "away" and tier_gap < 0)
        ))

        if (
            multi_minus_board
            and (dom_p["dominant_firepower"] or cup_tier_crush)
            and (opp_p["leaking_defense"] or opp_p["loss_2plus_rate"] >= 0.30 or cup_tier_crush)
            and (opp_p["toothless_attack"] or not opp_p["scoring_resistance"])
            and dom_side not in ov["reverse_sides"]
        ):
            score_grain = "BLOWOUT_3PLUS"
            expected_score = "3:0" if dom_side == "home" else "0:3"
        elif (
            (dom_p["dominant_firepower"] or (dom_p["steady_attack"] and sharp_margin_support) or cup_tier_crush)
            and (opp_p["leaking_defense"] or opp_p["toothless_attack"] or cup_tier_crush)
            and (not opp_p["scoring_resistance"] or multi_minus_board or sharp_margin_support)
            and not (single_minus_guard and opp_p["scoring_resistance"] and not sharp_margin_support)
            and dom_side not in ov["reverse_sides"]
        ):
            score_grain = "CLEAN_2GOAL_WIN"
            if opp_p["toothless_attack"]:
                expected_score = "2:0" if dom_side == "home" else "0:2"
            else:
                expected_score = "3:1" if dom_side == "home" else "1:3"
        else:
            score_grain = "TIGHT_1GOAL_WIN"
            if opp_p["scoring_resistance"] and not opp_p["toothless_attack"]:
                expected_score = "2:1" if dom_side == "home" else "1:2"
            else:
                expected_score = "1:0" if dom_side == "home" else "0:1"

    # Totals tendency (strictly aligned with goals in `expected_score`)
    hg_exp, ag_exp = [int(x) for x in expected_score.split(":")]
    tot_goals_exp = hg_exp + ag_exp
    open_matchup = (
        (hp["style_open_shootout"] and ap["style_open_shootout"])
        or (_fn(h2h.get("avg_goals"), 0.0) >= 3.2 and _fn(h2h.get("btts_rate"), 0.0) >= 0.65)
    )
    if tot_goals_exp >= 3 or (open_matchup and board.get("tot_lean") == "over") or ov["tot_steam"] == "over":
        totals_lean = "over" if (tot_goals_exp >= 3 or open_matchup) else "under"
    else:
        totals_lean = "under"

    return {
        "home": home,
        "away": away,
        "league": league,
        "hp": hp,
        "ap": ap,
        "ov": ov,
        "h2h": h2h,
        "env": env,
        "is_cup_intl": is_cup_intl,
        "tier_gap": tier_gap,
        "board": board,
        "fav_side": fav_side,
        "dog_side": dog_side,
        "dom_side": dom_side,
        "score_grain": score_grain,
        "totals_lean": totals_lean,
        "trap_signals": trap_signals,
        "domain_badges": domain_badges[:4],
        "lambda_home": float(hg_exp),
        "mu_away": float(ag_exp),
        "summary": {
            "expected_score": expected_score,
            "score_grain": score_grain,
        },
    }


# ---------------------------------------------------------------------------
# 4. Option Selectors & Consistent Single-Direction Korean Narrative Builder
# ---------------------------------------------------------------------------
def _opt_1x2(options: Sequence[Dict[str, Any]], side: str) -> Optional[Dict[str, Any]]:
    for o in options:
        if o.get("market_key") == "1x2" and o.get("selection_side") == side:
            return o
    return None


def _opt_plus_shield(options: Sequence[Dict[str, Any]], team_side: str) -> Optional[Dict[str, Any]]:
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
        if (team_side == "home" and 0.5 <= ln <= 1.5) or (team_side == "away" and -1.5 <= ln <= -0.5):
            cands.append(o)
    cands.sort(key=lambda x: (0 if abs(abs(_fn(x.get("line"))) - 1.0) < 1e-6 else 1, abs(_fn(x.get("line")))))
    return cands[0] if cands else None


def _opt_minus_handicap(
    options: Sequence[Dict[str, Any]],
    team_side: str,
    *,
    allow_deep: bool,
) -> Optional[Dict[str, Any]]:
    """Select minus-handicap line strictly matching the proven goal-margin grain (`-1/-1.5` for 2-goal win; `-2/-2.5` for 3+ goal blowout).
    Zero odds-chasing: never picks a deeper line just because its decimal_odds are higher."""
    cands = []
    for o in options:
        if o.get("market_key") != "handicap" or o.get("selection_side") != team_side:
            continue
        ln = _fn(o.get("line"), 0.0)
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
        # 3+ goal blowout (`3:0/4:0` grain): `-2.0` / `-2.5` is the exact causal margin line; falls back to `-1.0/-1.5` if `-2` isn't offered
        cands.sort(key=lambda x: (0 if 1.5 < abs(_fn(x.get("line"))) <= 2.5 else 1, abs(abs(_fn(x.get("line"))) - 2.0)))
    else:
        # 2-goal clean win (`2:0/3:1` grain): strictly `-1.0` / `-1.5` (clearing by 2 goals), NEVER jumping to `-2` for higher odds!
        cands.sort(key=lambda x: abs(_fn(x.get("line"))))
    return cands[0]


def _opt_main_totals(
    options: Sequence[Dict[str, Any]],
    direction: str,
    main_line: float,
) -> Optional[Dict[str, Any]]:
    """Select main goal line (`2.5` / `main_line`) without jumping to artificial `4.5 언더` / `1.5 오버`."""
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


def _align_badge_score_with_pick(base_score: str, picked_opt: Dict[str, Any], dom_side: str) -> str:
    """Guarantee 100% consistency between `유력결` badge and chosen target (Rule 4.5: ZERO `2.5 오버` + `1:0`!)."""
    parts = [int(x) for x in base_score.split(":")]
    hg, ag = parts[0], parts[1]
    mk = picked_opt.get("market_key")
    sd = picked_opt.get("selection_side")
    ln = _fn(picked_opt.get("line"), 0.0)

    if mk == "totals":
        if sd == "over" and (hg + ag) <= ln:
            need = int(math.floor(ln)) + 1
            if dom_side == "home":
                hg = max(2, need - 1)
                ag = max(1, need - hg)
            elif dom_side == "away":
                ag = max(2, need - 1)
                hg = max(1, need - ag)
            else:
                hg = ag = max(2, (need + 1) // 2)
        elif sd == "under" and (hg + ag) >= ln:
            max_g = max(0, int(math.ceil(ln)) - 1)
            if max_g <= 1:
                hg, ag = (1, 0) if dom_side == "home" else ((0, 1) if dom_side == "away" else (0, 0))
            else:
                hg, ag = (1, 1) if dom_side == "neutral" else ((2, 0) if dom_side == "home" else (0, 2))
    elif mk == "1x2":
        if sd == "home" and hg <= ag:
            hg, ag = ag + 1, ag
        elif sd == "away" and ag <= hg:
            hg, ag = hg, hg + 1
        elif sd == "draw" and hg != ag:
            hg = ag = min(hg, ag)
    elif mk == "handicap":
        diff_after = (hg + ln) - ag
        if sd == "home" and diff_after <= 0:
            req_margin = int(math.floor(-ln)) + 1 if ln < 0 else 0
            if req_margin >= 2:
                hg, ag = max(2, req_margin), 0
            else:
                hg = ag = 1
        elif sd == "away" and diff_after >= 0:
            req_margin = int(math.floor(ln)) + 1 if ln > 0 else 0
            if req_margin >= 2:
                hg, ag = 0, max(2, req_margin)
            else:
                hg = ag = 1

    return f"{hg}:{ag}"


def _compose_causal_reason_ko(
    synth: Dict[str, Any],
    picked_opt: Dict[str, Any],
    aligned_score: str,
    *,
    is_manager: bool,
) -> str:
    """Compose clean, non-repetitive, single-direction Korean football explanation matching `picked_opt`."""
    home = synth["home"]
    away = synth["away"]
    hp = synth["hp"]
    ap = synth["ap"]
    ov = synth["ov"]
    h2h = synth["h2h"]
    board = synth["board"]
    dom_side = synth["dom_side"]
    grain = synth["score_grain"]
    traps = synth["trap_signals"]

    mk = picked_opt.get("market_key")
    lbl = str(picked_opt.get("raw_pick") or picked_opt.get("label") or "")
    odd = _fn(picked_opt.get("decimal_odds"), 0.0)
    odd_txt = f"{odd:.2f}배" if odd > 1.0 else ""

    clauses: List[str] = []

    if grain in ("UPSET_COUNTER_WIN", "DOG_PLUS_SHIELD") and dom_side in ("home", "away"):
        dog_nm = _team_label(dom_side, home, away)
        fav_nm = _team_label(_opp_side(dom_side), home, away)
        dog_p = hp if dom_side == "home" else ap
        if traps:
            clauses.append(traps[0])
        if dog_p["style_clinical_counter"] and dog_p["sot_for"] is not None:
            clauses.append(f"{dog_nm} 수비블록 구축 후 직선 역습 타격(경기당 유효슈팅 {dog_p['sot_for']:.1f}개) 상성 우위")
        elif dog_p["solid_defense"]:
            clauses.append(f"{dog_nm} 최근 경기당 {dog_p['v_ga']:.2f}실점 억제력과 반격 저항 유지")
        if dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"]:
            clauses.append(f"해외 오즈메이커 배당 흐름도 {dog_nm} 방향 하락 지지 일치")
        if grain == "DOG_PLUS_SHIELD":
            clauses.append(f"{fav_nm} 일방적 다득점 승리가 어려운 {aligned_score} 저항 결로 [{lbl} ({odd_txt})] 직결")
        else:
            clauses.append(f"{fav_nm} 뒷공간 균열을 공략하는 {aligned_score} 역습 결로 [{lbl} ({odd_txt})] 승부처 직결")

    elif grain == "DEADLOCK_DRAW":
        clauses.append(f"{home}(득점 {hp['v_gf']:.2f}·실점 {hp['v_ga']:.2f})과 {away}(득점 {ap['v_gf']:.2f}·실점 {ap['v_ga']:.2f})의 전술·공수 균형 교착")
        if hp["style_low_block"] or ap["style_low_block"]:
            clauses.append("수비블록 중심 운영으로 박스 안 결정적 기회 창출이 제한되는 잠그기 흐름")
        if "draw" in ov["steam_sides"] or ov["tot_steam"] == "under":
            clauses.append("해외 배당 흐름 역시 저득점·무승부 접전 구간 지지")
        clauses.append(f"승패 추가 기울지 않는 {aligned_score} 결에 맞춰 [{lbl} ({odd_txt})] 직결")

    elif dom_side in ("home", "away"):
        dom_nm = _team_label(dom_side, home, away)
        opp_nm = _team_label(_opp_side(dom_side), home, away)
        dom_p = hp if dom_side == "home" else ap
        opp_p = ap if dom_side == "home" else hp
        venue_word = "홈" if dom_side == "home" else "원정"

        if synth["is_cup_intl"] and abs(synth["tier_gap"]) >= 0.18:
            clauses.append(f"{dom_nm} 리그·전력 체급 우위와 {venue_word} 경기 주도권 장악")
        elif dom_p["high_urgency"] and not opp_p["high_urgency"]:
            mot_ko = "선두·승격 경쟁" if dom_p["motivation"] == "TITLE_PROMOTION" else "잔류 생존 경쟁"
            clauses.append(f"{dom_nm} {mot_ko} 동기부여 우위 속 초반부터 강한 압박 전개")
        elif dom_p["sot_for"] is not None:
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['v_gf']:.2f}득점 및 유효슈팅 {dom_p['sot_for']:.1f}개의 공격 창출 우위")
        else:
            clauses.append(f"{dom_nm} {venue_word} 평균 {dom_p['v_gf']:.2f}득점·{dom_p['v_ga']:.2f}실점의 공수 밸런스 우위")

        if dom_p["tactical_shift_note"] and dom_p["shift_gf_delta"] > 0:
            clauses.append(f"{dom_nm} {dom_p['tactical_shift_note']} 상승세 반영")
        elif h2h.get("immediate_rematch") and h2h.get("last_score_for_current_pair"):
            clauses.append(f"최근 맞대결({h2h['last_score_for_current_pair']}) 상성 흐름 이어짐")

        if opp_p["leaking_defense"]:
            if opp_p["conceded_streak"] >= 3:
                clauses.append(f"{opp_nm} 최근 {opp_p['conceded_streak']}경기 연속 실점으로 수비 조직력 흔들림 노출")
            else:
                clauses.append(f"{opp_nm} 경기당 {opp_p['v_ga']:.2f}실점 허용으로 박스 안 수비 제어 불안")
        elif opp_p["toothless_attack"]:
            clauses.append(f"{opp_nm} 평균 {opp_p['v_gf']:.2f}득점 빈공으로 반격 동력 제한")
        elif opp_p["scoring_resistance"]:
            clauses.append(f"{opp_nm} 역시 평균 {opp_p['v_gf']:.2f}득점 반격 저항력이 살아 있어 1골 차 승부 구도")

        if dom_side in ov["steam_sides"] or dom_side in ov["ah_steam_sides"]:
            clauses.append(f"해외 배당 흐름에서도 {dom_nm} 방향 하락 지지 동반")

        if mk == "totals":
            clauses.append(f"{board.get('tot_intent_ko') or '기준점 흐름'}과 맞물린 {aligned_score} 결로 [{lbl} ({odd_txt})] 직결")
        elif grain == "BLOWOUT_3PLUS":
            clauses.append(f"베트맨 다중 마핸 개방과 맞물린 {aligned_score} 다득점 대승 결로 [{lbl} ({odd_txt})] 직격")
        elif grain == "CLEAN_2GOAL_WIN":
            if is_manager and mk == "handicap":
                clauses.append(f"상대 반격을 제어하며 2골 차 이상 벌리는 {aligned_score} 완승 결로 [{lbl} ({odd_txt})] 승부처 직결")
            else:
                clauses.append(f"안정적인 {aligned_score} 완승 결에 맞춰 가장 순리대로 들어오는 [{lbl} ({odd_txt})] 정석 직결")
        else:
            if is_manager:
                clauses.append(f"상대 저항을 감안해 무리한 마핸 점프 없이 {aligned_score} 결에 맞는 [{lbl} ({odd_txt})] 단통 직결")
            else:
                clauses.append(f"1골 차 승부({aligned_score} 결)에서도 가장 안전하게 적중하는 [{lbl} ({odd_txt})] 정석 직결")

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

    # Rule 1.6 & 5.4: Never fabricate picks when team stats or main 1X2 market are missing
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

    # -----------------------------------------------------------------------
    # 1) Proto LIVE Pick (`proto_opt`): Easiest, Most Natural Target (Rule 5.2)
    # -----------------------------------------------------------------------
    proto_opt: Optional[Dict[str, Any]] = None
    if grain in ("BLOWOUT_3PLUS", "CLEAN_2GOAL_WIN", "TIGHT_1GOAL_WIN") and dom_side in ("home", "away"):
        # Rule 5.2: Dominant win textures ALWAYS take easiest `일반 승/패` first; NEVER minus-handicap on `TIGHT_1GOAL_WIN`!
        proto_opt = _opt_1x2(options, dom_side)
        if proto_opt is None and grain in ("BLOWOUT_3PLUS", "CLEAN_2GOAL_WIN"):
            proto_opt = _opt_minus_handicap(options, dom_side, allow_deep=False)
        if proto_opt is None:
            proto_opt = _opt_main_totals(options, tot_lean, main_tline)
    elif grain == "UPSET_COUNTER_WIN" and dom_side in ("home", "away"):
        proto_opt = _opt_plus_shield(options, dom_side) or _opt_1x2(options, dom_side)
    elif grain == "DOG_PLUS_SHIELD" and dom_side in ("home", "away"):
        proto_opt = _opt_plus_shield(options, dom_side) or _opt_main_totals(options, "under", main_tline) or _opt_1x2(options, "draw")
    elif grain == "DEADLOCK_DRAW":
        proto_opt = _opt_main_totals(options, "under", main_tline) or _opt_1x2(options, "draw")

    if proto_opt is None:
        proto_opt = _opt_1x2(options, "home") or options[0]

    aligned_proto_score = _align_badge_score_with_pick(base_exp_score, proto_opt, dom_side)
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
        "reason_ko": proto_reason,
        "stat_badge": proto_badge,
        "score_grain": grain,
    }

    # -----------------------------------------------------------------------
    # 2) Manager Investment Pick (`mgr_candidate`): Attacking Conviction TOP 10 (Rule 5.1)
    #    - 100% EXCLUDES `totals` (`언더/오버`)
    #    - 100% EXCLUDES defensive `+1` plus-handicap shields (`홈 +1 핸디승` / `홈 -1 핸디패`)
    # -----------------------------------------------------------------------
    mgr_opt: Optional[Dict[str, Any]] = None
    mgr_role_ko = ""
    mgr_tier_order = 99
    mgr_triggers: List[str] = list(synth["domain_badges"])

    # Pure Evidence-Driven Manager Target Selection (ZERO odds-threshold filtering, ZERO match-dodging):
    # - Proto LIVE takes the safest, easiest route (`일반 승·패`, `+1` shield, main `언더/오버`).
    # - Manager Investment Picks NEVER hides behind `+1` shields or `언더/오버` and NEVER skips a match because of its odds number;
    #   it confronts every match head-on using 100% of collected evidence to pinpoint the exact causal outcome (`일반 승/무/패` or proven `-1/-2` minus-handicap).
    if grain == "BLOWOUT_3PLUS" and dom_side in ("home", "away"):
        mgr_opt = _opt_minus_handicap(options, dom_side, allow_deep=True) or _opt_1x2(options, dom_side)
        mgr_role_ko = "전항목 일치 다득점 대승 마핸" if (mgr_opt and mgr_opt["market_key"] == "handicap") else "전항목 일치 압도적 완승 단통"
    elif grain == "CLEAN_2GOAL_WIN" and dom_side in ("home", "away"):
        mgr_opt = _opt_minus_handicap(options, dom_side, allow_deep=False) or _opt_1x2(options, dom_side)
        mgr_role_ko = "공수완벽 우위 2골차 마핸" if (mgr_opt and mgr_opt["market_key"] == "handicap") else "공수완벽 우위 정석 단통"
    elif grain == "UPSET_COUNTER_WIN" and dom_side in ("home", "away"):
        mgr_opt = _opt_1x2(options, dom_side)
        mgr_role_ko = "정배 균열·역습 상성 역배 승부"
    elif grain == "DOG_PLUS_SHIELD" and dom_side in ("home", "away"):
        # Confronts the favorite-trap match head-on without hiding behind a `+1` shield:
        # decides between Counter Upset (`일반 역배`) vs Stalemate (`일반 무`) strictly from attacking vs defensive evidence!
        dog_p = synth["hp"] if dom_side == "home" else synth["ap"]
        fav_p = synth["ap"] if dom_side == "home" else synth["hp"]
        ov = synth["ov"]
        if (
            (dog_p["style_clinical_counter"] or dog_p["steady_attack"])
            and (fav_p["leaking_defense"] or fav_p["lineup_compromised"] or dom_side in ov["steam_sides"])
        ):
            mgr_opt = _opt_1x2(options, dom_side)
            mgr_role_ko = "정배 허점 타격 역습 단통"
        else:
            mgr_opt = _opt_1x2(options, "draw")
            mgr_role_ko = "정배 지공제어·저항 무승부 승부"
    elif grain == "DEADLOCK_DRAW":
        mgr_opt = _opt_1x2(options, "draw")
        mgr_role_ko = "전술·수비블록 교착 무승부 승부"
    elif grain == "TIGHT_1GOAL_WIN" and dom_side in ("home", "away"):
        # Honest 1X2 single regardless of whether odds are 1.45 or 2.45; NEVER jumps to minus-handicap on a 1-goal win!
        mgr_opt = _opt_1x2(options, dom_side)
        mgr_role_ko = "실전 상성·주도권 1골차 승리 단통"

    # Hard Role Guardrail (Rule 5.1): Manager Picks NEVER include Totals or Defensive Plus-Handicap shields
    if mgr_opt is not None:
        if mgr_opt.get("market_key") == "totals":
            mgr_opt = None
        elif mgr_opt.get("market_key") == "handicap":
            ln_chk = _fn(mgr_opt.get("line"), 0.0)
            sd_chk = mgr_opt.get("selection_side")
            if (sd_chk == "home" and ln_chk > 0.0) or (sd_chk == "away" and ln_chk < 0.0):
                mgr_opt = None

    mgr_candidate: Optional[Dict[str, Any]] = None
    if mgr_opt is not None and (kts is None or float(kts) > ref_now):
        mgr_score = _align_badge_score_with_pick(base_exp_score, mgr_opt, dom_side)
        mgr_reason = _compose_causal_reason_ko(synth, mgr_opt, mgr_score, is_manager=True)

        # Rank TOP 10 strictly by Evidence Completeness & Multi-Step Causal Convergence (NEVER by decimal_odds!):
        # 1) Full bilateral shooting + recent form + overseas market collected (`domains_collected` / `both_shots_observed`)
        # 2) Confirmed XI starting lineup verified (`confirmed_xi`)
        # 3) Market & Football Causal Alignment (Overseas & Betman flow aligns with tactical/shooting conclusion, zero unaddressed conflict)
        # 4) Clarity of tactical/shooting edge (`BLOWOUT_3PLUS` / `CLEAN_2GOAL_WIN` / `UPSET_COUNTER_WIN` / verified `DEADLOCK_DRAW` / `TIGHT_1GOAL_WIN`)
        both_shots_ok = bool(dossier.get("both_shots_observed"))
        doms_collected = _i(dossier.get("domains_collected"), 0)
        xi_verified = bool(synth["hp"]["confirmed_xi"] and synth["ap"]["confirmed_xi"])
        xi_partial = bool(synth["hp"]["confirmed_xi"] or synth["ap"]["confirmed_xi"])
        target_side_for_flow = "draw" if mgr_opt["selection_side"] == "draw" else dom_side
        market_aligned = bool(
            target_side_for_flow in synth["ov"]["steam_sides"]
            or target_side_for_flow in synth["ov"]["ah_steam_sides"]
            or (grain in ("DOG_PLUS_SHIELD", "UPSET_COUNTER_WIN") and synth["fav_side"] in synth["ov"]["reverse_sides"])
        )
        market_conflict = bool(
            target_side_for_flow in synth["ov"]["reverse_sides"]
            or (grain in ("BLOWOUT_3PLUS", "CLEAN_2GOAL_WIN", "TIGHT_1GOAL_WIN") and bool(synth["trap_signals"]))
        )
        causal_clarity_rank = {
            "BLOWOUT_3PLUS": 1,
            "CLEAN_2GOAL_WIN": 1,
            "UPSET_COUNTER_WIN": 1,
            "DEADLOCK_DRAW": 2 if ("draw" in synth["ov"]["steam_sides"] or (synth["hp"]["style_low_block"] and synth["ap"]["style_low_block"])) else 3,
            "DOG_PLUS_SHIELD": 2 if len(synth["trap_signals"]) >= 2 else 3,
            "TIGHT_1GOAL_WIN": 2 if not synth["trap_signals"] else 3,
        }.get(grain, 4)

        mgr_sort_key = (
            0 if not market_conflict else 1,
            0 if both_shots_ok else 1,
            causal_clarity_rank,
            0 if market_aligned else 1,
            0 if xi_verified else (1 if xi_partial else 2),
            -doms_collected,
            float(kts or 0.0),
        )
        priority_ord = float(
            (20 if not market_conflict else 0)
            + (15 if both_shots_ok else 0)
            + (10 - causal_clarity_rank * 2)
            + (8 if market_aligned else 0)
            + (6 if xi_verified else (3 if xi_partial else 0))
            + min(doms_collected, 13)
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
            "conviction_score": priority_ord,
            "role_ko": mgr_role_ko,
            "triggers": mgr_triggers,
            "stat_badge": f"유력결 {mgr_score}",
            "reason_ko": mgr_reason,
            "_sort_key": mgr_sort_key,
        }

    # 3) Today's TOP 3 Candidate (upcoming, complete data, uncompromised causal + market alignment)
    top3_candidate: Optional[Dict[str, Any]] = None
    if (
        (kts is None or float(kts) > ref_now)
        and data_state == "READY"
        and board.get("complete_1x2")
        and grain in ("BLOWOUT_3PLUS", "CLEAN_2GOAL_WIN", "TIGHT_1GOAL_WIN")
        and proto_opt.get("market_key") == "1x2"
        and not synth["trap_signals"]
    ):
        grain_rk = {"BLOWOUT_3PLUS": 0, "CLEAN_2GOAL_WIN": 1, "TIGHT_1GOAL_WIN": 2}.get(grain, 3)
        ov_hit = 0 if (dom_side in synth["ov"]["steam_sides"] or dom_side in synth["ov"]["ah_steam_sides"]) else 1
        xi_hit = 0 if (synth["hp"]["confirmed_xi"] or synth["ap"]["confirmed_xi"]) else 1
        top3_candidate = {
            "match_id": mid,
            "_sort_key": (grain_rk, xi_hit, ov_hit, float(kts or 0.0)),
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


def _evaluate_toto14_slate(
    toto_matches: Sequence[Dict[str, Any]],
    toto_dossiers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Evaluate all 14 Soccer Toto matches with ZERO `vote` usage, honest `무` singles, and smart swing doubles."""
    if not toto_matches:
        return []

    evaluated: List[Dict[str, Any]] = []
    swing_candidates: List[Tuple[int, int, str]] = []  # (swing_priority, idx_in_list, second_mark)

    for idx, raw_m in enumerate(toto_matches):
        clean_m = {k: v for k, v in raw_m.items() if not str(k).startswith("vote")}
        tid = str(clean_m.get("id") or "")
        dos = toto_dossiers.get(tid) or {}
        home = str(clean_m.get("home") or dos.get("home_ko") or "").strip()
        away = str(clean_m.get("away") or dos.get("away_ko") or "").strip()
        league = str(clean_m.get("league") or dos.get("league_ko") or "축구").strip()

        board = analyze_betman_board(clean_m)
        synth = _synthesize_5step_match(home, away, league, dos, board)
        grain = synth["score_grain"]
        dom = synth["dom_side"]
        hp = synth["hp"]
        ap = synth["ap"]
        exp_sc = synth["summary"]["expected_score"]

        if grain == "DEADLOCK_DRAW":
            primary_mark = "무"
            second_mark = "승" if hp["v_gf"] >= ap["v_gf"] else "패"
            swing_prio = 2
            reason_ko = f"{home}·{away} 공수 균형 및 저득점 교착({exp_sc} 결) — 주력 단통 [무]"
        elif grain == "DOG_PLUS_SHIELD":
            primary_mark = "무"
            second_mark = "승" if dom == "home" else "패"
            swing_prio = 1
            dog_nm = _team_label(dom, home, away)
            reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else f'{dog_nm} 수비 저항 우위'}({exp_sc} 결) — 주력 [무]"
        elif grain == "UPSET_COUNTER_WIN":
            primary_mark = "승" if dom == "home" else "패"
            second_mark = "무"
            swing_prio = 1
            reason_ko = f"{synth['trap_signals'][0] if synth['trap_signals'] else '역습 상성 우위'}({exp_sc} 결) — 역배 주력 [{primary_mark}]"
        elif grain == "TIGHT_1GOAL_WIN":
            primary_mark = "승" if dom == "home" else "패"
            second_mark = "무"
            swing_prio = 3 if (ap["scoring_resistance"] if dom == "home" else hp["scoring_resistance"]) else 9
            win_nm = _team_label(dom, home, away)
            reason_ko = f"{win_nm} 실전 슈팅·공수 주도권 우위({exp_sc} 결) — 주력 [{primary_mark}]"
        else:
            primary_mark = "승" if dom == "home" else "패"
            second_mark = ""
            swing_prio = 99
            win_nm = _team_label(dom, home, away)
            reason_ko = f"{win_nm} 화력 압도 및 상대 수비 균열({exp_sc} 결) — 단통 [{primary_mark}]"

        if swing_prio <= 3 and second_mark and second_mark != primary_mark:
            swing_candidates.append((swing_prio, idx, second_mark))

        evaluated.append({
            **clean_m,
            "fixture_id": dos.get("fixture_id"),
            "home_logo": dos.get("home_logo"),
            "away_logo": dos.get("away_logo"),
            "primary_mark": primary_mark,
            "ticket_marks": [primary_mark],
            "pick": primary_mark,
            "multi_pick_label": primary_mark,
            "expected_score": exp_sc,
            "stat_badge": f"유력결 {exp_sc}",
            "reason_ko": reason_ko,
            "lineup_badge": dos.get("lineup_badge") or "🔮 예상 선발·전술 분석",
        })

    # Assign double marks (`복수 마킹`) strictly to the top up-to-4 razor-thin swing matches (`16조합 = 16,000원` practical ticket)
    swing_candidates.sort(key=lambda x: x[0])
    mark_order = {"승": 0, "무": 1, "패": 2}
    for _, target_idx, sec_m in swing_candidates[:4]:
        row_t = evaluated[target_idx]
        marks = sorted({row_t["primary_mark"], sec_m}, key=lambda m: mark_order.get(m, 9))
        row_t["ticket_marks"] = marks
        joined_m = "+".join(marks)
        row_t["multi_pick_label"] = joined_m
        row_t["reason_ko"] = f"{row_t['reason_ko']} · 초박빙 복수 [{joined_m}] 방어"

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

    # Fallback TOP3 if fewer than 3 strict candidates exist: use ready upcoming 1X2 picks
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
                t3_cands.append({"match_id": mid, "_sort_key": (5, 1, 1, float(kts or 0.0))})

    t3_cands.sort(key=lambda x: x["_sort_key"])
    proto_top3 = [
        {"match_id": c["match_id"], "top_rank": idx}
        for idx, c in enumerate(t3_cands[:3], start=1)
    ]

    # Top 10 Manager Investment Picks (`owner_private_slate`)
    mgr_cands.sort(key=lambda x: x["_sort_key"])
    owner_private_slate: List[Dict[str, Any]] = []
    for idx, mc in enumerate(mgr_cands[:10], start=1):
        clean_mc = {k: v for k, v in mc.items() if k != "_sort_key"}
        clean_mc["owner_rank"] = idx
        clean_mc["member_rank"] = idx
        owner_private_slate.append(clean_mc)

    toto14_slate = _evaluate_toto14_slate(toto_matches or [], toto_dossiers or {})

    return {
        "engine_version": ENGINE_VERSION,
        "proto_results": proto_results,
        "proto_top3": proto_top3,
        "owner_private_slate": owner_private_slate,
        "toto14_slate": toto14_slate,
    }

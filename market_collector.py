# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Lossless Multi-Market Collector & Board Intent Decoder.

Clean modular replacement (File 2 of 8 — v22 Clean Slate):
- Collects ALL Betman Proto markets without loss:
  * 1X2 (`일반 승 / 무 / 패`) — strictly isolated so Odd/Even (`홀/짝`), `SUM`, or half-time rows NEVER mix in
  * All 3-way integer handicaps (`H -1.0`, `H -2.0`, `H -3.0`, `H +1.0`, `H +2.0`, ...)
  * All 2-way fractional handicaps (`H -1.5`, `H -2.5`, `H -3.5`, `H +1.5`, `H +2.5`, `H +3.5` where draw is None)
  * All Under/Over goal lines (`1.5`, `2.5`, `3.5`, `4.5`, ...)
  * Toto 14 (`축구토토 승무패 14경기` schedule only — zero public `vote` scraping, cleared when round ends)
- Excludes already-finished yesterday/earlier matches from Proto LIVE (`ACTIVE_MATCH_WINDOW_HOURS`),
  retaining pre-deadline Betman odds strictly while matches are upcoming or currently in-play.
- Enforces `ensure_clean_version_slate()` so pre-v22 legacy `betman_data.json` or `wisetoto_toto14_raw.json`
  never contaminate fresh round collection.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from config import KST, WORK_DIR, ensure_clean_version_slate, normalize_alias_key

WISETOTO_BASE_URL: str = "https://www.wisetoto.com"
BETMAN_DATA_PATH: Path = WORK_DIR / "betman_data.json"
TOTO14_RAW_PATH: Path = WORK_DIR / "wisetoto_toto14_raw.json"
ACTIVE_MATCH_WINDOW_HOURS: float = 3.25
BASKETBALL_BETMAN_DATA_PATH: Path = WORK_DIR / "basketball_betman_data.json"
BASKETBALL_W5L_RAW_PATH: Path = WORK_DIR / "wisetoto_bk_w5l_raw.json"
BASKETBALL_ACTIVE_MATCH_WINDOW_HOURS: float = 3.5
PROTO_MIN_SCRAPE_ROWS: int = 1


# ---------------------------------------------------------------------------
# 1. Time, Numeric & Atomic File Helpers
# ---------------------------------------------------------------------------
def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or value == "":
        return default
    try:
        fv = float(value)
        return fv if (math.isfinite(fv) and fv > 0.0) else default
    except (TypeError, ValueError):
        return default


def _valid_odd(value: Any) -> Optional[float]:
    fv = _safe_float(value, None)
    return round(fv, 3) if (fv is not None and fv > 1.0) else None


def parse_kst_kickoff(raw_time: Any, *, now_dt: Optional[datetime] = None) -> Optional[datetime]:
    """Parse Betman/Wisetoto/ISO match time strings into timezone-aware KST datetime."""
    s = str(raw_time or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)
    except Exception:
        pass

    m_full = re.search(r"(20\d{2}|\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})\D+(\d{1,2}):(\d{2})", s)
    if m_full:
        yr = int(m_full.group(1))
        if yr < 100:
            yr += 2000
        try:
            return datetime(
                yr,
                int(m_full.group(2)),
                int(m_full.group(3)),
                int(m_full.group(4)),
                int(m_full.group(5)),
                tzinfo=KST,
            )
        except ValueError:
            return None

    m_short = re.search(r"(\d{1,2})[.\-/](\d{1,2})\D+(\d{1,2}):(\d{2})", s)
    if m_short:
        ref = now_dt or datetime.now(KST)
        try:
            cand = datetime(
                ref.year,
                int(m_short.group(1)),
                int(m_short.group(2)),
                int(m_short.group(3)),
                int(m_short.group(4)),
                tzinfo=KST,
            )
            if (cand - ref).days < -180:
                cand = cand.replace(year=ref.year + 1)
            elif (cand - ref).days > 180:
                cand = cand.replace(year=ref.year - 1)
            return cand
        except ValueError:
            return None
    return None


def parse_kst_timestamp(raw_time: Any, *, now_dt: Optional[datetime] = None) -> Optional[float]:
    dt = parse_kst_kickoff(raw_time, now_dt=now_dt)
    return dt.timestamp() if dt is not None else None


def parse_betman_sales_deadline(raw_time: Any, *, now_dt: Optional[datetime] = None) -> Optional[datetime]:
    """Return Betman's official sales deadline in KST (10m before daytime kickoff; 22:00 night close for 22:00~08:10 kickoffs)."""
    ko = parse_kst_kickoff(raw_time, now_dt=now_dt)
    if ko is None:
        return None
    if ko.hour < 8 or (ko.hour == 8 and ko.minute <= 10):
        return (ko - timedelta(days=1)).replace(hour=22, minute=0, second=0, microsecond=0)
    if ko.hour > 22 or (ko.hour == 22 and ko.minute > 0):
        return ko.replace(hour=22, minute=0, second=0, microsecond=0)
    return ko - timedelta(minutes=10)


def is_match_upcoming_or_inplay(
    record: Dict[str, Any],
    *,
    now_dt: Optional[datetime] = None,
    active_window_hours: float = ACTIVE_MATCH_WINDOW_HOURS,
) -> bool:
    """Return True only if the match has not yet finished (`now <= kickoff + active_window_hours`)."""
    ref_now = now_dt or datetime.now(KST)
    ko = parse_kst_kickoff(record.get("match_time") or record.get("time"), now_dt=ref_now)
    if ko is None:
        return True
    return ref_now <= ko + timedelta(hours=active_window_hours)


def canonical_match_signature(record: Dict[str, Any]) -> str:
    """Stable match key `(YYYY-MM-DDTHH:MM|home_norm|away_norm)` immune to sub-market ID shifts."""
    hm = normalize_alias_key(record.get("home"))
    aw = normalize_alias_key(record.get("away"))
    dt = parse_kst_kickoff(record.get("match_time") or record.get("time"))
    t_key = dt.strftime("%Y-%m-%dT%H:%M") if dt else str(record.get("match_time") or record.get("time") or "").strip()
    return f"{t_key}|{hm}|{aw}"


def atomic_write_json(path: Path | str, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def read_json_safe(path: Path | str, default: Any = None) -> Any:
    p = Path(path)
    if not p.is_file():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return default


# ---------------------------------------------------------------------------
# 2. Wisetoto Lossless Multi-Market Scraper (Proto + Toto14, Zero Auxiliary Mixing)
# ---------------------------------------------------------------------------
def _get_decoded_html(session: requests.Session, url: str, **kwargs: Any) -> str:
    kwargs.setdefault("timeout", 12)
    resp = session.get(url, **kwargs)
    resp.raise_for_status()
    raw = resp.content
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


_AUX_LINE_SKIP_RE = re.compile(
    r"전반|후반|연장|승부차기|홀짝|홀/짝|\bsum\b|핸디캡\s*외|\b1h\b|\b2h\b|odd/even|oddeven",
    re.IGNORECASE,
)
_ODD_EVEN_CELL_TOKEN_RE = re.compile(r"(?:^|\s)(?:홀|짝|SUM|홀짝)(?:\s|$)", re.IGNORECASE)
_CANCELLED_STATUS_TAG_RE = re.compile(r"경기취소|발매취소|경기연기|적중특례|취소|연기", re.IGNORECASE)
_BLOCKED_STATUS_TAG_RE = re.compile(r"발매차단|발매중지|판매중지|발매전", re.IGNORECASE)
_CLOSED_OR_LIVE_STATUS_TAG_RE = re.compile(r"발매마감|마감|경기중|진행중|전반|후반|경기종료|종료|결과", re.IGNORECASE)


def _extract_official_opening_odds(ul: str) -> Dict[str, float]:
    """Extract Betman's official 1st-round opening odds (`-1차- 기존`) from Wisetoto `msgset_list` tooltip."""
    out: Dict[str, float] = {}
    for m_msg in re.finditer(r"msgset_list\(\s*(['\"])([\s\S]*?)\1\s*\)", ul, flags=re.IGNORECASE):
        txt = re.sub(r"<[^>]+>", " ", html.unescape(m_msg.group(2)))
        if "(기존)" not in txt:
            continue
        for key, pat in (
            ("w", r"승\s*\(기존\)\s*([0-9]+(?:\.[0-9]+)?)"),
            ("d", r"무\s*\(기존\)\s*([0-9]+(?:\.[0-9]+)?)"),
            ("l", r"패\s*\(기존\)\s*([0-9]+(?:\.[0-9]+)?)"),
            ("u", r"(?:U|언더)\s*\(기존\)\s*([0-9]+(?:\.[0-9]+)?)"),
            ("o", r"(?:O|오버)\s*\(기존\)\s*([0-9]+(?:\.[0-9]+)?)"),
        ):
            if key not in out:
                m_v = re.search(pat, txt, flags=re.IGNORECASE)
                if m_v:
                    ov = _valid_odd(m_v.group(1))
                    if ov is not None:
                        out[key] = ov
    return out


def _normalize_handicap_markets(markets: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate by line, preserve 2-way fractional (`draw=None`) & 3-way integer lines, sorted cleanly."""
    by_line: Dict[float, Dict[str, Any]] = {}
    for raw_m in (markets or []):
        if not isinstance(raw_m, dict):
            continue
        raw_line = raw_m.get("line")
        if raw_line is None:
            raw_line = raw_m.get("base") if raw_m.get("base") is not None else raw_m.get("handicap_base")
        try:
            ln = round(float(raw_line), 2)
        except (TypeError, ValueError):
            continue
        if abs(ln) < 1e-9 or not math.isfinite(ln):
            continue

        hh = _valid_odd(raw_m.get("home") if raw_m.get("home") is not None else raw_m.get("odd_h"))
        hd = _valid_odd(raw_m.get("draw") if raw_m.get("draw") is not None else raw_m.get("odd_d"))
        ha = _valid_odd(raw_m.get("away") if raw_m.get("away") is not None else raw_m.get("odd_a"))
        if hh is None and ha is None:
            continue

        is_fractional = abs(ln - round(ln)) > 1e-9
        if is_fractional:
            hd = None

        prev = by_line.get(ln) or {}
        merged_hh = hh if hh is not None else prev.get("home")
        merged_hd = None if is_fractional else (hd if hd is not None else prev.get("draw"))
        merged_ha = ha if ha is not None else prev.get("away")

        entry: Dict[str, Any] = {
            "source_market_id": str(raw_m.get("source_market_id") or prev.get("source_market_id") or ""),
            "line": ln,
            "home": merged_hh,
            "draw": merged_hd,
            "away": merged_ha,
            "is_two_way": bool(is_fractional or merged_hd is None),
            "odds_source": str(raw_m.get("odds_source") or prev.get("odds_source") or "betman"),
        }
        for op_k in ("opening_home", "opening_draw", "opening_away"):
            op_v = _valid_odd(raw_m.get(op_k)) or _valid_odd(prev.get(op_k))
            if op_v is not None and not (is_fractional and op_k == "opening_draw"):
                entry[op_k] = op_v
        by_line[ln] = entry

    return sorted(by_line.values(), key=lambda x: (abs(float(x["line"])), float(x["line"])))


def _normalize_totals_markets(markets: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate Under/Over markets by goal line (`1.5`, `2.5`, `3.5`, `4.5`, ...) sorted ascending."""
    by_line: Dict[float, Dict[str, Any]] = {}
    for raw_t in (markets or []):
        if not isinstance(raw_t, dict):
            continue
        raw_line = raw_t.get("line")
        if raw_line is None:
            raw_line = raw_t.get("base") if raw_t.get("base") is not None else raw_t.get("totals_base")
        try:
            ln = round(float(raw_line), 2)
        except (TypeError, ValueError):
            continue
        if ln <= 0.0 or not math.isfinite(ln):
            continue

        uu = _valid_odd(raw_t.get("under") if raw_t.get("under") is not None else raw_t.get("uo_under"))
        uo = _valid_odd(raw_t.get("over") if raw_t.get("over") is not None else raw_t.get("uo_over"))
        if uu is None and uo is None:
            continue

        prev = by_line.get(ln) or {}
        entry: Dict[str, Any] = {
            "source_market_id": str(raw_t.get("source_market_id") or prev.get("source_market_id") or ""),
            "line": ln,
            "under": uu if uu is not None else prev.get("under"),
            "over": uo if uo is not None else prev.get("over"),
            "odds_source": str(raw_t.get("odds_source") or prev.get("odds_source") or "betman"),
        }
        for op_k in ("opening_under", "opening_over"):
            op_v = _valid_odd(raw_t.get(op_k)) or _valid_odd(prev.get(op_k))
            if op_v is not None:
                entry[op_k] = op_v
        by_line[ln] = entry

    return sorted(by_line.values(), key=lambda x: float(x["line"]))


def _dedupe_handicap_by_source_id(
    h_list: List[Dict[str, Any]],
    odd_h: Optional[float],
    odd_a: Optional[float],
) -> List[Dict[str, Any]]:
    """Ensure each non-empty `source_market_id` maps to AT MOST ONE handicap line (purges legacy ghost lines)."""
    if len(h_list) <= 1:
        return h_list
    by_sid: Dict[str, List[Dict[str, Any]]] = {}
    for item in h_list:
        sid = str(item.get("source_market_id") or "").strip()
        if sid:
            by_sid.setdefault(sid, []).append(item)
    if not any(len(v) > 1 for v in by_sid.values()):
        return h_list

    chosen_line_for_sid: Dict[str, float] = {}
    for sid, group in by_sid.items():
        if len(group) == 1:
            chosen_line_for_sid[sid] = float(group[0]["line"])
            continue
        if odd_h is not None and odd_a is not None and abs(odd_h - odd_a) > 1e-6:
            want_positive_home_line = bool(odd_h > odd_a)
            aligned = [g for g in group if (float(g["line"]) > 0.0) == want_positive_home_line]
            pick = aligned[-1] if aligned else group[-1]
        else:
            pick = sorted(
                group,
                key=lambda g: abs((_valid_odd(g.get("home")) or 9.9) - (_valid_odd(g.get("away")) or 9.9)),
            )[0]
        chosen_line_for_sid[sid] = float(pick["line"])

    cleaned = [
        item
        for item in h_list
        if not str(item.get("source_market_id") or "").strip()
        or abs(float(item["line"]) - chosen_line_for_sid[str(item.get("source_market_id")).strip()]) < 1e-6
    ]
    return sorted(cleaned, key=lambda x: (abs(float(x["line"])), float(x["line"])))


def _dedupe_totals_by_source_id(t_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ensure each non-empty `source_market_id` maps to AT MOST ONE Under/Over line."""
    if len(t_list) <= 1:
        return t_list
    by_sid: Dict[str, List[Dict[str, Any]]] = {}
    for item in t_list:
        sid = str(item.get("source_market_id") or "").strip()
        if sid:
            by_sid.setdefault(sid, []).append(item)
    if not any(len(v) > 1 for v in by_sid.values()):
        return t_list

    chosen_line_for_sid: Dict[str, float] = {}
    for sid, group in by_sid.items():
        if len(group) == 1:
            chosen_line_for_sid[sid] = float(group[0]["line"])
        else:
            pick = sorted(
                group,
                key=lambda g: abs((_valid_odd(g.get("under")) or 9.9) - (_valid_odd(g.get("over")) or 9.9)),
            )[0]
            chosen_line_for_sid[sid] = float(pick["line"])

    cleaned = [
        item
        for item in t_list
        if not str(item.get("source_market_id") or "").strip()
        or abs(float(item["line"]) - chosen_line_for_sid[str(item.get("source_market_id")).strip()]) < 1e-6
    ]
    return sorted(cleaned, key=lambda x: float(x["line"]))


def _sync_primary_summary_fields(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Populate top-level `handi_*` and `uo_*` from full `handicap_markets` & `totals_markets` lists."""
    oh_ref = _valid_odd(rec.get("odd_h"))
    oa_ref = _valid_odd(rec.get("odd_a"))
    h_list = _dedupe_handicap_by_source_id(
        _normalize_handicap_markets(rec.get("handicap_markets") or []),
        oh_ref,
        oa_ref,
    )
    if not h_list and rec.get("handi_base") not in (None, "", 0, "0"):
        h_list = _normalize_handicap_markets([
            {
                "line": rec.get("handi_base"),
                "home": rec.get("handi_h"),
                "draw": rec.get("handi_d"),
                "away": rec.get("handi_a"),
                "odds_source": "betman",
            }
        ])
    rec["handicap_markets"] = h_list
    if h_list:
        if rec.get("sport") == "basketball" and len(h_list) > 1:
            prim_h = sorted(
                h_list,
                key=lambda hm: (
                    abs((_valid_odd(hm.get("home")) or 9.9) - (_valid_odd(hm.get("away")) or 9.9)),
                    abs(float(hm["line"])),
                ),
            )[0]
        else:
            prim_h = h_list[0]
        rec["handi_base"] = prim_h["line"]
        rec["handi_h"] = prim_h["home"]
        rec["handi_d"] = prim_h["draw"]
        rec["handi_a"] = prim_h["away"]
    else:
        rec["handi_base"] = None
        rec["handi_h"] = None
        rec["handi_d"] = None
        rec["handi_a"] = None

    t_list = _dedupe_totals_by_source_id(_normalize_totals_markets(rec.get("totals_markets") or []))
    if not t_list and rec.get("uo_base") not in (None, "", 0, "0"):
        t_list = _normalize_totals_markets([
            {
                "line": rec.get("uo_base"),
                "under": rec.get("uo_under"),
                "over": rec.get("uo_over"),
                "odds_source": "betman",
            }
        ])
    rec["totals_markets"] = t_list
    if t_list:
        ref_tline = (
            float(t_list[len(t_list) // 2]["line"])
            if rec.get("sport") == "basketball"
            else 2.5
        )
        scored_t = sorted(
            t_list,
            key=lambda tm: (
                abs((tm.get("under") or 9.9) - (tm.get("over") or 9.9)),
                abs(float(tm["line"]) - ref_tline),
            ),
        )
        prim_t = scored_t[0]
        rec["uo_base"] = prim_t["line"]
        rec["uo_under"] = prim_t["under"]
        rec["uo_over"] = prim_t["over"]
    else:
        rec["uo_base"] = None
        rec["uo_under"] = None
        rec["uo_over"] = None

    return rec


def _format_wisetoto_dt(
    raw_tm: str,
    game_year: str,
    *,
    has_december_in_round: bool = False,
    now_dt: Optional[datetime] = None,
) -> str:
    """Format Wisetoto short `MM.DD(요일) HH:MM` into `YY.MM.DD (요일) HH:MM` with year-end rollover safety."""
    cleaned = re.sub(r"\s+", " ", html.unescape(str(raw_tm or "")).strip().replace("(", " (")).strip()
    if not cleaned:
        return ""
    if re.match(r"^(?:20\d{2}|\d{2})[.\-/]\d{1,2}[.\-/]\d{1,2}\b", cleaned):
        return cleaned
    yr = int(game_year) if str(game_year).isdigit() else (now_dt or datetime.now(KST)).year
    m_md = re.match(r"^(\d{1,2})[.\-/](\d{1,2})\b", cleaned)
    if m_md:
        mm = int(m_md.group(1))
        ref = now_dt or datetime.now(KST)
        if mm == 1 and (has_december_in_round or (ref.month == 12 and yr == ref.year)):
            yr += 1
        elif mm == 12 and ref.month == 1 and yr == ref.year:
            yr -= 1
    return f"{str(yr)[-2:]}.{cleaned}"


def is_toto14_round_active(
    matches: Sequence[Dict[str, Any]],
    *,
    now_dt: Optional[datetime] = None,
    post_finish_grace_hours: float = 2.5,
) -> bool:
    """Return True if a Toto 14 round is upcoming or currently in progress; False once all matches finished."""
    if not matches:
        return False
    ref_now = now_dt or datetime.now(KST)
    kickoffs = [
        ko
        for r in matches
        if isinstance(r, dict)
        and (ko := parse_kst_kickoff(r.get("match_time") or r.get("time"), now_dt=ref_now)) is not None
    ]
    if not kickoffs:
        return True
    latest_ko = max(kickoffs)
    return ref_now <= latest_ko + timedelta(hours=post_finish_grace_hours)


def parse_wisetoto_proto_html(
    html_text: str,
    game_year: str,
    *,
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Parse Wisetoto Proto HTML into multi-market match dicts while isolating Odd/Even, half-time & blocked markets."""
    ref_now = now_dt or datetime.now(KST)
    gm: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    order_keys: List[Tuple[str, str, str]] = []
    base_nulls = (
        "odd_h", "odd_d", "odd_a",
        "handi_h", "handi_d", "handi_a", "handi_base",
        "uo_under", "uo_over", "uo_base",
    )

    all_uls = re.findall(r"<ul[^>]*>[\s\S]*?</ul>", html_text)
    sc_uls = [u for u in all_uls if re.search(r'class=["\'][^"\']*\ba3\s+sc\b', u)]
    round_has_live_rs = any("rs(" in u for u in sc_uls)
    in_betman_daytime_sale = bool(8 <= ref_now.hour < 22)
    raw_months = [
        int(m.group(1))
        for m in (re.search(r'"a2"[^>]*>\s*(\d{1,2})[.\-/]\d{1,2}', u) for u in all_uls)
        if m
    ]
    has_dec = 12 in raw_months

    for ul in sc_uls:

        no = re.findall(r'class=["\'][^"\']*\ba1\b[^"\']*["\'][^>]*>\s*(\d+)\s*<', ul)
        tm = re.findall(r'class=["\'][^"\']*\ba2\b[^"\']*["\'][^>]*>([^<]+)<', ul)
        lg = re.findall(r'class=["\'][^"\']*\ba4\b[^"\']*["\'][^>]*>([^<]+)<', ul)
        ln_matches = re.findall(
            r'class=["\'][^"\']*\b(hm|hp|un|sm|oe|fh|sh)\b[^"\']*["\'][^>]*>([^<]*)<',
            ul,
            flags=re.IGNORECASE,
        )
        ts = re.findall(
            r"tr\(\s*'(\d+)'\s*,\s*'(\d+)'\s*,\s*'([^']+)'\s*,\s*'([ha])'\s*\)[^<>]*>([^<]+)<",
            ul,
        )
        if not (no and tm and len(ts) >= 2):
            continue

        ln_cls = (ln_matches[0][0] if ln_matches else "").lower()
        lt = html.unescape(ln_matches[0][1] if ln_matches else "").strip()
        if ln_cls in ("sm", "oe", "fh", "sh") or _AUX_LINE_SKIP_RE.search(lt):
            continue

        hi = next((t for t in ts if t[3] == "h"), ts[0])
        ai = next((t for t in ts if t[3] == "a"), ts[-1])
        hn = html.unescape(hi[4]).strip()
        an = html.unescape(ai[4]).strip()
        if not hn or not an:
            continue

        lgs = re.sub(r"\s+", "", html.unescape(lg[0] if lg else "축구"))

        # Inspect `rs(...)` quotes first: preserves `s1`/`d5` Single 1X2 rows while blocking Odd/Even & Half-Time (`hf == 'y'`)
        rm: Dict[Tuple[str, str, str], float] = {}
        has_any_rs = False
        has_aux_rs = False
        for c, u, h, hf, v in re.findall(
            r"rs\([^)]*'sc'\s*,\s*'([wdl])'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([yn])'\s*\)[^<>]*>(?:\s*<[^>]+>\s*)*\s*([0-9]+(?:\.[0-9]+)?)",
            ul,
        ):
            has_any_rs = True
            if hf != "n":
                has_aux_rs = True
                continue
            if (u, h) in (("", "n"), ("", "y"), ("u", "u"), ("o", "u")):
                rm[(c, u, h)] = float(v)
            else:
                has_aux_rs = True

        if has_aux_rs and not rm:
            continue

        dt = _format_wisetoto_dt(tm[0], game_year, has_december_in_round=has_dec, now_dt=ref_now)
        dl_dt = parse_betman_sales_deadline(dt, now_dt=ref_now)
        is_pre_deadline_row = bool(dl_dt is not None and ref_now < dl_dt - timedelta(minutes=5))

        tag_txts = re.findall(
            r'<span[^>]*class=["\'][^"\']*\btag\b[^"\']*["\'][^>]*>([^<]*)<',
            ul,
            flags=re.IGNORECASE,
        )
        status_tag_str = " ".join(html.unescape(x).strip() for x in tag_txts if x).strip()
        is_cancelled_row = bool(_CANCELLED_STATUS_TAG_RE.search(status_tag_str))
        explicit_blocked_tag = bool(_BLOCKED_STATUS_TAG_RE.search(status_tag_str))
        explicit_closed_or_live_tag = bool(_CLOSED_OR_LIVE_STATUS_TAG_RE.search(status_tag_str))
        is_blocked_row = bool(
            explicit_blocked_tag
            or (
                not has_any_rs
                and not explicit_closed_or_live_tag
                and round_has_live_rs
                and in_betman_daytime_sale
                and is_pre_deadline_row
            )
        )

        dl_label = (dl_dt.strftime("%H:%M") + " 마감") if dl_dt is not None else ((dt.split()[-1] + " 마감") if dt else "")
        gk = (hi[2], hn, an)
        if gk not in gm:
            gm[gk] = {
                **dict.fromkeys(base_nulls),
                "id": no[0],
                "league": lgs,
                "time": dt,
                "match_time": dt,
                "deadline_time": dl_label,
                "home": hn,
                "away": an,
                "handicap_markets": [],
                "totals_markets": [],
                "_blocked_market_ids": [],
                "_sale_blocked_1x2": False,
                "_explicit_blocked_1x2": False,
                "_match_cancelled": False,
            }
            order_keys.append(gk)

        rec = gm[gk]
        has_1x2_rs = any(k[1:] == ("", "n") for k in rm)
        has_hcap_rs = any(k[2] == "y" for k in rm)
        has_uo_rs = any(k[2] == "u" for k in rm)
        has_line_num = bool(re.search(r"[+-]?\d+(?:\.\d+)?", lt))

        is_uo_row = bool(has_uo_rs or (((ln_cls == "un") or lt.upper().startswith("U")) and has_line_num))
        is_hcap_row = bool(not is_uo_row and (has_hcap_rs or (((ln_cls in ("hm", "hp")) or lt.upper().startswith("H")) and has_line_num)))

        if is_cancelled_row or is_blocked_row:
            rec["_blocked_market_ids"].append(no[0])
            if not is_hcap_row and not is_uo_row and lt == "":
                rec["id"] = no[0]
                if is_cancelled_row:
                    rec["_match_cancelled"] = True
                else:
                    rec["_sale_blocked_1x2"] = True
                    if explicit_blocked_tag:
                        rec["_explicit_blocked_1x2"] = True
            continue

        closed_cells: Dict[str, float] = {}
        has_odd_even_text = False
        if not has_any_rs:
            visible_non_team = re.sub(r"<[^>]+>", " ", html.unescape(ul))
            for safe_tok in (hn, an, lgs):
                if safe_tok:
                    visible_non_team = visible_non_team.replace(safe_tok, " ")
            if _AUX_LINE_SKIP_RE.search(visible_non_team):
                continue
            a9_cells = re.findall(
                r'<li[^>]*class=["\'][^"\']*\ba9\b[^"\']*["\'][^>]*>([\s\S]*?)</li>',
                ul,
                flags=re.IGNORECASE,
            )
            if len(a9_cells) >= 3:
                for ch_key, raw_c in zip(("w", "d", "l"), a9_cells[:3]):
                    txt_c = re.sub(r"<[^>]+>", " ", html.unescape(raw_c))
                    if _ODD_EVEN_CELL_TOKEN_RE.search(txt_c):
                        has_odd_even_text = True
                    m_odd = re.search(r"(?<!\d)(\d+\.\d+)(?!\d)", txt_c)
                    if m_odd:
                        ov = _valid_odd(m_odd.group(1))
                        if ov is not None:
                            closed_cells[ch_key] = ov
            else:
                for cell_cls, ch_key in (("a5", "w"), ("a6", "d"), ("a7", "l")):
                    m_cell = re.search(
                        rf'<li[^>]*class=["\'][^"\']*\b{cell_cls}\b[^"\']*["\'][^>]*>([\s\S]*?)</li>',
                        ul,
                    )
                    if m_cell:
                        txt_c = re.sub(r"<[^>]+>", " ", html.unescape(m_cell.group(1)))
                        if _ODD_EVEN_CELL_TOKEN_RE.search(txt_c):
                            has_odd_even_text = True
                        m_odd = re.search(r"\b(\d+\.\d{2})\b", txt_c)
                        if m_odd:
                            ov = _valid_odd(m_odd.group(1))
                            if ov is not None:
                                closed_cells[ch_key] = ov
        if has_odd_even_text:
            continue
        official_open = _extract_official_opening_odds(ul)

        if not is_hcap_row and not is_uo_row and (has_1x2_rs or lt == ""):
            if has_any_rs:
                oh = _valid_odd(rm.get(("w", "", "n")))
                od = _valid_odd(rm.get(("d", "", "n")))
                oa = _valid_odd(rm.get(("l", "", "n")))
            else:
                oh = _valid_odd(closed_cells.get("w"))
                od = _valid_odd(closed_cells.get("d"))
                oa = _valid_odd(closed_cells.get("l"))
                # Closed soccer 1X2 ALWAYS has all 3 quotes (`승/무/패`), whereas closed SUM/홀짝 is 2-way (`od is None`)
                if not (oh is not None and od is not None and oa is not None):
                    continue
            if oh and oa:
                rec["id"] = no[0]
                rec["odd_h"], rec["odd_d"], rec["odd_a"] = oh, od, oa
                if official_open.get("w"):
                    rec["opening_odd_h"] = official_open["w"]
                if official_open.get("d"):
                    rec["opening_odd_d"] = official_open["d"]
                if official_open.get("l"):
                    rec["opening_odd_a"] = official_open["l"]

        elif is_hcap_row:
            mh = re.search(r"[+-]?\d+(?:\.\d+)?", lt)
            if mh:
                hb = float(mh.group(0))
                if ln_cls == "hm" and hb > 0:
                    hb = -hb
                elif ln_cls == "hp" and hb < 0:
                    hb = abs(hb)
                if has_any_rs:
                    hh = _valid_odd(rm.get(("w", "", "y")))
                    hd2 = _valid_odd(rm.get(("d", "", "y")))
                    ha = _valid_odd(rm.get(("l", "", "y")))
                else:
                    hh = _valid_odd(closed_cells.get("w"))
                    hd2 = _valid_odd(closed_cells.get("d"))
                    ha = _valid_odd(closed_cells.get("l"))
                if hh or ha:
                    is_frac_line = abs(hb - round(hb)) > 1e-9
                    hm_entry: Dict[str, Any] = {
                        "source_market_id": no[0],
                        "line": hb,
                        "home": hh,
                        "draw": None if is_frac_line else hd2,
                        "away": ha,
                        "is_two_way": bool(is_frac_line or hd2 is None),
                        "odds_source": "betman",
                    }
                    if official_open.get("w"):
                        hm_entry["opening_home"] = official_open["w"]
                    if official_open.get("d") and not is_frac_line:
                        hm_entry["opening_draw"] = official_open["d"]
                    if official_open.get("l"):
                        hm_entry["opening_away"] = official_open["l"]
                    rec["handicap_markets"].append(hm_entry)

        elif is_uo_row:
            mu = re.search(r"\d+(?:\.\d+)?", lt)
            if mu:
                ub = float(mu.group(0))
                if has_any_rs:
                    uu = _valid_odd(rm.get(("w", "u", "u")))
                    uo = _valid_odd(rm.get(("l", "u", "u")) or rm.get(("l", "o", "u")))
                else:
                    uu = _valid_odd(closed_cells.get("w"))
                    uo = _valid_odd(closed_cells.get("l"))
                if uu or uo:
                    tm_entry: Dict[str, Any] = {
                        "source_market_id": no[0],
                        "line": ub,
                        "under": uu,
                        "over": uo,
                        "odds_source": "betman",
                    }
                    if official_open.get("u") or official_open.get("w"):
                        tm_entry["opening_under"] = official_open.get("u") or official_open.get("w")
                    if official_open.get("o") or official_open.get("l"):
                        tm_entry["opening_over"] = official_open.get("o") or official_open.get("l")
                    rec["totals_markets"].append(tm_entry)

    results: List[Dict[str, Any]] = []
    for gk in order_keys:
        rec = _sync_primary_summary_fields(gm[gk])
        if (
            rec["odd_h"]
            or rec["handicap_markets"]
            or rec["totals_markets"]
            or rec.get("_sale_blocked_1x2")
            or rec.get("_match_cancelled")
        ):
            results.append(rec)
    return results


def fetch_proto(session: Optional[requests.Session] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Fetch current Betman Proto round via Wisetoto AJAX (fast, UTF-8 safe, Osaka-compatible)."""
    own_session = session is None
    s = session or requests.Session()
    try:
        hd = {"User-Agent": "Mozilla/5.0", "Referer": f"{WISETOTO_BASE_URL}/index.htm?tab_type=proto"}
        ix = _get_decoded_html(s, hd["Referer"], headers=hd, timeout=12).replace(" ", "")
        m = re.search(
            r"get_gameinfo_body\('proto','pt1','(\d{4})','(\d+)','[^']*','[^']*','(\d+)'",
            ix,
        )
        if not m:
            raise RuntimeError("와이즈토토 프로토 회차 파라미터를 찾지 못했습니다.")
        gy, gr, gs = m.groups()
        u1 = (
            f"{WISETOTO_BASE_URL}/util/gameinfo/get_proto_list.htm"
            f"?game_category=pt1&game_year={gy}&game_round={gr}&game_info_master_seq={gs}&sports=sc&tab_type=proto"
        )
        tx = _get_decoded_html(s, u1, headers={**hd, "X-Requested-With": "XMLHttpRequest"}, timeout=15)
        matches = parse_wisetoto_proto_html(tx, gy)
        gts = f"{gy[-2:]}{int(gr):04d}"
        meta = {
            "gm_id": "G101",
            "gm_ts": gts,
            "round_id": gts,
            "display_round": str(int(gr)),
            "url": u1,
        }
        return meta, matches
    finally:
        if own_session:
            s.close()


def parse_wisetoto_toto14_html(html_text: str, game_year: str, round_no: str) -> List[Dict[str, Any]]:
    """Parse Soccer Toto 14 schedule cleanly (ZERO public `vote` scraping; supports div & table layouts)."""
    ys = str(game_year)[-2:]
    gts = f"{ys}{int(round_no):04d}"
    toto_months = [
        int(mm_m.group(1))
        for mm_m in re.finditer(r"(?:sub_bet|a2)[^>]*>\s*(\d{1,2})[.\-/]\d{1,2}", html_text, flags=re.I)
    ]
    has_dec_toto = 12 in toto_months
    out: List[Dict[str, Any]] = []

    # Primary Layout: `<div id="line1"> ... </div>`
    for blk in re.split(r'(?=<div\b[^>]*\bid=["\']line\d+["\'])', html_text, flags=re.I):
        mi = re.search(r'class=["\']sub1_1["\'][^>]*>\s*(\d+)\s*<', blk, flags=re.I)
        if not mi:
            continue
        num = int(mi.group(1))
        if not (1 <= num <= 14) or any(x["num"] == num for x in out):
            continue
        mh = re.search(r'id=["\']home_team_info_\d+["\'][\s\S]*?<a[^>]*>([^<]+)<', blk, flags=re.I)
        ma = re.search(r'id=["\']away_team_info_\d+["\'][\s\S]*?<a[^>]*>([^<]+)<', blk, flags=re.I)
        if not (mh and ma):
            continue
        hm = html.unescape(mh.group(1)).strip()
        aw = html.unescape(ma.group(1)).strip()
        if not hm or not aw:
            continue
        mlg = re.search(r'class=["\']sub2_1["\'][^>]*>([^<]+)<', blk, flags=re.I)
        mtm = re.search(r'class=["\']sub_bet["\'][^>]*>([^<]+)<', blk, flags=re.I)
        lg = html.unescape(mlg.group(1)).strip() if mlg else "축구"
        dt = _format_wisetoto_dt(mtm.group(1), game_year, has_december_in_round=has_dec_toto) if mtm else ""
        out.append({
            "num": num,
            "game_no": num,
            "id": f"G011_{gts}_{num:02d}",
            "round_id": str(int(round_no)),
            "gm_ts": gts,
            "league": lg,
            "home": hm,
            "away": aw,
            "time": dt,
            "match_time": dt,
        })

    # Fallback Layout: `<tr>` / `<ul>` rows if Wisetoto serves tabular markup
    if len(out) < 14:
        blocks = re.findall(r"<tr\b[^>]*>[\s\S]*?</tr>", html_text, flags=re.I) or re.findall(
            r"<ul\b[^>]*>[\s\S]*?</ul>", html_text, flags=re.I
        )
        for blk in blocks:
            ts = re.findall(
                r"tr\(\s*'(\d+)'\s*,\s*'(\d+)'\s*,\s*'([^']*)'\s*,\s*'([ha])\s*'\s*\)[^>]*>([^<]+)<",
                blk,
                flags=re.I,
            )
            hm = aw = ""
            if len(ts) >= 2:
                hi = next((t for t in ts if t[3].lower() == "h"), ts[0])
                ai = next((t for t in ts if t[3].lower() == "a"), ts[-1])
                hm, aw = html.unescape(hi[4]).strip(), html.unescape(ai[4]).strip()
            plain = re.sub(r"<[^>]+>", " | ", html.unescape(blk))
            cells = [re.sub(r"\s+", " ", c).strip() for c in plain.split("|") if c.strip()]
            if not (hm and aw):
                for idx_c, c in enumerate(cells):
                    if c.lower() == "vs" and idx_c > 0 and idx_c + 1 < len(cells):
                        hm, aw = cells[idx_c - 1], cells[idx_c + 1]
                        break
            if not (hm and aw) or hm in ("홈팀", "홈") or aw in ("원정팀", "원정"):
                continue
            num_m = next((int(c) for c in cells[:4] if c.isdigit() and 1 <= int(c) <= 14), len(out) + 1)
            if not (1 <= num_m <= 14) or any(x["num"] == num_m for x in out):
                continue
            joined = " ".join(cells)
            tm_m = re.search(r"(\d{1,2}[./-]\d{1,2}\s*(?:\([^)]+\))?\s*\d{1,2}:\d{2})", joined)
            dt = _format_wisetoto_dt(tm_m.group(1), game_year, has_december_in_round=has_dec_toto) if tm_m else ""
            lg_m = re.findall(r'class=["\'][^"\']*(?:a4|sub2_1|league)[^"\']*["\'][^>]*>([^<]+)<', blk, flags=re.I)
            lg = html.unescape(lg_m[0]).strip() if lg_m else "축구"
            out.append({
                "num": num_m,
                "game_no": num_m,
                "id": f"G011_{gts}_{num_m:02d}",
                "round_id": str(int(round_no)),
                "gm_ts": gts,
                "league": lg,
                "home": hm,
                "away": aw,
                "time": dt,
                "match_time": dt,
            })

    out.sort(key=lambda r: int(r["num"]))
    return out


def fetch_toto14(session: Optional[requests.Session] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fetch current Betman Soccer Toto 14 round schedule via Wisetoto AJAX (ZERO `vote` fields)."""
    own_session = session is None
    s = session or requests.Session()
    try:
        hd = {"User-Agent": "Mozilla/5.0", "Referer": f"{WISETOTO_BASE_URL}/index.htm?tab_type=toto"}
        ix = _get_decoded_html(
            s,
            f"{WISETOTO_BASE_URL}/index.htm?tab_type=toto&game_type=sc&game_category=sc1",
            headers=hd,
            timeout=12,
        )
        m = re.search(
            r"get_gameinfo_body\('toto'\s*,\s*'sc1'\s*,\s*'(\d{4})'\s*,\s*'(\d+)'\s*,\s*'[^']*'\s*,\s*'[^']*'\s*,\s*'(\d+)'",
            ix.replace(" ", ""),
        )
        if not m:
            return None, []
        gy, gr, gs = m.groups()
        gts = f"{gy[-2:]}{int(gr):04d}"
        u1 = (
            f"{WISETOTO_BASE_URL}/util/gameinfo/get_toto_list.htm"
            f"?game_category=sc1&game_year={gy}&game_round={gr}&game_info_master_seq={gs}"
        )
        tx = _get_decoded_html(s, u1, headers={**hd, "X-Requested-With": "XMLHttpRequest"}, timeout=15)
        out = parse_wisetoto_toto14_html(tx, gy, gr)
        meta = {
            "gm_id": "G011",
            "gm_ts": gts,
            "round_id": str(int(gr)),
            "display_round": str(int(gr)),
            "url": u1,
        }
        return meta, out
    finally:
        if own_session:
            s.close()


# ---------------------------------------------------------------------------
# 3. Non-Destructive Market Merger (Preserves In-Play Odds, Drops Finished Matches)
# ---------------------------------------------------------------------------
def _strip_transient_scrape_keys(rec: Dict[str, Any]) -> Dict[str, Any]:
    for tk in ("_blocked_market_ids", "_sale_blocked_1x2", "_explicit_blocked_1x2", "_match_cancelled"):
        rec.pop(tk, None)
    return rec


def _merge_single_proto_match(
    fresh: Dict[str, Any],
    prev: Dict[str, Any],
    *,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Merge fresh scrape with previous snapshot while replacing shifted `source_market_id` lines & purging blocked rows."""
    ref_now = now_dt or datetime.now(KST)
    clean_prev = _sync_primary_summary_fields(dict(prev))
    merged = dict(clean_prev)
    f_id, p_id = str(fresh.get("id") or ""), str(clean_prev.get("id") or "")
    if p_id.isdigit() and f_id.isdigit():
        merged["id"] = p_id if int(p_id) <= int(f_id) else f_id
    else:
        merged["id"] = f_id or p_id

    for meta_k in ("sport", "league", "time", "match_time", "deadline_time", "home", "away", "fixture_id", "api_fixture_id"):
        if fresh.get(meta_k) not in (None, ""):
            merged[meta_k] = fresh[meta_k]

    dl_dt = parse_betman_sales_deadline(merged.get("match_time") or merged.get("time"), now_dt=ref_now)
    pre_deadline = bool(dl_dt is not None and ref_now < dl_dt - timedelta(minutes=5))
    blocked_ids = {str(x).strip() for x in (fresh.get("_blocked_market_ids") or []) if str(x).strip()}
    sale_blocked_1x2 = bool(fresh.get("_sale_blocked_1x2"))
    explicit_blocked_1x2 = bool(fresh.get("_explicit_blocked_1x2"))
    active_1x2_block = bool(sale_blocked_1x2 and (pre_deadline or explicit_blocked_1x2))

    if isinstance(fresh.get("w5l_market"), dict) and any(fresh["w5l_market"].get(k) for k in ("home", "five", "away")):
        prev_w5l = clean_prev.get("w5l_market") if isinstance(clean_prev.get("w5l_market"), dict) else {}
        w5l_merged = dict(prev_w5l)
        w5l_merged.update({k: v for k, v in fresh["w5l_market"].items() if v is not None})
        for sk, ok in (("home", "opening_home"), ("five", "opening_five"), ("away", "opening_away")):
            op_v = (
                _valid_odd(fresh["w5l_market"].get(ok))
                or _valid_odd(prev_w5l.get(ok))
                or _valid_odd(prev_w5l.get(sk))
                or _valid_odd(fresh["w5l_market"].get(sk))
            )
            if op_v is not None:
                w5l_merged[ok] = op_v
        merged["w5l_market"] = w5l_merged

    for k_cur, k_open in (("odd_h", "opening_odd_h"), ("odd_d", "opening_odd_d"), ("odd_a", "opening_odd_a")):
        p_cur = _valid_odd(clean_prev.get(k_cur))
        f_open = _valid_odd(fresh.get(k_open))
        p_open = _valid_odd(clean_prev.get(k_open)) or p_cur
        f_cur = _valid_odd(fresh.get(k_cur))
        if f_open is not None:
            merged[k_open] = f_open
        elif p_open is not None:
            merged[k_open] = p_open
        elif f_cur is not None:
            merged[k_open] = f_cur
        if active_1x2_block:
            merged[k_cur] = None
        else:
            merged[k_cur] = f_cur if f_cur is not None else p_cur

    if active_1x2_block:
        merged["sale_blocked"] = True
    else:
        merged.pop("sale_blocked", None)

    fresh_has_live_scrape = bool(
        _valid_odd(fresh.get("odd_h")) is not None
        or _valid_odd(fresh.get("odd_a")) is not None
        or fresh.get("handicap_markets")
        or fresh.get("totals_markets")
        or sale_blocked_1x2
        or blocked_ids
    )

    # Handicap markets merge: match by `source_market_id` first so shifted lines (`-1.0 -> +1.0`) NEVER leave ghosts!
    prev_h_list = _normalize_handicap_markets(clean_prev.get("handicap_markets") or [])
    fresh_h_list = _normalize_handicap_markets(fresh.get("handicap_markets") or [])
    prev_h_by_sid = {str(m["source_market_id"]): m for m in prev_h_list if str(m.get("source_market_id") or "")}
    prev_h_by_line = {float(m["line"]): m for m in prev_h_list}
    fresh_h_sids = {str(m["source_market_id"]) for m in fresh_h_list if str(m.get("source_market_id") or "")}
    fresh_h_lines = {float(m["line"]) for m in fresh_h_list}

    merged_h_list: List[Dict[str, Any]] = []
    for fm in fresh_h_list:
        ln = float(fm["line"])
        sid = str(fm.get("source_market_id") or "")
        if sid and sid in blocked_ids:
            continue
        if sid and sid in prev_h_by_sid:
            pm = prev_h_by_sid[sid]
        else:
            cand_pm = prev_h_by_line.get(ln) or {}
            cand_sid = str(cand_pm.get("source_market_id") or "")
            pm = {} if (cand_sid and sid and cand_sid != sid) else cand_pm

        same_line = bool(pm and abs(float(pm.get("line", 0.0)) - ln) < 1e-6)
        is_frac = abs(ln - round(ln)) > 1e-9
        hm_out: Dict[str, Any] = {
            "source_market_id": sid or (str(pm.get("source_market_id") or "") if same_line else ""),
            "line": ln,
            "home": _valid_odd(fm.get("home")) or (_valid_odd(pm.get("home")) if same_line else None),
            "draw": None if is_frac else (_valid_odd(fm.get("draw")) or (_valid_odd(pm.get("draw")) if same_line else None)),
            "away": _valid_odd(fm.get("away")) or (_valid_odd(pm.get("away")) if same_line else None),
            "is_two_way": bool(is_frac or (fm.get("draw") is None and (not same_line or pm.get("draw") is None))),
            "odds_source": str(fm.get("odds_source") or (pm.get("odds_source") if same_line else None) or "betman"),
        }
        for side_k, op_k in (("home", "opening_home"), ("draw", "opening_draw"), ("away", "opening_away")):
            fm_op = _valid_odd(fm.get(op_k))
            fm_cur = _valid_odd(fm.get(side_k))
            has_distinct_official_open = bool(fm_op is not None and fm_cur is not None and abs(fm_op - fm_cur) > 1e-6)
            if has_distinct_official_open:
                op_val = fm_op
            elif same_line:
                op_val = _valid_odd(pm.get(op_k)) or _valid_odd(pm.get(side_k)) or fm_op or fm_cur
            else:
                op_val = fm_op or fm_cur
            if op_val is not None and not (is_frac and side_k == "draw"):
                hm_out[op_k] = op_val
        if hm_out["home"] or hm_out["away"]:
            merged_h_list.append(hm_out)

    # Retain closed/in-play `prev` handicap rows ONLY after deadline (and NEVER if their `source_market_id` shifted or was blocked)
    if not (pre_deadline and fresh_has_live_scrape):
        for pm in prev_h_list:
            p_sid = str(pm.get("source_market_id") or "")
            p_ln = float(pm["line"])
            if p_sid and (p_sid in fresh_h_sids or p_sid in blocked_ids):
                continue
            if p_ln in fresh_h_lines:
                continue
            merged_h_list.append(dict(pm))
    merged["handicap_markets"] = merged_h_list

    # Totals markets merge: match by `source_market_id` first so shifted goal lines NEVER leave ghosts!
    prev_t_list = _normalize_totals_markets(clean_prev.get("totals_markets") or [])
    fresh_t_list = _normalize_totals_markets(fresh.get("totals_markets") or [])
    prev_t_by_sid = {str(m["source_market_id"]): m for m in prev_t_list if str(m.get("source_market_id") or "")}
    prev_t_by_line = {float(m["line"]): m for m in prev_t_list}
    fresh_t_sids = {str(m["source_market_id"]) for m in fresh_t_list if str(m.get("source_market_id") or "")}
    fresh_t_lines = {float(m["line"]) for m in fresh_t_list}

    merged_t_list: List[Dict[str, Any]] = []
    for ft in fresh_t_list:
        ln = float(ft["line"])
        sid = str(ft.get("source_market_id") or "")
        if sid and sid in blocked_ids:
            continue
        if sid and sid in prev_t_by_sid:
            pt = prev_t_by_sid[sid]
        else:
            cand_pt = prev_t_by_line.get(ln) or {}
            cand_sid = str(cand_pt.get("source_market_id") or "")
            pt = {} if (cand_sid and sid and cand_sid != sid) else cand_pt

        same_line = bool(pt and abs(float(pt.get("line", 0.0)) - ln) < 1e-6)
        tm_out: Dict[str, Any] = {
            "source_market_id": sid or (str(pt.get("source_market_id") or "") if same_line else ""),
            "line": ln,
            "under": _valid_odd(ft.get("under")) or (_valid_odd(pt.get("under")) if same_line else None),
            "over": _valid_odd(ft.get("over")) or (_valid_odd(pt.get("over")) if same_line else None),
            "odds_source": str(ft.get("odds_source") or (pt.get("odds_source") if same_line else None) or "betman"),
        }
        for side_k, op_k in (("under", "opening_under"), ("over", "opening_over")):
            ft_op = _valid_odd(ft.get(op_k))
            ft_cur = _valid_odd(ft.get(side_k))
            has_distinct_official_open = bool(ft_op is not None and ft_cur is not None and abs(ft_op - ft_cur) > 1e-6)
            if has_distinct_official_open:
                op_val = ft_op
            elif same_line:
                op_val = _valid_odd(pt.get(op_k)) or _valid_odd(pt.get(side_k)) or ft_op or ft_cur
            else:
                op_val = ft_op or ft_cur
            if op_val is not None:
                tm_out[op_k] = op_val
        if tm_out["under"] or tm_out["over"]:
            merged_t_list.append(tm_out)

    if not (pre_deadline and fresh_has_live_scrape):
        for pt in prev_t_list:
            p_sid = str(pt.get("source_market_id") or "")
            p_ln = float(pt["line"])
            if p_sid and (p_sid in fresh_t_sids or p_sid in blocked_ids):
                continue
            if p_ln in fresh_t_lines:
                continue
            merged_t_list.append(dict(pt))
    merged["totals_markets"] = merged_t_list

    merged.pop("retained_from_last_good", None)
    _strip_transient_scrape_keys(merged)
    return _sync_primary_summary_fields(merged)


def _seed_opening_prices(rec: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(rec)
    if out.get("_sale_blocked_1x2"):
        out["sale_blocked"] = True
    _strip_transient_scrape_keys(out)
    for k_cur, k_open in (("odd_h", "opening_odd_h"), ("odd_d", "opening_odd_d"), ("odd_a", "opening_odd_a")):
        cur = _valid_odd(out.get(k_cur))
        if cur is not None and _valid_odd(out.get(k_open)) is None:
            out[k_open] = cur
    h_list = _normalize_handicap_markets(out.get("handicap_markets") or [])
    for hm in h_list:
        for sk, ok in (("home", "opening_home"), ("draw", "opening_draw"), ("away", "opening_away")):
            if hm.get(sk) is not None and hm.get(ok) is None:
                hm[ok] = hm[sk]
    out["handicap_markets"] = h_list

    t_list = _normalize_totals_markets(out.get("totals_markets") or [])
    for tm in t_list:
        for sk, ok in (("under", "opening_under"), ("over", "opening_over")):
            if tm.get(sk) is not None and tm.get(ok) is None:
                tm[ok] = tm[sk]
    out["totals_markets"] = t_list
    return _sync_primary_summary_fields(out)


def merge_proto_preserving_odds(
    fresh_records: Sequence[Dict[str, Any]],
    previous_records: Sequence[Dict[str, Any]],
    *,
    now_dt: Optional[datetime] = None,
    active_window_hours: float = ACTIVE_MATCH_WINDOW_HOURS,
) -> List[Dict[str, Any]]:
    """Merge fresh Proto rows with previous snapshot while keeping ONLY upcoming & in-play matches."""
    ref_now = now_dt or datetime.now(KST)
    prev_by_sig: Dict[str, Dict[str, Any]] = {}
    prev_by_id: Dict[str, Dict[str, Any]] = {}
    for pr in (previous_records or []):
        if not isinstance(pr, dict) or not pr.get("home") or not pr.get("away"):
            continue
        sig = canonical_match_signature(pr)
        prev_by_sig[sig] = pr
        if pr.get("id"):
            prev_by_id[str(pr["id"])] = pr

    merged_out: List[Dict[str, Any]] = []
    used_sigs: set[str] = set()
    used_ids: set[str] = set()

    for fr in (fresh_records or []):
        if not isinstance(fr, dict) or not fr.get("home") or not fr.get("away"):
            continue
        if not is_match_upcoming_or_inplay(fr, now_dt=ref_now, active_window_hours=active_window_hours):
            continue
        sig = canonical_match_signature(fr)
        fid_s = str(fr.get("id") or "")
        if fr.get("_match_cancelled"):
            used_sigs.add(sig)
            if fid_s and fid_s in prev_by_id:
                pr_c = prev_by_id[fid_s]
                if (
                    normalize_alias_key(pr_c.get("home")) == normalize_alias_key(fr.get("home"))
                    and normalize_alias_key(pr_c.get("away")) == normalize_alias_key(fr.get("away"))
                ):
                    used_ids.add(fid_s)
                    used_sigs.add(canonical_match_signature(pr_c))
            continue
        prev_match = prev_by_sig.get(sig)
        if prev_match is None and fid_s and fid_s in prev_by_id:
            cand_prev = prev_by_id[fid_s]
            # Strict Same-Fixture Guard: NEVER merge across different teams sharing the same 3-digit game number across rounds!
            if (
                normalize_alias_key(cand_prev.get("home")) == normalize_alias_key(fr.get("home"))
                and normalize_alias_key(cand_prev.get("away")) == normalize_alias_key(fr.get("away"))
            ):
                ko_f = parse_kst_kickoff(fr.get("match_time") or fr.get("time"), now_dt=ref_now)
                ko_p = parse_kst_kickoff(cand_prev.get("match_time") or cand_prev.get("time"), now_dt=ref_now)
                if ko_f is None or ko_p is None or abs((ko_f - ko_p).total_seconds()) <= 36 * 3600:
                    prev_match = cand_prev
        if prev_match is not None:
            item = _merge_single_proto_match(fr, prev_match, now_dt=ref_now)
        else:
            item = _seed_opening_prices(fr)
        merged_out.append(item)
        used_sigs.add(canonical_match_signature(item))
        if item.get("id"):
            used_ids.add(str(item["id"]))

    for pr in (previous_records or []):
        if not isinstance(pr, dict) or not pr.get("home") or not pr.get("away"):
            continue
        sig = canonical_match_signature(pr)
        pid_s = str(pr.get("id") or "")
        if sig in used_sigs or (pid_s and pid_s in used_ids):
            continue
        if is_match_upcoming_or_inplay(pr, now_dt=ref_now, active_window_hours=active_window_hours):
            retained = _seed_opening_prices(pr)
            retained["retained_from_last_good"] = True
            merged_out.append(retained)
            used_sigs.add(sig)
            if pid_s:
                used_ids.add(pid_s)

    merged_out.sort(
        key=lambda r: (
            int(r["id"]) if str(r.get("id") or "").isdigit() else 999999,
            str(r.get("match_time") or ""),
        )
    )
    return merged_out


# ---------------------------------------------------------------------------
# 4. De-Vigging, Candidate Option Builder & Pure Structural Board Intent Decoder
# ---------------------------------------------------------------------------
def devig_probabilities(odds: Sequence[Optional[float]]) -> Tuple[List[float], float]:
    """Remove Betman bookmaker vig to obtain relative market shares + payout rate."""
    valid_inv = [(1.0 / o) if (o is not None and o > 1.0) else 0.0 for o in odds]
    sum_inv = sum(valid_inv)
    if sum_inv <= 1e-9:
        return [0.0 for _ in odds], 0.0
    probs = [round(iv / sum_inv, 4) for iv in valid_inv]
    payout = round(1.0 / sum_inv, 4)
    return probs, payout


def _format_line_str(line_val: float, *, signed: bool) -> str:
    is_int = abs(line_val - round(line_val)) < 1e-9
    if signed:
        return f"{int(round(line_val)):+d}" if is_int else f"{line_val:+.1f}"
    return f"{int(round(line_val))}" if is_int else f"{line_val:.1f}"


def _detect_directional_move(
    cur_odd: float,
    open_odd: float,
    cur_share: float,
    open_share: float,
) -> Tuple[bool, bool]:
    """Detect genuine Betman price cut (`steam_drop`) vs upward drift (`reverse_rise`) structurally without magic % cutoffs."""
    is_steam = bool(
        cur_odd < open_odd - 1e-6
        and (open_share <= 0.0 or cur_share >= open_share - 1e-6)
    )
    is_reverse = bool(
        cur_odd > open_odd + 1e-6
        and (open_share <= 0.0 or cur_share <= open_share + 1e-6)
    )
    return is_steam, is_reverse


def build_offered_options(bm: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Convert ALL Betman markets (1X2, ±1/±2/±3.5 handicaps, multi-line U/O) into candidate options (ZERO market suppression)."""
    if isinstance(bm, dict) and bm.get("sale_blocked"):
        return []
    rec = _sync_primary_summary_fields(dict(bm or {}))
    options: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, Optional[float]]] = set()

    oh, od, oa = _valid_odd(rec.get("odd_h")), _valid_odd(rec.get("odd_d")), _valid_odd(rec.get("odd_a"))
    op_oh = _valid_odd(rec.get("opening_odd_h")) or oh
    op_od = _valid_odd(rec.get("opening_odd_d")) or od
    op_oa = _valid_odd(rec.get("opening_odd_a")) or oa
    p_1x2, pay_1x2 = devig_probabilities([oh, od, oa])
    p_1x2_open, _ = devig_probabilities([op_oh, op_od, op_oa])

    for idx, (side, lbl, cur_o, op_o) in enumerate((
        ("home", "일반 승", oh, op_oh),
        ("draw", "일반 무", od, op_od),
        ("away", "일반 패", oa, op_oa),
    )):
        if cur_o is None:
            continue
        seen.add(("1x2", side, None))
        eff_op = op_o or cur_o
        drift = round(cur_o - eff_op, 3)
        st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, p_1x2[idx], p_1x2_open[idx])
        options.append({
            "option_id": f"1x2_{side}",
            "source_candidate_index": len(options),
            "market_key": "1x2",
            "selection_side": side,
            "line": None,
            "is_two_way": False,
            "label": lbl,
            "raw_pick": lbl,
            "decimal_odds": cur_o,
            "observed_decimal_price": cur_o,
            "opening_odds": eff_op,
            "odds_drift": drift,
            "betman_steam_drop": st_drop,
            "betman_reverse_rise": rv_rise,
            "betman_fair_prob": p_1x2[idx],
            "payout_rate": pay_1x2,
            "source_product": {"market_key": "1x2", "selection_side": side, "raw_pick": lbl},
        })

    for hm in (rec.get("handicap_markets") or []):
        ln = float(hm["line"])
        l_str = _format_line_str(ln, signed=True)
        hh, hd, ha = _valid_odd(hm.get("home")), _valid_odd(hm.get("draw")), _valid_odd(hm.get("away"))
        op_hh = _valid_odd(hm.get("opening_home")) or hh
        op_hd = _valid_odd(hm.get("opening_draw")) or hd
        op_ha = _valid_odd(hm.get("opening_away")) or ha
        is_2way = bool(hm.get("is_two_way") or abs(ln - round(ln)) > 1e-9 or hd is None)
        if is_2way:
            p_2w, pay_h = devig_probabilities([hh, ha])
            p_2w_op, _ = devig_probabilities([op_hh, op_ha])
            probs_h = [p_2w[0], 0.0, p_2w[1]]
            probs_h_op = [p_2w_op[0], 0.0, p_2w_op[1]]
        else:
            probs_h, pay_h = devig_probabilities([hh, hd, ha])
            probs_h_op, _ = devig_probabilities([op_hh, op_hd, op_ha])

        for idx, (side, stxt, cur_o, op_o) in enumerate((
            ("home", "핸디승", hh, op_hh),
            ("draw", "핸디무", None if is_2way else hd, None if is_2way else op_hd),
            ("away", "핸디패", ha, op_ha),
        )):
            if cur_o is None or ("handicap", side, ln) in seen:
                continue
            seen.add(("handicap", side, ln))
            eff_op = op_o or cur_o
            drift = round(cur_o - eff_op, 3)
            st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, probs_h[idx], probs_h_op[idx])
            lbl = f"홈 {l_str} {stxt}"
            options.append({
                "option_id": f"hcap_{l_str}_{side}",
                "source_candidate_index": len(options),
                "market_key": "handicap",
                "selection_side": side,
                "line": ln,
                "is_two_way": is_2way,
                "label": lbl,
                "raw_pick": lbl,
                "decimal_odds": cur_o,
                "observed_decimal_price": cur_o,
                "opening_odds": eff_op,
                "odds_drift": drift,
                "betman_steam_drop": st_drop,
                "betman_reverse_rise": rv_rise,
                "betman_fair_prob": probs_h[idx],
                "payout_rate": pay_h,
                "source_market_id": hm.get("source_market_id"),
                "source_product": {
                    "market_key": "handicap",
                    "selection_side": side,
                    "handicap_base": ln,
                    "is_two_way": is_2way,
                    "raw_pick": lbl,
                },
            })

    for tm in (rec.get("totals_markets") or []):
        ln = float(tm["line"])
        l_str = _format_line_str(ln, signed=False)
        uu, uo = _valid_odd(tm.get("under")), _valid_odd(tm.get("over"))
        op_uu = _valid_odd(tm.get("opening_under")) or uu
        op_uo = _valid_odd(tm.get("opening_over")) or uo
        probs_t, pay_t = devig_probabilities([uu, uo])
        probs_t_op, _ = devig_probabilities([op_uu, op_uo])
        for idx, (side, stxt, cur_o, op_o) in enumerate((
            ("under", "언더", uu, op_uu),
            ("over", "오버", uo, op_uo),
        )):
            if cur_o is None or ("totals", side, ln) in seen:
                continue
            seen.add(("totals", side, ln))
            eff_op = op_o or cur_o
            drift = round(cur_o - eff_op, 3)
            st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, probs_t[idx], probs_t_op[idx])
            lbl = f"{l_str} {stxt}"
            options.append({
                "option_id": f"tot_{l_str}_{side}",
                "source_candidate_index": len(options),
                "market_key": "totals",
                "selection_side": side,
                "line": ln,
                "is_two_way": True,
                "label": lbl,
                "raw_pick": lbl,
                "decimal_odds": cur_o,
                "observed_decimal_price": cur_o,
                "opening_odds": eff_op,
                "odds_drift": drift,
                "betman_steam_drop": st_drop,
                "betman_reverse_rise": rv_rise,
                "betman_fair_prob": probs_t[idx],
                "payout_rate": pay_t,
                "source_market_id": tm.get("source_market_id"),
                "source_product": {
                    "market_key": "totals",
                    "selection_side": side,
                    "totals_base": ln,
                    "raw_pick": lbl,
                },
            })

    return options


def analyze_betman_board(bm: Dict[str, Any]) -> Dict[str, Any]:
    """Decode Betman's handicap & totals design intent purely from intra-board option polarity (ZERO magic odds constants)."""
    opts = build_offered_options(bm)
    odds_1x2: Dict[str, float] = {}
    fair_1x2: Dict[str, float] = {}
    drift_1x2: Dict[str, float] = {}
    hcap_by_line: Dict[float, Dict[str, Any]] = {}
    tot_by_line: Dict[float, Dict[str, Any]] = {}
    steam_options: List[str] = []
    reverse_options: List[str] = []

    for o in opts:
        mk = o["market_key"]
        sd = o["selection_side"]
        od = o["decimal_odds"]
        ln = o["line"]
        if o.get("betman_steam_drop"):
            steam_options.append(o["raw_pick"])
        if o.get("betman_reverse_rise"):
            reverse_options.append(o["raw_pick"])
        if mk == "1x2":
            odds_1x2[sd] = od
            fair_1x2[sd] = o["betman_fair_prob"]
            drift_1x2[sd] = o["odds_drift"]
        elif mk == "handicap" and ln is not None:
            slot = hcap_by_line.setdefault(ln, {"is_two_way": o["is_two_way"], "odds": {}, "fair": {}, "drift": {}})
            slot["odds"][sd] = od
            slot["fair"][sd] = o["betman_fair_prob"]
            slot["drift"][sd] = o["odds_drift"]
        elif mk == "totals" and ln is not None:
            tslot = tot_by_line.setdefault(ln, {"odds": {}, "fair": {}, "drift": {}})
            tslot["odds"][sd] = od
            tslot["fair"][sd] = o["betman_fair_prob"]
            tslot["drift"][sd] = o["odds_drift"]

    h_lines = sorted(hcap_by_line.keys())
    neg_lines = [x for x in h_lines if x < 0.0]
    pos_lines = [x for x in h_lines if x > 0.0]
    deepest_minus = min(neg_lines) if neg_lines else 0.0
    deepest_plus = max(pos_lines) if pos_lines else 0.0
    has_fractional_hcap = any(abs(x - round(x)) > 1e-9 for x in h_lines)

    oh = odds_1x2.get("home", 0.0)
    od_draw = odds_1x2.get("draw", 0.0)
    oa = odds_1x2.get("away", 0.0)
    oh_s = f"{oh:.2f}" if oh > 1.0 else "-"
    oa_s = f"{oa:.2f}" if oa > 1.0 else "-"

    fav_side_1x2 = "home" if (oh > 1.0 and oa > 1.0 and oh < oa) else ("away" if (oh > 1.0 and oa > 1.0 and oa < oh) else "neutral")
    fav_odd_1x2 = min(oh, oa) if (oh > 1.0 and oa > 1.0) else (oh or oa or 0.0)
    dog_odd_1x2 = max(oh, oa) if (oh > 1.0 and oa > 1.0) else 0.0
    odds_gap_1x2 = round(abs(oa - oh), 3) if (oh > 1.0 and oa > 1.0) else 0.0

    # Pure 3-way 1X2 geometric toss-up check (ZERO arbitrary `0.55` / `2.05` cutoffs):
    # Both teams cluster closer to each other (`dog - fav`) than the underdog sits from the Draw (`|draw - dog|`),
    # AND the 1X2 leader does not outweigh Draw + Opponent combined (`1/fav <= 1/draw + 1/dog`)!
    if oh > 1.0 and od_draw > 1.0 and oa > 1.0:
        is_tight_1x2_balance = bool(
            (1.0 / fav_odd_1x2) <= ((1.0 / od_draw) + (1.0 / dog_odd_1x2))
            and (dog_odd_1x2 <= od_draw or od_draw <= fav_odd_1x2)
            and (dog_odd_1x2 - fav_odd_1x2) <= abs(od_draw - dog_odd_1x2)
        )
    elif oh > 1.0 and oa > 1.0:
        is_tight_1x2_balance = bool(abs(oh - oa) <= 1e-6)
    else:
        is_tight_1x2_balance = False

    # Inspect `-0.5 / -1.0 / -1.5` and `+0.5 / +1.0 / +1.5` plus `-2 / +2` handicap polarities symmetrically
    h1_slot = hcap_by_line.get(-1.0) or hcap_by_line.get(-0.5) or hcap_by_line.get(-1.5) or {}
    h1_home_odd = h1_slot.get("odds", {}).get("home", 0.0)
    h1_away_odd = h1_slot.get("odds", {}).get("away", 0.0)
    h1_draw_odd = (hcap_by_line.get(-1.0) or {}).get("odds", {}).get("draw", 0.0)

    h2_slot = hcap_by_line.get(-2.0) or hcap_by_line.get(-2.5) or {}
    h2_home_odd = h2_slot.get("odds", {}).get("home", 0.0)
    h2_away_odd = h2_slot.get("odds", {}).get("away", 0.0)

    p1_slot = hcap_by_line.get(1.0) or hcap_by_line.get(0.5) or hcap_by_line.get(1.5) or {}
    p1_home_odd = p1_slot.get("odds", {}).get("home", 0.0)
    p1_away_odd = p1_slot.get("odds", {}).get("away", 0.0)
    p1_draw_odd = (hcap_by_line.get(1.0) or {}).get("odds", {}).get("draw", 0.0)

    p2_slot = hcap_by_line.get(2.0) or hcap_by_line.get(2.5) or {}
    p2_home_odd = p2_slot.get("odds", {}).get("home", 0.0)
    p2_away_odd = p2_slot.get("odds", {}).get("away", 0.0)

    # Pure structural handicap polarity comparisons (ZERO `1.62`, `4.50`, `1.85`, `1.68` magic numbers!)
    home_multi_goal_favored = bool(
        (h1_home_odd > 1.0 and h1_away_odd > 1.0 and h1_home_odd <= h1_away_odd)
        or (h2_home_odd > 1.0 and h2_away_odd > 1.0 and h2_home_odd <= h2_away_odd)
        or (deepest_minus <= -2.5 and h1_home_odd <= 1.0)
    )
    away_plus1_shield_beats_home_win = bool(
        (h1_away_odd > 1.0 and oh > 1.0 and h1_away_odd <= oh)
        or (oh > 1.0 and oa > 1.0 and oh >= oa)
        or is_tight_1x2_balance
    )

    away_multi_goal_favored = bool(
        (p1_away_odd > 1.0 and p1_home_odd > 1.0 and p1_away_odd <= p1_home_odd)
        or (p2_away_odd > 1.0 and p2_home_odd > 1.0 and p2_away_odd <= p2_home_odd)
        or (deepest_plus >= 2.5 and p1_away_odd <= 1.0)
    )
    home_plus1_shield_beats_away_win = bool(
        (p1_home_odd > 1.0 and oa > 1.0 and p1_home_odd <= oa)
        or (oh > 1.0 and oa > 1.0 and oa >= oh)
        or is_tight_1x2_balance
    )

    if deepest_minus <= -2.0 and not pos_lines:
        if home_multi_goal_favored:
            regime = "DEEP_HOME_MINUS_OPEN"
            board_fav = "home"
            intent_ko = (
                f"베트맨 다중 마핸 개방(홈 {deepest_minus:g}까지 개설·마핸 정배 지지) — 압도적 체급차·다득점 대승 가능성을 "
                f"열어둔 배당판(프로토 정석 일반승 + 주전·화력·상대붕괴 일치 시 깊은 마핸 검증)"
            )
        elif away_plus1_shield_beats_home_win:
            regime = "BALANCED_MULTI_HCAP_DOG_SHIELD"
            board_fav = "neutral"
            a_sh_s = f"{h1_away_odd:.2f}" if h1_away_odd > 1.0 else "-"
            intent_ko = (
                f"경합 배당({oh_s} vs {oa_s})에 홈 {deepest_minus:g}까지 형식 개설(원정 플핸 {a_sh_s} 우위) — "
                f"홈 대승 판이 아닌 접전·원정 저항 우위 배당판(원정 플핸 방어력 및 역배 검증)"
            )
        else:
            regime = "MODERATE_HOME_MULTI_MINUS"
            board_fav = "home"
            intent_ko = (
                f"홈 우세({oh_s}) 속 -1/{deepest_minus:g} 개설 — 1골차 신승과 2골차 이상 완승 갈림길 스탯 검증 구간"
            )
    elif deepest_plus >= 2.0 and not neg_lines:
        if away_multi_goal_favored:
            regime = "DEEP_AWAY_MINUS_OPEN"
            board_fav = "away"
            intent_ko = (
                f"베트맨 원정 다중 마핸 개방(홈 +{deepest_plus:g}까지 개설·원정 마핸 정배 지지) — 원정 강팀 대승 가능성을 "
                f"열어둔 배당판(프로토 정석 일반패 + 원정 다득점 마핸 검증)"
            )
        elif home_plus1_shield_beats_away_win:
            regime = "BALANCED_PLUS_HCAP_HOME_SHIELD"
            board_fav = "neutral"
            p1_s = f"{p1_home_odd:.2f}" if p1_home_odd > 1.0 else "-"
            intent_ko = (
                f"경합 배당({oh_s} vs {oa_s}) 속 홈 +1/+{deepest_plus:g} 개설(홈 플핸 {p1_s} 우위) — "
                f"홈 플핸 저항력 및 역배 반격 검증 구간"
            )
        else:
            regime = "MODERATE_AWAY_MULTI_MINUS"
            board_fav = "away"
            p1_s = f"{p1_home_odd:.2f}" if p1_home_odd > 1.0 else "-"
            intent_ko = (
                f"원정 우세({oa_s}) 속 홈 +1/+{deepest_plus:g} 개설 — 1골차 승부와 2골차 완승(홈 플핸 {p1_s}) 갈림길 스탯 검증 구간"
            )
    elif neg_lines and not pos_lines:
        ln_desc = "/".join(_format_line_str(x, signed=True) for x in neg_lines)
        if away_plus1_shield_beats_home_win:
            regime = "SINGLE_HOME_MINUS1_DOG_SHIELD"
            board_fav = "neutral"
            a_sh_s = f"{h1_away_odd:.2f}" if h1_away_odd > 1.0 else "-"
            intent_ko = (
                f"팽팽한 배당({oh_s} vs {oa_s})에 홈 {ln_desc} 개설(원정 플핸 {a_sh_s} 우위) — "
                f"1골차 이내 접전·무승부·역배 가능성이 높아 원정 플핸 방어력이 돋보이는 배당판"
            )
        else:
            regime = "SINGLE_HOME_MINUS1_GUARD"
            board_fav = "home"
            intent_ko = (
                f"홈 정배({oh_s})이나 -2.0 없이 홈 {ln_desc} 개설 — 베트맨이 1:0·2:1 한 골 차 신승 또는 "
                f"무승부 가능성을 경계하는 배당판(상대 빈공·수비붕괴 확인 시에만 마핸 진입)"
            )
    elif pos_lines and not neg_lines:
        ln_desc = "/".join(_format_line_str(x, signed=True) for x in pos_lines)
        regime = "HOME_PLUS1_BAIT_OR_RESIST"
        board_fav = "neutral" if home_plus1_shield_beats_away_win else "away"
        p1_s = f"{p1_home_odd:.2f}" if p1_home_odd > 1.0 else "-"
        if board_fav == "neutral":
            intent_ko = (
                f"경합 배당({oh_s} vs {oa_s}) 속 홈 {ln_desc} 개설(홈 플핸 {p1_s} 우위) — "
                f"홈 득점 저항·전술 저력으로 버티거나 뒤집는 실전 플핸/역배 판 검증 구간"
            )
        else:
            intent_ko = (
                f"원정 우세({oa_s}) 속 홈 {ln_desc} 단독 개설 — 0:2 완패를 숨긴 플핸 유혹 미끼인지, "
                f"홈 득점 저항·전술 저력으로 버티는 실전 저항 판인지 스탯 교차검증 필수"
            )
    elif neg_lines and pos_lines:
        regime = "DUAL_SIGN_HANDICAP"
        board_fav = "neutral" if is_tight_1x2_balance else fav_side_1x2
        intent_ko = f"양방향 핸디캡 개설({h_lines}) — 스코어 편차 가능 구간"
    else:
        regime = "NO_HANDICAP_1X2_ONLY"
        board_fav = "neutral" if is_tight_1x2_balance else fav_side_1x2
        intent_ko = "핸디캡 미개설(승무패 단독 또는 오픈 대기 구간)"

    # Pure Totals Polarity & Directional Drift (ZERO `+0.08`, `+0.15`, `-0.04` magic constants!)
    t_lines = sorted(tot_by_line.keys())
    max_tline = max(t_lines) if t_lines else 0.0
    main_tline = 2.5
    tot_lean = "neutral"
    tot_intent_ko = ""
    if tot_by_line:
        ranked_t = sorted(
            tot_by_line.items(),
            key=lambda kv: abs(kv[1]["odds"].get("under", 9.9) - kv[1]["odds"].get("over", 9.9)),
        )
        main_tline, main_tv = ranked_t[0]
        uu = main_tv["odds"].get("under", 0.0)
        uo = main_tv["odds"].get("over", 0.0)
        ov_drift = main_tv["drift"].get("over", 0.0)
        un_drift = main_tv["drift"].get("under", 0.0)

        if uo > 1.0 and uu > 1.0 and uo < uu:
            tot_lean = "over"
            if main_tline >= 3.5:
                tot_intent_ko = f"고기준점 {main_tline:g} 다득점 난타전 개방(오버 {uo:.2f} 우위)"
            else:
                tot_intent_ko = f"{main_tline:g} 오버({uo:.2f}) 우세 흐름"
        elif uu > 1.0 and uo > 1.0 and uu < uo:
            tot_lean = "under"
            if main_tline >= 3.5:
                tot_intent_ko = f"기준점 {main_tline:g} 상향 후 언더({uu:.2f}) 정배 방어(컵대회·관리 경기 체크)"
            else:
                tot_intent_ko = f"{main_tline:g} 언더({uu:.2f}) 저득점 방어 흐름"
        else:
            tot_intent_ko = f"{main_tline:g} 기준 언더({uu:.2f})·오버({uo:.2f}) 균형"

        if ov_drift < -1e-6 and ov_drift < un_drift:
            tot_lean = "over"
            tot_intent_ko += f" · 베트맨 오버 배당하락({ov_drift:+.2f})"
        elif un_drift < -1e-6 and un_drift < ov_drift:
            tot_lean = "under"
            tot_intent_ko += f" · 베트맨 언더 배당하락({un_drift:+.2f})"

    has_1x2 = len(odds_1x2) >= 2
    complete_1x2 = len(odds_1x2) == 3
    has_hcap = len(hcap_by_line) >= 1
    has_totals = len(tot_by_line) >= 1

    margin_structure = {
        "home_minus1_win_odd": h1_home_odd or None,
        "home_exact1_draw_odd": h1_draw_odd or None,
        "away_plus1_shield_odd": h1_away_odd or None,
        "away_minus1_win_odd": p1_away_odd or None,
        "away_exact1_draw_odd": p1_draw_odd or None,
        "home_plus1_shield_odd": p1_home_odd or None,
        "fav_side_1x2": fav_side_1x2,
        "fav_odd_1x2": fav_odd_1x2 or None,
        "dog_odd_1x2": dog_odd_1x2 or None,
        "draw_odd_1x2": od_draw or None,
        "odds_gap_1x2": odds_gap_1x2,
    }

    return {
        "regime": regime,
        "board_fav": board_fav,
        "complete_1x2": complete_1x2,
        "is_tight_1x2_balance": is_tight_1x2_balance,
        "intent_ko": intent_ko,
        "odds_1x2": odds_1x2,
        "fair_1x2": fair_1x2,
        "drift_1x2": drift_1x2,
        "handicap_lines": h_lines,
        "deepest_minus": deepest_minus,
        "deepest_plus": deepest_plus,
        "has_fractional_handicap": has_fractional_hcap,
        "hcap_by_line": hcap_by_line,
        "margin_structure": margin_structure,
        "steam_options": steam_options,
        "reverse_options": reverse_options,
        "totals_lines": t_lines,
        "main_totals_line": main_tline,
        "max_totals_line": max_tline,
        "tot_lean": tot_lean,
        "tot_intent_ko": tot_intent_ko,
        "tot_by_line": tot_by_line,
        "full_markets_open": bool(has_1x2 and has_hcap and has_totals),
        "has_1x2": has_1x2,
        "has_handicap": has_hcap,
        "has_totals": has_totals,
        "offered_options": opts,
    }

# ---------------------------------------------------------------------------
# 5. Master Collection Entrypoint (`betman_data.json` + `wisetoto_toto14_raw.json`)
# ---------------------------------------------------------------------------
def collect_and_save_betman_data(
    out_path: Optional[Path | str] = None,
    *,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Scrape fresh Proto & Toto14 markets, keep only upcoming/in-play matches, and save `betman_data.json`."""
    target_path = Path(out_path) if out_path else BETMAN_DATA_PATH
    if target_path.resolve() == BETMAN_DATA_PATH.resolve():
        ensure_clean_version_slate()

    old_data = read_json_safe(target_path, {})
    if not isinstance(old_data, dict):
        old_data = {}

    old_proto = old_data.get("proto_matches") if isinstance(old_data.get("proto_matches"), list) else []
    old_toto_prim = old_data.get("toto_14_matches") if isinstance(old_data.get("toto_14_matches"), list) else []
    old_status = old_data.get("source_status") if isinstance(old_data.get("source_status"), dict) else {}
    old_proto_st = old_status.get("proto") if isinstance(old_status.get("proto"), dict) else {}
    old_toto_st = old_status.get("toto14") if isinstance(old_status.get("toto14"), dict) else {}

    now_dt = datetime.now(KST)
    now_iso = now_dt.isoformat(timespec="seconds")

    own_session = session is None
    s = session or requests.Session()
    proto_meta: Dict[str, Any] = {}
    fresh_proto: List[Dict[str, Any]] = []
    proto_ok = False
    proto_err = ""

    toto_meta: Optional[Dict[str, Any]] = None
    fresh_toto: List[Dict[str, Any]] = []
    toto_ok = False
    toto_err = ""

    try:
        try:
            proto_meta, fresh_proto = fetch_proto(s)
            proto_ok = len(fresh_proto) >= PROTO_MIN_SCRAPE_ROWS
        except Exception as e:
            proto_err = f"{type(e).__name__}: {e}"

        try:
            toto_meta, fresh_toto = fetch_toto14(s)
            toto_ok = len(fresh_toto) == 14
            if toto_ok and target_path.resolve() == BETMAN_DATA_PATH.resolve() and is_toto14_round_active(fresh_toto, now_dt=now_dt):
                atomic_write_json(TOTO14_RAW_PATH, fresh_toto)
        except Exception as e:
            toto_err = f"{type(e).__name__}: {e}"
    finally:
        if own_session:
            s.close()

    final_proto = merge_proto_preserving_odds(
        fresh_proto if proto_ok else [],
        old_proto,
        now_dt=now_dt,
    )

    toto_round_expired = False
    if toto_ok:
        if is_toto14_round_active(fresh_toto, now_dt=now_dt):
            final_toto = sorted(fresh_toto, key=lambda r: int(r.get("num") or 0))
        else:
            toto_round_expired = True
            final_toto = []
            if target_path.resolve() == BETMAN_DATA_PATH.resolve():
                atomic_write_json(TOTO14_RAW_PATH, [])
    else:
        if is_toto14_round_active(old_toto_prim, now_dt=now_dt):
            cleaned_old_toto = [
                {k: v for k, v in r.items() if not str(k).startswith("vote")}
                for r in old_toto_prim
                if isinstance(r, dict)
            ]
            final_toto = sorted(cleaned_old_toto, key=lambda r: int(r.get("num") or 0)) if len(cleaned_old_toto) == 14 else cleaned_old_toto
        else:
            toto_round_expired = bool(old_toto_prim)
            final_toto = []

    result_payload: Dict[str, Any] = {
        "proto_matches": final_proto,
        "toto_14_matches": final_toto,
        "toto_14_retained_matches": [],
        "collected_at": now_iso,
        "source_status": {
            "proto": {
                "fresh": proto_ok,
                "fresh_count": len(fresh_proto),
                "published_count": len(final_proto),
                "round_id": proto_meta.get("round_id") if proto_ok else old_proto_st.get("round_id"),
                "display_round": proto_meta.get("display_round") if proto_ok else old_proto_st.get("display_round"),
                "last_success_at": now_iso if proto_ok else old_proto_st.get("last_success_at"),
                "last_attempt_at": now_iso,
                "last_error": "" if proto_ok else proto_err[:500],
            },
            "toto14": {
                "fresh": toto_ok,
                "active_round": bool(final_toto),
                "round_expired": toto_round_expired,
                "fresh_count": len(fresh_toto),
                "published_count": len(final_toto),
                "retained_lifecycle_count": 0,
                "round_id": ((toto_meta or {}).get("round_id") if toto_ok else old_toto_st.get("round_id")) if final_toto else None,
                "gm_ts": (toto_meta or {}).get("gm_ts") if toto_ok else old_toto_st.get("gm_ts"),
                "last_success_at": now_iso if toto_ok else old_toto_st.get("last_success_at"),
                "last_attempt_at": now_iso,
                "last_error": "" if toto_ok else toto_err[:500],
            },
        },
    }
    atomic_write_json(target_path, result_payload)
    return result_payload


def load_betman_data(
    path: Optional[Path | str] = None,
    *,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    target = Path(path) if path else BETMAN_DATA_PATH
    if target.resolve() == BETMAN_DATA_PATH.resolve():
        ensure_clean_version_slate()
    data = read_json_safe(target, {})
    if not isinstance(data, dict):
        return {"proto_matches": [], "toto_14_matches": [], "toto_14_retained_matches": [], "source_status": {}}
    ref_now = now_dt or datetime.now(KST)
    data["proto_matches"] = [
        _sync_primary_summary_fields(dict(m))
        for m in (data.get("proto_matches") or [])
        if isinstance(m, dict) and is_match_upcoming_or_inplay(m, now_dt=ref_now)
    ]
    raw_toto = [
        {k: v for k, v in m.items() if not str(k).startswith("vote")}
        for m in (data.get("toto_14_matches") or [])
        if isinstance(m, dict)
    ]
    data["toto_14_matches"] = raw_toto if is_toto14_round_active(raw_toto, now_dt=ref_now) else []
    data["toto_14_retained_matches"] = []
    return data


# ---------------------------------------------------------------------------
# 6. Basketball Lossless Multi-Market Collector (`sports=bk` Proto + `bk1` 승5패 14)
# ---------------------------------------------------------------------------
_BK_AUX_SKIP_RE = re.compile(
    r"전반|후반|1쿼터|2쿼터|3쿼터|4쿼터|\b1q\b|\b2q\b|\b3q\b|\b4q\b|홀짝|홀/짝|\bsum\b|\b1h\b|\b2h\b|odd/even|oddeven",
    re.IGNORECASE,
)
_BK_PROTO_W5L_RE = re.compile(r"승\s*[⑤5]\s*패|⑤", re.IGNORECASE)


def parse_wisetoto_basketball_proto_html(
    html_text: str,
    game_year: str,
    *,
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Parse Wisetoto Basketball Proto (`a3 bk`) HTML into lossless 2-way ML, Spread, Totals & isolated `w5l_market`.

    Verified against live Wisetoto `a3 bk` markup:
    - Isolates `<li class="d5"> SUM</li>` (`h == 'e'`) so Odd/Even `1.80 / 1.80` NEVER leaks into 2-way `일반 승·패`.
    - Isolates `<li class="d5">승⑤패</li>` 3-way sub-rows into `w5l_market` so 2-way `일반 승·패` (`odd_d=None`) stays pure.
    - Indexes `rs(..., 'bk', c, res_code, h, hf)` by `(c, h)` so pre-game (`'u'`/`''`), in-play, and graded rows all parse without loss.
    - Excludes unpriced `[발매전]` / `[발매차단]` / `[경기취소]` fixtures so only purchasable `[발매중]` / in-play games with real 2-way `일반 승·패` odds are collected.
    """
    ref_now = now_dt or datetime.now(KST)
    gm: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    order_keys: List[Tuple[str, str, str]] = []
    base_nulls = (
        "odd_h", "odd_d", "odd_a",
        "handi_h", "handi_d", "handi_a", "handi_base",
        "uo_under", "uo_over", "uo_base",
    )

    all_uls = re.findall(r"<ul[^>]*>[\s\S]*?</ul>", html_text)
    raw_months = [
        int(m.group(1))
        for m in (re.search(r'"a2"[^>]*>\s*(\d{1,2})[.\-/]\d{1,2}', u) for u in all_uls)
        if m
    ]
    has_dec = 12 in raw_months

    for ul in all_uls:
        if not re.search(r'class=["\'][^"\']*\ba3\s+bk\b', ul):
            continue

        no = re.findall(r'class=["\'][^"\']*\ba1\b[^"\']*["\'][^>]*>\s*(\d+)\s*<', ul)
        tm = re.findall(r'class=["\'][^"\']*\ba2\b[^"\']*["\'][^>]*>([^<]+)<', ul)
        lg = re.findall(r'class=["\'][^"\']*\ba4\b[^"\']*["\'][^>]*>([^<]+)<', ul)
        ln_matches = re.findall(
            r'class=["\'][^"\']*\b(hm|hp|un|sm|oe|fh|sh)\b[^"\']*["\'][^>]*>([^<]*)<',
            ul,
            flags=re.IGNORECASE,
        )
        d5_matches = re.findall(
            r'class=["\'][^"\']*\bd5\b[^"\']*["\'][^>]*>([^<]*)<',
            ul,
            flags=re.IGNORECASE,
        )
        ts = re.findall(
            r"tr\(\s*'(\d+)'\s*,\s*'(\d+)'\s*,\s*'([^']+)'\s*,\s*'([ha])'\s*\)[^<>]*>([^<]+)<",
            ul,
        )
        if not (no and tm and len(ts) >= 2):
            continue

        ln_cls = (ln_matches[0][0] if ln_matches else "").lower()
        lt = html.unescape(ln_matches[0][1] if ln_matches else "").strip()
        d5_txt = " ".join(html.unescape(x).strip() for x in d5_matches if x).strip()

        if ln_cls in ("sm", "oe", "fh", "sh") or _BK_AUX_SKIP_RE.search(lt) or _BK_AUX_SKIP_RE.search(d5_txt):
            continue

        is_proto_w5l_row = bool(_BK_PROTO_W5L_RE.search(d5_txt) or _BK_PROTO_W5L_RE.search(lt))

        hi = next((t for t in ts if t[3] == "h"), ts[0])
        ai = next((t for t in ts if t[3] == "a"), ts[-1])
        hn = html.unescape(hi[4]).strip()
        an = html.unescape(ai[4]).strip()
        if not hn or not an:
            continue

        lgs = re.sub(r"\s+", "", html.unescape(lg[0] if lg else "농구"))

        rm_by_ch: Dict[Tuple[str, str], float] = {}
        has_any_rs = False
        has_aux_rs = False
        for c, _res_code, h, hf, v in re.findall(
            r"rs\([^)]*'bk'\s*,\s*'([wdl])'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([yn])'\s*\)[^<>]*>(?:\s*<[^>]+>\s*)*\s*([0-9]+(?:\.[0-9]+)?)",
            ul,
        ):
            has_any_rs = True
            if hf != "n" or h == "e":
                has_aux_rs = True
                continue
            if is_proto_w5l_row:
                rm_by_ch[(c, "w5l")] = float(v)
            elif h in ("n", "y", "u"):
                rm_by_ch[(c, h)] = float(v)
            else:
                has_aux_rs = True

        if has_aux_rs and not rm_by_ch:
            continue

        closed_cells: Dict[str, float] = {}
        has_odd_even_text = False
        if not has_any_rs:
            visible_non_team = re.sub(r"<[^>]+>", " ", html.unescape(ul))
            for safe_tok in (hn, an, lgs):
                if safe_tok:
                    visible_non_team = visible_non_team.replace(safe_tok, " ")
            if _BK_AUX_SKIP_RE.search(visible_non_team):
                continue
            a9_cells = re.findall(
                r'<li[^>]*class=["\'][^"\']*\ba9\b[^"\']*["\'][^>]*>([\s\S]*?)</li>',
                ul,
                flags=re.IGNORECASE,
            )
            if len(a9_cells) >= 3:
                for ch_key, raw_c in zip(("w", "d", "l"), a9_cells[:3]):
                    txt_c = re.sub(r"<[^>]+>", " ", html.unescape(raw_c))
                    if _ODD_EVEN_CELL_TOKEN_RE.search(txt_c):
                        has_odd_even_text = True
                    m_odd = re.search(r"(?<!\d)(\d+\.\d+)(?!\d)", txt_c)
                    if m_odd:
                        ov = _valid_odd(m_odd.group(1))
                        if ov is not None:
                            closed_cells[ch_key] = ov
        if has_odd_even_text:
            continue

        tag_txts_bk = re.findall(
            r'<span[^>]*class=["\'][^"\']*\btag\b[^"\']*["\'][^>]*>([^<]*)<',
            ul,
            flags=re.IGNORECASE,
        )
        status_tag_bk = " ".join(html.unescape(x).strip() for x in tag_txts_bk if x).strip()
        is_cancelled_bk = bool(_CANCELLED_STATUS_TAG_RE.search(status_tag_bk))
        is_blocked_bk = bool(_BLOCKED_STATUS_TAG_RE.search(status_tag_bk))

        official_open = _extract_official_opening_odds(ul)
        dt = _format_wisetoto_dt(tm[0], game_year, has_december_in_round=has_dec, now_dt=ref_now)
        dl_dt_bk = parse_betman_sales_deadline(dt, now_dt=ref_now)
        dl_label_bk = (dl_dt_bk.strftime("%H:%M") + " 마감") if dl_dt_bk is not None else ((dt.split()[-1] + " 마감") if dt else "")
        gk = (hi[2], hn, an)
        if gk not in gm:
            gm[gk] = {
                **dict.fromkeys(base_nulls),
                "id": no[0],
                "sport": "basketball",
                "league": lgs,
                "time": dt,
                "match_time": dt,
                "deadline_time": dl_label_bk,
                "home": hn,
                "away": an,
                "handicap_markets": [],
                "totals_markets": [],
                "w5l_market": None,
                "_blocked_market_ids": [],
                "_sale_blocked_1x2": False,
                "_explicit_blocked_1x2": False,
                "_match_cancelled": False,
            }
            order_keys.append(gk)

        rec = gm[gk]

        if is_proto_w5l_row:
            if has_any_rs:
                wh = _valid_odd(rm_by_ch.get(("w", "w5l")))
                wf = _valid_odd(rm_by_ch.get(("d", "w5l")))
                wa = _valid_odd(rm_by_ch.get(("l", "w5l")))
            else:
                wh = _valid_odd(closed_cells.get("w"))
                wf = _valid_odd(closed_cells.get("d"))
                wa = _valid_odd(closed_cells.get("l"))
            if wh and wf and wa:
                w5l_entry: Dict[str, Any] = {
                    "source_market_id": no[0],
                    "home": wh,
                    "five": wf,
                    "away": wa,
                    "odds_source": "betman",
                }
                if official_open.get("w"):
                    w5l_entry["opening_home"] = official_open["w"]
                if official_open.get("d"):
                    w5l_entry["opening_five"] = official_open["d"]
                if official_open.get("l"):
                    w5l_entry["opening_away"] = official_open["l"]
                rec["w5l_market"] = w5l_entry
            continue

        has_ml_rs = any(k[1] == "n" for k in rm_by_ch)
        has_hcap_rs = any(k[1] == "y" for k in rm_by_ch)
        has_uo_rs = any(k[1] == "u" for k in rm_by_ch)
        has_line_num = bool(re.search(r"[+-]?\d+(?:\.\d+)?", lt))

        is_uo_row = bool(has_uo_rs or (((ln_cls == "un") or lt.upper().startswith("U")) and has_line_num))
        is_hcap_row = bool(not is_uo_row and (has_hcap_rs or (((ln_cls in ("hm", "hp")) or lt.upper().startswith("H")) and has_line_num)))

        if is_cancelled_bk or is_blocked_bk:
            rec["_blocked_market_ids"].append(no[0])
            if not is_proto_w5l_row and not is_hcap_row and not is_uo_row and lt == "":
                rec["id"] = no[0]
                if is_cancelled_bk:
                    rec["_match_cancelled"] = True
                else:
                    rec["_sale_blocked_1x2"] = True
                    rec["_explicit_blocked_1x2"] = True
            continue

        if not is_hcap_row and not is_uo_row and (has_ml_rs or lt == ""):
            if has_any_rs:
                oh = _valid_odd(rm_by_ch.get(("w", "n")))
                od = _valid_odd(rm_by_ch.get(("d", "n")))
                oa = _valid_odd(rm_by_ch.get(("l", "n")))
            else:
                oh = _valid_odd(closed_cells.get("w"))
                od = _valid_odd(closed_cells.get("d"))
                oa = _valid_odd(closed_cells.get("l"))
            # Basketball `일반 승·패` is strictly 2-way (`od is None`); any 3-way row is `승⑤패` and never main ML!
            if od is not None:
                if oh and oa:
                    rec["w5l_market"] = rec.get("w5l_market") or {
                        "source_market_id": no[0],
                        "home": oh,
                        "five": od,
                        "away": oa,
                        "odds_source": "betman",
                    }
                continue
            if oh and oa:
                rec["id"] = no[0]
                rec["odd_h"], rec["odd_d"], rec["odd_a"] = oh, None, oa
                if official_open.get("w"):
                    rec["opening_odd_h"] = official_open["w"]
                if official_open.get("l"):
                    rec["opening_odd_a"] = official_open["l"]

        elif is_hcap_row:
            mh = re.search(r"[+-]?\d+(?:\.\d+)?", lt)
            if mh:
                hb = float(mh.group(0))
                if abs(hb) < 1e-9:
                    continue
                if ln_cls == "hm" and hb > 0:
                    hb = -hb
                elif ln_cls == "hp" and hb < 0:
                    hb = abs(hb)
                if has_any_rs:
                    hh = _valid_odd(rm_by_ch.get(("w", "y")))
                    hd2 = _valid_odd(rm_by_ch.get(("d", "y")))
                    ha = _valid_odd(rm_by_ch.get(("l", "y")))
                else:
                    hh = _valid_odd(closed_cells.get("w"))
                    hd2 = _valid_odd(closed_cells.get("d"))
                    ha = _valid_odd(closed_cells.get("l"))
                if hh or ha:
                    is_frac_line = abs(hb - round(hb)) > 1e-9
                    hm_entry: Dict[str, Any] = {
                        "source_market_id": no[0],
                        "line": hb,
                        "home": hh,
                        "draw": None if is_frac_line else hd2,
                        "away": ha,
                        "is_two_way": bool(is_frac_line or hd2 is None),
                        "odds_source": "betman",
                    }
                    if official_open.get("w"):
                        hm_entry["opening_home"] = official_open["w"]
                    if official_open.get("l"):
                        hm_entry["opening_away"] = official_open["l"]
                    rec["handicap_markets"].append(hm_entry)

        elif is_uo_row:
            mu = re.search(r"\d+(?:\.\d+)?", lt)
            if mu:
                ub = float(mu.group(0))
                if ub <= 0.0:
                    continue
                if has_any_rs:
                    uu = _valid_odd(rm_by_ch.get(("w", "u")))
                    uo = _valid_odd(rm_by_ch.get(("l", "u")))
                else:
                    uu = _valid_odd(closed_cells.get("w"))
                    uo = _valid_odd(closed_cells.get("l"))
                if uu or uo:
                    tm_entry: Dict[str, Any] = {
                        "source_market_id": no[0],
                        "line": ub,
                        "under": uu,
                        "over": uo,
                        "odds_source": "betman",
                    }
                    if official_open.get("u") or official_open.get("w"):
                        tm_entry["opening_under"] = official_open.get("u") or official_open.get("w")
                    if official_open.get("o") or official_open.get("l"):
                        tm_entry["opening_over"] = official_open.get("o") or official_open.get("l")
                    rec["totals_markets"].append(tm_entry)

    results: List[Dict[str, Any]] = []
    for gk in order_keys:
        rec = _sync_primary_summary_fields(gm[gk])
        rec["odd_d"] = None
        if _valid_odd(rec.get("odd_h")) and _valid_odd(rec.get("odd_a")):
            rec["odds_pending"] = False
            results.append(rec)
        elif rec.get("_match_cancelled") or rec.get("_explicit_blocked_1x2"):
            results.append(rec)
    return results


def fetch_basketball_proto(session: Optional[requests.Session] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Fetch current Betman Basketball Proto (`sports=bk`) round via Wisetoto AJAX."""
    own_session = session is None
    s = session or requests.Session()
    try:
        hd = {"User-Agent": "Mozilla/5.0", "Referer": f"{WISETOTO_BASE_URL}/index.htm?tab_type=proto"}
        ix = _get_decoded_html(s, hd["Referer"], headers=hd, timeout=12).replace(" ", "")
        m = re.search(
            r"get_gameinfo_body\('proto','pt1','(\d{4})','(\d+)','[^']*','[^']*','(\d+)'",
            ix,
        )
        if not m:
            raise RuntimeError("와이즈토토 프로토(농구) 회차 파라미터를 찾지 못했습니다.")
        gy, gr, gs = m.groups()
        u1 = (
            f"{WISETOTO_BASE_URL}/util/gameinfo/get_proto_list.htm"
            f"?game_category=pt1&game_year={gy}&game_round={gr}&game_info_master_seq={gs}&sports=bk&tab_type=proto"
        )
        tx = _get_decoded_html(s, u1, headers={**hd, "X-Requested-With": "XMLHttpRequest"}, timeout=15)
        matches = parse_wisetoto_basketball_proto_html(tx, gy)
        gts = f"{gy[-2:]}{int(gr):04d}"
        meta = {
            "gm_id": "G101_BK",
            "gm_ts": gts,
            "round_id": gts,
            "display_round": str(int(gr)),
            "url": u1,
        }
        return meta, matches
    finally:
        if own_session:
            s.close()


def parse_wisetoto_basketball_w5l_html(html_text: str, game_year: str, round_no: str) -> List[Dict[str, Any]]:
    """Parse Basketball Toto `승5패 14경기` (`game_category=bk1`) schedule cleanly (ZERO `vote` fields)."""
    raw_rows = parse_wisetoto_toto14_html(html_text, game_year, round_no)
    ys = str(game_year)[-2:]
    gts = f"{ys}{int(round_no):04d}"
    out: List[Dict[str, Any]] = []
    for row in raw_rows:
        num = int(row.get("num") or len(out) + 1)
        lg = str(row.get("league") or "").strip()
        if not lg or lg == "축구":
            lg = "농구"
        out.append({
            **row,
            "id": f"BK_W5L_{gts}_{num:02d}",
            "sport": "basketball",
            "league": lg,
        })
    return out


def fetch_basketball_w5l(session: Optional[requests.Session] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fetch current Betman Basketball Toto `승5패 14경기` (`bk1`) round schedule via Wisetoto AJAX."""
    own_session = session is None
    s = session or requests.Session()
    try:
        hd = {"User-Agent": "Mozilla/5.0", "Referer": f"{WISETOTO_BASE_URL}/index.htm?tab_type=toto"}
        ix = _get_decoded_html(
            s,
            f"{WISETOTO_BASE_URL}/index.htm?tab_type=toto&game_type=bk&game_category=bk1",
            headers=hd,
            timeout=12,
        )
        m = re.search(
            r"get_gameinfo_body\('toto'\s*,\s*'bk1'\s*,\s*'(\d{4})'\s*,\s*'(\d+)'\s*,\s*'[^']*'\s*,\s*'[^']*'\s*,\s*'(\d+)'",
            ix.replace(" ", ""),
        )
        if not m:
            return None, []
        gy, gr, gs = m.groups()
        gts = f"{gy[-2:]}{int(gr):04d}"
        u1 = (
            f"{WISETOTO_BASE_URL}/util/gameinfo/get_toto_list.htm"
            f"?game_category=bk1&game_year={gy}&game_round={gr}&game_info_master_seq={gs}"
        )
        tx = _get_decoded_html(s, u1, headers={**hd, "X-Requested-With": "XMLHttpRequest"}, timeout=15)
        out = parse_wisetoto_basketball_w5l_html(tx, gy, gr)
        meta = {
            "gm_id": "BK_W5L",
            "gm_ts": gts,
            "round_id": str(int(gr)),
            "display_round": str(int(gr)),
            "url": u1,
        }
        return meta, out
    finally:
        if own_session:
            s.close()


def build_basketball_offered_options(bm: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Convert Basketball Betman markets (2-way `일반 승·패`, 2-way point spreads, multi-line U/O) into options."""
    if isinstance(bm, dict) and bm.get("sale_blocked"):
        return []
    raw = dict(bm or {})
    raw["sport"] = "basketball"
    raw["odd_d"] = None
    rec = _sync_primary_summary_fields(raw)
    options: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, Optional[float]]] = set()

    oh, oa = _valid_odd(rec.get("odd_h")), _valid_odd(rec.get("odd_a"))
    op_oh = _valid_odd(rec.get("opening_odd_h")) or oh
    op_oa = _valid_odd(rec.get("opening_odd_a")) or oa
    p_ml, pay_ml = devig_probabilities([oh, oa])
    p_ml_op, _ = devig_probabilities([op_oh, op_oa])

    for idx, (side, lbl, cur_o, op_o) in enumerate((
        ("home", "일반 승", oh, op_oh),
        ("away", "일반 패", oa, op_oa),
    )):
        if cur_o is None:
            continue
        seen.add(("1x2", side, None))
        eff_op = op_o or cur_o
        drift = round(cur_o - eff_op, 3)
        st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, p_ml[idx], p_ml_op[idx])
        options.append({
            "option_id": f"ml_{side}",
            "source_candidate_index": len(options),
            "market_key": "1x2",
            "selection_side": side,
            "line": None,
            "is_two_way": True,
            "label": lbl,
            "raw_pick": lbl,
            "decimal_odds": cur_o,
            "observed_decimal_price": cur_o,
            "opening_odds": eff_op,
            "odds_drift": drift,
            "betman_steam_drop": st_drop,
            "betman_reverse_rise": rv_rise,
            "betman_fair_prob": p_ml[idx],
            "payout_rate": pay_ml,
            "source_product": {"market_key": "1x2", "selection_side": side, "raw_pick": lbl},
        })

    for hm in (rec.get("handicap_markets") or []):
        ln = float(hm["line"])
        l_str = _format_line_str(ln, signed=True)
        hh, ha = _valid_odd(hm.get("home")), _valid_odd(hm.get("away"))
        op_hh = _valid_odd(hm.get("opening_home")) or hh
        op_ha = _valid_odd(hm.get("opening_away")) or ha
        probs_h, pay_h = devig_probabilities([hh, ha])
        probs_h_op, _ = devig_probabilities([op_hh, op_ha])
        for idx, (side, stxt, cur_o, op_o) in enumerate((
            ("home", "핸디승", hh, op_hh),
            ("away", "핸디패", ha, op_ha),
        )):
            if cur_o is None or ("handicap", side, ln) in seen:
                continue
            seen.add(("handicap", side, ln))
            eff_op = op_o or cur_o
            drift = round(cur_o - eff_op, 3)
            st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, probs_h[idx], probs_h_op[idx])
            lbl = f"홈 {l_str} {stxt}"
            options.append({
                "option_id": f"hcap_{l_str}_{side}",
                "source_candidate_index": len(options),
                "market_key": "handicap",
                "selection_side": side,
                "line": ln,
                "is_two_way": True,
                "label": lbl,
                "raw_pick": lbl,
                "decimal_odds": cur_o,
                "observed_decimal_price": cur_o,
                "opening_odds": eff_op,
                "odds_drift": drift,
                "betman_steam_drop": st_drop,
                "betman_reverse_rise": rv_rise,
                "betman_fair_prob": probs_h[idx],
                "payout_rate": pay_h,
                "source_market_id": hm.get("source_market_id"),
                "source_product": {
                    "market_key": "handicap",
                    "selection_side": side,
                    "handicap_base": ln,
                    "is_two_way": True,
                    "raw_pick": lbl,
                },
            })

    for tm in (rec.get("totals_markets") or []):
        ln = float(tm["line"])
        l_str = _format_line_str(ln, signed=False)
        uu, uo = _valid_odd(tm.get("under")), _valid_odd(tm.get("over"))
        op_uu = _valid_odd(tm.get("opening_under")) or uu
        op_uo = _valid_odd(tm.get("opening_over")) or uo
        probs_t, pay_t = devig_probabilities([uu, uo])
        probs_t_op, _ = devig_probabilities([op_uu, op_uo])
        for idx, (side, stxt, cur_o, op_o) in enumerate((
            ("under", "언더", uu, op_uu),
            ("over", "오버", uo, op_uo),
        )):
            if cur_o is None or ("totals", side, ln) in seen:
                continue
            seen.add(("totals", side, ln))
            eff_op = op_o or cur_o
            drift = round(cur_o - eff_op, 3)
            st_drop, rv_rise = _detect_directional_move(cur_o, eff_op, probs_t[idx], probs_t_op[idx])
            lbl = f"{l_str} {stxt}"
            options.append({
                "option_id": f"tot_{l_str}_{side}",
                "source_candidate_index": len(options),
                "market_key": "totals",
                "selection_side": side,
                "line": ln,
                "is_two_way": True,
                "label": lbl,
                "raw_pick": lbl,
                "decimal_odds": cur_o,
                "observed_decimal_price": cur_o,
                "opening_odds": eff_op,
                "odds_drift": drift,
                "betman_steam_drop": st_drop,
                "betman_reverse_rise": rv_rise,
                "betman_fair_prob": probs_t[idx],
                "payout_rate": pay_t,
                "source_market_id": tm.get("source_market_id"),
                "source_product": {
                    "market_key": "totals",
                    "selection_side": side,
                    "totals_base": ln,
                    "raw_pick": lbl,
                },
            })

    return options


def analyze_basketball_board(bm: Dict[str, Any]) -> Dict[str, Any]:
    """Decode Betman Basketball 2-way Moneyline, Point-Spread (possession units) & Total-Points structure (ZERO magic odds constants)."""
    opts = build_basketball_offered_options(bm)
    odds_1x2: Dict[str, float] = {}
    open_1x2: Dict[str, float] = {}
    fair_1x2: Dict[str, float] = {}
    drift_1x2: Dict[str, float] = {}
    hcap_by_line: Dict[float, Dict[str, Any]] = {}
    tot_by_line: Dict[float, Dict[str, Any]] = {}
    steam_options: List[str] = []
    reverse_options: List[str] = []

    for o in opts:
        mk = o["market_key"]
        sd = o["selection_side"]
        od = o["decimal_odds"]
        ln = o["line"]
        if o.get("betman_steam_drop"):
            steam_options.append(o["raw_pick"])
        if o.get("betman_reverse_rise"):
            reverse_options.append(o["raw_pick"])
        if mk == "1x2":
            odds_1x2[sd] = od
            open_1x2[sd] = o["opening_odds"]
            fair_1x2[sd] = o["betman_fair_prob"]
            drift_1x2[sd] = o["odds_drift"]
        elif mk == "handicap" and ln is not None:
            slot = hcap_by_line.setdefault(ln, {"is_two_way": True, "odds": {}, "fair": {}, "drift": {}})
            slot["odds"][sd] = od
            slot["fair"][sd] = o["betman_fair_prob"]
            slot["drift"][sd] = o["odds_drift"]
        elif mk == "totals" and ln is not None:
            tslot = tot_by_line.setdefault(ln, {"odds": {}, "fair": {}, "drift": {}})
            tslot["odds"][sd] = od
            tslot["fair"][sd] = o["betman_fair_prob"]
            tslot["drift"][sd] = o["odds_drift"]

    oh = odds_1x2.get("home", 0.0)
    oa = odds_1x2.get("away", 0.0)
    op_oh = open_1x2.get("home", oh)
    op_oa = open_1x2.get("away", oa)
    has_1x2 = bool(oh > 1.0 and oa > 1.0)
    complete_1x2 = has_1x2
    has_hcap = len(hcap_by_line) >= 1
    has_totals = len(tot_by_line) >= 1

    h_lines = sorted(hcap_by_line.keys())
    main_spread_line: Optional[float] = None
    if hcap_by_line:
        ranked_h = sorted(
            hcap_by_line.items(),
            key=lambda kv: abs(kv[1]["odds"].get("home", 9.9) - kv[1]["odds"].get("away", 9.9)),
        )
        main_spread_line = float(ranked_h[0][0])

    ml_fav_flipped = bool(has_1x2 and (op_oh - op_oa) * (oh - oa) < -1e-6)
    ml_exact_tie = bool(has_1x2 and abs(oh - oa) <= 1e-6)

    # Physical basketball possession units: 1 possession <= 3.5 pts, 2~3 possessions = 4.0~8.0 pts, 3+ possessions >= 8.5 pts
    if main_spread_line is not None:
        if main_spread_line <= -8.5:
            regime = "DEEP_HOME_SPREAD_OPEN"
            board_fav = "home"
            intent_ko = f"홈 대형 마핸({main_spread_line:+.1f}점·3포제션 이상) 개설 — 두 자릿수 체급·화력 압도 우세 배당판"
        elif main_spread_line >= 8.5:
            regime = "DEEP_AWAY_SPREAD_OPEN"
            board_fav = "away"
            intent_ko = f"원정 대형 마핸(홈 {main_spread_line:+.1f}점·3포제션 이상) 개설 — 원정 강팀 두 자릿수 우세 배당판"
        elif main_spread_line <= -4.0:
            regime = "SOLID_HOME_SPREAD"
            board_fav = "home"
            intent_ko = f"홈 중형 기준점({main_spread_line:+.1f}점·2~3포제션) 개설 — 홈 주도권 우세 배당판"
        elif main_spread_line >= 4.0:
            regime = "SOLID_AWAY_SPREAD"
            board_fav = "away"
            intent_ko = f"원정 중형 기준점(홈 {main_spread_line:+.1f}점·2~3포제션) 개설 — 원정 주도권 우세 배당판"
        else:
            regime = "TIGHT_CLUTCH_SPREAD"
            board_fav = "home" if main_spread_line < 0 else ("away" if main_spread_line > 0 else "neutral")
            intent_ko = f"원포제션 클러치 기준점(홈 {main_spread_line:+.1f}점) 개설 — 4쿼터 막판 접전 및 플핸 저항 우위 배당판"
    else:
        regime = "NO_HANDICAP_ML_ONLY"
        if has_1x2 and not ml_exact_tie and not ml_fav_flipped:
            board_fav = "home" if oh < oa else "away"
        else:
            board_fav = "neutral"
        intent_ko = "핸디캡 미개설(일반 승·패 단독 또는 기준점 오픈 대기 구간)"

    t_lines = sorted(tot_by_line.keys())
    main_tline = 165.5
    tot_lean = "neutral"
    tot_intent_ko = ""
    if tot_by_line:
        ranked_t = sorted(
            tot_by_line.items(),
            key=lambda kv: abs(kv[1]["odds"].get("under", 9.9) - kv[1]["odds"].get("over", 9.9)),
        )
        main_tline, main_tv = ranked_t[0]
        uu = main_tv["odds"].get("under", 0.0)
        uo = main_tv["odds"].get("over", 0.0)
        ov_drift = main_tv["drift"].get("over", 0.0)
        un_drift = main_tv["drift"].get("under", 0.0)
        if uo > 1.0 and uu > 1.0 and uo < uu:
            tot_lean = "over"
            tot_intent_ko = f"총점 {main_tline:.1f} 오버({uo:.2f}) 우세 흐름"
        elif uu > 1.0 and uo > 1.0 and uu < uo:
            tot_lean = "under"
            tot_intent_ko = f"총점 {main_tline:.1f} 언더({uu:.2f}) 저득점 수비 흐름"
        else:
            tot_intent_ko = f"총점 {main_tline:.1f} 기준 언더({uu:.2f})·오버({uo:.2f}) 균형"
        if ov_drift < -1e-6 and ov_drift < un_drift:
            tot_lean = "over"
            tot_intent_ko += f" · 베트맨 오버 배당하락({ov_drift:+.2f})"
        elif un_drift < -1e-6 and un_drift < ov_drift:
            tot_lean = "under"
            tot_intent_ko += f" · 베트맨 언더 배당하락({un_drift:+.2f})"

    is_tight_balance = bool(
        (main_spread_line is not None and abs(main_spread_line) <= 3.5)
        or (main_spread_line is None and (ml_exact_tie or ml_fav_flipped))
    )

    return {
        "sport": "basketball",
        "regime": regime,
        "board_fav": board_fav,
        "complete_1x2": complete_1x2,
        "is_tight_1x2_balance": is_tight_balance,
        "intent_ko": intent_ko,
        "odds_1x2": odds_1x2,
        "fair_1x2": fair_1x2,
        "drift_1x2": drift_1x2,
        "handicap_lines": h_lines,
        "main_spread_line": main_spread_line,
        "deepest_minus": min([x for x in h_lines if x < 0.0], default=0.0),
        "deepest_plus": max([x for x in h_lines if x > 0.0], default=0.0),
        "has_fractional_handicap": True,
        "hcap_by_line": hcap_by_line,
        "steam_options": steam_options,
        "reverse_options": reverse_options,
        "totals_lines": t_lines,
        "main_totals_line": main_tline,
        "max_totals_line": max(t_lines) if t_lines else 0.0,
        "tot_lean": tot_lean,
        "tot_intent_ko": tot_intent_ko,
        "tot_by_line": tot_by_line,
        "full_markets_open": bool(has_1x2 and has_hcap and has_totals),
        "has_1x2": has_1x2,
        "has_handicap": has_hcap,
        "has_totals": has_totals,
        "offered_options": opts,
    }

def collect_and_save_basketball_betman_data(
    out_path: Optional[Path | str] = None,
    *,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Scrape fresh Basketball Proto (`sports=bk`) & Toto `승5패 14` (`bk1`) without touching soccer files."""
    target_path = Path(out_path) if out_path else BASKETBALL_BETMAN_DATA_PATH
    old_data = read_json_safe(target_path, {})
    if not isinstance(old_data, dict):
        old_data = {}

    old_proto = [
        m
        for m in (old_data.get("proto_matches") if isinstance(old_data.get("proto_matches"), list) else [])
        if isinstance(m, dict) and _valid_odd(m.get("odd_h")) and _valid_odd(m.get("odd_a"))
    ]
    old_w5l = old_data.get("w5l_14_matches") if isinstance(old_data.get("w5l_14_matches"), list) else []
    old_status = old_data.get("source_status") if isinstance(old_data.get("source_status"), dict) else {}
    old_proto_st = old_status.get("proto") if isinstance(old_status.get("proto"), dict) else {}
    old_w5l_st = old_status.get("w5l14") if isinstance(old_status.get("w5l14"), dict) else {}

    now_dt = datetime.now(KST)
    now_iso = now_dt.isoformat(timespec="seconds")

    own_session = session is None
    s = session or requests.Session()
    proto_meta: Dict[str, Any] = {}
    fresh_proto: List[Dict[str, Any]] = []
    proto_ok = False
    proto_err = ""

    w5l_meta: Optional[Dict[str, Any]] = None
    fresh_w5l: List[Dict[str, Any]] = []
    w5l_ok = False
    w5l_err = ""

    try:
        try:
            proto_meta, fresh_proto = fetch_basketball_proto(s)
            proto_ok = True
        except Exception as e:
            proto_err = f"{type(e).__name__}: {e}"

        try:
            w5l_meta, fresh_w5l = fetch_basketball_w5l(s)
            w5l_ok = len(fresh_w5l) == 14
            if (
                w5l_ok
                and target_path.resolve() == BASKETBALL_BETMAN_DATA_PATH.resolve()
                and is_toto14_round_active(fresh_w5l, now_dt=now_dt, post_finish_grace_hours=3.0)
            ):
                atomic_write_json(BASKETBALL_W5L_RAW_PATH, fresh_w5l)
        except Exception as e:
            w5l_err = f"{type(e).__name__}: {e}"
    finally:
        if own_session:
            s.close()

    merged_proto = merge_proto_preserving_odds(
        fresh_proto if proto_ok else [],
        old_proto,
        now_dt=now_dt,
        active_window_hours=BASKETBALL_ACTIVE_MATCH_WINDOW_HOURS,
    )
    final_proto: List[Dict[str, Any]] = []
    for item in merged_proto:
        if not (_valid_odd(item.get("odd_h")) and _valid_odd(item.get("odd_a"))):
            continue
        item["sport"] = "basketball"
        item["odd_d"] = None
        item["odds_pending"] = False
        final_proto.append(item)

    w5l_round_expired = False
    if w5l_ok:
        if is_toto14_round_active(fresh_w5l, now_dt=now_dt, post_finish_grace_hours=3.0):
            final_w5l = sorted(fresh_w5l, key=lambda r: int(r.get("num") or 0))
        else:
            w5l_round_expired = True
            final_w5l = []
            if target_path.resolve() == BASKETBALL_BETMAN_DATA_PATH.resolve():
                atomic_write_json(BASKETBALL_W5L_RAW_PATH, [])
    else:
        if is_toto14_round_active(old_w5l, now_dt=now_dt, post_finish_grace_hours=3.0):
            cleaned_old = [
                {k: v for k, v in r.items() if not str(k).startswith("vote")}
                for r in old_w5l
                if isinstance(r, dict)
            ]
            final_w5l = sorted(cleaned_old, key=lambda r: int(r.get("num") or 0))
        else:
            w5l_round_expired = bool(old_w5l)
            final_w5l = []

    payload: Dict[str, Any] = {
        "sport": "basketball",
        "proto_matches": final_proto,
        "w5l_14_matches": final_w5l,
        "collected_at": now_iso,
        "source_status": {
            "proto": {
                "fresh": proto_ok,
                "fresh_count": len(fresh_proto),
                "published_count": len(final_proto),
                "round_id": proto_meta.get("round_id") if proto_ok else old_proto_st.get("round_id"),
                "display_round": proto_meta.get("display_round") if proto_ok else old_proto_st.get("display_round"),
                "last_success_at": now_iso if proto_ok else old_proto_st.get("last_success_at"),
                "last_attempt_at": now_iso,
                "last_error": "" if proto_ok else proto_err[:500],
            },
            "w5l14": {
                "fresh": w5l_ok,
                "active_round": bool(final_w5l),
                "round_expired": w5l_round_expired,
                "fresh_count": len(fresh_w5l),
                "published_count": len(final_w5l),
                "round_id": ((w5l_meta or {}).get("round_id") if w5l_ok else old_w5l_st.get("round_id")) if final_w5l else None,
                "gm_ts": (w5l_meta or {}).get("gm_ts") if w5l_ok else old_w5l_st.get("gm_ts"),
                "last_success_at": now_iso if w5l_ok else old_w5l_st.get("last_success_at"),
                "last_attempt_at": now_iso,
                "last_error": "" if w5l_ok else w5l_err[:500],
            },
        },
    }
    atomic_write_json(target_path, payload)
    return payload


def load_basketball_betman_data(
    path: Optional[Path | str] = None,
    *,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    target = Path(path) if path else BASKETBALL_BETMAN_DATA_PATH
    data = read_json_safe(target, {})
    if not isinstance(data, dict):
        return {"sport": "basketball", "proto_matches": [], "w5l_14_matches": [], "source_status": {}}
    ref_now = now_dt or datetime.now(KST)
    cleaned_proto: List[Dict[str, Any]] = []
    for m in (data.get("proto_matches") or []):
        if not isinstance(m, dict):
            continue
        if not is_match_upcoming_or_inplay(m, now_dt=ref_now, active_window_hours=BASKETBALL_ACTIVE_MATCH_WINDOW_HOURS):
            continue
        item = dict(m)
        item["sport"] = "basketball"
        item = _sync_primary_summary_fields(item)
        item["odd_d"] = None
        if not (_valid_odd(item.get("odd_h")) and _valid_odd(item.get("odd_a"))):
            continue
        item["odds_pending"] = False
        cleaned_proto.append(item)

    raw_w5l = [
        {k: v for k, v in m.items() if not str(k).startswith("vote")}
        for m in (data.get("w5l_14_matches") or [])
        if isinstance(m, dict)
    ]
    data["proto_matches"] = cleaned_proto
    data["w5l_14_matches"] = raw_w5l if is_toto14_round_active(raw_w5l, now_dt=ref_now, post_finish_grace_hours=3.0) else []
    return data


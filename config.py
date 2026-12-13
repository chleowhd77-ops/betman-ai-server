# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Unified Configuration, Team Identity, Tier & Clean-Slate DB Layer.

Clean modular replacement (File 1 of 8 — v22 Clean Slate):
- Preserves ONLY member/board/inquiry DB (`users.db` / `members.db`) and `.env` / `brand_logo.png`.
- Isolates all analysis, predictions, and full-evidence caches onto brand-new v22 databases
  (`dj_v22_predictions.db`, `dj_v22_cache.db`) and automatically purges pre-v22 legacy analysis JSONs,
  lock files, `predictions.db`, `ai_predictions.db`, `api_runtime.db`, `stats_cache.db`, and `smart_mapping.json`.
- Strict separation of Women's (W / 여축) and Youth (U23/U21/U20/U19/U17) teams from Men's senior teams.
- Unified Korean->English team dictionary, bidirectional official crest resolver (zero default soccerball leaks
  on mapped clubs), and collision-safe cross-league / continental / national strength tiers.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

KST = timezone(timedelta(hours=9))
CLEAN_SLATE_VERSION: str = "dj_pure_football_logic_v46"

WORK_DIR = Path(__file__).resolve().parent
APP_ROOT = WORK_DIR.parent.parent if WORK_DIR.parent.name == "work" else WORK_DIR.parent
DATA_DIR = Path(os.getenv("DJ_DATA_DIR", "/opt/betman_ai/data"))


def _load_env_files() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None

    env_candidates = (
        DATA_DIR / ".env",
        Path("/opt/betman_ai/.env"),
        APP_ROOT / ".env",
        WORK_DIR / ".env",
    )
    for ef in env_candidates:
        if not ef.is_file():
            continue
        if load_dotenv is not None:
            load_dotenv(ef, override=False)
        for raw_line in ef.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


_load_env_files()

API_KEY: Optional[str] = (
    os.getenv("API_KEY")
    or os.getenv("API_SPORTS_KEY")
    or os.getenv("APISPORTS_KEY")
    or ""
).strip() or None

GITHUB_TOKEN: Optional[str] = (os.getenv("GITHUB_TOKEN") or "").strip() or None
GITHUB_REPO: str = (os.getenv("GITHUB_REPO") or "chleowhd77-ops/betman-ai-server").strip()
API_HOST: str = "v3.football.api-sports.io"

DEFAULT_LOGO: str = "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d3/Soccerball.svg/120px-Soccerball.svg.png"
STRICT_REFEREES: List[str] = ["Taylor", "Hernandez", "Lahoz", "Orsato", "Oliver", "Dean", "Turpin", "Makkelie"]

# API-SPORTS Daily Quota & SQLite Settings
API_DAILY_TOTAL_LIMIT: int = max(100, int(os.getenv("API_DAILY_TOTAL_LIMIT", "7500")))
API_LIVE_RESERVE: int = max(50, int(os.getenv("API_LIVE_RESERVE", "1500")))
API_ANALYSIS_SOFT_LIMIT: int = max(50, API_DAILY_TOTAL_LIMIT - API_LIVE_RESERVE)
API_MIN_REQUEST_INTERVAL: float = max(0.0, float(os.getenv("API_MIN_REQUEST_INTERVAL", "0.22")))
SQLITE_BUSY_TIMEOUT_MS: int = max(5000, min(60000, int(os.getenv("SQLITE_BUSY_TIMEOUT_MS", "30000"))))

# Clean v22 Databases (100% isolated from legacy ai_predictions.db / api_runtime.db / stats_cache.db)
AI_PREDICTIONS_DB: Path = WORK_DIR / "dj_v22_predictions.db"
API_RUNTIME_DB: Path = WORK_DIR / "dj_v22_cache.db"
MEMBER_DB_PATH: Path = Path(os.getenv("DJ_MEMBER_DB_PATH", str(DATA_DIR / "users.db")))
CLEAN_SLATE_MARKER_PATH: Path = WORK_DIR / ".dj_clean_slate_version"

_PROTECTED_MEMBER_PREFIXES: Tuple[str, ...] = ("users.db", "members.db")
_LEGACY_PURGE_EXACT_NAMES: Tuple[str, ...] = (
    "dashboard_data.json",
    "manager_investment_picks.json",
    "hybrid_latest_dashboard.json",
    "hybrid_latest_manager_picks.json",
    "hybrid_latest_toto14.json",
    "locked_initial_picks.json",
    "LOCKED_INITIAL_PICKS_SNAPSHOT.json",
    "scorecard_epoch.json",
    "v4_backtest_ledger.json",
    "betman_data.json",
    "wisetoto_toto14_raw.json",
    "live_scores.json",
    "collector_status.json",
    "smart_mapping.json",
)
_LEGACY_PURGE_DB_STEMS: Tuple[str, ...] = (
    "predictions.db",
    "ai_predictions.db",
    "hybrid_ai_predictions.db",
    "api_runtime.db",
    "stats_cache.db",
    "dj_v22_predictions.db",
)


def ensure_clean_version_slate(
    target_work_dir: Optional[Path] = None,
    target_data_dir: Optional[Path] = None,
) -> List[str]:
    """One-time version upgrade cleaner: preserves `users.db`/`members.db` 100%, purges all legacy analysis/cache files."""
    wdir = Path(target_work_dir) if target_work_dir else WORK_DIR
    ddir = Path(target_data_dir) if target_data_dir else DATA_DIR
    marker = wdir / ".dj_clean_slate_version"
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8", errors="ignore").strip() == CLEAN_SLATE_VERSION:
            return []
    except OSError:
        pass

    removed: List[str] = []

    def _safe_unlink(fp: Path) -> None:
        low_nm = fp.name.lower()
        if any(low_nm.startswith(pref) for pref in _PROTECTED_MEMBER_PREFIXES):
            return
        if low_nm in (".env", "brand_logo.png", "brand_logo.svg"):
            return
        try:
            if fp.is_file() or fp.is_symlink():
                fp.unlink()
                removed.append(str(fp))
        except OSError:
            pass

    for nm in _LEGACY_PURGE_EXACT_NAMES:
        _safe_unlink(wdir / nm)

    for folder in (wdir, ddir):
        if not folder.is_dir():
            continue
        for db_stem in _LEGACY_PURGE_DB_STEMS:
            for suffix in ("", "-wal", "-shm", "-journal"):
                _safe_unlink(folder / f"{db_stem}{suffix}")

    # Sanitize `dj_v22_cache.db`: preserve `api_usage_daily` quota counter & unexpired raw HTTP `request_cache`,
    # but wipe stale pre-v43 parsed `general_cache` snapshots (`+2.5` AH bug, `F`-only ace, old dossiers)
    cache_db_fp = wdir / "dj_v22_cache.db"
    if cache_db_fp.is_file():
        try:
            c_conn = sqlite3.connect(str(cache_db_fp), timeout=10.0)
            c_conn.execute("DELETE FROM general_cache")
            c_conn.execute("DELETE FROM request_cache WHERE expires <= strftime('%s','now')")
            c_conn.commit()
            c_conn.close()
            removed.append(f"{cache_db_fp}:general_cache")
        except Exception:
            pass

    try:
        wdir.mkdir(parents=True, exist_ok=True)
        marker.write_text(CLEAN_SLATE_VERSION + "\n", encoding="utf-8")
    except OSError:
        pass
    return removed


# ---------------------------------------------------------------------------
# 1. Official Crests, Team Translation Maps & Sanitized Direct Info
# ---------------------------------------------------------------------------
OFFICIAL_TEAM_LOGOS: Dict[str, str] = {
    "김포": "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png",
    "김포FC": "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png",
    "Gimpo": "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png",
    "Gimpo FC": "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png",
    "충북청주": "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png",
    "충북청주FC": "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png",
    "충북청주 프로축구단": "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png",
    "Chungbuk Cheongju": "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png",
    "화성": "https://www.kleague.com/assets/images/emblem/emblem_K39%403x.png",
    "화성FC": "https://www.kleague.com/assets/images/emblem/emblem_K39%403x.png",
    "Hwaseong": "https://www.kleague.com/assets/images/emblem/emblem_K39%403x.png",
    "Hwaseong FC": "https://www.kleague.com/assets/images/emblem/emblem_K39%403x.png",
}

OFFICIAL_TEAM_LOGOS_BY_ID: Dict[int, str] = {
    10453: "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png",
    10452: "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png",
    7087: "https://www.kleague.com/assets/images/emblem/emblem_K39%403x.png",
}

TEAM_NAME_MAP: Dict[str, str] = {
    "ACF피오렌티나": "Fiorentina",
    "AC몬차": "Monza",
    "AC밀란": "AC Milan",
    "AC오모니아": "Omonia",
    "ADO덴하흐": "ADO Den Haag",
    "AEK아테": "AEK Athens",
    "AEK아테네": "AEK Athens",
    "AFC본머스": "Bournemouth",
    "AFC아약스": "Ajax",
    "AGF오르후스": "Aarhus",
    "AJ오세르": "Auxerre",
    "AS 로마": "Roma",
    "AS로마": "Roma",
    "AS모나코": "Monaco",
    "AT마드": "Atletico Madrid",
    "AZ알크마르": "AZ Alkmaar",
    "A니가타": "Albirex Niigata",
    "A빌라": "Aston Villa",
    "A빌바오": "Athletic Club",
    "BG빠툼유": "BG Pathum United",
    "B아키타": "Blaublitz Akita",
    "CA 플라텐세": "Platense",
    "CA플라텐세": "Platense",
    "CF몽레알": "Montreal Impact",
    "CR플라멩구": "Flamengo",
    "CSKA소피아": "CSKA Sofia",
    "C삿포로": "Consadole Sapporo",
    "C소피아": "CSKA Sofia",
    "C오사카": "Cerezo Osaka",
    "DC유나이티드": "DC United",
    "D자그레": "Dinamo Zagreb",
    "FC 안양": "FC Anyang",
    "FC댈러스": "FC Dallas",
    "FC도쿄": "FC Tokyo",
    "FC마치다 젤비아": "Machida Zelvia",
    "FC서울": "FC Seoul",
    "FC신시내": "FC Cincinnati",
    "FC신시내티": "FC Cincinnati",
    "FC안양": "FC Anyang",
    "FC이마바리": "Imabari",
    "FC툰": "FC Thun",
    "FC포르투": "FC Porto",
    "FK츠르베나 즈베즈다": "Crvena Zvezda",
    "FSV마인츠05": "FSV Mainz 05",
    "F시타르": "Fortuna Sittard",
    "GNK디나모 자그레브": "Dinamo Zagreb",
    "G오사카": "Gamba Osaka",
    "H베르셰": "Hapoel Beer Sheva",
    "J알파이": "Al Faisaly",
    "J이와타": "Jubilo Iwata",
    "KAA헨트": "Gent",
    "KF에그나티아": "Egnatia",
    "KuPS쿠오": "KuPS",
    "K도야마": "Kataller Toyama",
    "LA 갤럭시": "LA Galaxy",
    "LAFC": "Los Angeles FC",
    "LASK": "LASK Linz",
    "L소피아": "Levski Sofia",
    "L포즈난": "Lech Poznan",
    "NK첼레": "Celje",
    "OFI크레": "OFI Crete",
    "OFI크레타": "OFI Crete",
    "OGC니스": "Nice",
    "O알나흐": "Al-Nahda",
    "PEC즈볼러": "PEC Zwolle",
    "PSG": "Paris Saint Germain",
    "PSV": "PSV Eindhoven",
    "PSV 에인트호번": "PSV Eindhoven",
    "PSV에인트호번": "PSV Eindhoven",
    "RB라이프치히": "RB Leipzig",
    "RB오미야": "Omiya Ardija",
    "RB오미야 아르디자": "Omiya Ardija",
    "오미야": "Omiya Ardija",
    "라이프치": "RB Leipzig",
    "도치기시": "Tochigi City",
    "도치기시티": "Tochigi City",
    "브리로어": "Brisbane Roar",
    "브리즈번 로어": "Brisbane Roar",
    "마멜로디": "Mamelodi Sundowns",
    "마멜로디 선다운스": "Mamelodi Sundowns",
    "오클랜드FC": "Auckland FC",
    "RCD에스파뇰": "Espanyol",
    "RC랑스": "Lens",
    "RC셀타데비고": "Celta Vigo",
    "RC스트라": "Strasbourg",
    "RC스트라스부르": "Strasbourg",
    "RSC안더레흐트": "Anderlecht",
    "SC캄뷔르": "Cambuur",
    "SC코린티안스": "Corinthians",
    "SC프라이부르크": "SC Freiburg",
    "SC헤이렌베인": "Heerenveen",
    "SE파우메": "Palmeiras",
    "SE파우메이라스": "Palmeiras",
    "SH도네츠": "Shakhtar Donetsk",
    "SK브란": "Brann",
    "SK슬로반 브라티슬라바": "Slovan Bratislava",
    "SL벤피카": "Benfica",
    "SSC나폴리": "Napoli",
    "SS라치오": "Lazio",
    "S그라츠": "Sturm Graz",
    "S알이티": "Al-Ittihad FC",
    "US 레체": "Lecce",
    "US레체": "Lecce",
    "US사수올로": "Sassuolo",
    "U베를린": "Union Berlin",
    "U알와흐": "Al Wahda FC",
    "U알자지": "Al-Jazira",
    "U크라이": "Universitatea Craiova",
    "V-바렌 나가사키": "V-Varen Nagasaki",
    "V고후": "Ventforet Kofu",
    "V바렌 나가사키": "V-Varen Nagasaki",
    "V바렌나": "V-Varen Nagasaki",
    "V바렌나가사키": "V-Varen Nagasaki",
    "V센다이": "Vegalta Sendai",
    "가시마 앤틀러스": "Kashima Antlers",
    "가시마A": "Kashima Antlers",
    "가시와 레이솔": "Kashiwa Reysol",
    "가시와R": "Kashiwa Reysol",
    "가와사키": "Kawasaki Frontale",
    "가와사키 프론탈레": "Kawasaki Frontale",
    "갈라타사": "Galatasaray",
    "갈라타사라이": "Galatasaray",
    "감바 오사카": "Gamba Osaka",
    "강원FC": "Gangwon FC",
    "경남FC": "Gyeongnam FC",
    "고어헤드": "GO Ahead Eagles",
    "고어헤드 이글스": "Go Ahead Eagles",
    "골고하르": "Gol Gohar",
    "광주FC": "Gwangju FC",
    "교토 상가FC": "Kyoto Sanga",
    "교토상가": "Kyoto Sanga",
    "김천상무": "Gimcheon Sangmu",
    "김천상무 프로축구단": "Gimcheon Sangmu",
    "김포FC": "Gimpo FC",
    "김해FC": "Gimhae",
    "김해FC 2008": "Gimhae",
    "꽁안하노": "Cong An Ha Noi",
    "꽁안하노이": "Cong An Ha Noi",
    "나고야 그램퍼스": "Nagoya Grampus",
    "나고야G": "Nagoya Grampus",
    "나사프": "Nasaf",
    "나폴리": "Napoli",
    "남딘FC": "Nam Dinh",
    "내슈빌SC": "Nashville SC",
    "네이메헌": "NEC Nijmegen",
    "네프페르": "Neftchi Fergana",
    "노르셸란": "FC Nordsjaelland",
    "노리치 시티": "Norwich City",
    "노리치C": "Norwich City",
    "노팅엄 포레스트": "Nottingham Forest",
    "노팅엄 포리스트": "Nottingham Forest",
    "노팅엄F": "Nottingham Forest",
    "뉴욕 레드불스": "New York Red Bulls",
    "뉴욕 시티FC": "New York City FC",
    "뉴잉글랜드 레벌루션": "New England Revolution",
    "뉴잉레벌": "New England Revolution",
    "뉴캐슬 유나이티드": "Newcastle",
    "뉴캐슬U": "Newcastle",
    "뉴캐제츠": "Newcastle Jets",
    "니스": "Nice",
    "대구FC": "Daegu FC",
    "대전 하나시티즌": "Daejeon Citizen",
    "대전하나": "Daejeon Citizen",
    "더비 카운티": "Derby",
    "더비카운": "Derby",
    "더비카운티": "Derby",
    "데포르티보 라코루냐": "Deportivo La Coruna",
    "데포르티보 아코루냐": "Deportivo La Coruna",
    "데포아코": "Deportivo La Coruna",
    "덴하흐": "ADO Den Haag",
    "도르트문": "Borussia Dortmund",
    "도르트문트": "Borussia Dortmund",
    "도치기": "Tochigi",
    "도치기 시티FC": "Tochigi",
    "도쿄 베르디": "Tokyo Verdy",
    "도쿄베르": "Tokyo Verdy",
    "도쿠시마": "Tokushima Vortis",
    "도쿠시마 보르티스": "Tokushima Vortis",
    "드레스덴": "Dynamo Dresden",
    "라싱 산탄데르": "Racing Santander",
    "라싱산탄": "Racing Santander",
    "라요바예": "Rayo Vallecano",
    "라이언시": "Lion City Sailors",
    "라치오": "Lazio",
    "랏차부리": "Ratchaburi",
    "레반테": "Levante",
    "레버쿠젠": "Bayer Leverkusen",
    "레알 마드리드": "Real Madrid",
    "레알 베티스": "Real Betis",
    "레알 소시에다드": "Real Sociedad",
    "레알 솔트레이크": "Real Salt Lake",
    "레알마드": "Real Madrid",
    "레알소시": "Real Sociedad",
    "레알솔트": "Real Salt Lake",
    "레인저스": "Rangers",
    "레체": "Lecce",
    "레프스키 소피아": "Levski Sofia",
    "레흐 포즈난": "Lech Poznan",
    "렉섬": "Wrexham",
    "로리앙": "Lorient",
    "로마": "Roma",
    "루가노": "FC Lugano",
    "르망FC": "Le Mans",
    "르아브르": "Le Havre",
    "르아브르AC": "Le Havre",
    "리가FC": "Riga FC",
    "리버풀": "Liverpool",
    "리옹": "Lyon",
    "리즈 유나이티드": "Leeds",
    "리즈U": "Leeds",
    "릴": "Lille",
    "릴OSC": "Lille",
    "릴레스트": "Lillestrom",
    "릴레스트룀SK": "Lillestrom",
    "링컨 시티": "Lincoln",
    "링컨레드": "Lincoln Red Imps FC",
    "마르세유": "Marseille",
    "마인츠05": "FSV Mainz 05",
    "마치다": "Machida Zelvia",
    "마치다Z": "Machida Zelvia",
    "말라가": "Malaga",
    "맥아서FC": "Macarthur FC",
    "맨유": "Manchester United",
    "맨체스C": "Manchester City",
    "맨체스U": "Manchester United",
    "맨체스터 시티": "Manchester City",
    "맨체스터 유나이티드": "Manchester United",
    "맨체스터U": "Manchester United",
    "멜버른 빅토리": "Melbourne Victory",
    "멜버른빅토리": "Melbourne Victory",
    "멜버빅토": "Melbourne Victory",
    "멜버시티": "Melbourne City",
    "모나코": "Monaco",
    "몬테디오 야마가타": "Montedio Yamagata",
    "묀헨글라": "Borussia Mönchengladbach",
    "묀헨글라트바흐": "Borussia Monchengladbach",
    "무하라크": "Muharraq",
    "미네소타 유나이티드FC": "Minnesota United",
    "미들즈브": "Middlesbrough",
    "미들즈브러": "Middlesbrough",
    "미야자키": "Tegevajaro Miyazaki",
    "미엘뷔": "Mjallby",
    "미엘뷔AIF": "Mjallby",
    "미토 홀리호크": "Mito Hollyhock",
    "미토홀리": "Mito Hollyhock",
    "미트윌란": "FC Midtjylland",
    "밀월": "Millwall",
    "바르셀로": "Barcelona",
    "바르셀로나": "Barcelona",
    "바이뮌헨": "Bayern Munich",
    "바이에른": "Bayern Munich",
    "바이에른 뮌헨": "Bayern Munich",
    "바젤": "FC Basel 1893",
    "반라우레 하치노헤": "Vanraure Hachinohe",
    "반라우레 하치노헤FC": "Vanraure Hachinohe",
    "반포레 고후": "Ventforet",
    "발렌시아": "Valencia",
    "발렌시아CF": "Valencia",
    "방콕유나": "Bangkok United",
    "밴쿠버 화이트캡스FC": "Vancouver Whitecaps",
    "밴쿠화이": "Vancouver Whitecaps",
    "버밍엄 시티": "Birmingham",
    "버밍엄C": "Birmingham",
    "번리": "Burnley",
    "베갈타 센다이": "Vegalta Sendai",
    "베네치아": "Venezia",
    "베르더 브레멘": "Werder Bremen",
    "베르더브레멘": "Werder Bremen",
    "베식타시": "Besiktas",
    "베이궈안": "Beijing Guoan",
    "베이징궈": "Beijing Guoan",
    "베이징궈안": "Beijing Guoan",
    "베트남": "Vietnam",
    "베티스": "Real Betis",
    "벤피카": "Benfica",
    "보되글림": "Bodo/Glimt",
    "보되글림트": "Bodo/Glimt",
    "보라츠바": "Borac Banja Luka",
    "본머스": "Bournemouth",
    "볼로냐": "Bologna",
    "볼턴 원더러스": "Bolton",
    "볼턴W": "Bolton",
    "부리람": "Buriram United",
    "부리람U": "Buriram United",
    "부산 아이파크": "Busan I Park",
    "부산아이": "Busan I Park",
    "부천FC": "Bucheon FC 1995",
    "부천FC 1995": "Bucheon FC 1995",
    "브라가": "SC Braga",
    "브라이턴": "Brighton",
    "브라이턴&호브 앨비언": "Brighton",
    "브라이튼": "Brighton",
    "브레멘": "Werder Bremen",
    "브레스투": "Stade Brestois 29",
    "브레스트": "Stade Brestois 29",
    "브렌트퍼": "Brentford",
    "브렌트퍼드": "Brentford",
    "브리스C": "Bristol City",
    "브리스틀 시티": "Bristol City",
    "브리즈번": "Brisbane Roar",
    "블라우블리츠 아키타": "Blaublitz Akita",
    "블랙번 로버스": "Blackburn",
    "블랙번R": "Blackburn",
    "비셀 고베": "Vissel Kobe",
    "비셀고베": "Vissel Kobe",
    "비야레알": "Villarreal",
    "비야레알CF": "Villarreal",
    "비킹FK": "Viking",
    "빅토리아 플젠": "Viktoria Plzen",
    "빌럼2": "Willem II",
    "빌럼II": "Willem II",
    "빌바오": "Athletic Club",
    "빠툼유나": "BG Pathum United",
    "사간 도스": "Sagan Tosu",
    "사간도스": "Sagan Tosu",
    "사바FK": "Sabah FA",
    "사수올로": "Sassuolo",
    "사우샘프": "Southampton",
    "사우샘프턴": "Southampton",
    "산둥타이": "Shandong Taishan",
    "산둥타이산": "Shandong Taishan",
    "산프레체 히로시마": "Sanfrecce Hiroshima",
    "산프히로": "Sanfrecce Hiroshima",
    "삿포로": "Consadole Sapporo",
    "상하선화": "Shanghai Shenhua",
    "상하이선": "Shanghai Shenhua",
    "상하이선화": "Shanghai Shenhua",
    "상하이하이강": "Shanghai Port",
    "상하이하이강FC": "Shanghai Port",
    "상하하이": "Shanghai Port",
    "새너어스": "San Jose Earthquakes",
    "새너제이 어스퀘이크스": "San Jose Earthquakes",
    "샌디에이고FC": "San Diego",
    "샤밥알아": "Shabab Al-Ahli Dubai",
    "샬럿FC": "Charlotte",
    "샬케 04": "FC Schalke 04",
    "샬케04": "FC Schalke 04",
    "서울 이랜드": "Seoul E-Land",
    "서울이랜": "Seoul E-Land",
    "서울이랜드": "Seoul E-Land",
    "선덜랜드": "Sunderland",
    "선전신펑청": "Shenzhen Peng City",
    "선전신펑청FC": "Shenzhen Peng City",
    "성남FC": "Seongnam FC",
    "세레소 오사카": "Cerezo Osaka",
    "세르베트": "Servette FC",
    "세비야": "Sevilla",
    "세비야FC": "Sevilla",
    "세인시티": "St. Louis City",
    "세인트루이스 시티SC": "St. Louis City",
    "세파한": "Sepahan FC",
    "센트매리": "Central Coast Mariners",
    "셀타비고": "Celta Vigo",
    "셀틱": "Celtic",
    "셰필드 유나이티드": "Sheffield Utd",
    "셰필드U": "Sheffield Utd",
    "소시에다": "Real Sociedad",
    "쇼난 벨마레": "Shonan Bellmare",
    "쇼난벨마": "Shonan Bellmare",
    "수원 삼성블루윙즈": "Suwon Samsung",
    "수원FC": "Suwon FC",
    "수원삼성": "Suwon Samsung",
    "슈투트가": "VfB Stuttgart",
    "스완지 시티": "Swansea",
    "스완지C": "Swansea",
    "스타드 렌": "Rennes",
    "스타드 브레스투아29": "Stade Brestois 29",
    "스타드렌": "Rennes",
    "스토크 시티": "Stoke City",
    "스토크C": "Stoke City",
    "스파로테": "Sparta Rotterdam",
    "스파르타 로테르담": "Sparta Rotterdam",
    "스파프라": "Sparta Praha",
    "스포르CP": "Sporting CP",
    "스포르팅": "Sporting CP",
    "스포르팅 CP": "Sporting CP",
    "스포르팅CP": "Sporting CP",
    "스포팅 캔자스시티": "Sporting Kansas City",
    "슬라프라": "Slavia Praha",
    "슬랑오르": "Selangor",
    "슬로반브": "Slovan Bratislava",
    "시드니 FC": "Sydney FC",
    "시드니FC": "Sydney FC",
    "시미즈 에스펄스": "Shimizu S-Pulse",
    "시미즈S": "Shimizu S-Pulse",
    "시미즈S펄스": "Shimizu S-Pulse",
    "시애사운": "Seattle Sounders",
    "시애틀 사운더스FC": "Seattle Sounders",
    "시카고 파이어FC": "Chicago Fire",
    "신트 트라위던VV": "Sint-Truiden",
    "신트트라": "Sint-Truiden",
    "아라라트": "Ararat-Armenia",
    "아라라트 아르메니아": "Ararat-Armenia",
    "아르카다": "Arkadag",
    "아비스파 후쿠오카": "Avispa Fukuoka",
    "아비후쿠": "Avispa Fukuoka",
    "아스널": "Arsenal",
    "아약스": "Ajax",
    "아우크스": "FC Augsburg",
    "아우크스부르크": "FC Augsburg",
    "아탈란타": "Atalanta",
    "아탈란타BC": "Atalanta",
    "아틀랜타 유나이티드FC": "Atlanta United",
    "아틀레티코 마드리드": "Atletico Madrid",
    "아틀레틱 빌바오": "Athletic Club",
    "안더레흐": "Anderlecht",
    "안산 그리너스": "Ansan Greeners",
    "안산그리": "Ansan Greeners",
    "알가라파": "Al-Gharafa",
    "알나스르": "Al-Nassr",
    "알두하일": "Al-Duhail SC",
    "알라베스": "Alaves",
    "알라이얀": "Al-Rayyan SC",
    "알비니가": "Albirex Niigata",
    "알비렉스 니가타": "Albirex Niigata",
    "알사드": "Al-Sadd",
    "알샤말": "Al-Shamal",
    "알아인": "Al-Ain",
    "알아흘리": "Al-Ahli Jeddah",
    "알아흘사": "Al-Ahli Jeddah",
    "알와슬": "Al-Wasl FC",
    "알이티사": "Al-Ittihad FC",
    "알이티하드": "Al-Ittihad FC",
    "알크마르": "AZ Alkmaar",
    "알타아원": "Al Taawon",
    "알힐랄": "Al-Hilal Saudi FC",
    "앙제SCO": "Angers",
    "애들유나": "Adelaide United",
    "애스턴 빌라": "Aston Villa",
    "애스턴빌": "Aston Villa",
    "애틀랜타 유나이티드FC": "Atlanta United",
    "애틀랜타U": "Atlanta United",
    "야기엘로": "Jagiellonia Bialystok",
    "야기엘로니아 비아위스토크": "Jagiellonia",
    "야마가타": "Montedio Yamagata",
    "야블로네": "FK Jablonec",
    "에그나티": "Egnatia",
    "에버턴": "Everton",
    "에스라플": "Estudiantes L.P.",
    "에스칼데": "Inter Club d'Escaldes",
    "에스테글": "Esteghlal FC",
    "에스투디안테스 데 라플라타": "Estudiantes L.P.",
    "에스투디안테스데 라플라타": "Estudiantes L.P.",
    "에스파뇰": "Espanyol",
    "엑셀시오": "Excelsior",
    "엑셀시오르": "Excelsior",
    "엑셀시오르 로테르담": "Excelsior",
    "엘버스베": "SV Elversberg",
    "엘체": "Elche",
    "영보이스": "BSC Young Boys",
    "오르후스": "Aarhus",
    "오모니아": "Omonia Nicosia",
    "오미야 아르디자": "Omiya Ardija",
    "오사수나": "Osasuna",
    "오사카C": "Cerezo Osaka",
    "오사카G": "Gamba Osaka",
    "오세르": "Auxerre",
    "오스틴FC": "Austin",
    "오이타 트리니타": "Oita Trinita",
    "오이타T": "Oita Trinita",
    "오카야마": "Fagiano Okayama",
    "오클FC": "Auckland FC",
    "올랜도 시티SC": "Orlando City",
    "올랜시티": "Orlando City SC",
    "올랭피크 리옹": "Lyon",
    "올랭피크드 마르세유": "Marseille",
    "올림피아": "Olympiakos Piraeus",
    "올림피아코스": "Olympiakos Piraeus",
    "왓포드": "Watford",
    "요코FC": "Yokohama FC",
    "요코FM": "Yokohama F. Marinos",
    "요코마리": "Yokohama F. Marinos",
    "요코하마 F 마리노스": "Yokohama F. Marinos",
    "요코하마 F마리노스": "Yokohama F. Marinos",
    "요코하마FC": "Yokohama FC",
    "요코하마F마리노스": "Yokohama F. Marinos",
    "용인FC": "Yongin",
    "우니베르시타테아 크라이오바": "Universitatea Craiova",
    "우디네세": "Udinese",
    "우라와 레드": "Urawa Red Diamonds",
    "우라와R": "Urawa Red Diamonds",
    "우한싼전": "Wuhan Three Towns",
    "울버햄W": "Wolves",
    "울버햄튼": "Wolves",
    "울버햄튼 원더러스": "Wolves",
    "울산 HD": "Ulsan Hyundai",
    "울산 HDFC": "Ulsan Hyundai",
    "울산HD": "Ulsan Hyundai",
    "울산HDFC": "Ulsan Hyundai",
    "웨스브로": "West Brom",
    "웨스원더": "Western Sydney Wanderers",
    "웨스트브로미치 앨비언": "West Brom",
    "웨스트햄": "West Ham",
    "웨스트햄 유나이티드": "West Ham",
    "웰링피닉": "Wellington Phoenix",
    "위니옹SG": "Union St. Gilloise",
    "위트레흐": "Utrecht",
    "위트레흐트": "Utrecht",
    "유벤투스": "Juventus",
    "이마바리": "Imabari",
    "이베리아": "Iberia 1999",
    "이베리아1999 트빌리시": "Iberia 1999",
    "이와키": "Iwaki",
    "이와키FC": "Iwaki",
    "인천 유나이티드": "Incheon United",
    "인천유나": "Incheon United",
    "인터 마이애미": "Inter Miami",
    "인터 마이애미CF": "Inter Miami",
    "인터 밀란": "Inter",
    "인터마이": "Inter Miami",
    "인터밀란": "Inter",
    "인테르": "Inter",
    "인테르나치오날레 밀라노": "Inter",
    "입스위치": "Ipswich",
    "입스위치 타운": "Ipswich",
    "잘츠부르": "Red Bull Salzburg",
    "저장FC": "Zhejiang FC",
    "전남 드래곤즈": "Jeonnam Dragons",
    "전남드래": "Jeonnam Dragons",
    "전북 현대": "Jeonbuk Motors",
    "전북 현대모터스": "Jeonbuk Motors",
    "전북현대": "Jeonbuk Motors",
    "제노아": "Genoa",
    "제주 SKFC": "Jeju United",
    "제주SKFC": "Jeju United",
    "제프 유나이티드": "JEF United Chiba",
    "제프유나": "JEF United Chiba",
    "조호르DT": "Johor Darul Takzim",
    "조호르다": "Johor Darul Takzim",
    "주빌로 이와타": "Jubilo Iwata",
    "즈볼러": "PEC Zwolle",
    "찰턴 애슬레틱": "Charlton",
    "찰턴A": "Charlton",
    "천안 시티FC": "Cheonan City",
    "천안시티": "Cheonan City",
    "청두룽청": "Chengdu Rongcheng",
    "첼시": "Chelsea",
    "충남아산": "Chungnam Asan",
    "충남아산 프로축구단": "Chungnam Asan",
    "충북청주": "Chungbuk Cheongju",
    "충북청주 프로축구단": "Chungbuk Cheongju",
    "츠르베나": "Crvena Zvezda",
    "카디프 시티": "Cardiff City",
    "카디프C": "Cardiff",
    "카야일로": "Kaya FC",
    "카우노 잘기리스": "Kauno Zalgiris",
    "카우노잘": "Kauno Zalgiris",
    "카이라트": "Kairat Almaty",
    "카이라트 알마티": "Kairat",
    "카탈레 도야마": "Kataller",
    "칼리아리": "Cagliari",
    "캄뷔르": "Cambuur",
    "코린티안스": "Corinthians",
    "코모1907": "Como",
    "코번트리": "Coventry",
    "코번트리 시티": "Coventry",
    "코벤트리": "Coventry City",
    "코펜하겐": "FC Copenhagen",
    "콘사도레 삿포로": "Consadole Sapporo",
    "콜럼버스 크루": "Columbus Crew",
    "콜럼크루": "Columbus Crew",
    "콜로라도 래피즈": "Colorado Rapids",
    "쾰른": "1. FC Köln",
    "퀸즈파크": "QPR",
    "퀸즈파크 레인저스": "QPR",
    "크리스털": "Crystal Palace",
    "크리스털 팰리스": "Crystal Palace",
    "클루브 아메리카": "Club America",
    "클뤼브뤼": "Club Brugge KV",
    "킷치SC": "Kitchee",
    "타이포FC": "Tai Po",
    "태국": "Thailand",
    "탬피로버": "Tampines Rovers",
    "테게바자로 미야자키": "Tegevajaro",
    "텐진진먼후": "Tianjin Jinmen Tiger",
    "텔스타": "Telstar",
    "토렌세": "Torreense",
    "토론토FC": "Toronto FC",
    "토리노": "Torino",
    "토트넘": "Tottenham",
    "토트넘 홋스퍼": "Tottenham",
    "툴루즈": "Toulouse",
    "트라브존": "Trabzonspor",
    "트라브존스포르": "Trabzonspor",
    "트루아AC": "Troyes",
    "트벤테": "Twente",
    "파나티나": "Panathinaikos",
    "파더보른": "SC Paderborn 07",
    "파더보른07": "SC Paderborn 07",
    "파르마": "Parma",
    "파리 생제르맹": "Paris Saint Germain",
    "파리FC": "Paris FC",
    "파리생제": "Paris Saint Germain",
    "파리생제르맹": "Paris Saint Germain",
    "파우메이라스": "Palmeiras",
    "파주 프런티어": "Paju Citizen",
    "파주프런": "Paju Citizen",
    "파지아노 오카야마": "Fagiano Okayama",
    "파포스FC": "Pafos",
    "파흐타코": "Pakhtakor",
    "퍼스글로": "Perth Glory",
    "페네르SK": "Fenerbahce",
    "페네르바체": "Fenerbahce",
    "페네르바흐체": "Fenerbahce",
    "페네르바흐체SK": "Fenerbahce",
    "페렌츠바": "Ferencvaros",
    "페렌츠바로시TC": "Ferencvarosi",
    "페르세폴": "Persepolis FC",
    "페예노르": "Feyenoord",
    "페예노르트": "Feyenoord",
    "포르투": "FC Porto",
    "포르튀나 시타르트": "Fortuna Sittard",
    "포츠머스": "Portsmouth",
    "포트FC": "Port FC",
    "포틀랜드 팀버스": "Portland Timbers",
    "포틀팀버": "Portland Timbers",
    "포항 스틸러스": "Pohang Steelers",
    "포항스틸": "Pohang Steelers",
    "풀럼": "Fulham",
    "풀루미넨시": "Fluminense",
    "프라이부": "SC Freiburg",
    "프라이부르크": "SC Freiburg",
    "프랑크푸": "Eintracht Frankfurt",
    "프랑크푸르트": "Eintracht Frankfurt",
    "프레스턴": "Preston",
    "프레스턴 노스엔드": "Preston",
    "프로시노": "Frosinone",
    "프로시노네": "Frosinone",
    "플라멩구": "Flamengo",
    "플라텐세": "Platense",
    "플루미넨시": "Fluminense",
    "플젠": "Viktoria Plzen",
    "피오렌티": "Fiorentina",
    "필라델피아 유니언": "Philadelphia Union",
    "필라유니": "Philadelphia Union",
    "하노이FC": "Ha Noi FC",
    "하노이폴": "Cong An Ha Noi",
    "하이두크": "HNK Hajduk Split",
    "하치노헤": "Vanraure Hachinohe",
    "하트오브": "Heart Of Midlothian",
    "함부르크": "Hamburger SV",
    "허난FC": "Henan FC",
    "헐 시티": "Hull City",
    "헐시티": "Hull City",
    "헤이렌베": "Heerenveen",
    "헤이렌베인": "Heerenveen",
    "헤타페": "Getafe",
    "호펜하임": "1899 Hoffenheim",
    "홀슈킬": "Holstein Kiel",
    "홀슈타인": "Holstein Kiel",
    "화성FC": "Hwaseong",
    "후지에다": "Fujieda MYFC",
    "후지에다 MYFC": "Fujieda",
    "후쿠오카": "Avispa Fukuoka",
    "휴스다이": "Houston Dynamo",
    "휴스턴 다이너모FC": "Houston Dynamo",
    "흐로닝언": "Groningen",
    # --- v22 Extended Betman Shorthands (UCL / UEL / UECL / Top-5 & 2nd-Tier / AFC Country-Prefixed) ---
    "S알나스": "Al-Nassr",
    "S알힐랄": "Al-Hilal Saudi FC",
    "S알아흘": "Al-Ahli Jeddah",
    "S알타아": "Al Taawon",
    "S알샤밥": "Al Shabab",
    "알샤밥": "Al Shabab",
    "S알에티": "Al Ettifaq",
    "알에티파": "Al Ettifaq",
    "S알파테": "Al Fateh",
    "S알파이": "Al Fayha",
    "S다마크": "Damac",
    "S알칼리": "Al Khaleej",
    "S알카디": "Al Qadisiyah",
    "S알리야": "Al Riyadh",
    "S알아크": "Al Akhdoud",
    "S알오루": "Al Orobah",
    "S알웨흐": "Al Wehda Club",
    "U알아인": "Al-Ain",
    "U알와슬": "Al-Wasl FC",
    "U샤밥알": "Shabab Al-Ahli Dubai",
    "U샤르자": "Sharjah FC",
    "샤르자FC": "Sharjah FC",
    "U알나스": "Al-Nasr",
    "Q알사드": "Al-Sadd",
    "Q알두하": "Al-Duhail SC",
    "Q알가라": "Al-Gharafa",
    "Q알라이": "Al-Rayyan SC",
    "Q알와크": "Al-Wakrah",
    "알와크라": "Al-Wakrah",
    "Q알샤말": "Al-Shamal",
    "I에스테": "Esteghlal FC",
    "I페르세": "Persepolis FC",
    "I세파한": "Sepahan FC",
    "I트락토": "Tractor Sazi",
    "트락토르": "Tractor Sazi",
    "I골고하": "Gol Gohar",
    "J알후세": "Al-Hussein",
    "알후세인": "Al-Hussein",
    "J알웨흐": "Al-Wehdat",
    "알웨흐다": "Al-Wehdat",
    "B무하라": "Muharraq",
    "B알칼리": "Al Khalidiyah",
    "알칼리디": "Al Khalidiyah",
    "알쿠와알": "Al Quwa Al Jawiya",
    "알쇼르타": "Al Shorta",
    "지로나": "Girona",
    "지로나FC": "Girona",
    "마요르카": "Mallorca",
    "라스팔마": "Las Palmas",
    "레가네스": "Leganes",
    "바야돌리": "Valladolid",
    "레알바야": "Valladolid",
    "알메리아": "Almeria",
    "그라나다": "Granada CF",
    "카디스": "Cadiz",
    "에이바르": "Eibar",
    "레알오비": "Real Oviedo",
    "스포히혼": "Sporting Gijon",
    "사라고사": "Zaragoza",
    "테네리페": "Tenerife",
    "미란데스": "Mirandes",
    "엘덴세": "Eldense",
    "부르고스": "Burgos",
    "카스테욘": "Castellon",
    "알바세테": "Albacete",
    "우에스카": "Huesca",
    "코르도바": "Cordoba",
    "레스터C": "Leicester",
    "레스터": "Leicester",
    "루턴타운": "Luton",
    "루턴": "Luton",
    "셰필드W": "Sheffield Wednesday",
    "옥스퍼드": "Oxford United",
    "옥스퍼U": "Oxford United",
    "플리머스": "Plymouth",
    "포츠머스FC": "Portsmouth",
    "위건": "Wigan",
    "위건A": "Wigan",
    "허더즈필": "Huddersfield",
    "레딩": "Reading",
    "반즐리": "Barnsley",
    "블랙풀": "Blackpool",
    "피터버러": "Peterborough",
    "스톡포트": "Stockport County",
    "로더럼": "Rotherham",
    "로더럼U": "Rotherham",
    "맨시티": "Manchester City",
    "아스톤빌": "Aston Villa",
    "크리스탈": "Crystal Palace",
    "하이덴하": "1. FC Heidenheim",
    "하이덴하임": "1. FC Heidenheim",
    "볼프스부": "VfL Wolfsburg",
    "볼프스부르크": "VfL Wolfsburg",
    "장크트파": "FC St. Pauli",
    "상파울리": "FC St. Pauli",
    "보훔": "VfL Bochum",
    "VfL보훔": "VfL Bochum",
    "다름슈타": "SV Darmstadt 98",
    "하노버96": "Hannover 96",
    "하노버": "Hannover 96",
    "카를스루": "Karlsruher SC",
    "뒤셀도르": "Fortuna Dusseldorf",
    "카이저슬": "FC Kaiserslautern",
    "뉘른베르": "1. FC Nurnberg",
    "그로이터": "Greuther Furth",
    "마그데부": "1. FC Magdeburg",
    "헤르타": "Hertha BSC",
    "헤르타BSC": "Hertha BSC",
    "브라운슈": "Eintracht Braunschweig",
    "프로이센": "Preussen Munster",
    "울름": "SSV Ulm 1846",
    "SSV울름": "SSV Ulm 1846",
    "레겐스부": "Jahn Regensburg",
    "빌레펠트": "Arminia Bielefeld",
    "엠폴리": "Empoli",
    "베로나": "Verona",
    "엘라스베": "Verona",
    "몬차": "Monza",
    "살레르니": "Salernitana",
    "삼프도리": "Sampdoria",
    "팔레르모": "Palermo",
    "크레모네": "Cremonese",
    "스페치아": "Spezia",
    "피사": "Pisa",
    "피사SC": "Pisa",
    "바리": "Bari",
    "SSC바리": "Bari",
    "체세나": "Cesena",
    "모데나": "Modena",
    "브레시아": "Brescia",
    "코센차": "Cosenza",
    "치타델라": "Cittadella",
    "레지아나": "Reggiana",
    "만토바": "Mantova",
    "수트티롤": "Sudtirol",
    "카라레세": "Carrarese",
    "유베스타": "Juve Stabia",
    "생테티엔": "Saint Etienne",
    "AS생테티": "Saint Etienne",
    "몽펠리에": "Montpellier",
    "낭트": "Nantes",
    "FC낭트": "Nantes",
    "랭스": "Reims",
    "스타드랭": "Reims",
    "메스": "Metz",
    "FC메스": "Metz",
    "로데즈": "Rodez",
    "갱강": "Guingamp",
    "카앙": "Caen",
    "SM카앙": "Caen",
    "바스티아": "Bastia",
    "아미앵": "Amiens",
    "그르노블": "Grenoble",
    "덩케르크": "Dunkerque",
    "라발": "Laval",
    "아작시오": "Ajaccio",
    "레드스타": "Red Star FC 93",
    "클레르몽": "Clermont Foot",
    "올랭리옹": "Lyon",
    "비토리아": "Guimaraes",
    "비토기마": "Guimaraes",
    "파말리캉": "Famalicao",
    "질비센트": "Gil Vicente",
    "모레이렌": "Moreirense",
    "산타클라": "Santa Clara",
    "히우아브": "Rio Ave",
    "카사피아": "Casa Pia",
    "아로카": "Arouca",
    "보아비스": "Boavista",
    "에스토릴": "Estoril",
    "에스트렐": "Estrela",
    "나시오날": "Nacional",
    "파렌스": "Farense",
    "SC브라가": "SC Braga",
    "세르클러": "Cercle Brugge",
    "세르브뤼": "Cercle Brugge",
    "헹크": "Genk",
    "KRC헹크": "Genk",
    "앤트워프": "Antwerp",
    "스탕다르": "Standard Liege",
    "메헬렌": "KV Mechelen",
    "샤를루아": "Charleroi",
    "베스테를": "Westerlo",
    "OH뢰번": "OH Leuven",
    "뢰번": "OH Leuven",
    "덴더르": "Dender",
    "코르트레": "Kortrijk",
    "알메러C": "Almere City",
    "브레다": "NAC Breda",
    "NAC브레다": "NAC Breda",
    "발베이크": "RKC Waalwijk",
    "헤라클레": "Heracles",
    "AZ알크마": "AZ Alkmaar",
    "FC트벤테": "Twente",
    "애버딘": "Aberdeen",
    "하이버니": "Hibernian",
    "던디U": "Dundee Utd",
    "던디FC": "Dundee",
    "마더웰": "Motherwell",
    "세인트미": "St Mirren",
    "킬마녹": "Kilmarnock",
    "로스카운": "Ross County",
    "세인트존": "St Johnstone",
    "하츠": "Heart Of Midlothian",
    "파옥": "PAOK",
    "PAOK": "PAOK",
    "카라바흐": "Qarabag",
    "말뫼": "Malmo FF",
    "말뫼FF": "Malmo FF",
    "몰데": "Molde",
    "몰데FK": "Molde",
    "엘프스보": "Elfsborg",
    "유르고르": "Djurgardens IF",
    "해켄": "BK Hacken",
    "BK해켄": "BK Hacken",
    "함마르비": "Hammarby FF",
    "라피드빈": "Rapid Vienna",
    "아우스트빈": "Austria Vienna",
    "볼프스베": "Wolfsberger AC",
    "잘츠부르크": "Red Bull Salzburg",
    "바샥셰히": "Istanbul Basaksehir",
    "삼순스포": "Samsunspor",
    "괴즈테페": "Goztepe",
    "에유프스": "Eyupspor",
    "카슴파샤": "Kasimpasa",
    "알라니아": "Alanyaspor",
    "안탈리아": "Antalyaspor",
    "시바스스": "Sivasspor",
    "코니아스": "Konyaspor",
    "리제스포": "Rizespor",
    "가지안테": "Gaziantep",
    "루도고레": "Ludogorets",
    "루도고레츠": "Ludogorets",
    "마카비텔": "Maccabi Tel Aviv",
    "마카비하": "Maccabi Haifa",
    "레기아": "Legia Warszawa",
    "레기아바": "Legia Warszawa",
    "라쿠프": "Rakow Czestochowa",
    "포곤슈체": "Pogon Szczecin",
    "올림류블": "Olimpija Ljubljana",
    "마리보르": "Maribor",
    "디나모키": "Dynamo Kyiv",
    "D키이우": "Dynamo Kyiv",
    "디나모자": "Dinamo Zagreb",
    "샤흐타르": "Shakhtar Donetsk",
    "빅토플젠": "Viktoria Plzen",
    "믈라다볼": "Mlada Boleslav",
    "바니크오": "Banik Ostrava",
    "장크트갈": "St. Gallen",
    "취리히": "FC Zurich",
    "FC취리히": "FC Zurich",
    "루체른": "Luzern",
    "바치카토": "TSC Backa Topola",
    "TSC바치": "TSC Backa Topola",
    "파르티잔": "Partizan",
    "아포엘": "APOEL",
    "APOEL": "APOEL",
    "아리스리": "Aris Limassol",
    "아리스테": "Aris Thessalonikis",
    "삼록로버": "Shamrock Rovers",
    "샴록로버": "Shamrock Rovers",
    "샴록": "Shamrock Rovers",
    "라르네": "Larne",
    "더뉴세인": "The New Saints",
    "더뉴세인츠": "The New Saints",
    "비킹구르": "Vikingur Reykjavik",
    "브레이다": "Breidablik",
    "FC노아": "FC Noah",
    "노아": "FC Noah",
    "디나모민": "Dinamo Minsk",
    "디나모민스크": "Dinamo Minsk",
    "페트로쿠": "Petrocub",
    "페트로쿠브": "Petrocub",
    "아스타나": "Astana",
    "슈테아우": "FCSB",
    "FCSB": "FCSB",
    "클루지": "CFR 1907 Cluj",
    "CFR클루지": "CFR 1907 Cluj",
    "브뢴비": "Brondby",
    "실케보르": "Silkeborg",
    "비보르": "Viborg",
    "란데르스": "Randers FC",
    "로센보르": "Rosenborg",
    "프레드릭": "Fredrikstad",
    "트롬쇠": "Tromso",
    "사르프스": "Sarpsborg 08",
    "스트룀스": "Stromsgodset",
    "크리스티": "Kristiansund BK",
    "HJK헬싱": "HJK helsinki",
    "일베스": "Ilves",
    "클락스비": "KI Klaksvik",
    "산타콜로": "UE Santa Coloma",
    "비르투스": "Virtus",
    "발카니": "Ballkani",
    "드리타": "Drita",
    "즈린스키": "Zrinjski",
    "리만FC": "Lee Man",
    "이스턴SC": "Eastern",
    "페르시브": "Persib Bandung",
    "무앙통U": "Muangthong United",
    "웨스턴U": "Western United",
    "위컴": "Wycombe",
    "위컴W": "Wycombe",
    "위컴원더": "Wycombe",
    "위컴 원더러스": "Wycombe",
    "김포": "Gimpo FC",
    "화성": "Hwaseong",
    "포항": "Pohang Steelers",
    "울산": "Ulsan Hyundai",
    "전북": "Jeonbuk Motors",
    "제주": "Jeju United",
    "인테르나시오날": "Internacional",
    "SC인테르나시오날": "Internacional",
    "아틀레티코 나시오날": "Atletico Nacional",
    "아틀나시": "Atletico Nacional",
    "클루브 나시오날": "Club Nacional",
    "EC비토리아": "Vitoria",
    "센트럴 코르도바": "Central Cordoba",
    "센트코르": "Central Cordoba",
    "바르셀로나SC": "Barcelona SC",
    "아스널 사란디": "Arsenal Sarandi",
    "아스널 툴라": "Arsenal Tula",
    "리버풀 몬테비데오": "Liverpool Montevideo",
    "에버턴 비냐델마르": "Everton de Vina",
    "비르투스 엔텔라": "Virtus Entella",
    "비르투스 베로나": "Virtus Verona",
    "디나모 브레스트": "Dinamo Brest"
}

MANUAL_TEAM_MAP: Dict[str, str] = {
    "AC밀란": "AC Milan",
    "AC오모니아": "Omonia",
    "AEK아테네": "AEK Athens",
    "AGF오르후스": "Aarhus",
    "AT마드": "Atletico Madrid",
    "A빌라": "Aston Villa",
    "A빌바오": "Athletic Club",
    "BG빠툼유": "BG Pathum United",
    "CSKA소피아": "CSKA Sofia",
    "C삿포로": "Consadole Sapporo",
    "C오사카": "Cerezo Osaka",
    "FC서울": "FC Seoul",
    "FC툰": "FC Thun",
    "FC포르투": "FC Porto",
    "FK츠르베나 즈베즈다": "Crvena Zvezda",
    "GNK디나모 자그레브": "Dinamo Zagreb",
    "G오사카": "Gamba Osaka",
    "KF에그나티아": "Egnatia",
    "NK첼레": "Celje",
    "OFI크레타": "OFI Crete",
    "RC셀타데비고": "Celta Vigo",
    "RSC안더레흐트": "Anderlecht",
    "SK슬로반 브라티슬라바": "Slovan Bratislava",
    "SL벤피카": "Benfica",
    "S알이티": "Al-Ittihad FC",
    "US레체": "Lecce",
    "가시마A": "Kashima Antlers",
    "가시와R": "Kashiwa Reysol",
    "가와사키": "Kawasaki Frontale",
    "갈라타사": "Galatasaray",
    "경남FC": "Gyeongnam FC",
    "교토상가": "Kyoto Sanga",
    "김포FC": "Gimpo FC",
    "꽁안하노": "Cong An Ha Noi",
    "꽁안하노이": "Cong An Ha Noi",
    "나고야G": "Nagoya Grampus",
    "나사프": "Nasaf",
    "남딘FC": "Nam Dinh",
    "네프페르": "Neftchi Fergana",
    "노팅엄 포레스트": "Nottingham Forest",
    "노팅엄F": "Nottingham Forest",
    "뉴캐슬U": "Newcastle",
    "뉴캐제츠": "Newcastle Jets",
    "니스": "Nice",
    "대구FC": "Daegu FC",
    "대전하나": "Daejeon Citizen",
    "도쿄베르": "Tokyo Verdy",
    "드레스덴": "Dynamo Dresden",
    "라이언시": "Lion City Sailors",
    "랏차부리": "Ratchaburi",
    "레알 마드리드": "Real Madrid",
    "레알 베티스": "Real Betis",
    "레알 소시에다드": "Real Sociedad",
    "레알마드": "Real Madrid",
    "레알소시": "Real Sociedad",
    "레인저스": "Rangers",
    "레프스키 소피아": "Levski Sofia",
    "레흐 포즈난": "Lech Poznan",
    "리가FC": "Riga FC",
    "리즈U": "Leeds",
    "릴": "Lille",
    "릴OSC": "Lille",
    "릴레스트룀SK": "Lillestrom",
    "마르세유": "Marseille",
    "마치다": "Machida Zelvia",
    "마치다Z": "Machida Zelvia",
    "맥아서FC": "Macarthur FC",
    "맨체스C": "Manchester City",
    "맨체스U": "Manchester United",
    "맨체스터 시티": "Manchester City",
    "맨체스터 유나이티드": "Manchester United",
    "멜버빅토": "Melbourne Victory",
    "멜버시티": "Melbourne City",
    "모나코": "Monaco",
    "미엘뷔AIF": "Mjallby",
    "미토홀리": "Mito Hollyhock",
    "바르셀로": "Barcelona",
    "바르셀로나": "Barcelona",
    "바이뮌헨": "Bayern Munich",
    "바이에른": "Bayern Munich",
    "바이에른 뮌헨": "Bayern Munich",
    "바젤": "FC Basel 1893",
    "발렌시아CF": "Valencia",
    "방콕유나": "Bangkok United",
    "베이궈안": "Beijing Guoan",
    "베이징궈": "Beijing Guoan",
    "베이징궈안": "Beijing Guoan",
    "벤피카": "Benfica",
    "보되글림": "Bodo/Glimt",
    "보되글림트": "Bodo/Glimt",
    "볼턴W": "Bolton",
    "부리람": "Buriram United",
    "부리람U": "Buriram United",
    "부산아이": "Busan I Park",
    "부천FC": "Bucheon FC 1995",
    "브레스투": "Stade Brestois 29",
    "브레스트": "Stade Brestois 29",
    "브렌트퍼": "Brentford",
    "브리즈번": "Brisbane Roar",
    "비셀고베": "Vissel Kobe",
    "비야레알CF": "Villarreal",
    "비킹FK": "Viking",
    "빅토리아 플젠": "Viktoria Plzen",
    "빌럼II": "Willem II",
    "빌바오": "Athletic Club",
    "빠툼유나": "BG Pathum United",
    "산둥타이": "Shandong Taishan",
    "산둥타이산": "Shandong Taishan",
    "산프히로": "Sanfrecce Hiroshima",
    "상하이선": "Shanghai Shenhua",
    "상하이선화": "Shanghai Shenhua",
    "상하이하이강": "Shanghai Port",
    "상하이하이강FC": "Shanghai Port",
    "상하하이": "Shanghai Port",
    "샤밥알아": "Shabab Al-Ahli Dubai",
    "서울이랜": "Seoul E-Land",
    "선덜랜드": "Sunderland",
    "선전신펑청": "Shenzhen Peng City",
    "선전신펑청FC": "Shenzhen Peng City",
    "성남FC": "Seongnam FC",
    "세르베트": "Servette FC",
    "세비야": "Sevilla",
    "세비야FC": "Sevilla",
    "세파한": "Sepahan FC",
    "센트매리": "Central Coast Mariners",
    "셀타비고": "Celta Vigo",
    "소시에다": "Real Sociedad",
    "수원삼성": "Suwon Samsung",
    "슈투트가": "VfB Stuttgart",
    "스타드 브레스투아29": "Stade Brestois 29",
    "스포르CP": "Sporting CP",
    "스포르팅": "Sporting CP",
    "슬랑오르": "Selangor",
    "시미즈S": "Shimizu S-Pulse",
    "신트 트라위던VV": "Sint-Truiden",
    "아라라트 아르메니아": "Ararat-Armenia",
    "아비후쿠": "Avispa Fukuoka",
    "아탈란타": "Atalanta",
    "아틀랜타 유나이티드FC": "Atlanta United",
    "아틀레티코 마드리드": "Atletico Madrid",
    "아틀레틱 빌바오": "Athletic Club",
    "안산그리": "Ansan Greeners",
    "알가라파": "Al-Gharafa",
    "알나스르": "Al-Nassr",
    "알두하일": "Al-Duhail SC",
    "알비니가": "Albirex Niigata",
    "알사드": "Al-Sadd",
    "알샤말": "Al-Shamal",
    "알아인": "Al-Ain",
    "알아흘리": "Al-Ahli Jeddah",
    "알아흘사": "Al-Ahli Jeddah",
    "알와슬": "Al-Wasl FC",
    "알이티사": "Al-Ittihad FC",
    "알이티하드": "Al-Ittihad FC",
    "알힐랄": "Al-Hilal Saudi FC",
    "애들유나": "Adelaide United",
    "애스턴빌": "Aston Villa",
    "애틀랜타U": "Atlanta United",
    "야기엘로니아 비아위스토크": "Jagiellonia",
    "에스테글": "Esteghlal FC",
    "에스파뇰": "Espanyol",
    "엑셀시오": "Excelsior",
    "엘버스베": "SV Elversberg",
    "영보이스": "BSC Young Boys",
    "오사수나": "Osasuna",
    "오세르": "Auxerre",
    "오클FC": "Auckland FC",
    "올림피아코스": "Olympiakos Piraeus",
    "요코FC": "Yokohama FC",
    "요코FM": "Yokohama F. Marinos",
    "우니베르시타테아 크라이오바": "Universitatea Craiova",
    "우라와R": "Urawa Red Diamonds",
    "우한싼전": "Wuhan Three Towns",
    "울버햄W": "Wolves",
    "울버햄튼": "Wolves",
    "울버햄튼 원더러스": "Wolves",
    "울산 HD": "Ulsan Hyundai",
    "울산HD": "Ulsan Hyundai",
    "울산HDFC": "Ulsan Hyundai",
    "웨스원더": "Western Sydney Wanderers",
    "웰링피닉": "Wellington Phoenix",
    "유벤투스": "Juventus",
    "이베리아1999 트빌리시": "Iberia 1999",
    "인천유나": "Incheon United",
    "인터 마이애미": "Inter Miami",
    "인터 밀란": "Inter",
    "인터밀란": "Inter",
    "인테르": "Inter",
    "입스위치": "Ipswich",
    "저장FC": "Zhejiang FC",
    "전남드래": "Jeonnam Dragons",
    "전북 현대": "Jeonbuk Motors",
    "전북현대": "Jeonbuk Motors",
    "제노아": "Genoa",
    "제프유나": "JEF United Chiba",
    "조호르DT": "Johor Darul Takzim",
    "조호르다": "Johor Darul Takzim",
    "천안시티": "Cheonan City",
    "청두룽청": "Chengdu Rongcheng",
    "충남아산": "Chungnam Asan",
    "충북청주": "Chungbuk Cheongju",
    "카야일로": "Kaya FC",
    "카우노 잘기리스": "Kauno Zalgiris",
    "카이라트 알마티": "Kairat",
    "칼리아리": "Cagliari",
    "코번트리": "Coventry",
    "콜럼버스 크루": "Columbus Crew",
    "퀸즈파크": "QPR",
    "크리스털": "Crystal Palace",
    "클루브 아메리카": "Club America",
    "킷치SC": "Kitchee",
    "타이포FC": "Tai Po",
    "텐진진먼후": "Tianjin Jinmen Tiger",
    "토트넘 홋스퍼": "Tottenham",
    "트라브존스포르": "Trabzonspor",
    "파리 생제르맹": "Paris Saint Germain",
    "파리생제": "Paris Saint Germain",
    "파리생제르맹": "Paris Saint Germain",
    "파흐타코": "Pakhtakor",
    "퍼스글로": "Perth Glory",
    "페네르바체": "Fenerbahce",
    "페렌츠바로시TC": "Ferencvarosi",
    "페르세폴": "Persepolis FC",
    "포르투": "FC Porto",
    "포트FC": "Port FC",
    "포항 스틸러스": "Pohang Steelers",
    "포항스틸": "Pohang Steelers",
    "프라이부": "SC Freiburg",
    "하노이FC": "Ha Noi FC",
    "하노이폴": "Cong An Ha Noi",
    "허난FC": "Henan FC",
    "홀슈킬": "Holstein Kiel",
    "홀슈타인": "Holstein Kiel",
    "화성FC": "Hwaseong"
}

DIRECT_TEAM_INFO: Dict[str, Dict[str, Any]] = {
    "AC몬차": {
        "id": 1579,
        "name": "Monza",
        "logo": "https://media.api-sports.io/football/teams/1579.png"
    },
    "AC밀란": {
        "id": 489,
        "name": "AC Milan",
        "logo": "https://media.api-sports.io/football/teams/489.png"
    },
    "AEK아테": {
        "id": 575,
        "name": "AEK Athens",
        "logo": "https://media.api-sports.io/football/teams/575.png"
    },
    "AS로마": {
        "id": 497,
        "name": "AS Roma",
        "logo": "https://media.api-sports.io/football/teams/497.png"
    },
    "AT마드": {
        "id": 530,
        "name": "Atletico Madrid",
        "logo": "https://media.api-sports.io/football/teams/530.png"
    },
    "A니가타": {
        "id": 311,
        "name": "Albirex Niigata",
        "logo": "https://media.api-sports.io/football/teams/311.png"
    },
    "A빌라": {
        "id": 66,
        "name": "Aston Villa",
        "logo": "https://media.api-sports.io/football/teams/66.png"
    },
    "A빌바오": {
        "id": 531,
        "name": "Athletic Club",
        "logo": "https://media.api-sports.io/football/teams/531.png"
    },
    "BG빠툼유": {
        "id": 2769,
        "name": "BG Pathum United",
        "logo": "https://media.api-sports.io/football/teams/2769.png"
    },
    "B아키타": {
        "id": 4315,
        "name": "Blaublitz Akita",
        "logo": "https://media.api-sports.io/football/teams/4315.png"
    },
    "CF몽레알": {
        "id": 1614,
        "name": "CF Montreal",
        "logo": "https://media.api-sports.io/football/teams/1614.png"
    },
    "C삿포로": {
        "id": 279,
        "name": "Consadole Sapporo",
        "logo": "https://media.api-sports.io/football/teams/279.png"
    },
    "C소피아": {
        "id": 853,
        "name": "CSKA Sofia",
        "logo": "https://media.api-sports.io/football/teams/853.png"
    },
    "C오사카": {
        "id": 291,
        "name": "Cerezo Osaka",
        "logo": "https://media.api-sports.io/football/teams/291.png"
    },
    "DC유나이티드": {
        "id": 1615,
        "name": "DC United",
        "logo": "https://media.api-sports.io/football/teams/1615.png"
    },
    "D자그레": {
        "id": 620,
        "name": "Dinamo Zagreb",
        "logo": "https://media.api-sports.io/football/teams/620.png"
    },
    "FC 서울": {
        "id": 2766,
        "name": "FC Seoul",
        "logo": "https://media.api-sports.io/football/teams/2766.png"
    },
    "FC 안양": {
        "id": 2748,
        "name": "FC Anyang",
        "logo": "https://media.api-sports.io/football/teams/2748.png"
    },
    "FC댈러스": {
        "id": 1597,
        "name": "FC Dallas",
        "logo": "https://media.api-sports.io/football/teams/1597.png"
    },
    "FC도쿄": {
        "id": 292,
        "name": "FC Tokyo",
        "logo": "https://media.api-sports.io/football/teams/292.png"
    },
    "FC서울": {
        "id": 2766,
        "name": "FC Seoul",
        "logo": "https://media.api-sports.io/football/teams/2766.png"
    },
    "FC신시내": {
        "id": 2242,
        "name": "FC Cincinnati",
        "logo": "https://media.api-sports.io/football/teams/2242.png"
    },
    "FC안양": {
        "id": 2748,
        "name": "FC Anyang",
        "logo": "https://media.api-sports.io/football/teams/2748.png"
    },
    "FC툰": {
        "id": 1012,
        "name": "FC Thun",
        "logo": "https://media.api-sports.io/football/teams/1012.png"
    },
    "F시타르": {
        "id": 205,
        "name": "Fortuna Sittard",
        "logo": "https://media.api-sports.io/football/teams/205.png"
    },
    "G오사카": {
        "id": 293,
        "name": "Gamba Osaka",
        "logo": "https://media.api-sports.io/football/teams/293.png"
    },
    "H베르셰": {
        "id": 563,
        "name": "Hapoel Beer Sheva",
        "logo": "https://media.api-sports.io/football/teams/563.png"
    },
    "J알파이": {
        "id": 4531,
        "name": "Al Faisaly",
        "logo": "https://media.api-sports.io/football/teams/4531.png"
    },
    "J이와타": {
        "id": 280,
        "name": "Jubilo Iwata",
        "logo": "https://media.api-sports.io/football/teams/280.png"
    },
    "KAA헨트": {
        "id": 631,
        "name": "Gent",
        "logo": "https://media.api-sports.io/football/teams/631.png"
    },
    "KuPS쿠오": {
        "id": 1165,
        "name": "KuPS",
        "logo": "https://media.api-sports.io/football/teams/1165.png"
    },
    "K도야마": {
        "id": 4322,
        "name": "Kataller Toyama",
        "logo": "https://media.api-sports.io/football/teams/4322.png"
    },
    "LA 갤럭시": {
        "id": 1605,
        "name": "LA Galaxy",
        "logo": "https://media.api-sports.io/football/teams/1605.png"
    },
    "LAFC": {
        "id": 1616,
        "name": "Los Angeles FC",
        "logo": "https://media.api-sports.io/football/teams/1616.png"
    },
    "LASK": {
        "id": 1026,
        "name": "LASK Linz",
        "logo": "https://media.api-sports.io/football/teams/1026.png"
    },
    "L소피아": {
        "id": 646,
        "name": "Levski Sofia",
        "logo": "https://media.api-sports.io/football/teams/646.png"
    },
    "L포즈난": {
        "id": 347,
        "name": "Lech Poznan",
        "logo": "https://media.api-sports.io/football/teams/347.png"
    },
    "NK첼레": {
        "id": 4360,
        "name": "Celje",
        "logo": "https://media.api-sports.io/football/teams/4360.png"
    },
    "OFI크레": {
        "id": 1124,
        "name": "OFI",
        "logo": "https://media.api-sports.io/football/teams/1124.png"
    },
    "O알나흐": {
        "id": 5327,
        "name": "Al-Nahda",
        "logo": "https://media.api-sports.io/football/teams/5327.png"
    },
    "PSG": {
        "id": 85,
        "name": "Paris Saint Germain",
        "logo": "https://media.api-sports.io/football/teams/85.png"
    },
    "PSV": {
        "id": 197,
        "name": "PSV Eindhoven",
        "logo": "https://media.api-sports.io/football/teams/197.png"
    },
    "RC랑스": {
        "id": 116,
        "name": "Lens",
        "logo": "https://media.api-sports.io/football/teams/116.png"
    },
    "RC스트라": {
        "id": 95,
        "name": "Strasbourg",
        "logo": "https://media.api-sports.io/football/teams/95.png"
    },
    "SE파우메": {
        "id": 121,
        "name": "Palmeiras",
        "logo": "https://media.api-sports.io/football/teams/121.png"
    },
    "SH도네츠": {
        "id": 550,
        "name": "Shakhtar Donetsk",
        "logo": "https://media.api-sports.io/football/teams/550.png"
    },
    "SK브란": {
        "id": 319,
        "name": "Brann",
        "logo": "https://media.api-sports.io/football/teams/319.png"
    },
    "SL벤피카": {
        "id": 211,
        "name": "Benfica",
        "logo": "https://media.api-sports.io/football/teams/211.png"
    },
    "S그라츠": {
        "id": 637,
        "name": "Sturm Graz",
        "logo": "https://media.api-sports.io/football/teams/637.png"
    },
    "S알이티": {
        "id": 2938,
        "name": "Al-Ittihad FC",
        "logo": "https://media.api-sports.io/football/teams/2938.png"
    },
    "US레체": {
        "id": 867,
        "name": "Lecce",
        "logo": "https://media.api-sports.io/football/teams/867.png"
    },
    "U베를린": {
        "id": 182,
        "name": "Union Berlin",
        "logo": "https://media.api-sports.io/football/teams/182.png"
    },
    "U알와흐": {
        "id": 2875,
        "name": "Al Wahda FC",
        "logo": "https://media.api-sports.io/football/teams/2875.png"
    },
    "U알자지": {
        "id": 2871,
        "name": "Al-Jazira",
        "logo": "https://media.api-sports.io/football/teams/2871.png"
    },
    "U크라이": {
        "id": 632,
        "name": "Universitatea Craiova",
        "logo": "https://media.api-sports.io/football/teams/632.png"
    },
    "V고후": {
        "id": 308,
        "name": "Ventforet Kofu",
        "logo": "https://media.api-sports.io/football/teams/308.png"
    },
    "V바렌나": {
        "id": 285,
        "name": "V-varen Nagasaki",
        "logo": "https://media.api-sports.io/football/teams/285.png"
    },
    "V센다이": {
        "id": 286,
        "name": "Vegalta Sendai",
        "logo": "https://media.api-sports.io/football/teams/286.png"
    },
    "가시마A": {
        "id": 290,
        "name": "Kashima",
        "logo": "https://media.api-sports.io/football/teams/290.png"
    },
    "가시와R": {
        "id": 281,
        "name": "Kashiwa Reysol",
        "logo": "https://media.api-sports.io/football/teams/281.png"
    },
    "가와사키": {
        "id": 294,
        "name": "Kawasaki Frontale",
        "logo": "https://media.api-sports.io/football/teams/294.png"
    },
    "갈라타사라이": {
        "id": 645,
        "name": "Galatasaray",
        "logo": "https://media.api-sports.io/football/teams/645.png"
    },
    "강원FC": {
        "id": 2746,
        "name": "Gangwon FC",
        "logo": "https://media.api-sports.io/football/teams/2746.png"
    },
    "경남FC": {
        "id": 2751,
        "name": "Gyeongnam FC",
        "logo": "https://media.api-sports.io/football/teams/2751.png"
    },
    "고어헤드": {
        "id": 410,
        "name": "GO Ahead Eagles",
        "logo": "https://media.api-sports.io/football/teams/410.png"
    },
    "골고하르": {
        "id": 2714,
        "name": "Gol Gohar",
        "logo": "https://media.api-sports.io/football/teams/2714.png"
    },
    "광주FC": {
        "id": 2759,
        "name": "Gwangju FC",
        "logo": "https://media.api-sports.io/football/teams/2759.png"
    },
    "교토상가": {
        "id": 302,
        "name": "Kyoto Sanga",
        "logo": "https://media.api-sports.io/football/teams/302.png"
    },
    "김천상무": {
        "id": 2768,
        "name": "Gimcheon Sangmu FC",
        "logo": "https://media.api-sports.io/football/teams/2768.png"
    },
    "김천상무 프로축구단": {
        "id": 2768,
        "name": "Gimcheon Sangmu FC",
        "logo": "https://media.api-sports.io/football/teams/2768.png"
    },
    "김포FC": {
        "id": 10453,
        "name": "Gimpo FC",
        "logo": "https://www.kleague.com/assets/images/emblem/emblem_K36%403x.png"
    },
    "김해FC": {
        "id": 7076,
        "name": "Gimhae City",
        "logo": "https://media.api-sports.io/football/teams/7076.png"
    },
    "나고야G": {
        "id": 288,
        "name": "Nagoya Grampus",
        "logo": "https://media.api-sports.io/football/teams/288.png"
    },
    "나사프": {
        "id": 2257,
        "name": "Nasaf",
        "logo": "https://media.api-sports.io/football/teams/2257.png"
    },
    "나폴리": {
        "id": 492,
        "name": "Napoli",
        "logo": "https://media.api-sports.io/football/teams/492.png"
    },
    "내슈빌SC": {
        "id": 9569,
        "name": "Nashville SC",
        "logo": "https://media.api-sports.io/football/teams/9569.png"
    },
    "네이메헌": {
        "id": 413,
        "name": "NEC Nijmegen",
        "logo": "https://media.api-sports.io/football/teams/413.png"
    },
    "노르셸란": {
        "id": 398,
        "name": "FC Nordsjaelland",
        "logo": "https://media.api-sports.io/football/teams/398.png"
    },
    "노리치C": {
        "id": 71,
        "name": "Norwich",
        "logo": "https://media.api-sports.io/football/teams/71.png"
    },
    "노팅엄F": {
        "id": 65,
        "name": "Nottingham Forest",
        "logo": "https://media.api-sports.io/football/teams/65.png"
    },
    "뉴욕 레드불스": {
        "id": 1602,
        "name": "New York Red Bulls",
        "logo": "https://media.api-sports.io/football/teams/1602.png"
    },
    "뉴욕 시티FC": {
        "id": 1604,
        "name": "New York City FC",
        "logo": "https://media.api-sports.io/football/teams/1604.png"
    },
    "뉴잉레벌": {
        "id": 1609,
        "name": "New England Revolution",
        "logo": "https://media.api-sports.io/football/teams/1609.png"
    },
    "뉴캐슬U": {
        "id": 34,
        "name": "Newcastle",
        "logo": "https://media.api-sports.io/football/teams/34.png"
    },
    "뉴캐제츠": {
        "id": 946,
        "name": "Newcastle Jets",
        "logo": "https://media.api-sports.io/football/teams/946.png"
    },
    "니스": {
        "id": 84,
        "name": "Nice",
        "logo": "https://media.api-sports.io/football/teams/84.png"
    },
    "대구FC": {
        "id": 2747,
        "name": "Daegu FC",
        "logo": "https://media.api-sports.io/football/teams/2747.png"
    },
    "대전 하나시티즌": {
        "id": 2750,
        "name": "Daejeon Citizen",
        "logo": "https://media.api-sports.io/football/teams/2750.png"
    },
    "대전하나": {
        "id": 2750,
        "name": "Daejeon Citizen",
        "logo": "https://media.api-sports.io/football/teams/2750.png"
    },
    "더비카운": {
        "id": 69,
        "name": "Derby",
        "logo": "https://media.api-sports.io/football/teams/69.png"
    },
    "데포아코": {
        "id": 544,
        "name": "Deportivo La Coruna",
        "logo": "https://media.api-sports.io/football/teams/544.png"
    },
    "덴하흐": {
        "id": 198,
        "name": "ADO Den Haag",
        "logo": "https://media.api-sports.io/football/teams/198.png"
    },
    "도르트문": {
        "id": 165,
        "name": "Borussia Dortmund",
        "logo": "https://media.api-sports.io/football/teams/165.png"
    },
    "도쿄베르": {
        "id": 306,
        "name": "Tokyo Verdy",
        "logo": "https://media.api-sports.io/football/teams/306.png"
    },
    "도쿠시마": {
        "id": 299,
        "name": "Tokushima Vortis",
        "logo": "https://media.api-sports.io/football/teams/299.png"
    },
    "라싱산탄": {
        "id": 4665,
        "name": "Racing Santander",
        "logo": "https://media.api-sports.io/football/teams/4665.png"
    },
    "라요바예": {
        "id": 728,
        "name": "Rayo Vallecano",
        "logo": "https://media.api-sports.io/football/teams/728.png"
    },
    "라이프치": {
        "id": 173,
        "name": "RB Leipzig",
        "logo": "https://media.api-sports.io/football/teams/173.png"
    },
    "라치오": {
        "id": 487,
        "name": "Lazio",
        "logo": "https://media.api-sports.io/football/teams/487.png"
    },
    "레반테": {
        "id": 539,
        "name": "Levante",
        "logo": "https://media.api-sports.io/football/teams/539.png"
    },
    "레버쿠젠": {
        "id": 168,
        "name": "Bayer Leverkusen",
        "logo": "https://media.api-sports.io/football/teams/168.png"
    },
    "레알마드": {
        "id": 541,
        "name": "Real Madrid",
        "logo": "https://media.api-sports.io/football/teams/541.png"
    },
    "레알소시": {
        "id": 548,
        "name": "Real Sociedad",
        "logo": "https://media.api-sports.io/football/teams/548.png"
    },
    "레알솔트": {
        "id": 1606,
        "name": "Real Salt Lake",
        "logo": "https://media.api-sports.io/football/teams/1606.png"
    },
    "레인저스": {
        "id": 257,
        "name": "Rangers",
        "logo": "https://media.api-sports.io/football/teams/257.png"
    },
    "렉섬": {
        "id": 1837,
        "name": "Wrexham",
        "logo": "https://media.api-sports.io/football/teams/1837.png"
    },
    "로리앙": {
        "id": 97,
        "name": "Lorient",
        "logo": "https://media.api-sports.io/football/teams/97.png"
    },
    "로마": {
        "id": 497,
        "name": "Roma",
        "logo": "https://media.api-sports.io/football/teams/497.png"
    },
    "루가노": {
        "id": 606,
        "name": "FC Lugano",
        "logo": "https://media.api-sports.io/football/teams/606.png"
    },
    "르아브르": {
        "id": 111,
        "name": "Le Havre",
        "logo": "https://media.api-sports.io/football/teams/111.png"
    },
    "리버풀": {
        "id": 40,
        "name": "Liverpool",
        "logo": "https://media.api-sports.io/football/teams/40.png"
    },
    "리옹": {
        "id": 80,
        "name": "Lyon",
        "logo": "https://media.api-sports.io/football/teams/80.png"
    },
    "리즈U": {
        "id": 63,
        "name": "Leeds",
        "logo": "https://media.api-sports.io/football/teams/63.png"
    },
    "릴": {
        "id": 79,
        "name": "Lille",
        "logo": "https://media.api-sports.io/football/teams/79.png"
    },
    "릴OSC": {
        "id": 79,
        "name": "Lille",
        "logo": "https://media.api-sports.io/football/teams/79.png"
    },
    "릴레스트": {
        "id": 321,
        "name": "Lillestrom",
        "logo": "https://media.api-sports.io/football/teams/321.png"
    },
    "링컨레드": {
        "id": 667,
        "name": "Lincoln Red Imps FC",
        "logo": "https://media.api-sports.io/football/teams/667.png"
    },
    "마르세유": {
        "id": 81,
        "name": "Marseille",
        "logo": "https://media.api-sports.io/football/teams/81.png"
    },
    "마인츠05": {
        "id": 164,
        "name": "FSV Mainz 05",
        "logo": "https://media.api-sports.io/football/teams/164.png"
    },
    "마치다Z": {
        "id": 303,
        "name": "Machida Zelvia",
        "logo": "https://media.api-sports.io/football/teams/303.png"
    },
    "말라가": {
        "id": 535,
        "name": "Malaga",
        "logo": "https://media.api-sports.io/football/teams/535.png"
    },
    "맥아서FC": {
        "id": 15550,
        "name": "Macarthur",
        "logo": "https://media.api-sports.io/football/teams/15550.png"
    },
    "맨체스C": {
        "id": 50,
        "name": "Manchester City",
        "logo": "https://media.api-sports.io/football/teams/50.png"
    },
    "맨체스U": {
        "id": 33,
        "name": "Manchester United",
        "logo": "https://media.api-sports.io/football/teams/33.png"
    },
    "멜버빅토": {
        "id": 944,
        "name": "Melbourne Victory",
        "logo": "https://media.api-sports.io/football/teams/944.png"
    },
    "멜버시티": {
        "id": 945,
        "name": "Melbourne City",
        "logo": "https://media.api-sports.io/football/teams/945.png"
    },
    "모나코": {
        "id": 91,
        "name": "Monaco",
        "logo": "https://media.api-sports.io/football/teams/91.png"
    },
    "묀헨글라": {
        "id": 163,
        "name": "Borussia Mönchengladbach",
        "logo": "https://media.api-sports.io/football/teams/163.png"
    },
    "무하라크": {
        "id": 5488,
        "name": "Muharraq",
        "logo": "https://media.api-sports.io/football/teams/5488.png"
    },
    "미네소타 유나이티드FC": {
        "id": 1612,
        "name": "Minnesota United",
        "logo": "https://media.api-sports.io/football/teams/1612.png"
    },
    "미들즈브": {
        "id": 70,
        "name": "Middlesbrough",
        "logo": "https://media.api-sports.io/football/teams/70.png"
    },
    "미야자키": {
        "id": 10409,
        "name": "Tegevajaro Miyazaki",
        "logo": "https://media.api-sports.io/football/teams/10409.png"
    },
    "미엘뷔": {
        "id": 2240,
        "name": "Mjallby AIF",
        "logo": "https://media.api-sports.io/football/teams/2240.png"
    },
    "미토홀리": {
        "id": 305,
        "name": "Mito Hollyhock",
        "logo": "https://media.api-sports.io/football/teams/305.png"
    },
    "미트윌란": {
        "id": 397,
        "name": "FC Midtjylland",
        "logo": "https://media.api-sports.io/football/teams/397.png"
    },
    "밀월": {
        "id": 58,
        "name": "Millwall",
        "logo": "https://media.api-sports.io/football/teams/58.png"
    },
    "바르셀로": {
        "id": 529,
        "name": "Barcelona",
        "logo": "https://media.api-sports.io/football/teams/529.png"
    },
    "바이뮌헨": {
        "id": 157,
        "name": "Bayern München",
        "logo": "https://media.api-sports.io/football/teams/157.png"
    },
    "바이에른": {
        "id": 157,
        "name": "Bayern Munich",
        "logo": "https://media.api-sports.io/football/teams/157.png"
    },
    "바젤": {
        "id": 551,
        "name": "FC Basel 1893",
        "logo": "https://media.api-sports.io/football/teams/551.png"
    },
    "발렌시아": {
        "id": 532,
        "name": "Valencia",
        "logo": "https://media.api-sports.io/football/teams/532.png"
    },
    "밴쿠화이": {
        "id": 1603,
        "name": "Vancouver Whitecaps",
        "logo": "https://media.api-sports.io/football/teams/1603.png"
    },
    "버밍엄C": {
        "id": 54,
        "name": "Birmingham",
        "logo": "https://media.api-sports.io/football/teams/54.png"
    },
    "번리": {
        "id": 44,
        "name": "Burnley",
        "logo": "https://media.api-sports.io/football/teams/44.png"
    },
    "베네치아": {
        "id": 517,
        "name": "Venezia",
        "logo": "https://media.api-sports.io/football/teams/517.png"
    },
    "베식타시": {
        "id": 549,
        "name": "Beşiktaş",
        "logo": "https://media.api-sports.io/football/teams/549.png"
    },
    "베이징궈": {
        "id": 830,
        "name": "Beijing Guoan",
        "logo": "https://media.api-sports.io/football/teams/830.png"
    },
    "베티스": {
        "id": 543,
        "name": "Real Betis",
        "logo": "https://media.api-sports.io/football/teams/543.png"
    },
    "벤피카": {
        "id": 211,
        "name": "Benfica",
        "logo": "https://media.api-sports.io/football/teams/211.png"
    },
    "보되글림": {
        "id": 327,
        "name": "Bodo/Glimt",
        "logo": "https://media.api-sports.io/football/teams/327.png"
    },
    "보라츠바": {
        "id": 3364,
        "name": "Borac Banja Luka",
        "logo": "https://media.api-sports.io/football/teams/3364.png"
    },
    "본머스": {
        "id": 35,
        "name": "Bournemouth",
        "logo": "https://media.api-sports.io/football/teams/35.png"
    },
    "볼로냐": {
        "id": 500,
        "name": "Bologna",
        "logo": "https://media.api-sports.io/football/teams/500.png"
    },
    "볼턴W": {
        "id": 68,
        "name": "Bolton",
        "logo": "https://media.api-sports.io/football/teams/68.png"
    },
    "부리람": {
        "id": 2778,
        "name": "Buriram United",
        "logo": "https://media.api-sports.io/football/teams/2778.png"
    },
    "부산 아이파크": {
        "id": 2752,
        "name": "Busan I Park",
        "logo": "https://media.api-sports.io/football/teams/2752.png"
    },
    "부산아이": {
        "id": 2752,
        "name": "Busan I Park",
        "logo": "https://media.api-sports.io/football/teams/2752.png"
    },
    "부천FC": {
        "id": 2745,
        "name": "Bucheon FC 1995",
        "logo": "https://media.api-sports.io/football/teams/2745.png"
    },
    "부천FC 1995": {
        "id": 2745,
        "name": "Bucheon FC 1995",
        "logo": "https://media.api-sports.io/football/teams/2745.png"
    },
    "브라가": {
        "id": 217,
        "name": "SC Braga",
        "logo": "https://media.api-sports.io/football/teams/217.png"
    },
    "브라이턴": {
        "id": 51,
        "name": "Brighton",
        "logo": "https://media.api-sports.io/football/teams/51.png"
    },
    "브레멘": {
        "id": 162,
        "name": "Werder Bremen",
        "logo": "https://media.api-sports.io/football/teams/162.png"
    },
    "브레스투": {
        "id": 106,
        "name": "Stade Brestois 29",
        "logo": "https://media.api-sports.io/football/teams/106.png"
    },
    "브레스트": {
        "id": 106,
        "name": "Stade Brestois 29",
        "logo": "https://media.api-sports.io/football/teams/106.png"
    },
    "브렌트퍼": {
        "id": 55,
        "name": "Brentford",
        "logo": "https://media.api-sports.io/football/teams/55.png"
    },
    "브리스C": {
        "id": 56,
        "name": "Bristol City",
        "logo": "https://media.api-sports.io/football/teams/56.png"
    },
    "브리즈번": {
        "id": 941,
        "name": "Brisbane Roar",
        "logo": "https://media.api-sports.io/football/teams/941.png"
    },
    "블랙번R": {
        "id": 67,
        "name": "Blackburn",
        "logo": "https://media.api-sports.io/football/teams/67.png"
    },
    "비셀고베": {
        "id": 289,
        "name": "Vissel Kobe",
        "logo": "https://media.api-sports.io/football/teams/289.png"
    },
    "비야레알": {
        "id": 533,
        "name": "Villarreal",
        "logo": "https://media.api-sports.io/football/teams/533.png"
    },
    "비킹FK": {
        "id": 759,
        "name": "Viking",
        "logo": "https://media.api-sports.io/football/teams/759.png"
    },
    "빌럼II": {
        "id": 195,
        "name": "Willem II",
        "logo": "https://media.api-sports.io/football/teams/195.png"
    },
    "사간도스": {
        "id": 295,
        "name": "Sagan Tosu",
        "logo": "https://media.api-sports.io/football/teams/295.png"
    },
    "사바FK": {
        "id": 13976,
        "name": "Sabah FA",
        "logo": "https://media.api-sports.io/football/teams/13976.png"
    },
    "사수올로": {
        "id": 488,
        "name": "Sassuolo",
        "logo": "https://media.api-sports.io/football/teams/488.png"
    },
    "사우샘프": {
        "id": 41,
        "name": "Southampton",
        "logo": "https://media.api-sports.io/football/teams/41.png"
    },
    "산둥타이": {
        "id": 836,
        "name": "Shandong Taishan",
        "logo": "https://media.api-sports.io/football/teams/836.png"
    },
    "산프히로": {
        "id": 282,
        "name": "Sanfrecce Hiroshima",
        "logo": "https://media.api-sports.io/football/teams/282.png"
    },
    "상하선화": {
        "id": 833,
        "name": "Shanghai Shenhua",
        "logo": "https://media.api-sports.io/football/teams/833.png"
    },
    "상하하이": {
        "id": 842,
        "name": "Shanghai Port",
        "logo": "https://media.api-sports.io/football/teams/842.png"
    },
    "새너어스": {
        "id": 1596,
        "name": "San Jose Earthquakes",
        "logo": "https://media.api-sports.io/football/teams/1596.png"
    },
    "샬럿FC": {
        "id": 22510,
        "name": "Charlotte",
        "logo": "https://media.api-sports.io/football/teams/22510.png"
    },
    "샬케04": {
        "id": 174,
        "name": "FC Schalke 04",
        "logo": "https://media.api-sports.io/football/teams/174.png"
    },
    "서울 이랜드": {
        "id": 2749,
        "name": "Seoul E-Land FC",
        "logo": "https://media.api-sports.io/football/teams/2749.png"
    },
    "서울FC": {
        "id": 2766,
        "name": "FC Seoul",
        "logo": "https://media.api-sports.io/football/teams/2766.png"
    },
    "서울이랜": {
        "id": 2749,
        "name": "Seoul E-Land FC",
        "logo": "https://media.api-sports.io/football/teams/2749.png"
    },
    "서울이랜드": {
        "id": 2749,
        "name": "Seoul E-Land FC",
        "logo": "https://media.api-sports.io/football/teams/2749.png"
    },
    "선덜랜드": {
        "id": 746,
        "name": "Sunderland",
        "logo": "https://media.api-sports.io/football/teams/746.png"
    },
    "성남FC": {
        "id": 2757,
        "name": "Seongnam FC",
        "logo": "https://media.api-sports.io/football/teams/2757.png"
    },
    "세르베트": {
        "id": 2184,
        "name": "Servette FC",
        "logo": "https://media.api-sports.io/football/teams/2184.png"
    },
    "세비야": {
        "id": 536,
        "name": "Sevilla",
        "logo": "https://media.api-sports.io/football/teams/536.png"
    },
    "세인시티": {
        "id": 20787,
        "name": "St. Louis City",
        "logo": "https://media.api-sports.io/football/teams/20787.png"
    },
    "센트매리": {
        "id": 942,
        "name": "Central Coast Mariners",
        "logo": "https://media.api-sports.io/football/teams/942.png"
    },
    "셀타비고": {
        "id": 538,
        "name": "Celta Vigo",
        "logo": "https://media.api-sports.io/football/teams/538.png"
    },
    "셀틱": {
        "id": 247,
        "name": "Celtic",
        "logo": "https://media.api-sports.io/football/teams/247.png"
    },
    "셰필드U": {
        "id": 62,
        "name": "Sheffield Utd",
        "logo": "https://media.api-sports.io/football/teams/62.png"
    },
    "소시에다": {
        "id": 548,
        "name": "Real Sociedad",
        "logo": "https://media.api-sports.io/football/teams/548.png"
    },
    "쇼난벨마": {
        "id": 284,
        "name": "Shonan Bellmare",
        "logo": "https://media.api-sports.io/football/teams/284.png"
    },
    "수원 삼성블루윙즈": {
        "id": 2765,
        "name": "Suwon Bluewings",
        "logo": "https://media.api-sports.io/football/teams/2765.png"
    },
    "수원FC": {
        "id": 2756,
        "name": "Suwon City FC",
        "logo": "https://media.api-sports.io/football/teams/2756.png"
    },
    "수원삼성": {
        "id": 2765,
        "name": "Suwon Bluewings",
        "logo": "https://media.api-sports.io/football/teams/2765.png"
    },
    "슈투트가": {
        "id": 172,
        "name": "VfB Stuttgart",
        "logo": "https://media.api-sports.io/football/teams/172.png"
    },
    "스완지C": {
        "id": 76,
        "name": "Swansea",
        "logo": "https://media.api-sports.io/football/teams/76.png"
    },
    "스타드렌": {
        "id": 94,
        "name": "Rennes",
        "logo": "https://media.api-sports.io/football/teams/94.png"
    },
    "스토크C": {
        "id": 75,
        "name": "Stoke City",
        "logo": "https://media.api-sports.io/football/teams/75.png"
    },
    "스파로테": {
        "id": 426,
        "name": "Sparta Rotterdam",
        "logo": "https://media.api-sports.io/football/teams/426.png"
    },
    "스파프라": {
        "id": 628,
        "name": "Sparta Praha",
        "logo": "https://media.api-sports.io/football/teams/628.png"
    },
    "스포르CP": {
        "id": 228,
        "name": "Sporting CP",
        "logo": "https://media.api-sports.io/football/teams/228.png"
    },
    "스포르팅": {
        "id": 228,
        "name": "Sporting CP",
        "logo": "https://media.api-sports.io/football/teams/228.png"
    },
    "스포팅 캔자스시티": {
        "id": 1611,
        "name": "Sporting Kansas City",
        "logo": "https://media.api-sports.io/football/teams/1611.png"
    },
    "슬라프라": {
        "id": 560,
        "name": "Slavia Praha",
        "logo": "https://media.api-sports.io/football/teams/560.png"
    },
    "슬로반브": {
        "id": 656,
        "name": "Slovan Bratislava",
        "logo": "https://media.api-sports.io/football/teams/656.png"
    },
    "시드니FC": {
        "id": 943,
        "name": "Sydney FC",
        "logo": "https://media.api-sports.io/football/teams/943.png"
    },
    "시미즈S": {
        "id": 283,
        "name": "Shimizu S-pulse",
        "logo": "https://media.api-sports.io/football/teams/283.png"
    },
    "시애사운": {
        "id": 1595,
        "name": "Seattle Sounders",
        "logo": "https://media.api-sports.io/football/teams/1595.png"
    },
    "시카고 파이어FC": {
        "id": 1607,
        "name": "Chicago Fire",
        "logo": "https://media.api-sports.io/football/teams/1607.png"
    },
    "신트트라": {
        "id": 735,
        "name": "St. Truiden",
        "logo": "https://media.api-sports.io/football/teams/735.png"
    },
    "아라라트": {
        "id": 3683,
        "name": "Ararat-Armenia",
        "logo": "https://media.api-sports.io/football/teams/3683.png"
    },
    "아르카다": {
        "id": 21232,
        "name": "Arkadag",
        "logo": "https://media.api-sports.io/football/teams/21232.png"
    },
    "아스널": {
        "id": 42,
        "name": "Arsenal",
        "logo": "https://media.api-sports.io/football/teams/42.png"
    },
    "아약스": {
        "id": 194,
        "name": "Ajax",
        "logo": "https://media.api-sports.io/football/teams/194.png"
    },
    "아우크스": {
        "id": 170,
        "name": "FC Augsburg",
        "logo": "https://media.api-sports.io/football/teams/170.png"
    },
    "아탈란타": {
        "id": 499,
        "name": "Atalanta",
        "logo": "https://media.api-sports.io/football/teams/499.png"
    },
    "안더레흐": {
        "id": 554,
        "name": "Anderlecht",
        "logo": "https://media.api-sports.io/football/teams/554.png"
    },
    "안산 그리너스": {
        "id": 2989,
        "name": "Ansan Greeners",
        "logo": "https://media.api-sports.io/football/teams/2989.png"
    },
    "안산그리": {
        "id": 2989,
        "name": "Ansan Greeners",
        "logo": "https://media.api-sports.io/football/teams/2989.png"
    },
    "알가라파": {
        "id": 2899,
        "name": "Al-Gharafa",
        "logo": "https://media.api-sports.io/football/teams/2899.png"
    },
    "알나스르": {
        "id": 2939,
        "name": "Al-Nassr",
        "logo": "https://media.api-sports.io/football/teams/2939.png"
    },
    "알두하일": {
        "id": 2896,
        "name": "Al-Duhail SC",
        "logo": "https://media.api-sports.io/football/teams/2896.png"
    },
    "알라베스": {
        "id": 542,
        "name": "Alaves",
        "logo": "https://media.api-sports.io/football/teams/542.png"
    },
    "알라이얀": {
        "id": 2897,
        "name": "Al-Rayyan SC",
        "logo": "https://media.api-sports.io/football/teams/2897.png"
    },
    "알사드": {
        "id": 2895,
        "name": "Al-Sadd",
        "logo": "https://media.api-sports.io/football/teams/2895.png"
    },
    "알아인": {
        "id": 2866,
        "name": "Al-Ain",
        "logo": "https://media.api-sports.io/football/teams/2866.png"
    },
    "알아흘사": {
        "id": 2934,
        "name": "Al-Ahli Jeddah",
        "logo": "https://media.api-sports.io/football/teams/2934.png"
    },
    "알와슬": {
        "id": 2874,
        "name": "Al-Wasl FC",
        "logo": "https://media.api-sports.io/football/teams/2874.png"
    },
    "알이티사": {
        "id": 2938,
        "name": "Al-Ittihad FC",
        "logo": "https://media.api-sports.io/football/teams/2938.png"
    },
    "알크마르": {
        "id": 201,
        "name": "AZ Alkmaar",
        "logo": "https://media.api-sports.io/football/teams/201.png"
    },
    "알타아원": {
        "id": 2936,
        "name": "Al Taawon",
        "logo": "https://media.api-sports.io/football/teams/2936.png"
    },
    "알힐랄": {
        "id": 2932,
        "name": "Al-Hilal Saudi FC",
        "logo": "https://media.api-sports.io/football/teams/2932.png"
    },
    "앙제SCO": {
        "id": 77,
        "name": "Angers",
        "logo": "https://media.api-sports.io/football/teams/77.png"
    },
    "애들유나": {
        "id": 948,
        "name": "Adelaide United",
        "logo": "https://media.api-sports.io/football/teams/948.png"
    },
    "애틀랜타 유나이티드FC": {
        "id": 1608,
        "name": "Atlanta United",
        "logo": "https://media.api-sports.io/football/teams/1608.png"
    },
    "야기엘로": {
        "id": 336,
        "name": "Jagiellonia",
        "logo": "https://media.api-sports.io/football/teams/336.png"
    },
    "야마가타": {
        "id": 312,
        "name": "Montedio Yamagata",
        "logo": "https://media.api-sports.io/football/teams/312.png"
    },
    "야블로네": {
        "id": 1122,
        "name": "FK Jablonec",
        "logo": "https://media.api-sports.io/football/teams/1122.png"
    },
    "에그나티": {
        "id": 3327,
        "name": "Egnatia Rrogozhinë",
        "logo": "https://media.api-sports.io/football/teams/3327.png"
    },
    "에버턴": {
        "id": 45,
        "name": "Everton",
        "logo": "https://media.api-sports.io/football/teams/45.png"
    },
    "에스라플": {
        "id": 450,
        "name": "Estudiantes L.P.",
        "logo": "https://media.api-sports.io/football/teams/450.png"
    },
    "에스칼데": {
        "id": 3342,
        "name": "Inter Club d'Escaldes",
        "logo": "https://media.api-sports.io/football/teams/3342.png"
    },
    "에스테글": {
        "id": 2733,
        "name": "Esteghlal FC",
        "logo": "https://media.api-sports.io/football/teams/2733.png"
    },
    "에스파뇰": {
        "id": 540,
        "name": "Espanyol",
        "logo": "https://media.api-sports.io/football/teams/540.png"
    },
    "엑셀시오": {
        "id": 196,
        "name": "Excelsior",
        "logo": "https://media.api-sports.io/football/teams/196.png"
    },
    "엘버스베": {
        "id": 1660,
        "name": "SV Elversberg",
        "logo": "https://media.api-sports.io/football/teams/1660.png"
    },
    "엘체": {
        "id": 797,
        "name": "Elche",
        "logo": "https://media.api-sports.io/football/teams/797.png"
    },
    "영보이스": {
        "id": 565,
        "name": "BSC Young Boys",
        "logo": "https://media.api-sports.io/football/teams/565.png"
    },
    "오르후스": {
        "id": 406,
        "name": "Aarhus",
        "logo": "https://media.api-sports.io/football/teams/406.png"
    },
    "오모니아": {
        "id": 3402,
        "name": "Omonia Nicosia",
        "logo": "https://media.api-sports.io/football/teams/3402.png"
    },
    "오사수나": {
        "id": 727,
        "name": "Osasuna",
        "logo": "https://media.api-sports.io/football/teams/727.png"
    },
    "오세르": {
        "id": 108,
        "name": "Auxerre",
        "logo": "https://media.api-sports.io/football/teams/108.png"
    },
    "오스틴FC": {
        "id": 16489,
        "name": "Austin",
        "logo": "https://media.api-sports.io/football/teams/16489.png"
    },
    "오이타T": {
        "id": 298,
        "name": "Oita Trinita",
        "logo": "https://media.api-sports.io/football/teams/298.png"
    },
    "오카야마": {
        "id": 310,
        "name": "Fagiano Okayama",
        "logo": "https://media.api-sports.io/football/teams/310.png"
    },
    "올랜시티": {
        "id": 1598,
        "name": "Orlando City SC",
        "logo": "https://media.api-sports.io/football/teams/1598.png"
    },
    "올림피아": {
        "id": 553,
        "name": "Olympiakos Piraeus",
        "logo": "https://media.api-sports.io/football/teams/553.png"
    },
    "왓포드": {
        "id": 38,
        "name": "Watford",
        "logo": "https://media.api-sports.io/football/teams/38.png"
    },
    "요코FC": {
        "id": 307,
        "name": "Yokohama FC",
        "logo": "https://media.api-sports.io/football/teams/307.png"
    },
    "요코마리": {
        "id": 296,
        "name": "Yokohama F. Marinos",
        "logo": "https://media.api-sports.io/football/teams/296.png"
    },
    "용인FC": {
        "id": 9171,
        "name": "Yongin City",
        "logo": "https://media.api-sports.io/football/teams/9171.png"
    },
    "우디네세": {
        "id": 494,
        "name": "Udinese",
        "logo": "https://media.api-sports.io/football/teams/494.png"
    },
    "우라와R": {
        "id": 287,
        "name": "Urawa",
        "logo": "https://media.api-sports.io/football/teams/287.png"
    },
    "울버햄W": {
        "id": 39,
        "name": "Wolves",
        "logo": "https://media.api-sports.io/football/teams/39.png"
    },
    "울버햄튼": {
        "id": 39,
        "name": "Wolves",
        "logo": "https://media.api-sports.io/football/teams/39.png"
    },
    "울산 HDFC": {
        "id": 2767,
        "name": "Ulsan Hyundai FC",
        "logo": "https://media.api-sports.io/football/teams/2767.png"
    },
    "울산HD": {
        "id": 2767,
        "name": "Ulsan Hyundai FC",
        "logo": "https://media.api-sports.io/football/teams/2767.png"
    },
    "울산HDFC": {
        "id": 2767,
        "name": "Ulsan Hyundai FC",
        "logo": "https://media.api-sports.io/football/teams/2767.png"
    },
    "웨스브로": {
        "id": 60,
        "name": "West Brom",
        "logo": "https://media.api-sports.io/football/teams/60.png"
    },
    "웨스원더": {
        "id": 939,
        "name": "Western Sydney Wanderers",
        "logo": "https://media.api-sports.io/football/teams/939.png"
    },
    "웨스트햄": {
        "id": 48,
        "name": "West Ham",
        "logo": "https://media.api-sports.io/football/teams/48.png"
    },
    "웰링피닉": {
        "id": 940,
        "name": "Wellington Phoenix",
        "logo": "https://media.api-sports.io/football/teams/940.png"
    },
    "위니옹SG": {
        "id": 1393,
        "name": "Union St. Gilloise",
        "logo": "https://media.api-sports.io/football/teams/1393.png"
    },
    "위트레흐": {
        "id": 207,
        "name": "Utrecht",
        "logo": "https://media.api-sports.io/football/teams/207.png"
    },
    "유벤투스": {
        "id": 496,
        "name": "Juventus",
        "logo": "https://media.api-sports.io/football/teams/496.png"
    },
    "이베리아": {
        "id": 3502,
        "name": "FC Iberia 1999",
        "logo": "https://media.api-sports.io/football/teams/3502.png"
    },
    "이와키": {
        "id": 7127,
        "name": "Iwaki",
        "logo": "https://media.api-sports.io/football/teams/7127.png"
    },
    "인천 유나이티드": {
        "id": 2763,
        "name": "Incheon United",
        "logo": "https://media.api-sports.io/football/teams/2763.png"
    },
    "인천유나": {
        "id": 2763,
        "name": "Incheon United",
        "logo": "https://media.api-sports.io/football/teams/2763.png"
    },
    "인터마이": {
        "id": 9568,
        "name": "Inter Miami",
        "logo": "https://media.api-sports.io/football/teams/9568.png"
    },
    "인터밀란": {
        "id": 505,
        "name": "Inter",
        "logo": "https://media.api-sports.io/football/teams/505.png"
    },
    "인테르": {
        "id": 505,
        "name": "Inter",
        "logo": "https://media.api-sports.io/football/teams/505.png"
    },
    "입스위치": {
        "id": 57,
        "name": "Ipswich",
        "logo": "https://media.api-sports.io/football/teams/57.png"
    },
    "잘츠부르": {
        "id": 571,
        "name": "Red Bull Salzburg",
        "logo": "https://media.api-sports.io/football/teams/571.png"
    },
    "전남 드래곤즈": {
        "id": 2760,
        "name": "Jeonnam Dragons",
        "logo": "https://media.api-sports.io/football/teams/2760.png"
    },
    "전남드래": {
        "id": 2760,
        "name": "Jeonnam Dragons",
        "logo": "https://media.api-sports.io/football/teams/2760.png"
    },
    "전북 현대모터스": {
        "id": 2762,
        "name": "Jeonbuk Motors",
        "logo": "https://media.api-sports.io/football/teams/2762.png"
    },
    "전북현대": {
        "id": 2762,
        "name": "Jeonbuk Motors",
        "logo": "https://media.api-sports.io/football/teams/2762.png"
    },
    "제노아": {
        "id": 495,
        "name": "Genoa",
        "logo": "https://media.api-sports.io/football/teams/495.png"
    },
    "제주": {
        "id": 2761,
        "name": "Jeju United FC",
        "logo": "https://media.api-sports.io/football/teams/2761.png"
    },
    "제주 SKFC": {
        "id": 2761,
        "name": "Jeju United FC",
        "logo": "https://media.api-sports.io/football/teams/2761.png"
    },
    "제주 유나이티드": {
        "id": 2761,
        "name": "Jeju United FC",
        "logo": "https://media.api-sports.io/football/teams/2761.png"
    },
    "제주SKFC": {
        "id": 2761,
        "name": "Jeju United FC",
        "logo": "https://media.api-sports.io/football/teams/2761.png"
    },
    "제프유나": {
        "id": 301,
        "name": "JEF United Chiba",
        "logo": "https://media.api-sports.io/football/teams/301.png"
    },
    "조호르DT": {
        "id": 2527,
        "name": "Johor Darul Takzim",
        "logo": "https://media.api-sports.io/football/teams/2527.png"
    },
    "즈볼러": {
        "id": 193,
        "name": "PEC Zwolle",
        "logo": "https://media.api-sports.io/football/teams/193.png"
    },
    "찰턴A": {
        "id": 1335,
        "name": "Charlton",
        "logo": "https://media.api-sports.io/football/teams/1335.png"
    },
    "천안 시티FC": {
        "id": 7060,
        "name": "Cheonan City",
        "logo": "https://media.api-sports.io/football/teams/7060.png"
    },
    "천안시티": {
        "id": 7060,
        "name": "Cheonan City",
        "logo": "https://media.api-sports.io/football/teams/7060.png"
    },
    "청두룽청": {
        "id": 8372,
        "name": "Chengdu Rongcheng",
        "logo": "https://media.api-sports.io/football/teams/8372.png"
    },
    "첼시": {
        "id": 49,
        "name": "Chelsea",
        "logo": "https://media.api-sports.io/football/teams/49.png"
    },
    "충남아산": {
        "id": 3155,
        "name": "Chungnam Asan",
        "logo": "https://media.api-sports.io/football/teams/3155.png"
    },
    "충남아산 프로축구단": {
        "id": 3155,
        "name": "Chungnam Asan",
        "logo": "https://media.api-sports.io/football/teams/3155.png"
    },
    "충북청주": {
        "id": 10452,
        "name": "Chungbuk Cheongju",
        "logo": "https://www.kleague.com/assets/images/emblem/emblem_K37%403x.png"
    },
    "충북청주 프로축구단": {
        "id": 10452,
        "name": "Chungbuk Cheongju",
        "logo": "https://media.api-sports.io/football/teams/10452.png"
    },
    "츠르베나": {
        "id": 598,
        "name": "FK Crvena Zvezda",
        "logo": "https://media.api-sports.io/football/teams/598.png"
    },
    "카디프C": {
        "id": 43,
        "name": "Cardiff",
        "logo": "https://media.api-sports.io/football/teams/43.png"
    },
    "카이라트": {
        "id": 664,
        "name": "Kairat Almaty",
        "logo": "https://media.api-sports.io/football/teams/664.png"
    },
    "칼리아리": {
        "id": 490,
        "name": "Cagliari",
        "logo": "https://media.api-sports.io/football/teams/490.png"
    },
    "캄뷔르": {
        "id": 420,
        "name": "Cambuur",
        "logo": "https://media.api-sports.io/football/teams/420.png"
    },
    "코모1907": {
        "id": 895,
        "name": "Como",
        "logo": "https://media.api-sports.io/football/teams/895.png"
    },
    "코번트리": {
        "id": 1346,
        "name": "Coventry",
        "logo": "https://media.api-sports.io/football/teams/1346.png"
    },
    "코펜하겐": {
        "id": 400,
        "name": "FC Copenhagen",
        "logo": "https://media.api-sports.io/football/teams/400.png"
    },
    "콜럼크루": {
        "id": 1613,
        "name": "Columbus Crew",
        "logo": "https://media.api-sports.io/football/teams/1613.png"
    },
    "콜로라도 래피즈": {
        "id": 1610,
        "name": "Colorado Rapids",
        "logo": "https://media.api-sports.io/football/teams/1610.png"
    },
    "쾰른": {
        "id": 192,
        "name": "1. FC Köln",
        "logo": "https://media.api-sports.io/football/teams/192.png"
    },
    "퀸즈파크": {
        "id": 72,
        "name": "QPR",
        "logo": "https://media.api-sports.io/football/teams/72.png"
    },
    "크리스털": {
        "id": 52,
        "name": "Crystal Palace",
        "logo": "https://media.api-sports.io/football/teams/52.png"
    },
    "클뤼브뤼": {
        "id": 569,
        "name": "Club Brugge KV",
        "logo": "https://media.api-sports.io/football/teams/569.png"
    },
    "킷치SC": {
        "id": 4453,
        "name": "Kitchee",
        "logo": "https://media.api-sports.io/football/teams/4453.png"
    },
    "타이포FC": {
        "id": 4457,
        "name": "Wofoo Tai Po",
        "logo": "https://media.api-sports.io/football/teams/4457.png"
    },
    "탬피로버": {
        "id": 4206,
        "name": "Tampines Rovers",
        "logo": "https://media.api-sports.io/football/teams/4206.png"
    },
    "텔스타": {
        "id": 427,
        "name": "Telstar",
        "logo": "https://media.api-sports.io/football/teams/427.png"
    },
    "토렌세": {
        "id": 4799,
        "name": "Torreense",
        "logo": "https://media.api-sports.io/football/teams/4799.png"
    },
    "토론토FC": {
        "id": 1601,
        "name": "Toronto FC",
        "logo": "https://media.api-sports.io/football/teams/1601.png"
    },
    "토리노": {
        "id": 503,
        "name": "Torino",
        "logo": "https://media.api-sports.io/football/teams/503.png"
    },
    "토트넘": {
        "id": 47,
        "name": "Tottenham",
        "logo": "https://media.api-sports.io/football/teams/47.png"
    },
    "툴루즈": {
        "id": 96,
        "name": "Toulouse",
        "logo": "https://media.api-sports.io/football/teams/96.png"
    },
    "트라브존": {
        "id": 998,
        "name": "Trabzonspor",
        "logo": "https://media.api-sports.io/football/teams/998.png"
    },
    "트벤테": {
        "id": 415,
        "name": "Twente",
        "logo": "https://media.api-sports.io/football/teams/415.png"
    },
    "파나티나": {
        "id": 617,
        "name": "Panathinaikos",
        "logo": "https://media.api-sports.io/football/teams/617.png"
    },
    "파더보른": {
        "id": 185,
        "name": "SC Paderborn 07",
        "logo": "https://media.api-sports.io/football/teams/185.png"
    },
    "파르마": {
        "id": 523,
        "name": "Parma",
        "logo": "https://media.api-sports.io/football/teams/523.png"
    },
    "파리FC": {
        "id": 114,
        "name": "Paris FC",
        "logo": "https://media.api-sports.io/football/teams/114.png"
    },
    "파리생제": {
        "id": 85,
        "name": "Paris Saint Germain",
        "logo": "https://media.api-sports.io/football/teams/85.png"
    },
    "파주프런": {
        "id": 7098,
        "name": "Paju Citizen",
        "logo": "https://media.api-sports.io/football/teams/7098.png"
    },
    "파포스FC": {
        "id": 3403,
        "name": "Pafos",
        "logo": "https://media.api-sports.io/football/teams/3403.png"
    },
    "파흐타코": {
        "id": 2258,
        "name": "Pakhtakor",
        "logo": "https://media.api-sports.io/football/teams/2258.png"
    },
    "페네르SK": {
        "id": 611,
        "name": "Fenerbahçe",
        "logo": "https://media.api-sports.io/football/teams/611.png"
    },
    "페렌츠바": {
        "id": 651,
        "name": "Ferencvarosi TC",
        "logo": "https://media.api-sports.io/football/teams/651.png"
    },
    "페르세폴": {
        "id": 2742,
        "name": "Persepolis FC",
        "logo": "https://media.api-sports.io/football/teams/2742.png"
    },
    "페예노르": {
        "id": 209,
        "name": "Feyenoord",
        "logo": "https://media.api-sports.io/football/teams/209.png"
    },
    "포르투": {
        "id": 212,
        "name": "FC Porto",
        "logo": "https://media.api-sports.io/football/teams/212.png"
    },
    "포틀팀버": {
        "id": 1617,
        "name": "Portland Timbers",
        "logo": "https://media.api-sports.io/football/teams/1617.png"
    },
    "포항 스틸러스": {
        "id": 2764,
        "name": "Pohang Steelers",
        "logo": "https://media.api-sports.io/football/teams/2764.png"
    },
    "포항스틸": {
        "id": 2764,
        "name": "Pohang Steelers",
        "logo": "https://media.api-sports.io/football/teams/2764.png"
    },
    "풀럼": {
        "id": 36,
        "name": "Fulham",
        "logo": "https://media.api-sports.io/football/teams/36.png"
    },
    "프라이부": {
        "id": 160,
        "name": "SC Freiburg",
        "logo": "https://media.api-sports.io/football/teams/160.png"
    },
    "프랑크푸": {
        "id": 169,
        "name": "Eintracht Frankfurt",
        "logo": "https://media.api-sports.io/football/teams/169.png"
    },
    "프레스턴": {
        "id": 59,
        "name": "Preston",
        "logo": "https://media.api-sports.io/football/teams/59.png"
    },
    "프로시노": {
        "id": 512,
        "name": "Frosinone",
        "logo": "https://media.api-sports.io/football/teams/512.png"
    },
    "플젠": {
        "id": 567,
        "name": "Plzen",
        "logo": "https://media.api-sports.io/football/teams/567.png"
    },
    "피오렌티": {
        "id": 502,
        "name": "Fiorentina",
        "logo": "https://media.api-sports.io/football/teams/502.png"
    },
    "필라유니": {
        "id": 1599,
        "name": "Philadelphia Union",
        "logo": "https://media.api-sports.io/football/teams/1599.png"
    },
    "하이두크": {
        "id": 608,
        "name": "HNK Hajduk Split",
        "logo": "https://media.api-sports.io/football/teams/608.png"
    },
    "하치노헤": {
        "id": 4326,
        "name": "Vanraure Hachinohe",
        "logo": "https://media.api-sports.io/football/teams/4326.png"
    },
    "하트오브": {
        "id": 254,
        "name": "Heart Of Midlothian",
        "logo": "https://media.api-sports.io/football/teams/254.png"
    },
    "함부르크": {
        "id": 175,
        "name": "Hamburger SV",
        "logo": "https://media.api-sports.io/football/teams/175.png"
    },
    "헐시티": {
        "id": 64,
        "name": "Hull City",
        "logo": "https://media.api-sports.io/football/teams/64.png"
    },
    "헤이렌베": {
        "id": 210,
        "name": "Heerenveen",
        "logo": "https://media.api-sports.io/football/teams/210.png"
    },
    "헤타페": {
        "id": 546,
        "name": "Getafe",
        "logo": "https://media.api-sports.io/football/teams/546.png"
    },
    "호펜하임": {
        "id": 167,
        "name": "1899 Hoffenheim",
        "logo": "https://media.api-sports.io/football/teams/167.png"
    },
    "화성FC": {
        "id": 7087,
        "name": "Hwaseong",
        "logo": "https://media.api-sports.io/football/teams/7087.png"
    },
    "후지에다": {
        "id": 4317,
        "name": "Fujieda MYFC",
        "logo": "https://media.api-sports.io/football/teams/4317.png"
    },
    "후쿠오카": {
        "id": 316,
        "name": "Avispa Fukuoka",
        "logo": "https://media.api-sports.io/football/teams/316.png"
    },
    "휴스다이": {
        "id": 1600,
        "name": "Houston Dynamo",
        "logo": "https://media.api-sports.io/football/teams/1600.png"
    },
    "흐로닝언": {
        "id": 202,
        "name": "Groningen",
        "logo": "https://media.api-sports.io/football/teams/202.png"
    },
    "S알나스": {
        "id": 2939,
        "name": "Al-Nassr",
        "logo": "https://media.api-sports.io/football/teams/2939.png"
    },
    "S알힐랄": {
        "id": 2932,
        "name": "Al-Hilal Saudi FC",
        "logo": "https://media.api-sports.io/football/teams/2932.png"
    },
    "S알아흘": {
        "id": 2934,
        "name": "Al-Ahli Jeddah",
        "logo": "https://media.api-sports.io/football/teams/2934.png"
    },
    "알아흘리": {
        "id": 2934,
        "name": "Al-Ahli Jeddah",
        "logo": "https://media.api-sports.io/football/teams/2934.png"
    },
    "S알타아": {
        "id": 2936,
        "name": "Al Taawon",
        "logo": "https://media.api-sports.io/football/teams/2936.png"
    },
    "U알아인": {
        "id": 2866,
        "name": "Al-Ain",
        "logo": "https://media.api-sports.io/football/teams/2866.png"
    },
    "U알와슬": {
        "id": 2874,
        "name": "Al-Wasl FC",
        "logo": "https://media.api-sports.io/football/teams/2874.png"
    },
    "Q알사드": {
        "id": 2895,
        "name": "Al-Sadd",
        "logo": "https://media.api-sports.io/football/teams/2895.png"
    },
    "Q알두하": {
        "id": 2896,
        "name": "Al-Duhail SC",
        "logo": "https://media.api-sports.io/football/teams/2896.png"
    },
    "Q알가라": {
        "id": 2899,
        "name": "Al-Gharafa",
        "logo": "https://media.api-sports.io/football/teams/2899.png"
    },
    "Q알라이": {
        "id": 2897,
        "name": "Al-Rayyan SC",
        "logo": "https://media.api-sports.io/football/teams/2897.png"
    },
    "I에스테": {
        "id": 2733,
        "name": "Esteghlal FC",
        "logo": "https://media.api-sports.io/football/teams/2733.png"
    },
    "I페르세": {
        "id": 2742,
        "name": "Persepolis FC",
        "logo": "https://media.api-sports.io/football/teams/2742.png"
    },
    "I골고하": {
        "id": 2714,
        "name": "Gol Gohar",
        "logo": "https://media.api-sports.io/football/teams/2714.png"
    },
    "B무하라": {
        "id": 5488,
        "name": "Muharraq",
        "logo": "https://media.api-sports.io/football/teams/5488.png"
    },
    "샤흐타르": {
        "id": 550,
        "name": "Shakhtar Donetsk",
        "logo": "https://media.api-sports.io/football/teams/550.png"
    },
    "빅토플젠": {
        "id": 567,
        "name": "Viktoria Plzen",
        "logo": "https://media.api-sports.io/football/teams/567.png"
    },
    "갈라타사": {
        "id": 645,
        "name": "Galatasaray",
        "logo": "https://media.api-sports.io/football/teams/645.png"
    },
    "맨유": {
        "id": 33,
        "name": "Manchester United",
        "logo": "https://media.api-sports.io/football/teams/33.png"
    },
    "맨시티": {
        "id": 50,
        "name": "Manchester City",
        "logo": "https://media.api-sports.io/football/teams/50.png"
    }
}

# ---------------------------------------------------------------------------
# 2. National Team ISO Codes & Flag URLs
# ---------------------------------------------------------------------------
_COUNTRY_FLAG_ROWS: Tuple[Tuple[str, ...], ...] = (('af', 'Afghanistan', '아프가니스탄'), ('al', 'Albania', '알바니아'), ('dz', 'Algeria', '알제리'), ('ad', 'Andorra', '안도라'), ('ao', 'Angola', '앙골라'), ('ag', 'Antigua and Barbuda', 'Antigua Barbuda', '앤티가 바부다'), ('ar', 'Argentina', '아르헨티나'), ('am', 'Armenia', '아르메니아', '아르메니'), ('au', 'Australia', '호주', '오스트레일리아'), ('at', 'Austria', '오스트리아'), ('az', 'Azerbaijan', '아제르바이잔'), ('bs', 'Bahamas', '바하마'), ('bh', 'Bahrain', '바레인'), ('bd', 'Bangladesh', '방글라데시'), ('bb', 'Barbados', '바베이도스'), ('by', 'Belarus', '벨라루스'), ('be', 'Belgium', '벨기에'), ('bz', 'Belize', '벨리즈'), ('bj', 'Benin', '베냉'), ('bt', 'Bhutan', '부탄'), ('bo', 'Bolivia', '볼리비아'), ('ba', 'Bosnia and Herzegovina', 'Bosnia-Herzegovina', '보스니아 헤르체고비나'), ('bw', 'Botswana', '보츠와나'), ('br', 'Brazil', '브라질'), ('bn', 'Brunei', 'Brunei Darussalam', '브루나이'), ('bg', 'Bulgaria', '불가리아'), ('bf', 'Burkina Faso', '부르키나파소'), ('bi', 'Burundi', '부룬디'), ('kh', 'Cambodia', '캄보디아'), ('cm', 'Cameroon', '카메룬'), ('ca', 'Canada', '캐나다'), ('cv', 'Cape Verde', 'Cabo Verde', '카보베르데'), ('cf', 'Central African Republic', '중앙아프리카공화국'), ('td', 'Chad', '차드'), ('cl', 'Chile', '칠레'), ('cn', 'China', 'China PR', '중국'), ('tw', 'Chinese Taipei', 'Taiwan', '대만', '차이니스 타이베이'), ('co', 'Colombia', '콜롬비아'), ('km', 'Comoros', '코모로'), ('cg', 'Congo', 'Congo Republic', '콩고'), ('cd', 'DR Congo', 'Congo DR', 'Democratic Republic of the Congo', '콩고민주공화국'), ('cr', 'Costa Rica', '코스타리카'), ('hr', 'Croatia', '크로아티아', '크로아티'), ('cu', 'Cuba', '쿠바'), ('cw', 'Curacao', 'Curaçao', '퀴라소'), ('cy', 'Cyprus', '키프로스'), ('cz', 'Czech Republic', 'Czechia', '체코'), ('dk', 'Denmark', '덴마크'), ('dj', 'Djibouti', '지부티'), ('dm', 'Dominica', '도미니카 연방'), ('do', 'Dominican Republic', '도미니카공화국'), ('ec', 'Ecuador', '에콰도르'), ('eg', 'Egypt', '이집트'), ('sv', 'El Salvador', '엘살바도르'), ('gb-eng', 'England', '잉글랜드'), ('gq', 'Equatorial Guinea', '적도기니'), ('er', 'Eritrea', '에리트레아'), ('ee', 'Estonia', '에스토니아', '에스토니'), ('sz', 'Eswatini', 'Swaziland', '에스와티니'), ('et', 'Ethiopia', '에티오피아'), ('fo', 'Faroe Islands', '페로 제도'), ('fj', 'Fiji', '피지'), ('fi', 'Finland', '핀란드'), ('fr', 'France', '프랑스'), ('ga', 'Gabon', '가봉'), ('gm', 'Gambia', '감비아'), ('ge', 'Georgia', '조지아'), ('de', 'Germany', '독일'), ('gi', 'Gibraltar', '지브롤터'), ('gh', 'Ghana', '가나'), ('gr', 'Greece', '그리스'), ('gd', 'Grenada', '그레나다'), ('gt', 'Guatemala', '과테말라'), ('gn', 'Guinea', '기니'), ('gw', 'Guinea-Bissau', 'Guinea Bissau', '기니비사우'), ('gy', 'Guyana', '가이아나'), ('ht', 'Haiti', '아이티'), ('hn', 'Honduras', '온두라스'), ('hk', 'Hong Kong', 'Hong Kong SAR', '홍콩'), ('hu', 'Hungary', '헝가리'), ('is', 'Iceland', '아이슬란드', '아이슬란'), ('in', 'India', '인도'), ('id', 'Indonesia', '인도네시아'), ('ir', 'Iran', 'Iran Islamic Republic', '이란'), ('iq', 'Iraq', '이라크'), ('ie', 'Republic of Ireland', 'Ireland', '아일랜드'), ('il', 'Israel', '이스라엘'), ('it', 'Italy', '이탈리아'), ('ci', 'Ivory Coast', "Cote d'Ivoire", "Côte d'Ivoire", '코트디부아르'), ('jm', 'Jamaica', '자메이카'), ('jp', 'Japan', '일본'), ('jo', 'Jordan', '요르단'), ('kz', 'Kazakhstan', '카자흐스탄'), ('ke', 'Kenya', '케냐'), ('xk', 'Kosovo', '코소보'), ('kw', 'Kuwait', '쿠웨이트'), ('kg', 'Kyrgyzstan', 'Kyrgyz Republic', '키르기스스탄'), ('la', 'Laos', 'Lao PDR', '라오스'), ('lv', 'Latvia', '라트비아'), ('lb', 'Lebanon', '레바논'), ('ls', 'Lesotho', '레소토'), ('lr', 'Liberia', '라이베리아'), ('ly', 'Libya', '리비아'), ('li', 'Liechtenstein', '리히텐슈타인'), ('lt', 'Lithuania', '리투아니아'), ('lu', 'Luxembourg', '룩셈부르크', '룩셈부르'), ('mo', 'Macau', 'Macao', '마카오'), ('mg', 'Madagascar', '마다가스카르'), ('mw', 'Malawi', '말라위'), ('my', 'Malaysia', '말레이시아'), ('mv', 'Maldives', '몰디브'), ('ml', 'Mali', '말리'), ('mt', 'Malta', '몰타'), ('mr', 'Mauritania', '모리타니'), ('mu', 'Mauritius', '모리셔스'), ('mx', 'Mexico', '멕시코'), ('md', 'Moldova', '몰도바'), ('mn', 'Mongolia', '몽골'), ('me', 'Montenegro', '몬테네그로'), ('ma', 'Morocco', '모로코'), ('mz', 'Mozambique', '모잠비크'), ('mm', 'Myanmar', '미얀마'), ('na', 'Namibia', '나미비아'), ('np', 'Nepal', '네팔'), ('nl', 'Netherlands', 'Holland', '네덜란드'), ('nc', 'New Caledonia', '뉴칼레도니아'), ('nz', 'New Zealand', '뉴질랜드'), ('ni', 'Nicaragua', '니카라과'), ('ne', 'Niger', '니제르'), ('ng', 'Nigeria', '나이지리아'), ('mk', 'North Macedonia', 'Macedonia FYR', '북마케도니아', '북마케도'), ('gb-nir', 'Northern Ireland', '북아일랜드', '북아일랜'), ('kp', 'North Korea', 'Korea DPR', '북한'), ('no', 'Norway', '노르웨이'), ('om', 'Oman', '오만'), ('pk', 'Pakistan', '파키스탄'), ('ps', 'Palestine', '팔레스타인'), ('pa', 'Panama', '파나마'), ('pg', 'Papua New Guinea', '파푸아뉴기니'), ('py', 'Paraguay', '파라과이'), ('pe', 'Peru', '페루'), ('ph', 'Philippines', '필리핀'), ('pl', 'Poland', '폴란드'), ('pt', 'Portugal', '포르투갈'), ('pr', 'Puerto Rico', '푸에르토리코'), ('qa', 'Qatar', '카타르'), ('ro', 'Romania', '루마니아'), ('ru', 'Russia', '러시아'), ('rw', 'Rwanda', '르완다'), ('ws', 'Samoa', '사모아'), ('sm', 'San Marino', '산마리노'), ('sa', 'Saudi Arabia', '사우디아라비아', '사우디'), ('gb-sct', 'Scotland', '스코틀랜드', '스코틀랜'), ('sn', 'Senegal', '세네갈'), ('rs', 'Serbia', '세르비아'), ('sl', 'Sierra Leone', '시에라리온'), ('sg', 'Singapore', '싱가포르'), ('sk', 'Slovakia', '슬로바키아'), ('si', 'Slovenia', '슬로베니아', '슬로베니'), ('sb', 'Solomon Islands', '솔로몬 제도'), ('so', 'Somalia', '소말리아'), ('za', 'South Africa', '남아프리카공화국', '남아공'), ('kr', 'South Korea', 'Korea Republic', '대한민국', '한국'), ('ss', 'South Sudan', '남수단'), ('es', 'Spain', '스페인'), ('lk', 'Sri Lanka', '스리랑카'), ('sd', 'Sudan', '수단'), ('sr', 'Suriname', '수리남'), ('se', 'Sweden', '스웨덴'), ('ch', 'Switzerland', '스위스'), ('sy', 'Syria', '시리아'), ('tj', 'Tajikistan', '타지키스탄'), ('tz', 'Tanzania', '탄자니아'), ('th', 'Thailand', '태국'), ('tl', 'Timor-Leste', 'East Timor', '동티모르'), ('tg', 'Togo', '토고'), ('to', 'Tonga', '통가'), ('tt', 'Trinidad and Tobago', '트리니다드 토바고'), ('tn', 'Tunisia', '튀니지'), ('tr', 'Turkey', 'Turkiye', 'Türkiye', '튀르키예', '터키'), ('tm', 'Turkmenistan', '투르크메니스탄'), ('ug', 'Uganda', '우간다'), ('ua', 'Ukraine', '우크라이나', '우크라이'), ('ae', 'United Arab Emirates', 'UAE', '아랍에미리트'), ('us', 'United States', 'USA', 'United States of America', '미국'), ('uy', 'Uruguay', '우루과이'), ('uz', 'Uzbekistan', '우즈베키스탄'), ('ve', 'Venezuela', '베네수엘라'), ('vn', 'Vietnam', 'Viet Nam', '베트남'), ('gb-wls', 'Wales', '웨일스'), ('ye', 'Yemen', '예멘'), ('zm', 'Zambia', '잠비아'), ('zw', 'Zimbabwe', '짐바브웨'))

_LATIN_FOLD_TABLE = str.maketrans({
    "ø": "o", "Ø": "o",
    "æ": "ae", "Æ": "ae",
    "ß": "ss",
    "ł": "l", "Ł": "l",
    "đ": "d", "Đ": "d",
})


def normalize_alias_key(value: Any) -> str:
    """Normalize Korean & Latin team names while preserving Hangul syllables and folding Latin diacritics."""
    raw = str(value or "").translate(_LATIN_FOLD_TABLE).casefold()
    folded_chars: List[str] = []
    for ch in raw:
        if ord(ch) < 0xAC00:
            decomp = unicodedata.normalize("NFKD", ch)
            folded_chars.extend(c for c in decomp if unicodedata.category(c) != "Mn")
        else:
            folded_chars.append(ch)
    return re.sub(r"[^0-9a-z가-힣]+", "", "".join(folded_chars))


COUNTRY_FLAG_ISO_BY_ALIAS: Dict[str, str] = {}
COUNTRY_FLAG_NAME_BY_ISO: Dict[str, str] = {}
for _iso, _en_name, *_aliases in _COUNTRY_FLAG_ROWS:
    COUNTRY_FLAG_NAME_BY_ISO.setdefault(_iso, _en_name)
    for _al in (_en_name, *_aliases):
        _ak = normalize_alias_key(_al)
        if _ak:
            COUNTRY_FLAG_ISO_BY_ALIAS[_ak] = _iso

_SORTED_COUNTRY_ALIASES: List[Tuple[str, str]] = sorted(
    COUNTRY_FLAG_ISO_BY_ALIAS.items(), key=lambda item: len(item[0]), reverse=True
)

_NATIONAL_TEAM_SUFFIX_RE = re.compile(
    r"^(?:(?:women|womens|woman|ladies|female|w|men|mens|male|national|nationalteam|"
    r"olympic|youth|u\d{1,2}|under\d{1,2}|bteam|b)|(?:여자|여성|여|위민|남자|남성|"
    r"국가대표|대표팀|대표|올림픽|청소년|유스|\d{1,2}세이하))+$",
    re.IGNORECASE,
)

# Men's clubs whose Betman shorthand ends with 'W' (= Wednesday / Wanderers / Wien / Western), never Women's teams
_MENS_CLUB_W_SHORTHANDS = {
    "볼턴w", "울버햄w", "울버햄튼w", "셰필드w", "위컴w",
    "웨스원w", "웨스턴w", "웨스턴sw", "웰링턴w", "시드니w",
    "라피드w", "아우스트리아w", "몬테비데오w",
}
for _mk_w, _mv_en in (*TEAM_NAME_MAP.items(), *MANUAL_TEAM_MAP.items()):
    _mk_norm = normalize_alias_key(_mk_w)
    if _mk_norm.endswith("w") and not re.search(r"(?:women|female|ladies|(?:\s|\()w\)?)$", _mv_en.strip(), re.IGNORECASE):
        _MENS_CLUB_W_SHORTHANDS.add(_mk_norm)

# Note: standalone 'W' marker must be a trailing/parenthesized token (`Arsenal W`, `USA (W)`), NEVER a leading initial (`W. Bremen`)!
_WOMENS_EXPLICIT_RE = re.compile(
    r"여자|여성|여축|위민|wk리그|we리그|nwsl|uwcl|wsl|liga\s*f|frauen|feminine|femminile|femenil|damallsvenskan|"
    r"women|womens|woman|female|ladies|(?:[\s_\-\(])w(?:$|[\s_\-\)])",
    re.IGNORECASE,
)
_AGE_GROUP_RE = re.compile(
    r"(?:^|[^a-z])(?:u[\s_\-]?|under[\s_\-]?)(23|22|21|20|19|18|17|16)(?:$|[^0-9])|"
    r"(23|22|21|20|19|18|17|16)세이하",
    re.IGNORECASE,
)


def is_womens_team(team_name: str, league_name: str = "") -> bool:
    """Strictly separate Women's teams without misclassifying men's 'Wednesday/Wanderers/W.' clubs (`셰필드W`, `볼턴W`, `W. Bremen`)."""
    t_raw = str(team_name or "").strip()
    l_raw = str(league_name or "").strip()
    if _WOMENS_EXPLICIT_RE.search(l_raw):
        return True
    t_norm = normalize_alias_key(t_raw)
    if t_norm in _MENS_CLUB_W_SHORTHANDS:
        return False
    if _WOMENS_EXPLICIT_RE.search(t_raw):
        return True
    low = t_raw.casefold()
    if re.search(r"(?:[가-힣]|u\d{1,2})w$", low):
        base = low[:-1].strip()
        if normalize_alias_key(base) in COUNTRY_FLAG_ISO_BY_ALIAS or t_norm not in _MENS_CLUB_W_SHORTHANDS:
            return True
    return False


def extract_age_group(text: str, league_name: str = "") -> Optional[str]:
    """Return 'U23', 'U20', etc. if youth team/competition, else None.

    - Men's Olympic national football is U23, whereas Women's Olympic football is full senior (`None`),
      and senior clubs named 'Olympic' (`Olympic Charleroi`, `Sydney Olympic`, `Olympic Safi`) are `None`.
    """
    t_raw = str(text or "").strip()
    l_raw = str(league_name or "").strip()
    combined = f"{t_raw} {l_raw}"
    m = _AGE_GROUP_RE.search(combined)
    if m:
        num = m.group(1) or m.group(2)
        return f"U{num}"
    if "올림픽" in combined or re.search(r"\bolympics?\b", combined, re.IGNORECASE):
        if is_womens_team(t_raw, l_raw):
            return None
        in_league = bool("올림픽" in l_raw or re.search(r"\bolympics?\b", l_raw, re.IGNORECASE))
        is_nat_olympic = bool(
            ("올림픽" in t_raw or re.search(r"\bolympics?\b", t_raw, re.IGNORECASE))
            and national_team_country_code(t_raw)
        )
        if in_league or is_nat_olympic:
            return "U23"
    return None


def is_gender_age_compatible(
    local_team: str,
    local_league: str,
    api_team_name: str,
    api_league_name: str = "",
) -> bool:
    """Hard guard preventing men's senior records from matching women's or youth matches (and vice versa)."""
    loc_w = is_womens_team(local_team, local_league)
    api_w = is_womens_team(api_team_name, api_league_name)
    if loc_w != api_w:
        return False
    loc_age = extract_age_group(local_team, local_league)
    api_age = extract_age_group(api_team_name, api_league_name)
    if loc_age != api_age:
        return False
    return True


def national_team_country_code(team_name: str, api_team: Optional[Dict[str, Any]] = None) -> str:
    api_team = api_team if isinstance(api_team, dict) else {}
    candidates = [team_name]
    if api_team.get("national") is True:
        candidates.extend([str(api_team.get("country") or ""), str(api_team.get("name") or "")])
    for val in candidates:
        key = normalize_alias_key(val)
        if not key or key in _MENS_CLUB_W_SHORTHANDS:
            continue
        direct = COUNTRY_FLAG_ISO_BY_ALIAS.get(key)
        if direct:
            return direct
        for alias_key, iso_code in _SORTED_COUNTRY_ALIASES:
            if key.startswith(alias_key):
                suffix = key[len(alias_key):]
                if suffix and _NATIONAL_TEAM_SUFFIX_RE.fullmatch(suffix):
                    return iso_code
    return ""


def national_team_flag_url(team_name: str, api_team: Optional[Dict[str, Any]] = None) -> str:
    iso = national_team_country_code(team_name, api_team)
    return f"https://flagcdn.com/w160/{iso}.png" if iso else ""


def national_team_english_name(team_name: str, league_name: str = "") -> str:
    iso = national_team_country_code(team_name)
    country = COUNTRY_FLAG_NAME_BY_ISO.get(iso, "")
    if not country:
        return ""
    age = extract_age_group(team_name, league_name)
    if age:
        country = f"{country} {age}"
    if is_womens_team(team_name, league_name):
        country = f"{country} W"
    return country


# ---------------------------------------------------------------------------
# 3. Korean-English Phonetic Similarity, Bidirectional Crest Index & Static Resolver
# ---------------------------------------------------------------------------
_HANGUL_CH = ["k", "k", "n", "d", "t", "l", "m", "b", "p", "s", "s", "", "j", "j", "ch", "k", "t", "p", "h"]
_HANGUL_JU = ["a", "ae", "ya", "yae", "o", "e", "yo", "ye", "o", "wa", "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "", "ui", "i"]
_HANGUL_JO = ["", "k", "k", "ks", "n", "nj", "nh", "t", "l", "lk", "lm", "lb", "ls", "lt", "lp", "lh", "m", "p", "ps", "s", "s", "ng", "j", "ch", "k", "t", "p", "h"]
_EN_PHONETIC_MAP = {"r": "l", "g": "k", "c": "k", "q": "k", "v": "b", "f": "p", "z": "j"}


def _phonetic_skeleton(text: str) -> Tuple[str, str]:
    buf: List[str] = []
    for ch in str(text or ""):
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            idx = code - 0xAC00
            buf.append(_HANGUL_CH[idx // 588] + _HANGUL_JU[(idx % 588) // 28] + _HANGUL_JO[idx % 28])
        elif ch.isalnum():
            low = ch.lower()
            buf.append(_EN_PHONETIC_MAP.get(low, low))
    full = "".join(buf)
    cons = [x for i, x in enumerate(full) if x not in "aeiou" or i == 0]
    dedup = "".join(x for i, x in enumerate(cons) if i == 0 or cons[i - 1] != x)
    return full, dedup


def _lcs_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    dp = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b):
            tmp = dp[j + 1]
            dp[j + 1] = prev + 1 if x == y else max(dp[j + 1], dp[j])
            prev = tmp
    return dp[-1] / max(1, len(a))


def phonetic_similarity(ko_name: str, en_name: str) -> float:
    kf, kc = _phonetic_skeleton(ko_name)
    ef, ec = _phonetic_skeleton(en_name)
    if not kf or not ef:
        return 0.0
    bonus = 0.12 if (kf[:2] and ef[:2] == kf[:2]) else 0.0
    return round(0.55 * _lcs_ratio(kc, ec) + 0.35 * _lcs_ratio(kf, ef) + bonus, 4)


_NORMALIZED_TEAM_MAP: Dict[str, str] = {
    normalize_alias_key(k): v for k, v in TEAM_NAME_MAP.items()
}

# Bidirectional normalized index over DIRECT_TEAM_INFO (Korean key, English name, AND TEAM_NAME_MAP cross-aliases)
_DIRECT_BY_NORM_KEY: Dict[str, Dict[str, Any]] = {}
for _dk, _dv in DIRECT_TEAM_INFO.items():
    for _cand_alias in (
        _dk,
        _dv.get("name"),
        TEAM_NAME_MAP.get(_dk),
        MANUAL_TEAM_MAP.get(_dk),
    ):
        _ank = normalize_alias_key(_cand_alias)
        if _ank and _ank not in _DIRECT_BY_NORM_KEY:
            _DIRECT_BY_NORM_KEY[_ank] = _dv

_DIRECT_ENGLISH_SYNONYMS: Dict[str, str] = {
    "omonia": "오모니아",
    "oficrete": "OFI크레",
    "crvenazvezda": "츠르베나",
    "egnatia": "에그나티",
    "viktoriaplzen": "플젠",
    "sinttruiden": "신트트라",
    "urawareddiamonds": "우라와R",
    "kashimaantlers": "가시마A",
    "norwichcity": "노리치C",
    "cardiffcity": "카디프C",
    "coventrycity": "코번트리",
    "iberia1999": "이베리아",
    "kairat": "카이라트",
    "ferencvarosi": "페렌츠바",
    "ferencvaros": "페렌츠바",
    "mjallby": "미엘뷔",
    "ventforet": "V고후",
    "kataller": "K도야마",
    "tegevajaro": "미야자키",
    "fujieda": "후지에다",
    "orlandocity": "올랜시티",
    "gimhae": "김해FC",
}
for _syn_k, _ref_ko in _DIRECT_ENGLISH_SYNONYMS.items():
    if _ref_ko in DIRECT_TEAM_INFO and _syn_k not in _DIRECT_BY_NORM_KEY:
        _DIRECT_BY_NORM_KEY[_syn_k] = DIRECT_TEAM_INFO[_ref_ko]


_CLUB_PREFIX_STRIP_RE = re.compile(
    r"^(?:afc|cfc|sfc|fsv|vfl|vfb|tsv|ssv|rsc|krc|kaa|gnk|hnk|cfr|fcsb|rb|fk|sk|bk|ik|if|nk|ac|as|fc|sc|cf|cd|ud|rc|ca|ec|se|cr|sv|kv)+",
    re.IGNORECASE,
)
_CLUB_SUFFIX_STRIP_RE = re.compile(
    r"(?:프로축구단|축구단|프로농구단|농구단|afc|cfc|sfc|fk|sk|bk|ac|fc|sc|cf|bc|19\d{2}|20\d{2}|04|05|07|96|98)+$",
    re.IGNORECASE,
)


def _strip_club_affixes(nk: str) -> str:
    if not nk or len(nk) <= 2:
        return nk
    s = _CLUB_SUFFIX_STRIP_RE.sub("", nk)
    if len(s) >= 2:
        nk = s
    p = _CLUB_PREFIX_STRIP_RE.sub("", nk)
    if len(p) >= 2:
        nk = p
    return nk


def _fuzzy_lookup_normalized_map(nk: str, norm_map: Dict[str, str]) -> Optional[str]:
    """Lookup normalized team alias strictly by exact key or standard club-affix (`FC/SC/CF/프로축구단`) stripping.

    NEVER matches arbitrary substrings across distinct clubs (prevents `인테르나시오날->Nacional`, `비르투스엔텔라->Virtus`).
    """
    if not nk:
        return None
    direct = norm_map.get(nk)
    if direct:
        return direct
    core = _strip_club_affixes(nk)
    if core and core != nk and core in norm_map:
        return norm_map[core]
    if len(core) >= 2:
        matched_vals = {
            v_en
            for k_norm, v_en in norm_map.items()
            if _strip_club_affixes(k_norm) == core
        }
        if len(matched_vals) == 1:
            return next(iter(matched_vals))
    return None


def translate_team_name(team_name: str, league_name: str = "") -> str:
    """Translate Korean Betman shorthand/full name into canonical API-SPORTS English search name."""
    raw = str(team_name or "").strip()
    if not raw:
        return ""
    nat_en = national_team_english_name(raw, league_name)
    if nat_en:
        return nat_en

    is_w = is_womens_team(raw, league_name)
    age = extract_age_group(raw, league_name)

    base_raw = raw
    if is_w and re.search(r"[가-힣]w$", raw, re.IGNORECASE):
        base_raw = raw[:-1].strip()
    base_raw = re.sub(r"\s*(?:여자|위민|여성|W)$", "", base_raw, flags=re.IGNORECASE).strip() or raw

    en = MANUAL_TEAM_MAP.get(raw) or TEAM_NAME_MAP.get(raw)
    if not en:
        nk = normalize_alias_key(base_raw if is_w else raw)
        en = _fuzzy_lookup_normalized_map(nk, _NORMALIZED_TEAM_MAP)
        # Fallback for Betman single-letter country-prefixed shorthands (e.g. `S알나스`, `Q알샤말`, `I트락토`)
        if not en and re.match(r"^[A-Z][가-힣]{3,}$", base_raw):
            stripped_nk = normalize_alias_key(base_raw[1:])
            en = _fuzzy_lookup_normalized_map(stripped_nk, _NORMALIZED_TEAM_MAP)

    if not en:
        en = base_raw
    if age and age.lower() not in en.lower():
        en = f"{en} {age}"
    if is_w and not is_womens_team(en):
        en = f"{en} W"
    return en


def load_clean_smart_mapping(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Return strictly sanitized static team identity map (`DIRECT_TEAM_INFO`); never loads legacy `smart_mapping.json`."""
    _ = path
    return {k: dict(v) for k, v in DIRECT_TEAM_INFO.items()}


def resolve_team_logo(
    team_name: str,
    team_id: Optional[int] = None,
    api_logo: Optional[str] = None,
    league_name: str = "",
) -> str:
    """Deterministic logo resolver: official K-League crest -> national flag -> API logo/ID -> bidirectional static crest."""
    tid = int(team_id or 0)
    if tid in OFFICIAL_TEAM_LOGOS_BY_ID:
        return OFFICIAL_TEAM_LOGOS_BY_ID[tid]

    nk = normalize_alias_key(team_name)
    if not is_womens_team(team_name, league_name):
        for ok, url in OFFICIAL_TEAM_LOGOS.items():
            if normalize_alias_key(ok) == nk:
                return url

    flag_url = national_team_flag_url(team_name)
    if flag_url:
        return flag_url

    if api_logo and str(api_logo).strip() not in ("", "None", "null", DEFAULT_LOGO, "https://media.api-sports.io/football/teams/0.png"):
        return str(api_logo).strip()
    if tid > 0:
        return f"https://media.api-sports.io/football/teams/{tid}.png"

    if not is_womens_team(team_name, league_name) and not extract_age_group(team_name, league_name):
        en_nk = normalize_alias_key(translate_team_name(team_name, league_name))
        for cand_k in (nk, en_nk):
            dv = _DIRECT_BY_NORM_KEY.get(cand_k)
            if dv and dv.get("logo") and dv["logo"] != DEFAULT_LOGO:
                return str(dv["logo"])
    return DEFAULT_LOGO


def resolve_team_static(team_name: str, league_name: str = "") -> Dict[str, Any]:
    """Static pre-API lookup with bidirectional English reverse-lookup and strict Women's & Youth separation."""
    raw = str(team_name or "").strip()
    is_w = is_womens_team(raw, league_name)
    age = extract_age_group(raw, league_name)
    nat_iso = national_team_country_code(raw)
    en_name = translate_team_name(raw, league_name)

    tid: Optional[int] = None
    logo = DEFAULT_LOGO

    if nat_iso:
        logo = f"https://flagcdn.com/w160/{nat_iso}.png"
    elif not is_w and not age:
        nk = normalize_alias_key(raw)
        en_nk = normalize_alias_key(en_name)
        sm = DIRECT_TEAM_INFO.get(raw) or _DIRECT_BY_NORM_KEY.get(nk) or _DIRECT_BY_NORM_KEY.get(en_nk)
        if sm and sm.get("id"):
            cand_en = str(sm.get("name") or en_name)
            if is_gender_age_compatible(raw, league_name, cand_en):
                tid = int(sm["id"])
                logo = resolve_team_logo(raw, tid, sm.get("logo"), league_name)

    if logo == DEFAULT_LOGO:
        logo = resolve_team_logo(raw, tid, None, league_name)

    return {
        "local_name": raw,
        "english_name": en_name,
        "id": tid,
        "logo": logo,
        "is_women": is_w,
        "age_group": age,
        "is_national": bool(nat_iso),
    }


# ---------------------------------------------------------------------------
# 4. Global League, Club & National Team Strength Hierarchy (Collision-Safe & Inversion-Free)
# ---------------------------------------------------------------------------
CONTINENTAL_COMP_IDS = set([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 16, 17, 18, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 531, 536, 540, 541, 667, 848, 850, 1083, 1139])

# Unlisted lower-half club baselines per league (strictly calibrated BELOW each league's top/upper-mid clubs so unlisted relegation sides NEVER outrank giants!)
GLOBAL_LEAGUE_TIERS: Dict[int, float] = {
    # England (EPL 39 -> 0.88, Champ 40 -> 0.82, L1 41 -> 0.74, L2 42 -> 0.66)
    39: 0.88, 40: 0.82, 41: 0.74, 42: 0.66, 43: 0.58,
    # Spain (LaLiga 140 -> 0.87, LaLiga2 141 -> 0.79)
    140: 0.87, 141: 0.79,
    # Italy (Serie A 135 -> 0.86, Serie B 136 -> 0.78, Serie C 138 -> 0.70)
    135: 0.86, 136: 0.78, 138: 0.70,
    # Germany (Bundesliga 78 -> 0.86, 2.Bundesliga 79 -> 0.79, 3.Liga 80 -> 0.71)
    78: 0.86, 79: 0.79, 80: 0.71,
    # France (Ligue 1 61 -> 0.85, Ligue 2 62 -> 0.77, National 63 -> 0.69)
    61: 0.85, 62: 0.77, 63: 0.69,
    # Portugal, Netherlands, Belgium, Turkey
    94: 0.81, 95: 0.73,
    88: 0.81, 89: 0.72,
    144: 0.80, 145: 0.71,
    203: 0.80, 204: 0.72,
    # Secondary UEFA First/Second Divisions
    179: 0.77, 180: 0.68,  # Scotland
    218: 0.79, 219: 0.69,  # Austria
    207: 0.78, 208: 0.69,  # Switzerland
    119: 0.79, 120: 0.69,  # Denmark
    345: 0.79, 346: 0.69,  # Czechia
    197: 0.78,             # Greece
    235: 0.80, 236: 0.70,  # Russia
    333: 0.76,             # Ukraine
    103: 0.77, 104: 0.68,  # Norway
    113: 0.77, 114: 0.68,  # Sweden
    106: 0.77, 107: 0.68,  # Poland
    210: 0.77,             # Croatia
    286: 0.76,             # Serbia
    283: 0.76,             # Romania
    271: 0.75,             # Hungary
    172: 0.73,             # Bulgaria
    332: 0.73,             # Slovakia
    373: 0.72,             # Slovenia
    318: 0.75,             # Cyprus
    383: 0.76,             # Israel
    419: 0.72,             # Azerbaijan
    389: 0.70,             # Kazakhstan
    244: 0.70,             # Finland
    357: 0.69,             # Ireland
    164: 0.68,             # Iceland
    116: 0.68,             # Belarus
    315: 0.69,             # Bosnia
    327: 0.67,             # Georgia
    310: 0.67,             # Albania
    371: 0.66,             # North Macedonia
    664: 0.68,             # Kosovo
    394: 0.67,             # Moldova
    362: 0.65,             # Lithuania
    365: 0.66,             # Latvia
    329: 0.62,             # Estonia
    342: 0.66,             # Armenia
    355: 0.63,             # Montenegro
    408: 0.63,             # Northern Ireland
    261: 0.63,             # Luxembourg
    110: 0.60,             # Wales
    393: 0.61,             # Malta
    367: 0.59,             # Faroe Islands
    758: 0.48,             # Gibraltar
    312: 0.46, 368: 0.46,  # Andorra
    404: 0.40,             # San Marino
    # Americas (Brazil, Argentina, MLS, Liga MX, South America)
    71: 0.85, 72: 0.76,
    128: 0.83, 129: 0.73,
    253: 0.80,
    262: 0.81,
    239: 0.78, 242: 0.78, 250: 0.76, 265: 0.76, 268: 0.77, 281: 0.74, 344: 0.70,
    # Asia & Oceania (J1/J2/J3, K1/K2, Saudi, Qatar, UAE, Iran, China, Australia, SEA)
    98: 0.79, 99: 0.71, 100: 0.63,
    292: 0.78, 293: 0.70, 294: 0.62,
    307: 0.77, 308: 0.66,
    305: 0.74,
    301: 0.74,
    290: 0.75,
    169: 0.72,
    188: 0.75,
    296: 0.67,
    369: 0.68,
    278: 0.62, 274: 0.61, 340: 0.62, 323: 0.61, 299: 0.63, 330: 0.61, 387: 0.60,
}

CLUB_DIRECT_TIERS: Dict[str, float] = {
    "1899hoffenheim": 0.92,
    "acmilan": 0.96,
    "ac밀란": 0.96,
    "adelaideunited": 0.77,
    "aekathens": 0.85,
    "aek아테": 0.85,
    "ajax": 0.9,
    "alahlijeddah": 0.88,
    "alain": 0.82,
    "alduhailsc": 0.81,
    "algharafa": 0.79,
    "alhilal": 0.91,
    "alhilalsaudifc": 0.91,
    "alittihad": 0.88,
    "alittihadfc": 0.88,
    "aljazira": 0.77,
    "alnassr": 0.89,
    "alrayyansc": 0.79,
    "alsadd": 0.83,
    "alshamal": 0.68,
    "altaawon": 0.81,
    "alwahdafc": 0.78,
    "alwaslfc": 0.8,
    "anderlecht": 0.87,
    "apoel": 0.8,
    "arkadag": 0.64,
    "arsenal": 1.02,
    "asroma": 0.95,
    "astana": 0.73,
    "astonvilla": 0.95,
    "as로마": 0.95,
    "as모나코": 0.94,
    "atalanta": 0.96,
    "athleticclub": 0.96,
    "atlantaunited": 0.81,
    "atleticomadrid": 0.99,
    "at마드": 0.99,
    "azalkmaar": 0.88,
    "a빌라": 0.95,
    "a빌바오": 0.96,
    "barcelona": 1.03,
    "bayerleverkusen": 0.99,
    "bayernmunchen": 1.03,
    "bayernmunich": 1.03,
    "beijingguoan": 0.76,
    "benfica": 0.93,
    "besiktas": 0.87,
    "bgpathum": 0.72,
    "bgpathumunited": 0.72,
    "bg빠툼유": 0.72,
    "bodoglimt": 0.85,
    "bologna": 0.93,
    "borac": 0.7,
    "boracbanjaluka": 0.7,
    "borussiadortmund": 0.97,
    "borussiamonchengladbach": 0.91,
    "bournemouth": 0.94,
    "brentford": 0.93,
    "brest": 0.91,
    "brighton": 0.94,
    "bscyoungboys": 0.83,
    "buriramunited": 0.77,
    "burnley": 0.87,
    "busanipark": 0.73,
    "celje": 0.74,
    "celtavigo": 0.9,
    "celtic": 0.87,
    "cerezoosaka": 0.82,
    "chelsea": 0.97,
    "chengdurongcheng": 0.78,
    "clubbruggekv": 0.89,
    "columbuscrew": 0.85,
    "coventry": 0.84,
    "coventrycity": 0.84,
    "crvenazvezda": 0.84,
    "crystalpalace": 0.93,
    "c오사카": 0.82,
    "daegufc": 0.79,
    "daejeoncitizen": 0.81,
    "dinamozagreb": 0.85,
    "d자그레": 0.85,
    "egnatia": 0.68,
    "eintrachtfrankfurt": 0.95,
    "esteghlalfc": 0.79,
    "everton": 0.92,
    "fcbasel1893": 0.83,
    "fccincinnati": 0.84,
    "fccopenhagen": 0.86,
    "fcmidtjylland": 0.85,
    "fcnoah": 0.68,
    "fcporto": 0.92,
    "fcsb": 0.81,
    "fcseoul": 0.82,
    "fcthun": 0.76,
    "fctokyo": 0.81,
    "fc도쿄": 0.81,
    "fc서울": 0.82,
    "fc신시내": 0.84,
    "fc안양": 0.78,
    "fc툰": 0.76,
    "fenerbahce": 0.89,
    "ferencvaros": 0.82,
    "ferencvarosi": 0.82,
    "feyenoord": 0.91,
    "fiorentina": 0.94,
    "fsvmainz05": 0.91,
    "fulham": 0.94,
    "galatasaray": 0.9,
    "gambaosaka": 0.83,
    "gangwonfc": 0.81,
    "gent": 0.86,
    "gimcheonsangmu": 0.82,
    "girona": 0.92,
    "gwangjufc": 0.81,
    "g오사카": 0.83,
    "hapoelbeersheva": 0.8,
    "h베르세": 0.8,
    "h베르셰": 0.8,
    "incheonunited": 0.76,
    "inter": 1.01,
    "interclubdescaldes": 0.46,
    "intermiami": 0.86,
    "intermilan": 1.01,
    "internacional": 0.89,
    "interturku": 0.71,
    "jejuunited": 0.8,
    "jeonbukmotors": 0.82,
    "johordarultakzim": 0.79,
    "juventus": 0.96,
    "kaa헨트": 0.86,
    "kairat": 0.73,
    "kairatalmaty": 0.73,
    "kashimaantlers": 0.84,
    "kashiwareysol": 0.82,
    "kawasakifrontale": 0.83,
    "kups": 0.71,
    "kups쿠오": 0.71,
    "lafc": 0.85,
    "larne": 0.64,
    "lask": 0.82,
    "lasklinz": 0.82,
    "lazio": 0.95,
    "lechpoznan": 0.82,
    "leeds": 0.87,
    "lens": 0.92,
    "leverkusen": 0.99,
    "levskisofia": 0.76,
    "lille": 0.93,
    "lincolnredimps": 0.48,
    "lincolnredimpsfc": 0.48,
    "lioncity": 0.66,
    "lioncitysailors": 0.66,
    "liverpool": 1.02,
    "losangelesfc": 0.85,
    "lyon": 0.92,
    "l소피아": 0.76,
    "l포즈난": 0.82,
    "machida": 0.84,
    "machidazelvia": 0.84,
    "manchestercity": 1.04,
    "manchesterunited": 0.94,
    "marseille": 0.94,
    "melbournevictory": 0.77,
    "middlesbrough": 0.84,
    "monaco": 0.94,
    "nagoyagrampus": 0.81,
    "napoli": 0.96,
    "nasaf": 0.74,
    "neftchifergana": 0.58,
    "newcastle": 0.95,
    "nice": 0.92,
    "nottinghamforest": 0.94,
    "ogc니스": 0.92,
    "olympiakospiraeus": 0.87,
    "omonia": 0.79,
    "omonianicosia": 0.79,
    "osasuna": 0.9,
    "pakhtakor": 0.74,
    "panathinaikos": 0.85,
    "parisfc": 0.8,
    "parissaintgermain": 1.01,
    "persepolisfc": 0.8,
    "petrocub": 0.69,
    "pohangsteelers": 0.82,
    "porto": 0.92,
    "psg": 1.01,
    "psv": 0.92,
    "psveindhoven": 0.92,
    "rangers": 0.86,
    "rbleipzig": 0.97,
    "rc랑스": 0.92,
    "realbetis": 0.94,
    "realmadrid": 1.04,
    "realsaltlake": 0.82,
    "realsociedad": 0.94,
    "redbullsalzburg": 0.86,
    "rennes": 0.91,
    "roma": 0.95,
    "sanfreccehiroshima": 0.84,
    "scbraga": 0.89,
    "scfreiburg": 0.93,
    "seouleland": 0.74,
    "servettefc": 0.8,
    "sevilla": 0.91,
    "shakhtardonetsk": 0.85,
    "shandongtaishan": 0.78,
    "shanghaiport": 0.8,
    "shanghaishenhua": 0.8,
    "sheffieldutd": 0.86,
    "sh도네츠": 0.85,
    "slaviapraha": 0.87,
    "slovanbratislava": 0.79,
    "sl벤피카": 0.93,
    "spartapraha": 0.86,
    "sportingcp": 0.93,
    "stadebrestois29": 0.91,
    "stlouiscity": 0.79,
    "strasbourg": 0.89,
    "sturmgraz": 0.84,
    "sunderland": 0.85,
    "suwonfc": 0.8,
    "s그라츠": 0.84,
    "s알이티": 0.88,
    "taipo": 0.58,
    "tns": 0.6,
    "thenewsaints": 0.6,
    "torino": 0.9,
    "tottenham": 0.95,
    "trabzonspor": 0.84,
    "twente": 0.87,
    "udinese": 0.89,
    "ulsanhyundai": 0.84,
    "unionberlin": 0.9,
    "unionstgilloise": 0.88,
    "universitateacraiova": 0.79,
    "urawared": 0.83,
    "urawareddiamonds": 0.83,
    "u알와흐": 0.78,
    "u알자지": 0.77,
    "u크라이": 0.79,
    "valencia": 0.9,
    "vfbstuttgart": 0.95,
    "vikingur": 0.69,
    "vikingurreykjavik": 0.69,
    "viktoriaplzen": 0.85,
    "villarreal": 0.95,
    "visselkobe": 0.85,
    "werderbremen": 0.91,
    "westham": 0.92,
    "wolverhampton": 0.91,
    "wolves": 0.91,
    "yokohamafmarinos": 0.83,
    # --- Top-5 Leagues Mid/Lower Clubs & Major Secondary League Clubs (prevents intra-league tier inversion!) ---
    "ipswich": 0.88,
    "leicester": 0.89,
    "southampton": 0.88,
    "luton": 0.83,
    "rayovallecano": 0.9,
    "mallorca": 0.9,
    "getafe": 0.89,
    "alaves": 0.88,
    "espanyol": 0.88,
    "laspalmas": 0.87,
    "leganes": 0.87,
    "valladolid": 0.86,
    "elche": 0.85,
    "levante": 0.84,
    "como": 0.89,
    "genoa": 0.89,
    "parma": 0.88,
    "verona": 0.88,
    "cagliari": 0.88,
    "empoli": 0.87,
    "lecce": 0.87,
    "monza": 0.86,
    "venezia": 0.86,
    "sassuolo": 0.85,
    "vflwolfsburg": 0.91,
    "wolfsburg": 0.91,
    "fcaugsburg": 0.89,
    "augsburg": 0.89,
    "1fcheidenheim": 0.88,
    "heidenheim": 0.88,
    "fcstpauli": 0.87,
    "stpauli": 0.87,
    "vflbochum": 0.86,
    "bochum": 0.86,
    "holsteinkiel": 0.85,
    "1fckoln": 0.85,
    "hamburgersv": 0.85,
    "toulouse": 0.89,
    "reims": 0.88,
    "nantes": 0.88,
    "auxerre": 0.87,
    "saintetienne": 0.86,
    "lehavre": 0.86,
    "angers": 0.86,
    "montpellier": 0.85,
    "lorient": 0.84,
    "metz": 0.84,
    "utrecht": 0.85,
    "goaheadeagles": 0.83,
    "necnijmegen": 0.83,
    "spartarotterdam": 0.82,
    "heerenveen": 0.82,
    "guimaraes": 0.86,
    "famalicao": 0.83,
    "genk": 0.87,
    "antwerp": 0.85,
    "cerclebrugge": 0.83,
    "sinttruiden": 0.82,
    "istanbulbasaksehir": 0.84,
    "samsunspor": 0.82,
    "paok": 0.86,
    "qarabag": 0.83,
    "malmoff": 0.83,
    "molde": 0.82,
    "brann": 0.82,
    "viking": 0.81,
    "lillestrom": 0.77,
    "djurgardensif": 0.81,
    "elfsborg": 0.8,
    "bkhacken": 0.8,
    "hammarbyff": 0.8,
    "mjallby": 0.79,
    "brondby": 0.83,
    "fcnordsjaelland": 0.82,
    "aarhus": 0.81,
    "rapidvienna": 0.82,
    "austriavienna": 0.8,
    "fclugano": 0.81,
    "fczurich": 0.8,
    "stgallen": 0.8,
    "legiawarszawa": 0.82,
    "jagiellonia": 0.81,
    "jagielloniabialystok": 0.81,
    "rakowczestochowa": 0.81,
    "dynamokyiv": 0.83,
    "maccabitelaviv": 0.82,
    "maccabihaifa": 0.81,
    "ludogorets": 0.8,
    "cfr1907cluj": 0.79,
    "pafos": 0.8,
    "olimpijaljubljana": 0.75,
    "kaunozalgiris": 0.67,
    "iberia1999": 0.68,
    "araratarmenia": 0.69,
    "flamengo": 0.9,
    "palmeiras": 0.9,
    "corinthians": 0.87,
    "fluminense": 0.87,
    "clubamerica": 0.85,
    "estudianteslp": 0.85,
    # --- Namesake Disambiguation Entries (non-Top-5 clubs sharing giant names!) ---
    "barcelonasc": 0.8,
    "arsenalsarandi": 0.76,
    "arsenaltula": 0.72,
    "liverpoolmontevideo": 0.78,
    "evertondevina": 0.77,
    "virtusentella": 0.73,
    "virtusverona": 0.69,
    "dinamobrest": 0.69,
    # --- Korean direct keys retained for instant hit ---
    "가시마a": 0.84,
    "가시와r": 0.82,
    "가와사키": 0.83,
    "갈라타사라이": 0.9,
    "강원fc": 0.81,
    "광주fc": 0.81,
    "김천상무": 0.82,
    "나고야g": 0.81,
    "나사프": 0.74,
    "나폴리": 0.96,
    "네프페르": 0.58,
    "노아": 0.68,
    "노팅엄f": 0.94,
    "뉴캐슬": 0.95,
    "뉴캐슬u": 0.95,
    "니스": 0.92,
    "대구fc": 0.79,
    "대전하나": 0.81,
    "더뉴세인츠": 0.6,
    "도르트문": 0.97,
    "도르트문트": 0.97,
    "도쿄베르": 0.81,
    "디나모민스크": 0.69,
    "디나모자그레브": 0.85,
    "디나모키이우": 0.83,
    "라르네": 0.64,
    "라이언시": 0.66,
    "라이프치": 0.97,
    "라치오": 0.95,
    "레기아": 0.82,
    "레버쿠젠": 0.99,
    "레알마드리드": 1.04,
    "레알소시": 0.94,
    "레알솔트": 0.82,
    "레인저스": 0.86,
    "로마": 0.95,
    "루도고레츠": 0.8,
    "리버풀": 1.02,
    "리옹": 0.92,
    "리즈u": 0.87,
    "릴": 0.93,
    "릴osc": 0.93,
    "릴레스트": 0.77,
    "링컨레드": 0.48,
    "마르세유": 0.94,
    "마치다": 0.84,
    "마치다z": 0.84,
    "맨시티": 1.04,
    "맨유": 0.94,
    "맨체스u": 0.94,
    "맨체스터시티": 1.04,
    "맨체스터유나이티드": 0.94,
    "멜버른시티": 0.78,
    "멜버빅토": 0.77,
    "모나코": 0.94,
    "미들즈브": 0.84,
    "미트윌란": 0.85,
    "바르셀로나": 1.03,
    "바이뮌헨": 1.03,
    "바이에른": 1.03,
    "바이에른뮌헨": 1.03,
    "바젤": 0.83,
    "발카니": 0.69,
    "밴쿠화이": 0.83,
    "번리": 0.87,
    "베식타시": 0.87,
    "베이징궈": 0.76,
    "베티스": 0.94,
    "벤피카": 0.93,
    "보되글림": 0.85,
    "보되글림트": 0.85,
    "보라츠": 0.7,
    "본머스": 0.94,
    "볼로냐": 0.93,
    "부리람": 0.77,
    "부리람u": 0.77,
    "부산아이": 0.73,
    "브라가": 0.89,
    "브라이턴": 0.94,
    "브레스투": 0.91,
    "브레스트": 0.91,
    "브렌트퍼": 0.93,
    "비르투스": 0.4,
    "비셀고베": 0.85,
    "비야레알": 0.95,
    "비킹구르": 0.69,
    "빅토리아플젠": 0.85,
    "빌바오": 0.96,
    "산둥타이": 0.78,
    "산타콜로마": 0.46,
    "산프히로": 0.84,
    "상하선화": 0.8,
    "상하하이": 0.8,
    "샤흐타르": 0.85,
    "샴록": 0.7,
    "샴록로버스": 0.7,
    "서울이랜": 0.74,
    "선덜랜드": 0.85,
    "세르베트": 0.8,
    "세인시티": 0.79,
    "센트매리": 0.75,
    "셀틱": 0.87,
    "셰필드u": 0.86,
    "소시에다": 0.94,
    "수원fc": 0.8,
    "수원삼성": 0.75,
    "슈투트가": 0.95,
    "스타드렌": 0.91,
    "스파르타프라하": 0.86,
    "스파프라": 0.86,
    "스포르cp": 0.93,
    "스포르팅": 0.93,
    "슬라비아프라하": 0.87,
    "슬라프라": 0.87,
    "슬로반브": 0.79,
    "시드니fc": 0.78,
    "시애사운": 0.83,
    "신트트라": 0.82,
    "아르카다": 0.64,
    "아스널": 1.02,
    "아스타나": 0.73,
    "아약스": 0.9,
    "아탈란타": 0.96,
    "안더레흐": 0.87,
    "안더레흐트": 0.87,
    "알가라파": 0.79,
    "알나스르": 0.89,
    "알두하일": 0.81,
    "알라이얀": 0.79,
    "알사드": 0.83,
    "알샤말": 0.68,
    "알아인": 0.82,
    "알아흘리": 0.88,
    "알아흘사": 0.88,
    "알와슬": 0.8,
    "알이티사": 0.88,
    "알이티하드": 0.88,
    "알크마르": 0.88,
    "알타아원": 0.81,
    "알힐랄": 0.91,
    "애들유나": 0.77,
    "애스턴빌": 0.95,
    "애스턴빌라": 0.95,
    "야기엘로니아": 0.81,
    "에그나티": 0.68,
    "에버턴": 0.92,
    "에스칼데": 0.46,
    "에스테글": 0.79,
    "영보이스": 0.83,
    "오모니아": 0.79,
    "올랜시티": 0.82,
    "올림류블": 0.75,
    "올림피아": 0.87,
    "올림피아코스": 0.87,
    "요코fm": 0.83,
    "요코마리": 0.83,
    "요코하마fm": 0.83,
    "우라와r": 0.83,
    "울버햄w": 0.91,
    "울버햄튼": 0.91,
    "울산hd": 0.84,
    "웨스트햄": 0.92,
    "위니옹sg": 0.88,
    "유벤투스": 0.96,
    "인천유나": 0.76,
    "인터마이": 0.86,
    "인터밀란": 1.01,
    "인테르": 1.01,
    "인테르나치오날레밀라노": 1.01,
    "잘츠부르": 0.86,
    "전북현대": 0.82,
    "제주skfc": 0.8,
    "조호르dt": 0.79,
    "조호르다": 0.79,
    "청두룽청": 0.78,
    "첼레": 0.74,
    "첼시": 0.97,
    "츠르베나": 0.84,
    "카이라트": 0.73,
    "코번트리": 0.84,
    "코펜하겐": 0.86,
    "콜럼크루": 0.85,
    "크리스털": 0.93,
    "클락스비크": 0.61,
    "클럽브뤼헤": 0.89,
    "클루지": 0.79,
    "클뤼브뤼": 0.89,
    "킷치": 0.62,
    "타이포fc": 0.58,
    "토트넘": 0.95,
    "트라브존": 0.84,
    "트벤테": 0.87,
    "파나티나": 0.85,
    "파나티나이코스": 0.85,
    "파리fc": 0.8,
    "파리생제": 1.01,
    "파리생제르맹": 1.01,
    "파옥": 0.86,
    "파흐타코": 0.74,
    "페네르sk": 0.89,
    "페네르바체": 0.89,
    "페네르바흐체": 0.89,
    "페렌츠바": 0.82,
    "페르세폴": 0.8,
    "페예노르": 0.91,
    "페예노르트": 0.91,
    "페트로쿠브": 0.69,
    "포르투": 0.92,
    "포항": 0.82,
    "포항스틸": 0.82,
    "풀럼": 0.94,
    "프라이부": 0.93,
    "프랑크푸": 0.95,
    "플젠": 0.85,
    "피오렌티": 0.94,
    "호펜하임": 0.92,
    "히로시마": 0.84,
}

# Build exact + affix-stripped club tier index (ZERO arbitrary substring matching!)
_CLUB_TIER_BY_EXACT_OR_AFFIX: Dict[str, float] = {}
for _ck, _cv in CLUB_DIRECT_TIERS.items():
    _cnk = normalize_alias_key(_ck)
    if _cnk:
        _CLUB_TIER_BY_EXACT_OR_AFFIX[_cnk] = _cv
        # Do NOT strip 'sc' off `barcelonasc` so `barcelonasc` (0.80) never overwrites `barcelona` (1.03)!
        if _cnk not in ("barcelonasc",):
            _c_core = _strip_club_affixes(_cnk)
            if _c_core and len(_c_core) >= 3 and _c_core not in _CLUB_TIER_BY_EXACT_OR_AFFIX:
                _CLUB_TIER_BY_EXACT_OR_AFFIX[_c_core] = _cv

# Allowed domestic league IDs for European clubs whose plain names are shared by South American / lower-division clubs
_NAMESAKE_ALLOWED_DOMESTIC_LIDS: Dict[str, Tuple[int, ...]] = {
    "arsenal": (39, 45, 48),
    "아스널": (39, 45, 48),
    "liverpool": (39, 45, 48),
    "리버풀": (39, 45, 48),
    "everton": (39, 40, 45, 48),
    "에버턴": (39, 40, 45, 48),
    "barcelona": (140, 143, 556),
    "바르셀로나": (140, 143, 556),
    "바르셀로": (140, 143, 556),
    "brest": (61, 62, 66),
    "브레스트": (61, 62, 66),
    "virtus": (404,),
    "비르투스": (404,),
}

# Reserve / B-Team / II-Team pattern (e.g., `Jong Ajax`, `Porto B`, `Real Madrid Castilla`, `Milan Futuro`, `Juventus Next Gen`, `Dortmund II`)
_RESERVE_CLUB_RE = re.compile(
    r"^(?:jong\s+|용\s*)|"
    r"(?:\s+(?:ii|2|b|reserves?|castilla|futuro|next\s*gen|atletic|atl[eé]tico\s*b))$|"
    r"(?:리저브|2군|B팀)$",
    re.IGNORECASE,
)

NATIONAL_TEAM_TIERS: Dict[str, float] = {
    "아르헨티나": 1.02, "argentina": 1.02,
    "프랑스": 1.02, "france": 1.02,
    "스페인": 1.02, "spain": 1.02,
    "잉글랜드": 1.01, "england": 1.01,
    "브라질": 1.0, "brazil": 1.0,
    "포르투갈": 0.99, "portugal": 0.99,
    "네덜란드": 0.98, "netherlands": 0.98,
    "독일": 0.98, "germany": 0.98,
    "이탈리아": 0.97, "italy": 0.97,
    "벨기에": 0.96, "belgium": 0.96,
    "콜롬비아": 0.95, "colombia": 0.95,
    "우루과이": 0.95, "uruguay": 0.95,
    "크로아티아": 0.93, "croatia": 0.93,
    "모로코": 0.91, "morocco": 0.91,
    "일본": 0.9, "japan": 0.9,
    "스위스": 0.89, "switzerland": 0.89,
    "오스트리아": 0.89, "austria": 0.89,
    "덴마크": 0.89, "denmark": 0.89,
    "미국": 0.88, "usa": 0.88,
    "세네갈": 0.88, "senegal": 0.88,
    "튀르키예": 0.88, "터키": 0.88, "turkey": 0.88, "turkiye": 0.88,
    "대한민국": 0.87, "한국": 0.87, "southkorea": 0.87, "korearepublic": 0.87,
    "멕시코": 0.87, "mexico": 0.87,
    "에콰도르": 0.87, "ecuador": 0.87,
    "이란": 0.86, "iran": 0.86,
    "우크라이나": 0.86, "ukraine": 0.86,
    "세르비아": 0.86, "serbia": 0.86,
    "폴란드": 0.85, "poland": 0.85,
    "스웨덴": 0.85, "sweden": 0.85,
    "나이지리아": 0.85, "nigeria": 0.85,
    "노르웨이": 0.85, "norway": 0.85,
    "호주": 0.84, "australia": 0.84,
    "캐나다": 0.84, "canada": 0.84,
    "코트디부아르": 0.84, "체코": 0.84, "czechrepublic": 0.84,
    "웨일스": 0.83, "wales": 0.83,
    "이집트": 0.83, "egypt": 0.83,
    "알제리": 0.83, "algeria": 0.83,
    "스코틀랜드": 0.83, "scotland": 0.83,
    "그리스": 0.83, "greece": 0.83,
    "헝가리": 0.83, "hungary": 0.83,
    "루마니아": 0.82, "romania": 0.82,
    "슬로바키아": 0.82, "slovakia": 0.82,
    "카메룬": 0.81, "cameroon": 0.81,
    "슬로베니아": 0.81, "slovenia": 0.81,
    "파라과이": 0.81, "paraguay": 0.81,
    "조지아": 0.81, "georgia": 0.81,
    "칠레": 0.8, "chile": 0.8,
    "베네수엘라": 0.8, "venezuela": 0.8,
    "말리": 0.8, "튀니지": 0.8,
    "아일랜드": 0.79, "ireland": 0.79,
    "페루": 0.79, "peru": 0.79,
    "가나": 0.79,
    "알바니아": 0.79, "albania": 0.79,
    "파나마": 0.78,
    "코스타리카": 0.77,
    "남아공": 0.77,
    "사우디아라비아": 0.77, "사우디": 0.77, "saudiarabia": 0.77,
    "우즈베키스탄": 0.77, "uzbekistan": 0.77,
    "핀란드": 0.77,
    "이스라엘": 0.77,
    "자메이카": 0.76,
    "카타르": 0.76, "qatar": 0.76,
    "이라크": 0.76, "iraq": 0.76,
    "아이슬란드": 0.76,
    "보스니아": 0.76,
    "요르단": 0.75, "jordan": 0.75,
    "북마케도니아": 0.74, "몬테네그로": 0.74, "불가리아": 0.74, "북아일랜드": 0.74,
    "볼리비아": 0.73, "코소보": 0.73,
    "uae": 0.72, "아랍에미리트": 0.72, "온두라스": 0.72,
    "오만": 0.69, "oman": 0.69, "바레인": 0.69, "bahrain": 0.69, "아르메니아": 0.69,
    "엘살바도르": 0.68, "벨라루스": 0.68, "룩셈부르크": 0.68,
    "카자흐스탄": 0.67, "아제르바이잔": 0.67,
    "시리아": 0.65, "팔레스타인": 0.65, "키프로스": 0.65,
    "에스토니아": 0.64,
    "북한": 0.63, "northkorea": 0.63, "타지키스탄": 0.63, "라트비아": 0.63, "리투아니아": 0.63, "몰도바": 0.63,
    "키르기스스탄": 0.62,
    "중국": 0.6, "china": 0.6, "chinapr": 0.6, "태국": 0.6, "thailand": 0.6, "페로제도": 0.6,
    "베트남": 0.59, "vietnam": 0.59, "인도네시아": 0.59, "indonesia": 0.59, "레바논": 0.59,
    "쿠웨이트": 0.58,
    "말레이시아": 0.56, "malaysia": 0.56,
    "몰타": 0.55,
    "인도": 0.54, "india": 0.54,
    "필리핀": 0.52,
    "싱가포르": 0.5,
    "홍콩": 0.49,
    "미얀마": 0.46,
    "대만": 0.45,
    "안도라": 0.44,
    "지브롤터": 0.43,
    "리히텐슈타인": 0.42,
    "산마리노": 0.38,
}

# Complete 211-Country Men's Senior National Team ISO Tier Index (prevents unmapped microstates like Brunei/Bhutan from defaulting to 0.74!)
NATIONAL_TEAM_TIERS_BY_ISO: Dict[str, float] = {
    "ru": 0.82, "ba": 0.76, "cd": 0.79, "bf": 0.78, "cv": 0.77, "ao": 0.77, "gn": 0.77,
    "ga": 0.76, "gq": 0.76, "zm": 0.75, "bj": 0.74, "tz": 0.71, "ug": 0.72, "ke": 0.71,
    "mz": 0.72, "na": 0.70, "mr": 0.70, "gm": 0.71, "gw": 0.70, "zw": 0.71, "mw": 0.68,
    "mg": 0.68, "km": 0.70, "cg": 0.69, "tg": 0.71, "sl": 0.68, "rw": 0.68, "bi": 0.66,
    "ly": 0.69, "sd": 0.68, "ne": 0.67, "cf": 0.65, "bw": 0.67, "et": 0.65, "lr": 0.64,
    "ls": 0.62, "sz": 0.60, "ss": 0.58, "td": 0.58, "er": 0.55, "dj": 0.50, "so": 0.48,
    "mu": 0.52,
    "nz": 0.76, "nc": 0.56, "fj": 0.54, "sb": 0.54, "pg": 0.53, "vu": 0.52, "ws": 0.44, "to": 0.40,
    "gt": 0.73, "ht": 0.73, "tt": 0.72, "cw": 0.73, "sr": 0.73, "ni": 0.67, "cu": 0.65,
    "do": 0.64, "gy": 0.62, "pr": 0.58, "ag": 0.57, "bb": 0.54, "gd": 0.56, "dm": 0.50,
    "bz": 0.52, "bs": 0.46,
    "tm": 0.60, "ye": 0.56, "af": 0.54, "bd": 0.48, "np": 0.48, "kh": 0.49, "la": 0.45,
    "mv": 0.47, "pk": 0.46, "lk": 0.46, "mn": 0.44, "bt": 0.42, "tl": 0.43, "bn": 0.41, "mo": 0.40,
}
for _nt_k, _nt_v in NATIONAL_TEAM_TIERS.items():
    _nt_iso = national_team_country_code(_nt_k)
    if _nt_iso:
        NATIONAL_TEAM_TIERS_BY_ISO[_nt_iso] = _nt_v

# Dedicated Women's Senior National Team ISO Tiers (e.g., North Korea W 0.94, Japan W 0.95, USA W 0.98 vs Argentina W 0.78!)
WOMENS_NATIONAL_TIERS_BY_ISO: Dict[str, float] = {
    "es": 0.99, "us": 0.98, "gb-eng": 0.98, "de": 0.96, "se": 0.95, "fr": 0.95,
    "jp": 0.95, "kp": 0.94, "br": 0.94, "ca": 0.93, "nl": 0.93, "au": 0.92,
    "no": 0.90, "dk": 0.89, "it": 0.89, "co": 0.87, "cn": 0.86, "is": 0.86,
    "at": 0.85, "be": 0.85, "pt": 0.85, "kr": 0.84, "ch": 0.84, "ie": 0.83,
    "gb-sct": 0.82, "fi": 0.81, "pl": 0.82, "cz": 0.80, "gb-wls": 0.80,
    "ng": 0.83, "za": 0.79, "ma": 0.78, "zm": 0.78, "gh": 0.75, "cm": 0.76,
    "mx": 0.82, "ar": 0.78, "cl": 0.77, "py": 0.74, "uy": 0.73, "ve": 0.75,
    "nz": 0.81, "vn": 0.74, "ph": 0.74, "tw": 0.72, "th": 0.72, "uz": 0.72,
    "in": 0.66, "my": 0.56, "id": 0.56, "hk": 0.56, "sg": 0.52,
}

# Dedicated Women's Club Tiers (prevents Men's 1st-team tiers from polluting UWCL/WSL/Liga F/WK-League)
WOMENS_CLUB_TIERS: Dict[str, float] = {
    "barcelona": 1.00, "바르셀로나": 1.00, "바르셀로": 1.00,
    "lyon": 0.99, "리옹": 0.99, "올랭피크리옹": 0.99,
    "chelsea": 0.97, "첼시": 0.97,
    "arsenal": 0.95, "아스널": 0.95,
    "bayernmunich": 0.95, "bayernmunchen": 0.95, "바이에른": 0.95, "바이뮌헨": 0.95,
    "vflwolfsburg": 0.95, "wolfsburg": 0.95, "볼프스부": 0.95, "볼프스부르크": 0.95,
    "manchestercity": 0.95, "맨시티": 0.95, "맨체스c": 0.95,
    "parissaintgermain": 0.94, "psg": 0.94, "파리생제": 0.94,
    "realmadrid": 0.92, "레알마드": 0.92, "레알마드리드": 0.92,
    "roma": 0.90, "asroma": 0.90, "로마": 0.90, "as로마": 0.90,
    "juventus": 0.91, "유벤투스": 0.91,
    "manchesterunited": 0.90, "맨유": 0.90, "맨체스u": 0.90,
}

LEAGUE_NAME_HINTS: Tuple[Tuple[str, float], ...] = (
    ("gibraltar", 0.48), ("지브롤터", 0.48),
    ("andorra", 0.46), ("안도라", 0.46),
    ("san marino", 0.40), ("산마리노", 0.40),
    ("faroe", 0.59), ("페로", 0.59),
    ("cymru", 0.60), ("wales", 0.60),
    ("malta", 0.61),
    ("estonia", 0.62), ("meistriliiga", 0.62),
    ("luxembourg", 0.63),
    ("northern ireland", 0.63), ("nifl", 0.63),
    ("lithuania", 0.65), ("a lyga", 0.65),
    ("latvia", 0.66), ("virsliga", 0.66),
    ("kategoria superiore", 0.67), ("albania", 0.67),
    ("erovnuli", 0.67),
    ("kosovo", 0.68),
    ("moldova", 0.67),
    ("vysshaya", 0.68),
    ("premijer liga", 0.69),
    ("veikkausliiga", 0.70),
    ("kazakhstan", 0.70),
    ("prva liga", 0.72),
    ("parva liga", 0.73),
    ("nb i", 0.75),
    ("liga i", 0.76),
    ("ekstraklasa", 0.77),
    ("allsvenskan", 0.77),
    ("eliteserien", 0.77),
    ("superliga", 0.79),
    ("eredivisie", 0.82),
    ("primeira liga", 0.82),
)


def is_cup_or_international(comp_id: Optional[int], comp_name: str = "") -> bool:
    cn = str(comp_name or "").lower()
    return (comp_id in CONTINENTAL_COMP_IDS) or any(
        kw in cn
        for kw in (
            "champions", "europa", "conference", "acl", "cup", "컵", "fa컵", "포칼",
            "friendly", "친선", "world", "euro", "asian", "nations", "qualif", "예선", "평가전", "intl",
        )
    )


_LOWER_DIVISION_LEAGUE_IDS: set[int] = {
    40, 41, 42, 43,      # England: Championship, League One, League Two, National League
    141,                 # Spain: LaLiga 2
    136, 138,            # Italy: Serie B, Serie C
    79, 80,              # Germany: 2. Bundesliga, 3. Liga
    62, 63,              # France: Ligue 2, National
    95,                  # Portugal: Liga Portugal 2
    89,                  # Netherlands: Eerste Divisie
    145,                 # Belgium: Challenger Pro League
    204,                 # Turkey: 1. Lig
    180, 219, 208, 120, 346, 236, 104, 114, 107,  # UEFA 2nd divisions
    72, 129,             # Brazil Serie B, Argentina Primera Nacional
    99, 100,             # Japan: J2, J3
    293, 294,            # Korea: K League 2, K3
    308,                 # Saudi Division 1
}


def _lookup_league_baseline_tier(
    league_id: Optional[int],
    league_name: str,
    recent_league_ids: Sequence[int],
    *,
    is_w: bool = False,
) -> Optional[float]:
    if is_w:
        ln_w = str(league_name or "").casefold()
        if any(k in ln_w for k in ("nwsl", "wsl", "women's super league")):
            return 0.88
        if any(k in ln_w for k in ("uwcl", "women's champions")):
            return 0.88
        if any(k in ln_w for k in ("liga f", "frauen", "premiere ligue", "feminine", "femminile")):
            return 0.86
        if any(k in ln_w for k in ("damallsvenskan", "toppserien")):
            return 0.82
        if any(k in ln_w for k in ("we리그", "we league", "wk리그", "wk league")):
            return 0.79
        return 0.78

    dom_vals = [
        GLOBAL_LEAGUE_TIERS[int(lid)]
        for lid in recent_league_ids
        if lid and int(lid) in GLOBAL_LEAGUE_TIERS and int(lid) not in CONTINENTAL_COMP_IDS
    ]
    if dom_vals:
        return round(sum(dom_vals) / len(dom_vals), 3)

    if league_id and int(league_id) in GLOBAL_LEAGUE_TIERS and int(league_id) not in CONTINENTAL_COMP_IDS:
        return GLOBAL_LEAGUE_TIERS[int(league_id)]

    ln_low = str(league_name or "").casefold()
    if "efl챔" in ln_low or "챔피언십" in ln_low or "championship" in ln_low:
        return 0.82
    if "리그원" in ln_low or "league one" in ln_low:
        return 0.74
    if "리그투" in ln_low or "league two" in ln_low:
        return 0.66
    if "epl" in ln_low or "프리미어" in ln_low or "premier league" in ln_low:
        return 0.88
    if "라리가2" in ln_low or "laliga 2" in ln_low or "segunda" in ln_low:
        return 0.79
    if "라리가" in ln_low or "laliga" in ln_low:
        return 0.87
    if "세리에b" in ln_low or "serie b" in ln_low:
        return 0.78
    if "세리에a" in ln_low or "serie a" in ln_low:
        return 0.86
    if "분데스2" in ln_low or "독일2" in ln_low or "2. 분데스" in ln_low or "2. bundesliga" in ln_low:
        return 0.79
    if "분데스" in ln_low or "bundesliga" in ln_low:
        return 0.86
    if "리그2" in ln_low or "프리그2" in ln_low or "ligue 2" in ln_low:
        return 0.77
    if "리그1" in ln_low or "프리그1" in ln_low or "리그앙" in ln_low or "ligue 1" in ln_low:
        return 0.85
    if "j2" in ln_low:
        return 0.71
    if "j3" in ln_low:
        return 0.63
    if "j1" in ln_low:
        return 0.79
    if "k리그2" in ln_low or "k league 2" in ln_low:
        return 0.70
    if "k리그1" in ln_low or "k league 1" in ln_low:
        return 0.78
    if "에이르스터" in ln_low or "eerste" in ln_low:
        return 0.72
    if "에레디비" in ln_low or "프리메이라" in ln_low:
        return 0.81
    if "쉬페르" in ln_low:
        return 0.80
    if "사우디" in ln_low:
        return 0.77
    if "mls" in ln_low or "메이저리그사커" in ln_low:
        return 0.80
    if "호주" in ln_low or "a리그" in ln_low or "a-league" in ln_low:
        return 0.75
    for kw, val in LEAGUE_NAME_HINTS:
        if kw in ln_low:
            return val
    return None


def _resolve_active_domestic_division(
    league_id: Optional[int],
    league_name: str,
    recent_league_ids: Sequence[int],
) -> Tuple[Optional[int], Optional[float], bool]:
    """Identify a club's actual current domestic division `(dom_lid, dom_base, is_lower_div)`.

    Prevents static `CLUB_DIRECT_TIERS` from assigning old 1st-division giant ratings to relegated 2nd-division clubs
    (`Wolves` / `West Ham` in Championship, `Sagan Tosu` / `Sapporo` in J2) or old 2nd-division ratings to promoted
    1st-division clubs (`Paris FC` in Ligue 1, `Leeds` in EPL), while preserving full cross-division gaps in Cups/Playoffs.
    """
    dom_lids = [
        int(lid)
        for lid in (recent_league_ids or ())
        if lid and int(lid) in GLOBAL_LEAGUE_TIERS and int(lid) not in CONTINENTAL_COMP_IDS
    ]
    if dom_lids:
        counts: Dict[int, int] = {}
        first_pos: Dict[int, int] = {}
        for idx, dl in enumerate(dom_lids):
            counts[dl] = counts.get(dl, 0) + 1
            first_pos.setdefault(dl, idx)
        prim_lid = sorted(counts.keys(), key=lambda k: (-counts[k], first_pos[k]))[0]
        return prim_lid, GLOBAL_LEAGUE_TIERS[prim_lid], (prim_lid in _LOWER_DIVISION_LEAGUE_IDS)

    ln_low = str(league_name or "").casefold()
    is_playoff_or_cup = bool(
        is_cup_or_international(league_id, league_name)
        or "승강" in ln_low
        or re.search(r"(?:^|[^a-z])po(?:$|[^a-z])", ln_low)
    )
    if is_playoff_or_cup:
        return None, None, False

    if league_id and int(league_id) in GLOBAL_LEAGUE_TIERS and int(league_id) not in CONTINENTAL_COMP_IDS:
        dl = int(league_id)
        return dl, GLOBAL_LEAGUE_TIERS[dl], (dl in _LOWER_DIVISION_LEAGUE_IDS)

    if not league_id and ln_low:
        str_base = _lookup_league_baseline_tier(None, league_name, (), is_w=False)
        if str_base is not None:
            is_low_str = any(
                tok in ln_low
                for tok in (
                    "efl챔", "챔피언십", "championship", "리그원", "league one", "리그투", "league two",
                    "라리가2", "laliga 2", "segunda", "세리에b", "serie b", "분데스2", "독일2", "2. bundesliga",
                    "리그2", "프리그2", "ligue 2", "에이르스터", "eerste", "j2", "j3", "k리그2", "k league 2",
                )
            )
            return None, str_base, is_low_str

    return None, None, False


def infer_team_tier(
    team_name: str,
    league_id: Optional[int] = None,
    league_name: str = "",
    recent_league_ids: Sequence[int] = (),
) -> float:
    """Return collision-safe, current-division-synchronized strength tier (~0.38 to ~1.04)."""
    raw = str(team_name or "").strip()
    is_w = is_womens_team(raw, league_name)
    age_grp = extract_age_group(raw, league_name)
    nat_iso = national_team_country_code(raw)

    base_raw = raw
    if is_w and re.search(r"[가-힣]w$", base_raw, re.IGNORECASE):
        base_raw = base_raw[:-1].strip()
    base_raw = re.sub(r"\s*(?:여자|위민|여성|W)$", "", base_raw, flags=re.IGNORECASE).strip() or raw
    if age_grp:
        base_raw = re.sub(r"(?:^|[\s_\-])(?:u[\s_\-]?|under[\s_\-]?)\d{1,2}\b|\d{1,2}세이하", "", base_raw, flags=re.IGNORECASE).strip() or base_raw

    nk = normalize_alias_key(base_raw)
    en_nk = normalize_alias_key(translate_team_name(base_raw, ""))

    # 1) National Teams (Men's Senior, Women's Senior, and U23/U20/U17 Youth National Teams)
    if nat_iso:
        if is_w:
            if nat_iso in WOMENS_NATIONAL_TIERS_BY_ISO:
                w_tier = WOMENS_NATIONAL_TIERS_BY_ISO[nat_iso]
            else:
                m_ref = NATIONAL_TEAM_TIERS_BY_ISO.get(nat_iso, 0.66)
                w_tier = min(0.82, max(0.45, round(m_ref - 0.04, 3)))
            return min(w_tier, 0.90) if age_grp else w_tier

        sen_tier = NATIONAL_TEAM_TIERS_BY_ISO.get(nat_iso)
        if sen_tier is None:
            for cand in (nk, en_nk):
                if cand in NATIONAL_TEAM_TIERS:
                    sen_tier = NATIONAL_TEAM_TIERS[cand]
                    break
        if sen_tier is None:
            sen_tier = 0.65

        if age_grp:
            if sen_tier >= 0.96:
                return 0.90
            if sen_tier >= 0.89:
                return 0.87
            if sen_tier >= 0.84:
                return 0.85
            return sen_tier
        return sen_tier

    # 2) Women's Clubs (never inherit Men's 1st-team `CLUB_DIRECT_TIERS`!)
    if is_w:
        for cand in (nk, en_nk, _strip_club_affixes(nk), _strip_club_affixes(en_nk)):
            if cand and cand in WOMENS_CLUB_TIERS:
                return WOMENS_CLUB_TIERS[cand]
        return _lookup_league_baseline_tier(league_id, league_name, recent_league_ids, is_w=True) or 0.78

    # 3) Youth Academy Clubs (`Arsenal U21` in EFL Trophy) & Reserve / B-Teams (`Jong Ajax`, `Milan Futuro`, `Porto B`)
    is_reserve_club = bool(_RESERVE_CLUB_RE.search(raw) or _RESERVE_CLUB_RE.search(translate_team_name(raw, league_name)))
    if age_grp or is_reserve_club:
        lg_base = _lookup_league_baseline_tier(league_id, league_name, recent_league_ids, is_w=False)
        if age_grp and not is_reserve_club:
            return min(lg_base, 0.72) if lg_base is not None else 0.70
        return min(lg_base, 0.76) if lg_base is not None else 0.73

    # 4) Men's Senior Clubs — Exact / Affix-Stripped Lookup synchronized with Active Domestic Division
    _active_lid, active_dom_base, active_is_lower_div = _resolve_active_domestic_division(
        league_id, league_name, recent_league_ids
    )
    known_dom_lids = [
        int(lid) for lid in list(recent_league_ids) + ([int(league_id)] if league_id else [])
        if lid and int(lid) not in CONTINENTAL_COMP_IDS
    ]
    for cand in (nk, en_nk, _strip_club_affixes(nk), _strip_club_affixes(en_nk)):
        if not cand or cand not in _CLUB_TIER_BY_EXACT_OR_AFFIX:
            continue
        allowed_lids = _NAMESAKE_ALLOWED_DOMESTIC_LIDS.get(cand)
        if allowed_lids and known_dom_lids and not any(dl in allowed_lids for dl in known_dom_lids):
            continue
        static_tier = _CLUB_TIER_BY_EXACT_OR_AFFIX[cand]
        if active_dom_base is not None:
            if active_is_lower_div:
                # Relegated club competing in a 2nd/3rd division: synchronize to `[dom_base, dom_base + 0.03]`
                return round(min(max(static_tier, active_dom_base), active_dom_base + 0.03), 3)
            # Active 1st-division club: lift promoted clubs with old 2nd-div ratings up to `active_dom_base` floor
            return round(max(static_tier, active_dom_base), 3)
        return static_tier

    # 5) Domestic League Baseline Fallback
    if active_dom_base is not None:
        return active_dom_base
    return _lookup_league_baseline_tier(league_id, league_name, recent_league_ids, is_w=False) or 0.76

# ---------------------------------------------------------------------------
# 5. Fast SQLite Connection & Clean v22 Database Initializer
# ---------------------------------------------------------------------------
def connect_sqlite(db_path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    """Open SQLite with memory temp_store, mmap, and case_sensitive_like=ON (0.001s index lookup)."""
    p = Path(db_path)
    timeout_s = SQLITE_BUSY_TIMEOUT_MS / 1000.0
    if readonly:
        uri = f"file:{p.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=timeout_s)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(p), timeout=timeout_s)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA mmap_size = 536870912")
        conn.execute("PRAGMA case_sensitive_like = ON")
        if not readonly:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
    except Exception:
        pass
    return conn


def init_cache_db(db_path: Optional[Path | str] = None) -> None:
    """Initialize clean v22 predictions & cache schema (wipes pre-v22 legacy artifacts on first v22 boot)."""
    if db_path is None or Path(db_path).resolve() == AI_PREDICTIONS_DB.resolve():
        ensure_clean_version_slate()
    target = Path(db_path) if db_path else AI_PREDICTIONS_DB
    with connect_sqlite(target, readonly=False) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS db_meta (version INTEGER)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS api_cache ("
            "cache_key TEXT PRIMARY KEY, cache_value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id TEXT UNIQUE,
                league TEXT,
                home_team TEXT,
                away_team TEXT,
                prob_pick TEXT,
                prob_pick_prob REAL DEFAULT 0,
                ev_pick TEXT,
                ev_pick_prob REAL DEFAULT 0,
                odd_h REAL,
                odd_d REAL,
                odd_a REAL,
                actual_score TEXT DEFAULT '-:-',
                actual_result TEXT DEFAULT 'PENDING',
                is_correct_prob INTEGER DEFAULT 0,
                is_correct_ev INTEGER DEFAULT 0,
                ai_note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_toto14 INTEGER DEFAULT 0,
                api_fixture_id INTEGER DEFAULT 0,
                match_time TEXT DEFAULT '',
                analysis_version TEXT DEFAULT '',
                postmortem_json TEXT DEFAULT '{}'
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prediction_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id TEXT NOT NULL,
                analysis_version TEXT NOT NULL,
                stage TEXT NOT NULL,
                confidence REAL DEFAULT 0,
                prob_pick TEXT,
                prob_pick_prob REAL DEFAULT 0,
                ev_pick TEXT,
                ev_pick_prob REAL DEFAULT 0,
                odd_h REAL,
                odd_d REAL,
                odd_a REAL,
                api_fixture_id INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_prediction_snapshots_match ON prediction_snapshots(match_id, created_at)"
        )
        if not conn.execute("SELECT 1 FROM db_meta LIMIT 1").fetchone():
            conn.execute("INSERT INTO db_meta(version) VALUES(22)")
        conn.commit()


def shared_dossier_cache_key(
    home: str, away: str, kickoff_ts: Optional[float], raw_time: str = ""
) -> str:
    """Clean v43 dossier cache key (`dossier_v43_<24hex>`) — never reuses pre-v43 incomplete/corrupted caches."""
    if kickoff_ts is not None:
        ko_key = datetime.fromtimestamp(float(kickoff_ts), tz=KST).strftime("%Y-%m-%dT%H:%M")
    else:
        ko_key = str(raw_time or "").strip()
    ident = f"{str(home or '').strip().casefold()}|{str(away or '').strip().casefold()}|{ko_key}"
    digest = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:24]
    return f"dossier_v46_{digest}"


# ---------------------------------------------------------------------------
# 6. Basketball Team Identity & Broadcast Vector Crest Resolver (NBA · KBL · WKBL · EASL)
# ---------------------------------------------------------------------------
def make_club_crest_data_uri(
    top_label: str,
    bottom_label: str = "",
    *,
    bg_top: str = "#162033",
    bg_bot: str = "#0B111E",
    accent: str = "#D4AF37",
    text_color: str = "#FFFFFF",
) -> str:
    """Build a crisp, zero-latency (`0ms`, zero-404) vector club shield emblem in official team colors."""
    t1 = html.escape(str(top_label or "").strip()[:10])
    t2 = html.escape(str(bottom_label or "").strip()[:12])
    fs1 = 13.5 if len(t1) <= 5 else (11.2 if len(t1) <= 7 else 9.4)
    fs2 = 8.4 if len(t2) <= 8 else 7.2
    if t2:
        txt_nodes = (
            f"<text x='32' y='30' text-anchor='middle' fill='{text_color}' "
            f"font-family='Inter,Noto Sans KR,sans-serif' font-weight='900' font-size='{fs1}' letter-spacing='-0.3'>{t1}</text>"
            f"<text x='32' y='43' text-anchor='middle' fill='{accent}' "
            f"font-family='Inter,Noto Sans KR,sans-serif' font-weight='800' font-size='{fs2}' letter-spacing='0.4'>{t2}</text>"
        )
    else:
        txt_nodes = (
            f"<text x='32' y='37' text-anchor='middle' fill='{text_color}' "
            f"font-family='Inter,Noto Sans KR,sans-serif' font-weight='900' font-size='17' letter-spacing='-0.4'>{t1}</text>"
        )
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
        "<defs><linearGradient id='cg' x1='0' y1='0' x2='1' y2='1'>"
        f"<stop offset='0%' stop-color='{bg_top}'/><stop offset='100%' stop-color='{bg_bot}'/>"
        "</linearGradient></defs>"
        f"<path d='M32 4 L56 12 V31 C56 46 45.5 56.5 32 60 C18.5 56.5 8 46 8 31 V12 Z' "
        f"fill='url(#cg)' stroke='{accent}' stroke-width='2.4'/>"
        f"<path d='M32 8.5 L51.5 15 V30.5 C51.5 43 42.8 52 32 55.2 C21.2 52 12.5 43 12.5 30.5 V15 Z' "
        f"fill='none' stroke='#FFFFFF' stroke-opacity='0.18' stroke-width='1'/>"
        f"{txt_nodes}</svg>"
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


DEFAULT_BASKETBALL_LOGO: str = make_club_crest_data_uri(
    "BK", "ANALYTICS", bg_top="#162033", bg_bot="#0B111E", accent="#7DD3FC"
)

BASKETBALL_TEAM_NAME_MAP: Dict[str, str] = {
    # NBA (30 Teams)
    "애틀호크": "Atlanta Hawks",
    "애틀랜타 호크스": "Atlanta Hawks",
    "보스셀틱": "Boston Celtics",
    "보스턴 셀틱스": "Boston Celtics",
    "브루네츠": "Brooklyn Nets",
    "브루클린 네츠": "Brooklyn Nets",
    "샬럿호네": "Charlotte Hornets",
    "샬럿 호네츠": "Charlotte Hornets",
    "시카불스": "Chicago Bulls",
    "시카고 불스": "Chicago Bulls",
    "클리캐벌": "Cleveland Cavaliers",
    "클리블랜드 캐벌리어스": "Cleveland Cavaliers",
    "댈러매버": "Dallas Mavericks",
    "댈러스 매버릭스": "Dallas Mavericks",
    "덴버너게": "Denver Nuggets",
    "덴버 너기츠": "Denver Nuggets",
    "디트피스": "Detroit Pistons",
    "디트로이트 피스톤스": "Detroit Pistons",
    "골든워리": "Golden State Warriors",
    "골든스테이트 워리어스": "Golden State Warriors",
    "휴스로케": "Houston Rockets",
    "휴스턴 로키츠": "Houston Rockets",
    "인디페이": "Indiana Pacers",
    "인디애나 페이서스": "Indiana Pacers",
    "LA클리퍼": "Los Angeles Clippers",
    "LA 클리퍼스": "Los Angeles Clippers",
    "LA레이커": "Los Angeles Lakers",
    "LA 레이커스": "Los Angeles Lakers",
    "멤피그리": "Memphis Grizzlies",
    "멤피스 그리즐리스": "Memphis Grizzlies",
    "마이히트": "Miami Heat",
    "마이애미 히트": "Miami Heat",
    "밀워벅스": "Milwaukee Bucks",
    "밀워키 벅스": "Milwaukee Bucks",
    "미네울브": "Minnesota Timberwolves",
    "미네소타 팀버울브스": "Minnesota Timberwolves",
    "뉴올펠리": "New Orleans Pelicans",
    "뉴올리언스 펠리컨스": "New Orleans Pelicans",
    "뉴욕닉스": "New York Knicks",
    "뉴욕 닉스": "New York Knicks",
    "오클썬더": "Oklahoma City Thunder",
    "오클라호마시티 선더": "Oklahoma City Thunder",
    "올랜매직": "Orlando Magic",
    "올랜도 매직": "Orlando Magic",
    "필라76s": "Philadelphia 76ers",
    "필라76": "Philadelphia 76ers",
    "필라델피아 세븐티식서스": "Philadelphia 76ers",
    "피닉선즈": "Phoenix Suns",
    "피닉스 선스": "Phoenix Suns",
    "포틀트레": "Portland Trail Blazers",
    "포틀랜드 트레일블레이저스": "Portland Trail Blazers",
    "새크킹스": "Sacramento Kings",
    "새크라멘토 킹스": "Sacramento Kings",
    "샌안스퍼": "San Antonio Spurs",
    "샌안토니오 스퍼스": "San Antonio Spurs",
    "토론랩터": "Toronto Raptors",
    "토론토 랩터스": "Toronto Raptors",
    "유타재즈": "Utah Jazz",
    "유타 재즈": "Utah Jazz",
    "워싱위저": "Washington Wizards",
    "워싱턴 위저즈": "Washington Wizards",
    # KBL (10 Teams)
    "서울삼성": "Seoul Samsung Thunders",
    "삼성썬더": "Seoul Samsung Thunders",
    "서울SK": "Seoul SK Knights",
    "SK나이츠": "Seoul SK Knights",
    "창원LG": "Changwon LG Sakers",
    "LG세이커": "Changwon LG Sakers",
    "고양소노": "Goyang Sono Skygunners",
    "소노스카": "Goyang Sono Skygunners",
    "부산KCC": "Busan KCC Egis",
    "전주KCC": "Busan KCC Egis",
    "KCC이지": "Busan KCC Egis",
    "수원KT": "Suwon KT Sonicboom",
    "KT소닉붐": "Suwon KT Sonicboom",
    "원주DB": "Wonju DB Promy",
    "DB프로미": "Wonju DB Promy",
    "안양정관": "Anyang Jung Kwan Jang Red Boosters",
    "안양정관장": "Anyang Jung Kwan Jang Red Boosters",
    "안양KGC": "Anyang Jung Kwan Jang Red Boosters",
    "울산모비": "Ulsan Hyundai Mobis Phoebus",
    "현대모비": "Ulsan Hyundai Mobis Phoebus",
    "울산현대모비스": "Ulsan Hyundai Mobis Phoebus",
    "한국가스": "Daegu KOGAS Pegasus",
    "대구한국가스": "Daegu KOGAS Pegasus",
    "가스공사": "Daegu KOGAS Pegasus",
    # WKBL (6 Teams)
    "우리은행": "Asan Woori Bank Wibee",
    "아산우리": "Asan Woori Bank Wibee",
    "삼성생명": "Yongin Samsung Life Blueminx",
    "용인삼성": "Yongin Samsung Life Blueminx",
    "KB스타즈": "Cheongju KB Stars",
    "청주KB": "Cheongju KB Stars",
    "신한은행": "Incheon Shinhan Bank S-Birds",
    "인천신한": "Incheon Shinhan Bank S-Birds",
    "하나은행": "Bucheon Hana Bank",
    "하나원큐": "Bucheon Hana Bank",
    "부천하나": "Bucheon Hana Bank",
    "BNK썸": "Busan BNK Sum",
    "부산BNK": "Busan BNK Sum",
    # EASL / B.League / P.League+ / PBA
    "알바도쿄": "Alvark Tokyo",
    "류큐골든": "Ryukyu Golden Kings",
    "나가벨카": "Nagasaki Velca",
    "히로시마D": "Hiroshima Dragonflies",
    "치바제츠": "Chiba Jets",
    "우츠노미": "Utsunomiya Brex",
    "가와사키B": "Kawasaki Brave Thunders",
    "타이베푸": "Taipei Fubon Braves",
    "푸본브레": "Taipei Fubon Braves",
    "뉴타이베": "New Taipei Kings",
    "타오위안P": "Taoyuan Pauian Pilots",
    "마카오블": "Macau Black Bears",
    "홍콩이스": "Hong Kong Eastern",
    "산미겔비": "San Miguel Beermen",
    "메랄코볼": "Meralco Bolts",
    "지네브라": "Barangay Ginebra San Miguel",
    "아브라위": "Abra Weavers",
    "아브라위버": "Abra Weavers",
    "아브라위버스": "Abra Weavers",
}

_NORMALIZED_BASKETBALL_MAP: Dict[str, str] = {
    normalize_alias_key(k): v for k, v in BASKETBALL_TEAM_NAME_MAP.items()
}

# Teams where API-Basketball serves a blank grey shield (`서울삼성`), defunct franchise crest (`고양소노`, `안양정관`, `한국가스`), or dead 404 (`아브라위`)
_BK_FORCE_CREST_SPECS: Tuple[Tuple[Tuple[str, ...], str, str, str, str, str], ...] = (
    (
        ("서울삼성", "삼성썬더", "Seoul Samsung Thunders", "Seoul Thunders"),
        "SAMSUNG", "THUNDERS", "#0C4DA2", "#062356", "#FBBF24",
    ),
    (
        ("고양소노", "소노스카", "Goyang Sono Skygunners", "Goyang Skygunners", "Goyang Orions", "Goyang Dayone"),
        "SONO", "SKYGUNNERS", "#0284C7", "#0B2948", "#7DD3FC",
    ),
    (
        ("아브라위", "아브라위버", "아브라위버스", "Abra Weavers"),
        "ABRA", "WEAVERS", "#0F766E", "#042F2E", "#FCD34D",
    ),
    (
        ("안양정관", "안양정관장", "안양KGC", "Anyang Jung Kwan Jang Red Boosters", "Anyang KGC"),
        "정관장", "RED BOOSTERS", "#B91C1C", "#450A0A", "#FDE68A",
    ),
    (
        ("한국가스", "대구한국가스", "가스공사", "Daegu KOGAS Pegasus", "Korea Gas Corporation"),
        "KOGAS", "PEGASUS", "#1D4ED8", "#0F172A", "#38BDF8",
    ),
)

_BK_FALLBACK_CREST_SPECS: Tuple[Tuple[Tuple[str, ...], str, str, str, str, str], ...] = (
    (("서울SK", "Seoul SK Knights"), "서울 SK", "KNIGHTS", "#DC2626", "#450A0A", "#FDE047"),
    (("창원LG", "Changwon LG Sakers"), "창원 LG", "SAKERS", "#BE123C", "#3B0712", "#FBBF24"),
    (("부산KCC", "전주KCC", "Busan KCC Egis"), "부산 KCC", "EGIS", "#1E3A8A", "#0B1638", "#93C5FD"),
    (("수원KT", "Suwon KT Sonicboom"), "수원 KT", "SONICBOOM", "#18181B", "#09090B", "#EF4444"),
    (("원주DB", "Wonju DB Promy"), "원주 DB", "PROMY", "#15803D", "#052E16", "#86EFAC"),
    (("울산모비", "현대모비", "Ulsan Hyundai Mobis Phoebus"), "현대모비스", "PHOEBUS", "#B91C1C", "#1E293B", "#F8FAFC"),
    (("우리은행", "아산우리", "Asan Woori Bank Wibee"), "우리은행", "WON", "#0284C7", "#0C4A6E", "#BAE6FD"),
    (("삼성생명", "용인삼성", "Yongin Samsung Life Blueminx"), "삼성생명", "BLUEMINX", "#1D4ED8", "#0A2357", "#93C5FD"),
    (("KB스타즈", "청주KB", "Cheongju KB Stars"), "KB스타즈", "STARS", "#CA8A04", "#3F2A04", "#FEF08A"),
    (("신한은행", "인천신한", "Incheon Shinhan Bank S-Birds"), "신한은행", "S-BIRDS", "#1E40AF", "#0F172A", "#60A5FA"),
    (("하나은행", "하나원큐", "부천하나", "Bucheon Hana Bank"), "하나은행", "HANA", "#0D9488", "#042F2E", "#99F6E4"),
    (("BNK썸", "부산BNK", "Busan BNK Sum"), "BNK 썸", "SUM", "#DC2626", "#450A0A", "#FCA5A5"),
)

BASKETBALL_FORCE_OVERRIDE_LOGOS: Dict[str, str] = {}
for _aliases, _t1, _t2, _c1, _c2, _acc in _BK_FORCE_CREST_SPECS:
    _uri = make_club_crest_data_uri(_t1, _t2, bg_top=_c1, bg_bot=_c2, accent=_acc)
    for _al in _aliases:
        _nk = normalize_alias_key(_al)
        if _nk:
            BASKETBALL_FORCE_OVERRIDE_LOGOS[_nk] = _uri

BASKETBALL_FALLBACK_LOGOS: Dict[str, str] = {}
for _aliases, _t1, _t2, _c1, _c2, _acc in _BK_FALLBACK_CREST_SPECS:
    _uri = make_club_crest_data_uri(_t1, _t2, bg_top=_c1, bg_bot=_c2, accent=_acc)
    for _al in _aliases:
        _nk = normalize_alias_key(_al)
        if _nk:
            BASKETBALL_FALLBACK_LOGOS[_nk] = _uri

BASKETBALL_OFFICIAL_LOGOS: Dict[str, str] = {
    **BASKETBALL_FALLBACK_LOGOS,
    **BASKETBALL_FORCE_OVERRIDE_LOGOS,
}


def is_placeholder_or_suspect_logo_url(url: Any) -> bool:
    u = str(url or "").strip()
    if not u:
        return True
    if u.startswith("data:image/"):
        return False
    u_low = u.lower()
    if u == DEFAULT_LOGO:
        return True
    return any(
        tok in u_low
        for tok in (
            "/none.",
            "/null.",
            "/teams/0.png",
            "default_logo",
            "placeholder",
            "flaticon.com",
            "soccerball.svg",
            "basketball.svg",
            "basketball_ball",
        )
    )


def translate_basketball_team_name(team_name: str, league_name: str = "") -> str:
    """Translate Korean Betman basketball shorthand into canonical API-Basketball English search name."""
    _ = league_name
    raw = str(team_name or "").strip()
    if not raw:
        return ""
    direct = BASKETBALL_TEAM_NAME_MAP.get(raw)
    if direct:
        return direct
    nk = normalize_alias_key(raw)
    return _fuzzy_lookup_normalized_map(nk, _NORMALIZED_BASKETBALL_MAP) or raw


def resolve_basketball_team_logo(
    team_name: str,
    team_id: Optional[int] = None,
    api_logo: Optional[str] = None,
    league_name: str = "",
) -> str:
    """Deterministic basketball crest resolver: overrides blank/outdated KBL/EASL logos & eliminates 404 icons."""
    _ = team_id
    raw = str(team_name or "").strip()
    nk = normalize_alias_key(raw)
    en_nk = normalize_alias_key(translate_basketball_team_name(raw, league_name))

    for cand_k in (nk, en_nk):
        if cand_k and cand_k in BASKETBALL_FORCE_OVERRIDE_LOGOS:
            return BASKETBALL_FORCE_OVERRIDE_LOGOS[cand_k]

    if api_logo and not is_placeholder_or_suspect_logo_url(api_logo):
        u = str(api_logo).strip()
        if u.startswith("http://") or u.startswith("https://") or u.startswith("data:image/"):
            return u

    for cand_k in (nk, en_nk):
        if cand_k and cand_k in BASKETBALL_FALLBACK_LOGOS:
            return BASKETBALL_FALLBACK_LOGOS[cand_k]

    clean_label = raw[:6] if raw else "CLUB"
    lg_label = str(league_name or "BASKETBALL").strip()[:10]
    return make_club_crest_data_uri(
        clean_label,
        lg_label,
        bg_top="#162033",
        bg_bot="#0B111E",
        accent="#7DD3FC",
    )

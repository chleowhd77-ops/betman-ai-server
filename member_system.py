# -*- coding: utf-8 -*-
"""D.J SPORTS ANALYTICS — Member Auth, Tier Access, Proof Board & Private Club Manager.

Clean modular replacement (File 6 of 8 — v22 Clean Slate Member Preservation):
- Preserves existing member, board, notice, support-request, and 1:1 inquiry database (`users.db` or `members.db`)
  without loss across version upgrades:
  * Auto-discovers existing non-empty `users.db` or `members.db` in `DATA_DIR` or `WORK_DIR` before creating new files.
  * Preserves exact PBKDF2-HMAC-SHA256 (`240,000` rounds) password hashes, `legacy$` auto-upgrade,
    and SHA-256 browser session tokens so zero existing members or active logins are disrupted.
  * Preserves all tables: `users`, `posts`, `support_requests`, `audit_log`, `auth_sessions`,
    `club_settings`, `member_inquiries`, and `admin_user_notes`.
- Unifies all tier labels (`1차 일반회원`, `2차 유료회원`, `3차 유료회원`, `4차 VIP회원`, `관리자`) across every message,
  eliminates duplicate DB connections in `register_user()`, and unifies all queries under WAL + 20s busy-timeout `_connect()`.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from config import DATA_DIR, KST, WORK_DIR

# ---------------------------------------------------------------------------
# 1. Roles, Labels & Access Rules
# ---------------------------------------------------------------------------
ROLE_GUEST: str = "guest"
ROLE_FREE: str = "free"
ROLE_PAID: str = "paid"
ROLE_TIER3: str = "tier3"
ROLE_PREMIUM: str = "premium"
ROLE_ADMIN: str = "admin"

# Backward-compatible aliases
ROLE_MEMBER: str = ROLE_FREE
ROLE_SUPPORTER: str = ROLE_PREMIUM

LEGACY_ROLE_MAP: Dict[str, str] = {
    "member": ROLE_FREE,
    "supporter": ROLE_PREMIUM,
    "vip": ROLE_PREMIUM,
}

VALID_ROLES = {ROLE_FREE, ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM, ROLE_ADMIN}

ROLE_LABELS: Dict[str, str] = {
    ROLE_GUEST: "비회원",
    ROLE_FREE: "1차 일반회원",
    ROLE_PAID: "2차 유료회원 (2.9만)",
    ROLE_TIER3: "3차 유료회원 (5.9만)",
    ROLE_PREMIUM: "4차 VIP회원 (9.9만)",
    ROLE_ADMIN: "관리자",
    "member": "1차 일반회원",
    "supporter": "4차 VIP회원 (9.9만)",
}

ACCESS_RULES: Dict[str, Dict[str, Any]] = {
    ROLE_GUEST: {
        "status_label": "비회원 · TOP3 무료공개",
        "full_analysis": False,
        "match_limit": 0,
        "toto14_limit": 0,
        "toto14_full": False,
        "show_proto": False,
        "show_toto14": False,
        "show_manager": False,
        "manager_pick_limit": 0,
    },
    ROLE_FREE: {
        "status_label": "1차 일반회원 · 기본 3경기",
        "full_analysis": False,
        "match_limit": 3,
        "toto14_limit": 3,
        "toto14_full": False,
        "show_proto": True,
        "show_toto14": True,
        "show_manager": False,
        "manager_pick_limit": 0,
    },
    ROLE_PAID: {
        "status_label": "2차 유료회원 · 프로토 전체",
        "full_analysis": True,
        "match_limit": None,
        "toto14_limit": 3,
        "toto14_full": False,
        "show_proto": True,
        "show_toto14": True,
        "show_manager": False,
        "manager_pick_limit": 0,
    },
    ROLE_TIER3: {
        "status_label": "3차 유료회원 · 전경기+관리자픽1",
        "full_analysis": True,
        "match_limit": None,
        "toto14_limit": None,
        "toto14_full": True,
        "show_proto": True,
        "show_toto14": True,
        "show_manager": True,
        "manager_pick_limit": 1,
    },
    ROLE_PREMIUM: {
        "status_label": "4차 VIP회원 · 전경기+관리자픽2",
        "full_analysis": True,
        "match_limit": None,
        "toto14_limit": None,
        "toto14_full": True,
        "show_proto": True,
        "show_toto14": True,
        "show_manager": True,
        "manager_pick_limit": 2,
    },
    ROLE_ADMIN: {
        "status_label": "관리자 · 전체 이용",
        "full_analysis": True,
        "match_limit": None,
        "toto14_limit": None,
        "toto14_full": True,
        "show_proto": True,
        "show_toto14": True,
        "show_manager": True,
        "manager_pick_limit": 10,
    },
}

PBKDF2_ROUNDS: int = 240_000
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9가-힣_]{3,24}$")
MAX_POST_IMAGE_BYTES: int = 2 * 1024 * 1024
ALLOWED_POST_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
NOTICE_MODES = {"banner", "popup"}
NOTICE_AUDIENCES = {"all", "guest", "free", "paid", "tier3", "premium", "member", "supporter"}
AUTH_SESSION_DAYS: int = max(1, min(int(os.getenv("DJ_AUTH_SESSION_DAYS", "30")), 90))
SUPPORTER_ACCESS_DAYS: int = max(1, min(int(os.getenv("DJ_SUPPORTER_ACCESS_DAYS", "30")), 3650))
AUTH_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,256}$")

_STORAGE_LOCK = threading.RLock()
_DB_INIT_DONE_FOR: Optional[Path] = None
_DB_PATH_DISCOVERY_CACHE: Optional[Tuple[Tuple[Any, ...], Path]] = None
_LAST_EXPIRY_SWEEP_MONO: Dict[str, float] = {}
_REMOTE_STORAGE_RESTORED: bool = False
_REMOTE_STORAGE_NEEDS_INITIAL_SYNC: bool = False
_REMOTE_STORAGE_VERIFIED: bool = False
_REMOTE_STORAGE_LAST_ERROR: str = ""


def normalize_role(role: Optional[str]) -> str:
    """Normalize legacy ('member', 'supporter') and active roles into canonical 6-state roles."""
    raw = str(role or "").strip().lower()
    if raw in LEGACY_ROLE_MAP:
        return LEGACY_ROLE_MAP[raw]
    if raw in {ROLE_GUEST, ROLE_FREE, ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM, ROLE_ADMIN}:
        return raw
    return ROLE_GUEST


def get_access_profile(role: Optional[str]) -> Dict[str, Any]:
    norm = normalize_role(role)
    return dict(ACCESS_RULES.get(norm, ACCESS_RULES[ROLE_GUEST]))


# ---------------------------------------------------------------------------
# 2. Persistent Disk & Optional Private S3 Storage Sync
# ---------------------------------------------------------------------------
def _private_setting(name: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


def _candidate_file_sig(path: Path) -> Tuple[str, int, int, int]:
    try:
        st_main = path.stat()
        m_ns = st_main.st_mtime_ns
        sz = st_main.st_size
    except OSError:
        m_ns, sz = 0, 0
    wal_p = Path(f"{path}-wal")
    try:
        wal_sz = wal_p.stat().st_size
    except OSError:
        wal_sz = 0
    return (str(path), m_ns, sz, wal_sz)


def _inspect_member_db_activity(path: Path) -> Tuple[bool, int, str]:
    """Return `(is_valid_sqlite, total_member_records, latest_activity_marker)` without modifying disk."""
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return (False, 0, "")
    except OSError:
        return (False, 0, "")

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        chk = conn.execute("PRAGMA quick_check").fetchone()
        if not (chk and str(chk[0]).lower() == "ok"):
            return (False, 0, "")
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        total_rows = 0
        latest_marker = ""
        for tbl, ts_col in (
            ("users", "COALESCE(last_login_at, created_at, '')"),
            ("userstable", "''"),
            ("posts", "COALESCE(updated_at, created_at, '')"),
            ("support_requests", "COALESCE(reviewed_at, created_at, '')"),
            ("member_inquiries", "COALESCE(replied_at, created_at, '')"),
        ):
            if tbl not in tables:
                continue
            row = conn.execute(f"SELECT COUNT(*), MAX({ts_col}) FROM {tbl}").fetchone()
            if row:
                total_rows += int(row[0] or 0)
                mk = str(row[1] or "").strip()
                if mk > latest_marker:
                    latest_marker = mk
        return (True, total_rows, latest_marker)
    except Exception:
        return (False, 0, "")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_db_path() -> Path:
    """Discover existing populated `users.db` or `members.db` first so empty schema files never mask real members."""
    global _DB_PATH_DISCOVERY_CACHE
    configured = _private_setting("DJ_MEMBER_DB_PATH")

    if configured:
        cfg_p = Path(configured).expanduser().resolve()
        alt_sibling = cfg_p.with_name("members.db" if cfg_p.name == "users.db" else "users.db")
        candidates = [cfg_p] if alt_sibling == cfg_p else [cfg_p, alt_sibling]
    else:
        raw_cands = (
            DATA_DIR / "users.db",
            DATA_DIR / "members.db",
            WORK_DIR / "users.db",
            WORK_DIR / "members.db",
        )
        candidates = []
        seen_resolved: set[str] = set()
        for rc in raw_cands:
            rk = str(rc.expanduser().resolve())
            if rk not in seen_resolved:
                seen_resolved.add(rk)
                candidates.append(rc)

    cache_sig = (configured, tuple(_candidate_file_sig(c) for c in candidates))
    cached = _DB_PATH_DISCOVERY_CACHE
    if cached is not None and cached[0] == cache_sig:
        return cached[1]

    best_populated: Optional[Tuple[int, str, int, Path]] = None
    first_valid_nonempty: Optional[Path] = None

    for idx, cand in enumerate(candidates):
        valid_f, row_cnt, latest_mk = _inspect_member_db_activity(cand)
        if not valid_f:
            continue
        if first_valid_nonempty is None:
            first_valid_nonempty = cand
        if row_cnt > 0:
            score_tuple = (row_cnt, latest_mk, -idx, cand)
            if best_populated is None or score_tuple[:3] > best_populated[:3]:
                best_populated = score_tuple

    if best_populated is not None:
        chosen = best_populated[3]
    elif first_valid_nonempty is not None:
        chosen = first_valid_nonempty
    elif configured:
        chosen = candidates[0]
    elif DATA_DIR.is_dir():
        chosen = DATA_DIR / "users.db"
    else:
        chosen = WORK_DIR / "users.db"

    _DB_PATH_DISCOVERY_CACHE = (cache_sig, chosen)
    return chosen


def _member_s3_config() -> Optional[Dict[str, str]]:
    cfg = {
        "bucket": _private_setting("DJ_MEMBER_S3_BUCKET"),
        "key": _private_setting("DJ_MEMBER_S3_KEY") or "dj-sports/users.db",
        "region": _private_setting("DJ_MEMBER_S3_REGION") or "ap-northeast-2",
        "access_key": _private_setting("DJ_MEMBER_S3_ACCESS_KEY_ID"),
        "secret_key": _private_setting("DJ_MEMBER_S3_SECRET_ACCESS_KEY"),
    }
    return cfg if all((cfg["bucket"], cfg["access_key"], cfg["secret_key"])) else None


def _member_s3_client(cfg: Dict[str, str]) -> Any:
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3",
        region_name=cfg["region"],
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 2, "mode": "standard"},
        ),
    )


def _sqlite_file_is_valid(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        conn = sqlite3.connect(str(path), timeout=10)
        result = conn.execute("PRAGMA quick_check").fetchone()
        conn.close()
        return bool(result and str(result[0]).lower() == "ok")
    except Exception:
        return False


def _remote_storage_error_code(error: Exception) -> str:
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        error_info = response.get("Error", {})
        if isinstance(error_info, dict):
            code = str(error_info.get("Code") or "").strip()
            if code:
                return code
    return type(error).__name__


def _remote_storage_error_message(error: Exception) -> str:
    code = _remote_storage_error_code(error)
    messages = {
        "InvalidAccessKeyId": "S3 액세스 키를 확인해주세요.",
        "SignatureDoesNotMatch": "S3 시크릿 키를 확인해주세요.",
        "AccessDenied": "S3 저장 권한을 확인해주세요.",
        "403": "S3 저장 권한을 확인해주세요.",
        "NoSuchBucket": "S3 버킷 이름을 확인해주세요.",
        "EndpointConnectionError": "S3 리전 또는 네트워크 연결을 확인해주세요.",
        "ModuleNotFoundError": "boto3 설치 반영을 위해 앱을 다시 배포해주세요.",
    }
    return messages.get(code, f"S3 연결 오류가 발생했습니다. ({code})")


def _restore_remote_member_db() -> bool:
    """Restore S3 member DB safely via SQLite online backup without overwriting newer local records or corrupting WAL."""
    global _DB_PATH_DISCOVERY_CACHE
    global _REMOTE_STORAGE_LAST_ERROR, _REMOTE_STORAGE_NEEDS_INITIAL_SYNC
    global _REMOTE_STORAGE_RESTORED, _REMOTE_STORAGE_VERIFIED
    with _STORAGE_LOCK:
        if _REMOTE_STORAGE_RESTORED:
            return _REMOTE_STORAGE_VERIFIED
        cfg = _member_s3_config()
        if not cfg:
            return False
        _REMOTE_STORAGE_RESTORED = True
        db_path = get_db_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = db_path.with_name(f".{db_path.name}.restore.tmp")
        try:
            _member_s3_client(cfg).download_file(cfg["bucket"], cfg["key"], str(temp_path))
            rem_valid, rem_rows, rem_mk = _inspect_member_db_activity(temp_path)
            if not rem_valid:
                raise RuntimeError("원격 회원 DB 무결성 검사 실패")

            loc_valid, loc_rows, loc_mk = _inspect_member_db_activity(db_path)
            if loc_valid and (
                loc_rows > rem_rows
                or (loc_rows == rem_rows and loc_rows > 0 and loc_mk > rem_mk)
            ):
                # Local persistent DB has newer uncommitted-to-S3 records: preserve local DB and schedule upward sync!
                _REMOTE_STORAGE_NEEDS_INITIAL_SYNC = True
                _REMOTE_STORAGE_VERIFIED = True
                _REMOTE_STORAGE_LAST_ERROR = ""
                return True

            if loc_valid and db_path.is_file():
                src_c = sqlite3.connect(str(temp_path), timeout=15.0)
                dst_c = sqlite3.connect(str(db_path), timeout=15.0)
                try:
                    src_c.backup(dst_c)
                finally:
                    dst_c.close()
                    src_c.close()
                temp_path.unlink(missing_ok=True)
            else:
                for side_ext in ("-wal", "-shm"):
                    Path(f"{db_path}{side_ext}").unlink(missing_ok=True)
                os.replace(temp_path, db_path)

            _DB_PATH_DISCOVERY_CACHE = None
            _REMOTE_STORAGE_NEEDS_INITIAL_SYNC = False
            _REMOTE_STORAGE_VERIFIED = True
            _REMOTE_STORAGE_LAST_ERROR = ""
            return True
        except Exception as error:
            if _remote_storage_error_code(error) in {"404", "NoSuchKey", "NotFound"}:
                _REMOTE_STORAGE_NEEDS_INITIAL_SYNC = True
                _REMOTE_STORAGE_LAST_ERROR = ""
            else:
                _REMOTE_STORAGE_LAST_ERROR = _remote_storage_error_message(error)
            return False
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _sync_remote_member_db() -> bool:
    global _REMOTE_STORAGE_LAST_ERROR, _REMOTE_STORAGE_NEEDS_INITIAL_SYNC, _REMOTE_STORAGE_VERIFIED
    cfg = _member_s3_config()
    if not cfg:
        if _private_setting("DJ_PERSISTENT_DISK") == "1" or DATA_DIR.is_dir():
            _REMOTE_STORAGE_LAST_ERROR = ""
        else:
            _REMOTE_STORAGE_LAST_ERROR = "S3 비밀 설정을 확인해주세요."
        return False
    db_path = get_db_path()
    if not db_path.exists():
        _REMOTE_STORAGE_LAST_ERROR = "저장할 회원 DB 파일이 없습니다."
        return False
    with _STORAGE_LOCK:
        backup_path: Optional[Path] = None
        try:
            fd, raw_path = tempfile.mkstemp(prefix="dj-members-", suffix=".db")
            os.close(fd)
            backup_path = Path(raw_path)
            src = sqlite3.connect(str(db_path), timeout=15)
            dst = sqlite3.connect(str(backup_path), timeout=15)
            src.backup(dst)
            dst.close()
            src.close()
            if not _sqlite_file_is_valid(backup_path):
                raise RuntimeError("회원 DB 백업 무결성 검사 실패")
            _member_s3_client(cfg).upload_file(
                str(backup_path),
                cfg["bucket"],
                cfg["key"],
                ExtraArgs={"ServerSideEncryption": "AES256"},
            )
            _REMOTE_STORAGE_NEEDS_INITIAL_SYNC = False
            _REMOTE_STORAGE_VERIFIED = True
            _REMOTE_STORAGE_LAST_ERROR = ""
            return True
        except Exception as error:
            _REMOTE_STORAGE_VERIFIED = False
            _REMOTE_STORAGE_LAST_ERROR = _remote_storage_error_message(error)
            return False
        finally:
            if backup_path is not None:
                try:
                    backup_path.unlink(missing_ok=True)
                except OSError:
                    pass


def get_member_storage_status() -> Dict[str, Any]:
    cfg = _member_s3_config()
    configured = bool(cfg)
    if configured and _REMOTE_STORAGE_VERIFIED:
        return {
            "configured": True,
            "persistent": True,
            "backend": "private_s3",
            "error": "",
            "message": "회원 DB S3 영구 저장 정상",
        }
    if not configured and (_private_setting("DJ_PERSISTENT_DISK") == "1" or get_db_path().resolve().parent == DATA_DIR.resolve()):
        return {
            "configured": True,
            "persistent": True,
            "backend": "persistent_disk",
            "error": "",
            "message": "영구 디스크(SQLite WAL) 저장 정상",
        }
    return {
        "configured": configured,
        "persistent": False,
        "backend": "local_sqlite",
        "error": _REMOTE_STORAGE_LAST_ERROR,
        "message": (
            _REMOTE_STORAGE_LAST_ERROR
            or ("S3 설정 확인 및 최초 백업이 필요합니다." if configured else "로컬 SQLite 회원 DB 사용 중")
        ),
    }


def sync_member_storage_now() -> Tuple[bool, str]:
    if not _member_s3_config():
        db_path = get_db_path()
        if _sqlite_file_is_valid(db_path):
            return True, f"영구 디스크 회원 DB 무결성 확인 완료 ({db_path.name})"
        return False, "회원 DB 파일을 확인해주세요."
    if _sync_remote_member_db():
        return True, "회원 DB가 S3에 안전하게 저장됐습니다."
    return False, _REMOTE_STORAGE_LAST_ERROR or "회원 DB S3 저장에 실패했습니다."


# ---------------------------------------------------------------------------
# 3. Database Connection, Schema Migration & Password Hashing
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def kst_today() -> str:
    return datetime.now(KST).date().isoformat()


def _parse_utc_datetime(raw_val: Any) -> Optional[datetime]:
    """Parse ISO-8601 (`T` or space-separated, `Z`, `+09:00`, naive UTC, or `YYYY-MM-DD`) into timezone-aware UTC."""
    s = str(raw_val or "").strip()
    if not s:
        return None
    norm = s.replace("Z", "+00:00")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", norm):
        norm = f"{norm}T23:59:59+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        m_dt = re.match(r"^(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?:[T\s]+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?", s)
        if not m_dt:
            return None
        try:
            dt = datetime(
                int(m_dt.group(1)),
                int(m_dt.group(2)),
                int(m_dt.group(3)),
                int(m_dt.group(4) or 23),
                int(m_dt.group(5) or 59),
                int(m_dt.group(6) or 59),
                tzinfo=timezone.utc,
            )
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_password(password: str, salt_hex: Optional[str] = None) -> Tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return digest.hex(), salt.hex()


def _verify_password(password: str, stored_hash: str, salt_hex: str) -> bool:
    if stored_hash.startswith("legacy$"):
        legacy = hashlib.sha256(password.encode("utf-8")).hexdigest()
        return hmac.compare_digest(legacy, stored_hash[7:])
    candidate, _ = hash_password(password, salt_hex)
    return hmac.compare_digest(candidate, stored_hash)


def _supporter_expiry(
    current_expiry: Optional[str] = None,
    days: int = SUPPORTER_ACCESS_DAYS,
    *,
    stack_existing: bool = True,
) -> Tuple[str, str]:
    """Compute `(granted_at_iso, expires_at_iso)` in UTC; stacks remaining time ONLY when `stack_existing=True`."""
    now_dt = datetime.now(timezone.utc)
    base_dt = now_dt
    if stack_existing and current_expiry:
        parsed = _parse_utc_datetime(current_expiry)
        if parsed is not None and parsed > now_dt:
            base_dt = parsed
    granted_at = now_dt.isoformat(timespec="seconds")
    safe_days = max(1, min(int(days), 3650))
    expires_at = (base_dt + timedelta(days=safe_days)).isoformat(timespec="seconds")
    return granted_at, expires_at


def _expire_supporter_memberships(
    conn: sqlite3.Connection,
    now: Optional[str] = None,
    *,
    force: bool = False,
) -> List[str]:
    """Demote expired paid/VIP memberships using exact UTC `datetime` comparison instead of fragile SQLite string `<=`."""
    db_key = str(get_db_path())
    now_mono = time.monotonic()
    if not force and now is None and (now_mono - _LAST_EXPIRY_SWEEP_MONO.get(db_key, 0.0)) < 60.0:
        return []
    _LAST_EXPIRY_SWEEP_MONO[db_key] = now_mono

    checked_dt = _parse_utc_datetime(now) if now else datetime.now(timezone.utc)
    if checked_dt is None:
        checked_dt = datetime.now(timezone.utc)
    checked_iso = checked_dt.isoformat(timespec="seconds")

    has_legacy_role = conn.execute(
        "SELECT 1 FROM users WHERE role IN ('member', 'supporter') LIMIT 1"
    ).fetchone()
    if has_legacy_role:
        conn.execute("UPDATE users SET role=? WHERE role='member'", (ROLE_FREE,))
        conn.execute("UPDATE users SET role=? WHERE role='supporter'", (ROLE_PREMIUM,))

    candidates = conn.execute(
        """
        SELECT id, username, role, supporter_expires_at FROM users
        WHERE role IN (?, ?, ?)
          AND supporter_expires_at IS NOT NULL
          AND TRIM(supporter_expires_at) != ''
        """,
        (ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM),
    ).fetchall()

    expired_usernames: List[str] = []
    for row in candidates:
        exp_dt = _parse_utc_datetime(row["supporter_expires_at"])
        if exp_dt is None or exp_dt > checked_dt:
            continue
        conn.execute(
            "UPDATE users SET role=?, supporter_started_at=NULL, supporter_expires_at=NULL WHERE id=?",
            (ROLE_FREE, int(row["id"])),
        )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(NULL, ?, ?, ?)",
            ("membership_expired", f"{row['username']}:{row['role']}", checked_iso),
        )
        expired_usernames.append(str(row["username"]))
    return expired_usernames


def _upgrade_users_table_constraint_if_needed(conn: sqlite3.Connection) -> None:
    meta = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    if not meta or not meta["sql"]:
        return
    ddl = str(meta["sql"])
    if "'paid'" in ddl and "'tier3'" in ddl and "'premium'" in ddl:
        return

    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(users)")}
    if "supporter_started_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN supporter_started_at TEXT")
    if "supporter_expires_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN supporter_expires_at TEXT")

    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(
            """
            CREATE TABLE users_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'free'
                    CHECK(role IN ('free', 'paid', 'tier3', 'premium', 'admin', 'member', 'supporter')),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'suspended')),
                created_at TEXT NOT NULL,
                last_login_at TEXT,
                supporter_started_at TEXT,
                supporter_expires_at TEXT
            );
            INSERT INTO users_v2 (
                id, username, display_name, password_hash, password_salt,
                role, status, created_at, last_login_at,
                supporter_started_at, supporter_expires_at
            )
            SELECT
                id,
                TRIM(username),
                COALESCE(NULLIF(TRIM(display_name), ''), TRIM(username)),
                password_hash,
                COALESCE(password_salt, ''),
                CASE
                    WHEN LOWER(TRIM(COALESCE(role, ''))) = 'admin' THEN 'admin'
                    WHEN LOWER(TRIM(COALESCE(role, ''))) IN ('premium', 'supporter', 'vip') THEN 'premium'
                    WHEN LOWER(TRIM(COALESCE(role, ''))) = 'tier3' THEN 'tier3'
                    WHEN LOWER(TRIM(COALESCE(role, ''))) = 'paid' THEN 'paid'
                    ELSE 'free'
                END,
                CASE
                    WHEN LOWER(TRIM(COALESCE(status, ''))) = 'suspended' THEN 'suspended'
                    ELSE 'active'
                END,
                COALESCE(NULLIF(TRIM(created_at), ''), datetime('now')),
                last_login_at,
                supporter_started_at,
                supporter_expires_at
            FROM users
            WHERE TRIM(COALESCE(username, '')) != '';
            DROP TABLE users;
            ALTER TABLE users_v2 RENAME TO users;
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _migrate_legacy_users(conn: sqlite3.Connection) -> None:
    old_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='userstable'"
    ).fetchone()
    if not old_table:
        return
    for row in conn.execute("SELECT username, password, is_vip FROM userstable"):
        username = str(row[0] or "").strip()
        if not username:
            continue
        role = ROLE_ADMIN if username.lower() == "admin" else (
            ROLE_PREMIUM if int(row[2] or 0) else ROLE_FREE
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO users
                (username, display_name, password_hash, password_salt, role, created_at)
            VALUES (?, ?, ?, '', ?, ?)
            """,
            (username, username, f"legacy${row[1]}", role, utc_now()),
        )


def _ensure_schema_on_conn(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            password_salt TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'free'
                CHECK(role IN ('free', 'paid', 'tier3', 'premium', 'admin', 'member', 'supporter')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'suspended')),
            created_at TEXT NOT NULL,
            last_login_at TEXT,
            supporter_started_at TEXT,
            supporter_expires_at TEXT
        );

        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            author_id INTEGER NOT NULL,
            category TEXT NOT NULL DEFAULT 'proof'
                CHECK(category IN ('proof', 'free', 'notice')),
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            image_mime TEXT,
            image_data BLOB,
            notice_mode TEXT NOT NULL DEFAULT 'banner',
            notice_audience TEXT NOT NULL DEFAULT 'all',
            notice_start_at TEXT,
            notice_end_at TEXT,
            notice_link TEXT,
            status TEXT NOT NULL DEFAULT 'visible'
                CHECK(status IN ('visible', 'hidden', 'deleted')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(author_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS support_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            depositor_name TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            requested_tier TEXT NOT NULL DEFAULT 'paid',
            requested_days INTEGER NOT NULL DEFAULT 30,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'approved', 'rejected')),
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            reviewed_by INTEGER,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(reviewed_by) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(actor_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_seen_at TEXT,
            revoked_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );

        CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id ON auth_sessions(user_id);

        CREATE TABLE IF NOT EXISTS club_settings (
            key TEXT PRIMARY KEY,
            val TEXT NOT NULL
        );
        INSERT OR IGNORE INTO club_settings (key, val) VALUES ('max_members', '500');
        INSERT OR IGNORE INTO club_settings (key, val) VALUES ('signup_locked', '0');

        CREATE TABLE IF NOT EXISTS member_inquiries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '일반문의',
            content TEXT NOT NULL,
            admin_reply TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            replied_at TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS admin_user_notes (
            username TEXT PRIMARY KEY,
            memo TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    _upgrade_users_table_constraint_if_needed(conn)

    user_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(users)")}
    if "supporter_started_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN supporter_started_at TEXT")
    if "supporter_expires_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN supporter_expires_at TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_supporter_expires_at ON users(role, supporter_expires_at)")

    req_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(support_requests)")}
    if "requested_tier" not in req_cols:
        conn.execute("ALTER TABLE support_requests ADD COLUMN requested_tier TEXT NOT NULL DEFAULT 'paid'")
    if "requested_days" not in req_cols:
        conn.execute("ALTER TABLE support_requests ADD COLUMN requested_days INTEGER NOT NULL DEFAULT 30")

    post_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(posts)")}
    for col_nm, col_ddl in (
        ("image_mime", "TEXT"),
        ("image_data", "BLOB"),
        ("notice_mode", "TEXT NOT NULL DEFAULT 'banner'"),
        ("notice_audience", "TEXT NOT NULL DEFAULT 'all'"),
        ("notice_start_at", "TEXT"),
        ("notice_end_at", "TEXT"),
        ("notice_link", "TEXT"),
    ):
        if col_nm not in post_cols:
            conn.execute(f"ALTER TABLE posts ADD COLUMN {col_nm} {col_ddl}")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_posts_cat_status_created ON posts(category, status, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_support_requests_status_created ON support_requests(status, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_member_inquiries_user_id ON member_inquiries(username COLLATE NOCASE, id DESC)")

    _migrate_legacy_users(conn)
    _expire_supporter_memberships(conn, force=True)
    conn.commit()


@contextmanager
def _connect(
    *,
    ensure_init: bool = True,
    sync_remote: bool = True,
) -> Iterator[sqlite3.Connection]:
    global _DB_INIT_DONE_FOR, _DB_PATH_DISCOVERY_CACHE
    db_path = get_db_path()
    if ensure_init and _DB_INIT_DONE_FOR != db_path:
        init_member_db()
        db_path = get_db_path()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 20000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    committed_changes = False
    try:
        yield conn
        has_writes = conn.total_changes > 0
        if conn.in_transaction or has_writes:
            conn.commit()
        committed_changes = has_writes
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if committed_changes:
        _DB_PATH_DISCOVERY_CACHE = None
        if sync_remote and _member_s3_config():
            _sync_remote_member_db()


def init_member_db() -> None:
    global _DB_INIT_DONE_FOR, _DB_PATH_DISCOVERY_CACHE
    _restore_remote_member_db()
    db_path = get_db_path()
    with _STORAGE_LOCK:
        with _connect(ensure_init=False, sync_remote=False) as conn:
            _ensure_schema_on_conn(conn)
        _DB_INIT_DONE_FOR = db_path
        _DB_PATH_DISCOVERY_CACHE = None
    if _REMOTE_STORAGE_NEEDS_INITIAL_SYNC and _member_s3_config():
        _sync_remote_member_db()


# ---------------------------------------------------------------------------
# 4. User Registration, Login, Session Tokens & Role Administration
# ---------------------------------------------------------------------------
def _begin_immediate_if_needed(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def register_user(username: str, password: str, display_name: str = "") -> Tuple[bool, str]:
    username = username.strip()
    display_name = (display_name or username).strip()[:30]
    if not USERNAME_PATTERN.fullmatch(username):
        return False, "아이디는 한글·영문·숫자·밑줄로 3~24자까지 입력해주세요."
    if len(password) < 8:
        return False, "비밀번호는 8자 이상으로 만들어주세요."

    try:
        with _connect() as conn:
            _begin_immediate_if_needed(conn)
            cfg_rows = {
                str(r["key"]): str(r["val"])
                for r in conn.execute("SELECT key, val FROM club_settings").fetchall()
            }
            mx = max(1, int(cfg_rows.get("max_members") or 500))
            lk = str(cfg_rows.get("signup_locked") or "0") == "1"
            tot = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
            if lk or tot >= mx:
                return False, "🔒 현재 D.J 프라이빗 클럽 정원 마감(비공개 잠금) 상태입니다. 결원 발생 시에만 가입이 열립니다."
            dup = conn.execute(
                "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE LIMIT 1",
                (username,),
            ).fetchone()
            if dup:
                return False, "이미 사용 중인 아이디입니다."
            password_hash, salt = hash_password(password)
            conn.execute(
                """
                INSERT INTO users
                    (username, display_name, password_hash, password_salt, role, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (username, display_name, password_hash, salt, ROLE_FREE, utc_now()),
            )
        return True, "무료 회원가입이 완료되었습니다."
    except sqlite3.IntegrityError:
        return False, "이미 사용 중인 아이디입니다."
    except sqlite3.Error:
        return False, "회원 정보를 저장하지 못했습니다. 잠시 후 다시 시도해주세요."


def authenticate_user(username: str, password: str) -> Optional[Dict[str, Any]]:
    upgraded_pw = False
    expired_any = False
    with _connect(sync_remote=False) as conn:
        expired_any = bool(_expire_supporter_memberships(conn, force=True))
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)
        ).fetchone()
        if not row or row["status"] != "active":
            return None
        if not _verify_password(password, row["password_hash"], row["password_salt"]):
            return None

        if row["password_hash"].startswith("legacy$"):
            new_hash, new_salt = hash_password(password)
            conn.execute(
                "UPDATE users SET password_hash=?, password_salt=? WHERE id=?",
                (new_hash, new_salt, row["id"]),
            )
            upgraded_pw = True
        conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (utc_now(), row["id"]))
        user_dict = {
            "id": row["id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "role": normalize_role(row["role"]),
            "status": row["status"],
            "supporter_expires_at": row["supporter_expires_at"],
        }
    if (upgraded_pw or expired_any) and _member_s3_config():
        _sync_remote_member_db()
    return user_dict


def change_own_password(
    user_id: int, current_password: str, new_password: str
) -> Tuple[bool, str]:
    if not current_password or not new_password:
        return False, "현재 비밀번호와 새 비밀번호를 모두 입력해주세요."
    if len(new_password) < 8:
        return False, "새 비밀번호는 8자 이상으로 입력해주세요."
    if current_password == new_password:
        return False, "현재 비밀번호와 다른 새 비밀번호를 입력해주세요."

    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        row = conn.execute(
            "SELECT id, username, status, password_hash, password_salt FROM users WHERE id=?",
            (int(user_id),),
        ).fetchone()
        if not row or row["status"] != "active":
            return False, "정상 상태의 계정을 찾지 못했습니다."
        if not _verify_password(current_password, row["password_hash"], row["password_salt"]):
            return False, "현재 비밀번호가 일치하지 않습니다."
        new_hash, new_salt = hash_password(new_password)
        now = utc_now()
        conn.execute(
            "UPDATE users SET password_hash=?, password_salt=? WHERE id=?",
            (new_hash, new_salt, int(row["id"])),
        )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(row["id"]), "change_own_password", str(row["username"]), now),
        )
    return True, "비밀번호가 안전하게 변경되었습니다."


def admin_reset_user_password(
    actor_id: int, target_username: str, temp_password: str = ""
) -> Tuple[bool, str, str]:
    supplied = (temp_password or "").strip()
    if supplied and len(supplied) < 8:
        return False, "직접 입력하는 임시 비밀번호는 8자 이상이어야 합니다.", ""
    issued_password = supplied or ("DJ-" + secrets.token_hex(4).upper())

    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 비밀번호를 초기화할 수 있습니다.", ""
        target = conn.execute(
            "SELECT id, username FROM users WHERE username=? COLLATE NOCASE",
            (target_username.strip(),),
        ).fetchone()
        if not target:
            return False, "해당 회원을 찾지 못했습니다.", ""

        new_hash, new_salt = hash_password(issued_password)
        now = utc_now()
        conn.execute(
            "UPDATE users SET password_hash=?, password_salt=? WHERE id=?",
            (new_hash, new_salt, int(target["id"])),
        )
        if int(target["id"]) != int(actor_id):
            conn.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                (now, int(target["id"])),
            )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "admin_reset_password", str(target["username"]), now),
        )
    return (
        True,
        f"{target['username']} 회원의 비밀번호를 임시 비밀번호로 초기화했습니다.",
        issued_password,
    )


def _session_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_login_session(user_id: int, days: Optional[int] = None) -> Optional[str]:
    lifetime_days = AUTH_SESSION_DAYS if days is None else max(1, min(int(days), 90))
    token = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    expires_at = (now_dt + timedelta(days=lifetime_days)).isoformat(timespec="seconds")
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        conn.execute("DELETE FROM auth_sessions WHERE revoked_at IS NOT NULL")
        for s_row in conn.execute("SELECT token_hash, expires_at FROM auth_sessions").fetchall():
            exp_dt = _parse_utc_datetime(s_row["expires_at"])
            if exp_dt is not None and exp_dt <= now_dt:
                conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (s_row["token_hash"],))
        user = conn.execute(
            "SELECT id FROM users WHERE id=? AND status='active'", (int(user_id),)
        ).fetchone()
        if not user:
            return None
        conn.execute(
            """
            INSERT INTO auth_sessions(token_hash, user_id, created_at, expires_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (_session_token_hash(token), int(user_id), now, expires_at, now),
        )
    return token


def authenticate_session(token: str) -> Optional[Dict[str, Any]]:
    token = (token or "").strip()
    if not AUTH_TOKEN_PATTERN.fullmatch(token):
        return None
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat(timespec="seconds")
    tok_hash = _session_token_hash(token)
    expired_any = False
    with _connect(sync_remote=False) as conn:
        expired_any = bool(_expire_supporter_memberships(conn))
        row = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.role, u.status, u.supporter_expires_at,
                   s.expires_at, s.last_seen_at
            FROM auth_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.revoked_at IS NULL AND u.status = 'active'
            """,
            (tok_hash,),
        ).fetchone()
        if not row:
            return None
        sess_exp_dt = _parse_utc_datetime(row["expires_at"])
        if sess_exp_dt is not None and sess_exp_dt <= now_dt:
            return None

        should_touch = True
        seen_dt = _parse_utc_datetime(row["last_seen_at"])
        if seen_dt is not None and (now_dt - seen_dt).total_seconds() < 900.0:
            should_touch = False
        if should_touch:
            conn.execute(
                "UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?",
                (now, tok_hash),
            )
    if expired_any and _member_s3_config():
        _sync_remote_member_db()
    out = {k: row[k] for k in ("id", "username", "display_name", "role", "status", "supporter_expires_at")}
    out["role"] = normalize_role(out.get("role"))
    return out


def refresh_user_access(user_id: int) -> Optional[Dict[str, Any]]:
    expired_any = False
    with _connect(sync_remote=False) as conn:
        expired_any = bool(_expire_supporter_memberships(conn))
        row = conn.execute(
            """
            SELECT id, username, display_name, role, status, supporter_expires_at
            FROM users WHERE id=? AND status='active'
            """,
            (int(user_id),),
        ).fetchone()
    if expired_any and _member_s3_config():
        _sync_remote_member_db()
    if not row:
        return None
    out = dict(row)
    out["role"] = normalize_role(out.get("role"))
    return out


def revoke_login_session(token: str) -> None:
    token = (token or "").strip()
    if not AUTH_TOKEN_PATTERN.fullmatch(token):
        return
    with _connect() as conn:
        conn.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?",
            (utc_now(), _session_token_hash(token)),
        )


def list_users() -> List[Dict[str, Any]]:
    with _connect() as conn:
        _expire_supporter_memberships(conn, force=True)
        rows = conn.execute(
            """
            SELECT id, username, display_name, role, status, created_at, last_login_at,
                   supporter_started_at, supporter_expires_at
            FROM users ORDER BY created_at DESC
            """
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["role"] = normalize_role(item.get("role"))
        result.append(item)
    return result


def bootstrap_admin(
    user_id: int,
    username: str,
    supplied_token: str,
    configured_username: str,
    configured_token: str,
) -> Tuple[bool, str]:
    configured_username = configured_username.strip()
    configured_token = configured_token.strip()
    supplied_token = supplied_token.strip()
    if not configured_username or not configured_token:
        return False, "서버에 최초 관리자 설정이 아직 등록되지 않았습니다."
    if len(configured_token) < 8:
        return False, "관리자 인증키는 8자 이상으로 설정해주세요."
    if not hmac.compare_digest(username.casefold(), configured_username.casefold()):
        return False, "이 계정은 서버에 등록된 운영자 아이디와 다릅니다."
    if not hmac.compare_digest(supplied_token, configured_token):
        return False, "관리자 인증키가 일치하지 않습니다."

    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        _expire_supporter_memberships(conn, force=True)
        user = conn.execute(
            "SELECT id, username, status, role FROM users WHERE id=?", (int(user_id),)
        ).fetchone()
        if not user or user["status"] != "active":
            return False, "정상 상태의 로그인 계정을 찾지 못했습니다."
        if not hmac.compare_digest(str(user["username"]).casefold(), username.casefold()):
            return False, "로그인 정보가 변경되었습니다. 다시 로그인해주세요."
        if normalize_role(user["role"]) == ROLE_ADMIN:
            return True, "이미 관리자 계정으로 설정되어 있습니다."
        conn.execute(
            "UPDATE users SET role=?, supporter_started_at=NULL, supporter_expires_at=NULL WHERE id=?",
            (ROLE_ADMIN, int(user_id)),
        )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(user_id), "bootstrap_admin", str(user["username"]), utc_now()),
        )
    return True, "최초 관리자 인증이 완료되었습니다."


def set_user_role(
    actor_id: int,
    username: str,
    role: str,
    days: Optional[int] = None,
    *,
    stack_existing: bool = False,
) -> Tuple[bool, str]:
    """Admin manual role assignment: grants exact `days` from now by default (`stack_existing=False`) so adjustments never over-stack."""
    norm_role = normalize_role(role)
    if norm_role not in VALID_ROLES:
        return False, "지원하지 않는 등급입니다."
    grant_days = max(1, min(int(days if days is not None else SUPPORTER_ACCESS_DAYS), 3650))

    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        _expire_supporter_memberships(conn, force=True)
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 등급을 변경할 수 있습니다."
        target = conn.execute(
            "SELECT id, username, role, status, supporter_expires_at FROM users WHERE username=? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        if not target:
            return False, "해당 회원을 찾지 못했습니다."
        target_role = normalize_role(target["role"])
        if target_role == ROLE_ADMIN and target["status"] == "active" and norm_role != ROLE_ADMIN:
            active_admins = conn.execute(
                "SELECT COUNT(*) FROM users WHERE LOWER(TRIM(role))=? AND status='active'",
                (ROLE_ADMIN,),
            ).fetchone()[0]
            if int(active_admins) <= 1:
                return False, "마지막 정상 관리자 계정은 강등할 수 없습니다."

        expires_at = None
        if norm_role in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM}:
            should_stack = bool(stack_existing and target_role == norm_role)
            started_at, expires_at = _supporter_expiry(
                target["supporter_expires_at"],
                days=grant_days,
                stack_existing=should_stack,
            )
            conn.execute(
                "UPDATE users SET role=?, supporter_started_at=?, supporter_expires_at=? WHERE id=?",
                (norm_role, started_at, expires_at, target["id"]),
            )
        else:
            conn.execute(
                "UPDATE users SET role=?, supporter_started_at=NULL, supporter_expires_at=NULL WHERE id=?",
                (norm_role, target["id"]),
            )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (
                int(actor_id),
                "set_role",
                f"{target['username']}:{norm_role}:{grant_days}d:{expires_at or '-'}",
                utc_now(),
            ),
        )

    role_label = ROLE_LABELS.get(norm_role, norm_role)
    if norm_role in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM} and expires_at:
        expiry_kst = datetime.fromisoformat(expires_at).astimezone(KST)
        return True, f"{target['username']} 회원에게 {role_label} 권한 {grant_days}일을 적용했습니다. 만료: {expiry_kst:%Y-%m-%d %H:%M}"
    return True, f"{target['username']} 회원의 등급을 {role_label}(으)로 변경했습니다."


def set_user_status(actor_id: int, username: str, status: str) -> Tuple[bool, str]:
    if status not in {"active", "suspended"}:
        return False, "지원하지 않는 상태입니다."
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 계정 상태를 변경할 수 있습니다."
        target = conn.execute(
            "SELECT id, username, role, status FROM users WHERE username=? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        if not target:
            return False, "해당 회원을 찾지 못했습니다."
        if normalize_role(target["role"]) == ROLE_ADMIN and target["status"] == "active" and status == "suspended":
            active_admins = conn.execute(
                "SELECT COUNT(*) FROM users WHERE LOWER(TRIM(role))=? AND status='active'",
                (ROLE_ADMIN,),
            ).fetchone()[0]
            if int(active_admins) <= 1:
                return False, "마지막 정상 관리자 계정은 정지할 수 없습니다."
        now = utc_now()
        conn.execute("UPDATE users SET status=? WHERE id=?", (status, target["id"]))
        if status == "suspended":
            conn.execute(
                "UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                (now, int(target["id"])),
            )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "set_status", f"{target['username']}:{status}", now),
        )
    return True, f"{target['username']} 회원의 상태를 변경했습니다."


# ---------------------------------------------------------------------------
# 5. Proof Board (`인증 게시판`) & Notices (`공지/팝업`)
# ---------------------------------------------------------------------------
def can_write_board(role: str) -> bool:
    return normalize_role(role) in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM, ROLE_ADMIN}


def _detect_post_image_mime(image_bytes: bytes) -> Optional[str]:
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def _normalize_notice_date_str(raw_date: Optional[str]) -> Optional[str]:
    s = str(raw_date or "").strip()
    if not s:
        return None
    m_d = re.fullmatch(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", s)
    if not m_d:
        raise ValueError("invalid notice date")
    dt_obj = datetime(int(m_d.group(1)), int(m_d.group(2)), int(m_d.group(3))).date()
    return dt_obj.isoformat()


def create_post(
    author_id: int,
    title: str,
    body: str,
    category: str = "proof",
    image_bytes: Optional[bytes] = None,
    image_mime: Optional[str] = None,
) -> Tuple[bool, str]:
    title = title.strip()
    body = body.strip()
    if category not in {"proof", "free", "notice"}:
        category = "proof"
    if len(title) < 2 or len(title) > 80:
        return False, "제목은 2~80자로 입력해주세요."
    if len(body) < 5 or len(body) > 5000:
        return False, "내용은 5~5000자로 입력해주세요."

    stored_image: Optional[bytes] = None
    stored_mime: Optional[str] = None
    if image_bytes:
        if category != "proof":
            return False, "사진은 적중 인증 글에만 첨부할 수 있습니다."
        stored_image = bytes(image_bytes)
        if len(stored_image) > MAX_POST_IMAGE_BYTES:
            return False, "사진은 2MB 이하로 올려주세요."
        stored_mime = _detect_post_image_mime(stored_image)
        if stored_mime not in ALLOWED_POST_IMAGE_MIMES:
            return False, "JPG, PNG, WEBP 사진만 올릴 수 있습니다."
        if image_mime and image_mime not in ALLOWED_POST_IMAGE_MIMES:
            return False, "지원하지 않는 사진 형식입니다."

    with _connect() as conn:
        _expire_supporter_memberships(conn, force=True)
        user = conn.execute("SELECT role, status FROM users WHERE id=?", (int(author_id),)).fetchone()
        if not user or user["status"] != "active" or not can_write_board(user["role"]):
            return False, "2차·3차 유료회원, 4차 VIP회원 및 관리자만 글을 작성할 수 있습니다."
        if category == "notice" and normalize_role(user["role"]) != ROLE_ADMIN:
            return False, "공지사항은 관리자만 작성할 수 있습니다."
        now = utc_now()
        conn.execute(
            """
            INSERT INTO posts(
                author_id, category, title, body, image_mime, image_data, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(author_id), category, title, body, stored_mime, stored_image, now, now),
        )
    return True, "게시글을 등록했습니다."


def list_posts(limit: int = 100, include_hidden: bool = False) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    status_clause = "p.status IN ('visible', 'hidden')" if include_hidden else "p.status='visible'"
    with _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.id, p.author_id, p.category, p.title, p.body, p.status,
                   p.created_at, p.updated_at,
                   CASE WHEN p.image_data IS NULL THEN 0 ELSE 1 END AS has_image,
                   p.image_mime, u.username, u.display_name, u.role
            FROM posts p JOIN users u ON u.id = p.author_id
            WHERE p.category IN ('proof', 'free') AND {status_clause}
            ORDER BY p.created_at DESC LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["role"] = normalize_role(item.get("role"))
        result.append(item)
    return result


def get_post_image(post_id: int, include_hidden: bool = False) -> Optional[Tuple[str, bytes]]:
    status_clause = "status IN ('visible', 'hidden')" if include_hidden else "status='visible'"
    with _connect() as conn:
        row = conn.execute(
            f"SELECT image_mime, image_data FROM posts WHERE id=? AND {status_clause} AND image_data IS NOT NULL",
            (int(post_id),),
        ).fetchone()
    if not row:
        return None
    image_data = bytes(row["image_data"])
    detected_mime = _detect_post_image_mime(image_data)
    if detected_mime not in ALLOWED_POST_IMAGE_MIMES:
        return None
    return detected_mime, image_data


def list_notices(include_hidden: bool = False, limit: int = 20) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    status_clause = "p.status IN ('visible', 'hidden')" if include_hidden else "p.status='visible'"
    with _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.id, p.title, p.body, p.status, p.created_at, p.updated_at,
                   p.notice_mode, p.notice_audience, p.notice_start_at,
                   p.notice_end_at, p.notice_link, p.image_mime,
                   CASE WHEN p.image_data IS NULL THEN 0 ELSE 1 END AS has_image,
                   u.username, u.display_name
            FROM posts p JOIN users u ON u.id=p.author_id
            WHERE p.category='notice' AND {status_clause}
            ORDER BY p.created_at DESC LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def _valid_notice_link(link: str) -> bool:
    return not link or bool(re.fullmatch(r"https?://[^\s]+", link, flags=re.IGNORECASE))


def create_notice(
    actor_id: int,
    title: str,
    body: str,
    notice_mode: str = "banner",
    notice_audience: str = "all",
    notice_start_at: Optional[str] = None,
    notice_end_at: Optional[str] = None,
    notice_link: str = "",
    image_bytes: Optional[bytes] = None,
    image_mime: Optional[str] = None,
) -> Tuple[bool, str]:
    title = title.strip()
    body = body.strip()
    notice_link = notice_link.strip()
    if len(title) < 2 or len(title) > 80:
        return False, "제목은 2~80자로 입력해주세요."
    if len(body) < 5 or len(body) > 5000:
        return False, "내용은 5~5000자로 입력해주세요."
    if notice_mode not in NOTICE_MODES:
        return False, "공지 표시 방식을 확인해주세요."
    if notice_audience not in NOTICE_AUDIENCES:
        return False, "공지 공개 대상을 확인해주세요."
    try:
        norm_start = _normalize_notice_date_str(notice_start_at or kst_today()) or kst_today()
        norm_end = _normalize_notice_date_str(notice_end_at)
        start_date = datetime.strptime(norm_start, "%Y-%m-%d").date()
        end_date = datetime.strptime(norm_end, "%Y-%m-%d").date() if norm_end else None
    except ValueError:
        return False, "공지 날짜를 YYYY-MM-DD 형식으로 확인해주세요."
    if end_date and end_date < start_date:
        return False, "종료일은 시작일보다 빠를 수 없습니다."
    if not _valid_notice_link(notice_link):
        return False, "연결 주소는 http:// 또는 https://로 시작해야 합니다."

    stored_image = bytes(image_bytes) if image_bytes else None
    stored_mime = None
    if stored_image:
        if len(stored_image) > MAX_POST_IMAGE_BYTES:
            return False, "팝업 이미지는 2MB 이하로 올려주세요."
        stored_mime = _detect_post_image_mime(stored_image)
        if stored_mime not in ALLOWED_POST_IMAGE_MIMES:
            return False, "팝업 이미지는 JPG, PNG, WEBP만 사용할 수 있습니다."
        if image_mime and image_mime not in ALLOWED_POST_IMAGE_MIMES:
            return False, "팝업 이미지 형식을 확인해주세요."

    with _connect() as conn:
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 공지를 등록할 수 있습니다."
        now = utc_now()
        cursor = conn.execute(
            """
            INSERT INTO posts(
                author_id, category, title, body, notice_mode, notice_audience,
                notice_start_at, notice_end_at, notice_link, image_mime, image_data,
                created_at, updated_at
            ) VALUES (?, 'notice', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(actor_id), title, body, notice_mode, notice_audience,
                norm_start, norm_end, notice_link or None,
                stored_mime, stored_image, now, now,
            ),
        )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "create_notice", str(cursor.lastrowid), now),
        )
    return True, "공지를 등록했습니다."


def list_active_notices(
    role: str,
    notice_mode: Optional[str] = None,
    limit: int = 20,
    today: Optional[str] = None,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    try:
        current_day = _normalize_notice_date_str(today) or kst_today()
    except ValueError:
        current_day = kst_today()
    if notice_mode is not None and notice_mode not in NOTICE_MODES:
        return []
    norm_role = normalize_role(role)

    audience_clause = "1=1"
    audience_params: List[Any] = []
    if norm_role != ROLE_ADMIN:
        allowed_map = {
            ROLE_GUEST: ("all", "guest"),
            ROLE_FREE: ("all", "free", "member"),
            ROLE_PAID: ("all", "paid"),
            ROLE_TIER3: ("all", "tier3"),
            ROLE_PREMIUM: ("all", "premium", "supporter"),
        }
        allowed_audiences = allowed_map.get(norm_role, ("all",))
        placeholders = ", ".join("?" for _ in allowed_audiences)
        audience_clause = f"p.notice_audience IN ({placeholders})"
        audience_params.extend(allowed_audiences)

    mode_clause = "AND p.notice_mode=?" if notice_mode else ""
    mode_params = [notice_mode] if notice_mode else []
    params = [current_day, current_day, *audience_params, *mode_params, safe_limit]

    with _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.id, p.title, p.body, p.status, p.created_at, p.updated_at,
                   p.notice_mode, p.notice_audience, p.notice_start_at,
                   p.notice_end_at, p.notice_link, p.image_mime,
                   CASE WHEN p.image_data IS NULL THEN 0 ELSE 1 END AS has_image,
                   u.username, u.display_name
            FROM posts p JOIN users u ON u.id=p.author_id
            WHERE p.category='notice' AND p.status='visible'
              AND (p.notice_start_at IS NULL OR p.notice_start_at='' OR p.notice_start_at<=?)
              AND (p.notice_end_at IS NULL OR p.notice_end_at='' OR p.notice_end_at>=?)
              AND {audience_clause}
              {mode_clause}
            ORDER BY p.created_at DESC LIMIT ?
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def update_post(actor_id: int, post_id: int, title: str, body: str) -> Tuple[bool, str]:
    title = title.strip()
    body = body.strip()
    if len(title) < 2 or len(title) > 80:
        return False, "제목은 2~80자로 입력해주세요."
    if len(body) < 5 or len(body) > 5000:
        return False, "내용은 5~5000자로 입력해주세요."
    with _connect() as conn:
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        post = conn.execute("SELECT author_id, category, status FROM posts WHERE id=?", (int(post_id),)).fetchone()
        if not actor or actor["status"] != "active" or not post:
            return False, "게시글을 찾지 못했습니다."
        if post["category"] == "notice" or post["status"] == "deleted":
            return False, "수정할 수 없는 게시글입니다."
        if normalize_role(actor["role"]) != ROLE_ADMIN and int(post["author_id"]) != int(actor_id):
            return False, "수정 권한이 없습니다."
        now = utc_now()
        conn.execute("UPDATE posts SET title=?, body=?, updated_at=? WHERE id=?", (title, body, now, int(post_id)))
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "update_post", str(post_id), now),
        )
    return True, "게시글을 수정했습니다."


def set_post_visibility(actor_id: int, post_id: int, visible: bool) -> Tuple[bool, str]:
    with _connect() as conn:
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 게시글 공개 상태를 변경할 수 있습니다."
        post = conn.execute("SELECT category, status FROM posts WHERE id=?", (int(post_id),)).fetchone()
        if not post or post["category"] == "notice" or post["status"] == "deleted":
            return False, "게시글을 찾지 못했습니다."
        next_status = "visible" if visible else "hidden"
        now = utc_now()
        conn.execute("UPDATE posts SET status=?, updated_at=? WHERE id=?", (next_status, now, int(post_id)))
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "set_post_visibility", f"{post_id}:{next_status}", now),
        )
    return True, "게시글을 공개했습니다." if visible else "게시글을 숨겼습니다."


def set_notice_visibility(actor_id: int, post_id: int, visible: bool) -> Tuple[bool, str]:
    with _connect() as conn:
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or actor["status"] != "active" or normalize_role(actor["role"]) != ROLE_ADMIN:
            return False, "관리자만 공지 상태를 변경할 수 있습니다."
        notice = conn.execute(
            "SELECT id, status FROM posts WHERE id=? AND category='notice'", (int(post_id),)
        ).fetchone()
        if not notice or notice["status"] == "deleted":
            return False, "공지사항을 찾지 못했습니다."
        next_status = "visible" if visible else "hidden"
        now = utc_now()
        conn.execute("UPDATE posts SET status=?, updated_at=? WHERE id=?", (next_status, now, int(post_id)))
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "set_notice_visibility", f"{post_id}:{next_status}", now),
        )
    return True, "공지를 공개했습니다." if visible else "공지를 숨겼습니다."


def delete_post(actor_id: int, post_id: int) -> Tuple[bool, str]:
    with _connect() as conn:
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        post = conn.execute("SELECT author_id, category, status FROM posts WHERE id=?", (int(post_id),)).fetchone()
        if not actor or actor["status"] != "active" or not post or post["status"] == "deleted":
            return False, "게시글을 찾지 못했습니다."
        if normalize_role(actor["role"]) != ROLE_ADMIN and int(post["author_id"]) != int(actor_id):
            return False, "삭제 권한이 없습니다."
        now = utc_now()
        conn.execute("UPDATE posts SET status='deleted', updated_at=? WHERE id=?", (now, int(post_id)))
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (int(actor_id), "delete_post", f"{post_id}:{post['category']}", now),
        )
    return True, "게시글을 삭제했습니다."


# ---------------------------------------------------------------------------
# 6. Membership Upgrade Requests, Club Quota, 1:1 Inquiries & Admin Notes
# ---------------------------------------------------------------------------
def request_supporter(
    user_id: int,
    depositor_name: str,
    note: str = "",
    requested_tier: str = ROLE_PAID,
    requested_days: int = 30,
) -> Tuple[bool, str]:
    depositor_name = depositor_name.strip()
    if len(depositor_name) < 2 or len(depositor_name) > 30:
        return False, "입금자명을 2~30자로 확인해주세요."
    target_tier = normalize_role(requested_tier)
    if target_tier not in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM}:
        target_tier = ROLE_PAID
    safe_days = max(1, min(int(requested_days or 30), 3650))

    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        _expire_supporter_memberships(conn, force=True)
        user = conn.execute("SELECT role, status FROM users WHERE id=?", (int(user_id),)).fetchone()
        if not user or user["status"] != "active":
            return False, "정상 상태의 회원 계정을 찾지 못했습니다."
        if normalize_role(user["role"]) == ROLE_ADMIN:
            return False, "관리자 계정은 별도 전환 요청이 필요하지 않습니다."
        existing = conn.execute(
            "SELECT id FROM support_requests WHERE user_id=? AND status='pending' LIMIT 1",
            (int(user_id),),
        ).fetchone()
        if existing:
            return False, "이미 확인 대기 중인 전환·연장 요청이 있습니다."
        conn.execute(
            """
            INSERT INTO support_requests(
                user_id, depositor_name, note, requested_tier, requested_days, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(user_id), depositor_name, note.strip()[:500], target_tier, safe_days, utc_now()),
        )
    tier_label = ROLE_LABELS.get(target_tier, "2차 유료회원 (2.9만)")
    return True, f"{tier_label}({safe_days}일) 확인 요청이 접수되었습니다."


def list_support_requests() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT r.id, r.depositor_name, r.note, r.requested_tier, r.requested_days,
                   r.status, r.created_at, u.username, u.display_name, u.role AS current_role
            FROM support_requests r JOIN users u ON u.id=r.user_id
            ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END, r.created_at DESC
            """
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        rt = normalize_role(item.get("requested_tier"))
        item["requested_tier"] = rt if rt in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM} else ROLE_PAID
        item["requested_days"] = int(item.get("requested_days") or 30)
        item["current_role"] = normalize_role(item.get("current_role"))
        result.append(item)
    return result


def review_support_request(
    actor_id: int,
    request_id: int,
    decision: str,
    grant_role: Optional[str] = None,
    days: Optional[int] = None,
) -> Tuple[bool, str]:
    """Approve or reject membership requests: stacks remaining days ONLY on same-tier renewal; resets cleanly on tier change."""
    if decision not in {"approved", "rejected"}:
        return False, "지원하지 않는 처리 방식입니다."
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        _expire_supporter_memberships(conn, force=True)
        actor = conn.execute("SELECT role, status FROM users WHERE id=?", (int(actor_id),)).fetchone()
        if not actor or normalize_role(actor["role"]) != ROLE_ADMIN or actor["status"] != "active":
            return False, "관리자만 멤버십 확인 요청을 처리할 수 있습니다."
        req = conn.execute(
            """
            SELECT r.id, r.user_id, r.status, r.requested_tier, r.requested_days,
                   u.role, u.supporter_expires_at
            FROM support_requests r JOIN users u ON u.id=r.user_id
            WHERE r.id=?
            """,
            (int(request_id),),
        ).fetchone()
        if not req:
            return False, "확인 요청을 찾지 못했습니다."
        if req["status"] != "pending":
            return False, "이미 처리된 요청입니다."

        chosen_role = normalize_role(grant_role or req["requested_tier"])
        if chosen_role not in {ROLE_PAID, ROLE_TIER3, ROLE_PREMIUM}:
            chosen_role = ROLE_PAID
        chosen_days = max(
            1,
            min(int(days if days is not None else (req["requested_days"] or SUPPORTER_ACCESS_DAYS)), 3650),
        )
        now = utc_now()
        conn.execute(
            "UPDATE support_requests SET status=?, reviewed_at=?, reviewed_by=? WHERE id=?",
            (decision, now, int(actor_id), int(request_id)),
        )
        supporter_expires_at = None
        current_user_role = normalize_role(req["role"])
        if decision == "approved" and current_user_role != ROLE_ADMIN:
            is_same_tier_extension = bool(current_user_role == chosen_role)
            supporter_started_at, supporter_expires_at = _supporter_expiry(
                req["supporter_expires_at"],
                days=chosen_days,
                stack_existing=is_same_tier_extension,
            )
            conn.execute(
                "UPDATE users SET role=?, supporter_started_at=?, supporter_expires_at=? WHERE id=?",
                (chosen_role, supporter_started_at, supporter_expires_at, req["user_id"]),
            )
        conn.execute(
            "INSERT INTO audit_log(actor_id, action, target, created_at) VALUES(?, ?, ?, ?)",
            (
                int(actor_id),
                f"support_request_{decision}",
                f"{request_id}:{chosen_role}:{chosen_days}d:{supporter_expires_at or '-'}",
                now,
            ),
        )

    role_label = ROLE_LABELS.get(chosen_role, "2차 유료회원 (2.9만)")
    if decision == "approved" and supporter_expires_at:
        expiry_kst = datetime.fromisoformat(supporter_expires_at).astimezone(KST)
        return True, f"{role_label}({chosen_days}일) 전환·연장 요청을 승인했습니다. 권한은 {expiry_kst:%Y-%m-%d %H:%M}까지 유지됩니다."
    return True, f"유료 멤버십 전환 요청을 {'승인' if decision == 'approved' else '거절'}했습니다."


def get_club_quota_status() -> Dict[str, Any]:
    with _connect() as conn:
        rows = {str(r["key"]): str(r["val"]) for r in conn.execute("SELECT key, val FROM club_settings").fetchall()}
        tot = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    mx = max(1, int(rows.get("max_members") or 500))
    lk = str(rows.get("signup_locked") or "0") == "1"
    return {
        "current": tot,
        "max_members": mx,
        "signup_locked": lk,
        "is_closed": lk or (tot >= mx),
        "remaining": max(0, mx - tot),
    }


def set_club_quota_settings(max_members: int = 500, signup_locked: bool = False) -> Tuple[bool, str]:
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        conn.execute(
            "INSERT OR REPLACE INTO club_settings (key, val) VALUES ('max_members', ?)",
            (str(max(1, int(max_members))),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO club_settings (key, val) VALUES ('signup_locked', ?)",
            ("1" if signup_locked else "0",),
        )
    return True, "프라이빗 클럽 정원 설정이 저장되었습니다."


def create_member_inquiry(user_id: int, username: str, category: str, content: str) -> Tuple[bool, str]:
    body = str(content or "").strip()
    if len(body) < 2:
        return False, "문의 내용을 2글자 이상 입력해 주세요."
    now_s = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    clean_uname = str(username or "").strip()
    with _connect() as conn:
        if user_id:
            u_row = conn.execute("SELECT username FROM users WHERE id=?", (int(user_id),)).fetchone()
            if u_row and u_row["username"]:
                clean_uname = str(u_row["username"])
        conn.execute(
            """
            INSERT INTO member_inquiries (user_id, username, category, content, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (int(user_id or 0), clean_uname, str(category)[:40], body[:1500], now_s),
        )
    return True, "1:1 비밀 문의가 등록되었습니다. 대표 관리자만 열람합니다."


def list_member_inquiries(username: Optional[str] = None) -> List[Dict[str, Any]]:
    with _connect(sync_remote=False) as conn:
        if username:
            rows = conn.execute(
                "SELECT * FROM member_inquiries WHERE username=? COLLATE NOCASE ORDER BY id DESC LIMIT 30",
                (str(username).strip(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM member_inquiries ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, id DESC LIMIT 80"
            ).fetchall()
    return [dict(r) for r in rows]


def reply_member_inquiry(inquiry_id: int, reply_text: str) -> Tuple[bool, str]:
    rep = str(reply_text or "").strip()
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        existing = conn.execute(
            "SELECT id, status FROM member_inquiries WHERE id=?",
            (int(inquiry_id),),
        ).fetchone()
        if not existing:
            return False, "해당 문의 내역을 찾지 못했습니다."
        if not rep:
            if existing["status"] == "answered":
                conn.execute(
                    "UPDATE member_inquiries SET admin_reply='', status='pending', replied_at='' WHERE id=?",
                    (int(inquiry_id),),
                )
                return True, f"문의 #{inquiry_id} 답변을 초기화하고 미답변 상태로 전환했습니다."
            return False, "답변을 입력해 주세요."
        now_s = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        conn.execute(
            "UPDATE member_inquiries SET admin_reply=?, status='answered', replied_at=? WHERE id=?",
            (rep[:1500], now_s, int(inquiry_id)),
        )
    return True, f"문의 #{inquiry_id} 답변 완료"


def get_all_admin_user_notes() -> Dict[str, str]:
    with _connect(sync_remote=False) as conn:
        rows = conn.execute("SELECT username, memo FROM admin_user_notes").fetchall()
    out: Dict[str, str] = {}
    for r in rows:
        memo_s = str(r["memo"] or "").strip()
        if memo_s:
            uname_s = str(r["username"])
            out[uname_s] = memo_s
            out.setdefault(uname_s.lower(), memo_s)
    return out


def set_admin_user_note(username: str, memo: str) -> Tuple[bool, str]:
    now_s = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    target_u = str(username).strip()
    clean_memo = str(memo or "").strip()[:400]
    with _connect() as conn:
        _begin_immediate_if_needed(conn)
        u_row = conn.execute(
            "SELECT username FROM users WHERE username=? COLLATE NOCASE",
            (target_u,),
        ).fetchone()
        if u_row and u_row["username"]:
            target_u = str(u_row["username"])
        conn.execute("DELETE FROM admin_user_notes WHERE username=? COLLATE NOCASE", (target_u,))
        if clean_memo:
            conn.execute(
                "INSERT INTO admin_user_notes (username, memo, updated_at) VALUES (?, ?, ?)",
                (target_u, clean_memo, now_s),
            )
    return True, "고객 전담 메모 저장 완료"

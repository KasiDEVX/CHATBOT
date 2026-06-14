from flask import Flask, request, jsonify, render_template, session, redirect, url_for
import mysql.connector
from mysql.connector import pooling
from dotenv import load_dotenv
from groq import Groq
import json
import logging
import re
import uuid
import os
from contextlib import contextmanager
from pathlib import Path
from functools import wraps
from werkzeug.security import check_password_hash
import time
import hashlib
from datetime import datetime, timedelta, timezone
import smtplib
from email.message import EmailMessage

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True

secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    raise RuntimeError("SECRET_KEY is required.")

app.config["SECRET_KEY"] = secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Strict"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "true").lower() in ("1", "true", "yes")
app.config["X_CONTENT_TYPE_OPTIONS"] = "nosniff"
app.config["X_FRAME_OPTIONS"] = "DENY"
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB max upload size

# ── Rate Limiting ──────────────────────────────────────
_rate_limit_store: dict[str, tuple[int, float]] = {}

def rate_limit(key: str, limit: int, window: int) -> bool:
    """Returns True if allowed, False if rate limited. Window in seconds."""
    now = time.time()
    bucket = _rate_limit_store.get(key)
    if bucket is None or now - bucket[1] > window:
        _rate_limit_store[key] = (1, now)
        return True
    count, start = bucket
    if count >= limit:
        return False
    _rate_limit_store[key] = (count + 1, start)
    return True

def cleanup_rate_limits():
    now = time.time()
    for key in list(_rate_limit_store):
        if now - _rate_limit_store[key][1] > 600:
            del _rate_limit_store[key]

# ── Brute-force Protection ──────────────────────────────
_failed_logins: dict[str, tuple[int, float]] = {}
_MAX_LOGIN_ATTEMPTS = 7
_LOGIN_WINDOW = 300  # 5 minutes
_LOGIN_BLOCK_SECONDS = 600  # 10 minutes

AUTH_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9@._\-+\s]{3,120}$")
FACULTY_CODE_RE = re.compile(r"^[A-Za-z0-9._\-]{3,32}$")
CLASS_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _now_ts() -> float:
    return time.time()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _login_state_key(kind: str, value: str) -> str:
    return f"{kind}:{(value or '').strip().lower()}"


def _is_login_blocked(key: str) -> tuple[bool, int]:
    now = _now_ts()
    bucket = _failed_logins.get(key)
    if not bucket:
        return False, 0
    count, start = bucket
    elapsed = now - start
    if elapsed > (_LOGIN_WINDOW + _LOGIN_BLOCK_SECONDS):
        _failed_logins.pop(key, None)
        return False, 0
    if count < _MAX_LOGIN_ATTEMPTS:
        return False, 0
    if elapsed <= _LOGIN_WINDOW:
        return True, int(_LOGIN_WINDOW - elapsed)
    remain = int((_LOGIN_WINDOW + _LOGIN_BLOCK_SECONDS) - elapsed)
    if remain > 0:
        return True, remain
    _failed_logins.pop(key, None)
    return False, 0


def record_failed_login(key: str):
    now = _now_ts()
    bucket = _failed_logins.get(key)
    if not bucket:
        _failed_logins[key] = (1, now)
        return
    count, start = bucket
    if now - start > (_LOGIN_WINDOW + _LOGIN_BLOCK_SECONDS):
        _failed_logins[key] = (1, now)
        return
    _failed_logins[key] = (count + 1, start)


def reset_login_attempts(key: str):
    _failed_logins.pop(key, None)

def is_ratelimited(key: str, limit: int, window: int) -> bool:
    return not rate_limit(key, limit, window)

# ── Security Headers ───────────────────────────────────
@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    return response

# Make csrf_token available in all templates
@app.context_processor
def inject_csrf_token():
    return dict(csrf_token=generate_csrf_token())

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

db_pool = pooling.MySQLConnectionPool(
    pool_name="college_pool",
    pool_size=5,
    pool_reset_session=True,
    host=os.getenv("DB_HOST"),
    user=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME")
)


def get_db_connection():
    return db_pool.get_connection()


@contextmanager
def get_db_cursor(dictionary=True):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=dictionary)
    try:
        yield conn, cursor
    finally:
        try:
            cursor.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


try:
    import redis
    cache = redis.Redis(host='localhost', port=6379, db=0, decode_responses=True)
    cache.ping()
    logger.info("Redis connected")
except Exception:
    cache = None
    logger.warning("Redis unavailable - caching disabled")


def cache_get(key):
    if cache:
        try:
            return cache.get(key)
        except Exception:
            return None
    return None


def cache_set(key, value, ttl=60):
    if cache:
        try:
            cache.setex(key, ttl, value)
        except Exception:
            pass


def wants_json_response():
    return request.path.startswith("/api") or request.path in {
        "/risk_dashboard",
        "/department_analytics",
        "/backlog_predictions",
        "/simulate",
        "/query",
        "/me",
    } or request.path.startswith("/student_")


def unauthorized_response():
    if wants_json_response():
        return jsonify({"error": "Authentication required"}), 401
    return redirect(url_for("login"))


def login_required(view_fn):
    @wraps(view_fn)
    def wrapper(*args, **kwargs):
        if not session.get("faculty_id") or not session.get("class_id"):
            return unauthorized_response()
        return view_fn(*args, **kwargs)
    return wrapper


def current_scope():
    return {
        "faculty_id": session.get("faculty_id"),
        "faculty_name": session.get("faculty_name"),
        "class_id": session.get("class_id"),
        "class_name": session.get("class_name"),
    }


def is_student_in_scope(cursor, reg_no, class_id):
    cursor.execute(
        "SELECT 1 FROM cgpa_summary WHERE reg_no = %s AND class_id = %s LIMIT 1",
        (reg_no, class_id),
    )
    return cursor.fetchone() is not None


def ensure_class_catalog_table(cursor):
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS class_catalog (
            class_id VARCHAR(64) PRIMARY KEY,
            class_name VARCHAR(120) NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def normalize_name_login(value):
    if not value:
        return ""
    cleaned = value.strip().lower()
    cleaned = re.sub(r"^(mr|mrs|ms|miss|dr|prof)\.?\s+", "", cleaned)
    return cleaned.strip()


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def sanitize_auth_identifier(value: str) -> str:
    raw = (value or "").strip()
    if len(raw) > 120:
        return ""
    if not raw or not AUTH_IDENTIFIER_RE.match(raw):
        return ""
    return raw


def sanitize_name(value: str, max_len: int = 80) -> str:
    raw = (value or "").strip()
    if not raw or len(raw) > max_len:
        return ""
    return re.sub(r"\s+", " ", raw)


def sanitize_class_id(value: str) -> str:
    raw = (value or "").strip()
    if not raw or len(raw) > 64 or not CLASS_ID_RE.match(raw):
        return ""
    return raw


def validate_password_strength(password: str) -> tuple[bool, str]:
    if not password or len(password) < 10:
        return False, "Password must be at least 10 characters."
    if len(password) > 128:
        return False, "Password is too long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter."
    if not re.search(r"\d", password):
        return False, "Password must include at least one number."
    if not re.search(r"[^\w\s]", password):
        return False, "Password must include at least one special character."
    return True, ""


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def send_password_reset_email(recipient: str, reset_token: str) -> bool:
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from = os.getenv("SMTP_FROM") or smtp_user
    smtp_use_tls = os.getenv("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes")
    if not smtp_host or not smtp_from:
        return False

    app_base_url = os.getenv("APP_BASE_URL", "").rstrip("/")
    reset_url = f"{app_base_url}/login?reset_token={reset_token}" if app_base_url else f"Reset token: {reset_token}"

    msg = EmailMessage()
    msg["Subject"] = "Faculty Portal Password Reset"
    msg["From"] = smtp_from
    msg["To"] = recipient
    msg.set_content(
        "A password reset was requested for your faculty account.\n\n"
        f"Use this link/token within 20 minutes:\n{reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if smtp_use_tls:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(msg)
        return True
    except Exception as e:
        logger.error(f"send_password_reset_email failed: {e}")
        return False


def ensure_auth_tables(cursor):
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS faculty_signup_requests (
            id INT AUTO_INCREMENT PRIMARY KEY,
            faculty_code VARCHAR(64) NOT NULL,
            name VARCHAR(120) NOT NULL,
            email VARCHAR(190) NOT NULL,
            password_hash VARCHAR(255) NOT NULL,
            requested_class_id VARCHAR(64) NOT NULL,
            requested_class_name VARCHAR(120) NOT NULL,
            status ENUM('pending','approved','rejected') NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TIMESTAMP NULL DEFAULT NULL,
            reviewed_by INT NULL,
            review_note VARCHAR(255) NULL,
            INDEX idx_signup_status_created (status, created_at),
            INDEX idx_signup_email (email),
            INDEX idx_signup_code (faculty_code)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id INT AUTO_INCREMENT PRIMARY KEY,
            faculty_id INT NOT NULL,
            token_hash CHAR(64) NOT NULL,
            request_ip VARCHAR(64) NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at DATETIME NOT NULL,
            used_at DATETIME NULL,
            UNIQUE KEY uk_reset_token_hash (token_hash),
            INDEX idx_reset_faculty (faculty_id),
            INDEX idx_reset_expires (expires_at)
        )
        """
    )


# ── LLM Prompt Sanitizer ────────────────────────────────
def sanitize_llm_input(value: str, max_len: int = 200) -> str:
    """Strip control characters and truncate to prevent prompt injection."""
    if not value:
        return ""
    # Remove non-printable and control characters (allow newlines/spaces)
    cleaned = "".join(c for c in value if c == '\n' or c == '\t' or (32 <= ord(c) <= 126))
    cleaned = cleaned[:max_len]
    return cleaned


# ── CSRF Protection ─────────────────────────────────────
import secrets

def generate_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]

def csrf_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            # Check header first, then form body
            token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
            session_token = session.get("csrf_token")
            if not token or not session_token or not secrets.compare_digest(token, session_token):
                if wants_json_response():
                    return jsonify({"error": "CSRF token invalid or missing"}), 403
                return redirect(url_for("dashboard"))
        return f(*args, **kwargs)
    return wrapper

@app.route("/csrf-token", methods=["GET"])
@login_required
def get_csrf_token():
    return jsonify({"csrf_token": generate_csrf_token()})

# ── Subject Mappings ──────────────────────────────────
SEM1_SUBJECTS = {
    'hs3152': 'Professional English I',
    'ma3151': 'Matrices and Calculus',
    'ph3151': 'Engineering Physics',
    'cy3151': 'Engineering Chemistry',
    'ge3151': 'Python Programming',
    'ge3152': 'Heritage of Tamils',
    'ge3171': 'Problem Solving Lab',
    'bs3171': 'Physics & Chemistry Lab',
    'ge3172': 'English Laboratory',
}

SEM2_SUBJECTS = {
    'ad3251': 'Data Structures Design',
    'ad3271': 'DS Design Laboratory',
    'be3251': 'Basic Electrical & Electronics',
    'ge3251': 'Engineering Graphics',
    'ge3252': 'Tamils and Technology',
    'ge3271': 'Engineering Practices Lab',
    'ge3272': 'Communication Laboratory',
    'hs3252': 'Professional English II',
    'ma3251': 'Statistics & Numerical Methods',
    'ph3256': 'Physics for Information Science',
}

SEM3_SUBJECTS = {
    'ma3354': 'Discrete Mathematics',
    'cs3351': 'Digital Principles & Comp Org',
    'cw3301': 'Fundamentals of Economics',
    'cs3391': 'Object Oriented Programming',
    'ad3351': 'Design & Analysis of Algorithms',
    'ad3491': 'Data Science & Analytics',
    'cw3311': 'Business Communication Lab I',
    'cs3381': 'OOP Laboratory',
    'ge3361': 'Professional Development',
}

ALL_SEM_INFO = [
    (1, 'sem1_grades', SEM1_SUBJECTS),
    (2, 'sem2_grades', SEM2_SUBJECTS),
    (3, 'sem3_grades', SEM3_SUBJECTS),
]

GRADE_TO_MARKS = {
    'O': 95, 'A+': 85, 'A': 75, 'B+': 65,
    'B': 55, 'C': 45, 'U': 30,
}

DEPARTMENT_NAME = "CSBS"


# ── Helpers ───────────────────────────────────────────
def detect_trend(values):
    clean = [v for v in values if v is not None]
    if len(clean) < 2:
        return "stable"
    declines = sum(1 for i in range(1, len(clean)) if clean[i] < clean[i - 1])
    if declines > len(clean) // 2:
        return "declining"
    elif declines == 0:
        return "improving"
    return "fluctuating"


def grade_to_marks(grade):
    if not grade:
        return 0
    return GRADE_TO_MARKS.get(grade.strip(), 0)


def extract_grades(row, subject_map):
    grades = []
    for code, name in subject_map.items():
        g = row.get(f"{code}_grade")
        p = row.get(f"{code}_pts")
        grades.append({
            "code": code.upper(),
            "name": name,
            "grade": g if g else "N/A",
            "pts": float(p) if p else 0,
            "marks": grade_to_marks(g),
        })
    return grades


def get_all_grades(cursor, reg_no):
    all_grades = {}
    for sem_num, table, subject_map in ALL_SEM_INFO:
        cursor.execute(f"SELECT * FROM {table} WHERE reg_no = %s", (reg_no,))
        row = cursor.fetchone()
        if row:
            all_grades[sem_num] = {
                "grades": extract_grades(row, subject_map),
                "gpa": float(row["gpa"]) if row.get("gpa") else None,
                "failed_count": int(row["failed_count"]) if row.get("failed_count") else 0,
                "total_sum": float(row["total_sum"]) if row.get("total_sum") else 0,
            }
    return all_grades


def count_grade_distribution(all_grades):
    dist = {}
    for sem_data in all_grades.values():
        for g in sem_data["grades"]:
            letter = g["grade"]
            if letter and letter != "N/A":
                dist[letter] = dist.get(letter, 0) + 1
    return dist


def clamp(value, low, high):
    return max(low, min(high, value))


def calculate_simulation_risk(gpa, attendance, failed):
    score = (
        (10 - gpa) * 4 +
        (100 - attendance) * 0.3 +
        failed * 5
    )
    return round(min(100, max(0, score)), 2)


def simulation_category(score):
    if score >= 75:
        return "Critical"
    if score >= 50:
        return "High"
    if score >= 25:
        return "Moderate"
    return "Low"


def attendance_proxy(gpa, failed):
    # Proxy metric when direct attendance is unavailable in current schema.
    proxy = 82 + (gpa - 6.0) * 4.5 - failed * 3.5
    return round(clamp(proxy, 35, 99), 2)


# ── SQL Safety ────────────────────────────────────────
ALLOWED_TABLES = {
    "sem1_grades", "sem2_grades", "sem3_grades", "cgpa_summary",
}

# Upload tables the upload flow is allowed to create/write to.
ALLOWED_UPLOAD_TABLES = ALLOWED_TABLES | {"attendance"}

# Strict regex for column identifiers allowed in dynamic SQL.
# Rejects anything that could break out of backtick quoting or inject SQL.
SAFE_COLUMN_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")

# SQL keywords that must never appear as column identifiers.
_SQL_RESERVED = frozenset({
    "select", "insert", "update", "delete", "drop", "alter", "truncate",
    "create", "replace", "grant", "revoke", "union", "where", "from",
    "table", "index", "into", "values", "set", "order", "group",
    "having", "limit", "join", "on", "and", "or", "not", "null",
    "primary", "key", "foreign", "references", "exec", "execute",
    "outfile", "dumpfile", "load_file", "handler",
})

ALLOWED_FILE_EXTENSIONS = {".xlsx", ".xls", ".csv"}
MAX_UPLOAD_BYTES = 16 * 1024 * 1024  # 16 MB


def sanitize_column_name(col: str) -> str:
    """Validate a column name for safe use in dynamic SQL.

    Returns the cleaned column name if safe, or empty string if rejected.
    """
    cleaned = (col or "").strip().replace("`", "").replace(";", "")
    if not cleaned or not SAFE_COLUMN_RE.match(cleaned):
        return ""
    if cleaned.lower() in _SQL_RESERVED:
        return ""
    return cleaned

# Upload helpers
SHEET_TO_TABLE = {
    # Semester 1 variants
    "sem 1": "sem1_grades",
    "sem1": "sem1_grades",
    "semester 1": "sem1_grades",
    "semester1": "sem1_grades",
    "semester-1": "sem1_grades",
    "sem-i": "sem1_grades",
    "sem i": "sem1_grades",
    "semester i": "sem1_grades",
    "semester-i": "sem1_grades",
    "year 1": "sem1_grades",
    "year1": "sem1_grades",
    # Semester 2 variants
    "sem 2": "sem2_grades",
    "sem2": "sem2_grades",
    "semester 2": "sem2_grades",
    "semester2": "sem2_grades",
    "semester-2": "sem2_grades",
    "sem-ii": "sem2_grades",
    "sem ii": "sem2_grades",
    "semester ii": "sem2_grades",
    "semester-ii": "sem2_grades",
    "year 2": "sem2_grades",
    "year2": "sem2_grades",
    # Semester 3 variants
    "sem 3": "sem3_grades",
    "sem3": "sem3_grades",
    "semester 3": "sem3_grades",
    "semester3": "sem3_grades",
    "semester-3": "sem3_grades",
    "sem-iii": "sem3_grades",
    "sem iii": "sem3_grades",
    "semester iii": "sem3_grades",
    "semester-iii": "sem3_grades",
    "year 3": "sem3_grades",
    "year3": "sem3_grades",
    # CGPA / Summary variants (all normalize to cgpa_summary)
    "cgpa": "cgpa_summary",
    "summary": "cgpa_summary",
    "cgpa summary": "cgpa_summary",
    "cgpa_summary": "cgpa_summary",
    "cgpasummary": "cgpa_summary",
    "result": "cgpa_summary",
    "results": "cgpa_summary",
    "result summary": "cgpa_summary",
    "attendance": "attendance",
}


def normalize_column_name(col):
    """Normalize column name for matching."""
    return re.sub(r"[^a-z0-9]+", "", col.strip().lower())


def extract_reg_no(value):
    """Extract a numeric register number token from messy Excel cells."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    match = re.search(r"\d{6,20}", text)
    if not match:
        return None
    return match.group(0)


def normalize_class_token(value):
    return re.sub(r"[\s\-_]+", "", (value or "").strip().lower())


def make_unique_columns(columns):
    seen = {}
    out = []
    for c in columns:
        base = (str(c).strip() or "col").replace("`", "")
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(base if n == 0 else f"{base}_{n+1}")
    return out


def prepare_sheet_dataframe(df):
    """
    Normalize raw Excel sheet data (header=None preferred) into a clean DataFrame
    with a detected header row.
    """
    import pandas as pd

    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    work = work.dropna(axis=0, how="all").dropna(axis=1, how="all")
    if work.empty:
        return pd.DataFrame()

    # If input already has meaningful headers (e.g., CSV path), keep them.
    col_names = [str(c) for c in work.columns]
    has_good_headers = any("reg" in normalize_column_name(c) for c in col_names) or any(
        "name" in normalize_column_name(c) for c in col_names
    )
    if has_good_headers:
        out = work.copy()
        out.columns = make_unique_columns(out.columns)
        out = out.dropna(axis=0, how="all")
        return out

    reg_tokens = {"regno", "registerno", "registrationno", "rollno", "rollnumber"}
    header_idx = None
    max_scan = min(len(work), 20)
    for i in range(max_scan):
        row = [normalize_column_name(x) for x in work.iloc[i].tolist()]
        if not row:
            continue
        has_reg = any(tok in reg_tokens for tok in row)
        has_name = any("name" in tok for tok in row)
        if has_reg and has_name:
            header_idx = i
            break

    if header_idx is None:
        header_idx = 0

    header = make_unique_columns([str(x).strip() for x in work.iloc[header_idx].tolist()])
    out = work.iloc[header_idx + 1:].copy()
    out.columns = header
    out = out.dropna(axis=0, how="all").dropna(axis=1, how="all")
    return out


def resolve_upload_class_id(cursor, requested_class):
    requested = (requested_class or "").strip()
    if not requested:
        return ""

    # Reject anything that isn't alphanumeric + dash/underscore (prevent injection)
    if not re.match(r"^[A-Za-z0-9_\-]+$", requested):
        return ""

    ensure_class_catalog_table(cursor)

    cursor.execute("SELECT class_id FROM class_catalog")
    catalog_ids = [r["class_id"] for r in cursor.fetchall()]

    cursor.execute("SELECT DISTINCT class_id FROM faculty_class_map")
    map_ids = [r["class_id"] for r in cursor.fetchall()]

    cursor.execute("SELECT DISTINCT class_id FROM cgpa_summary WHERE class_id IS NOT NULL AND class_id <> ''")
    data_ids = [r["class_id"] for r in cursor.fetchall()]

    candidates = []
    seen = set()
    for cid in catalog_ids + map_ids + data_ids:
        key = (cid or "").strip()
        if key and key not in seen:
            seen.add(key)
            candidates.append(key)

    # Prefer exact match (case-insensitive), then normalized token match.
    for cid in candidates:
        if cid.lower() == requested.lower():
            return cid

    requested_norm = normalize_class_token(requested)
    for cid in candidates:
        if normalize_class_token(cid) == requested_norm:
            return cid

    # If no existing class matches, preserve user input as canonical ID.
    return requested


def extract_sql_from_llm_output(raw_output):
    if not raw_output:
        return ""
    raw = raw_output.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) >= 2:
            raw = parts[1].strip()
            if raw.lower().startswith("sql"):
                raw = raw[3:].strip()
    lowered = raw.lower()
    select_idx = lowered.find("select")
    if select_idx == -1:
        return ""
    query = raw[select_idx:].strip()
    semicolon_idx = query.find(";")
    if semicolon_idx != -1:
        query = query[:semicolon_idx]
    return query.strip()


def ensure_safe_select_sql(sql_query, max_limit=200):
    if not sql_query:
        raise ValueError("No SQL generated.")
    normalized = sql_query.strip()
    if not normalized.lower().startswith("select"):
        raise ValueError("Only SELECT queries are allowed.")
    if ";" in normalized:
        raise ValueError("Multiple statements are not allowed.")
    forbidden_markers = ["--", "/*", "*/", "#"]
    if any(marker in normalized for marker in forbidden_markers):
        raise ValueError("SQL comments are not allowed.")
    forbidden_pattern = re.compile(
        r"\b(insert|update|delete|drop|alter|truncate|create|replace|grant|revoke|call|do|handler|outfile|dumpfile|load_file)\b",
        re.IGNORECASE,
    )
    if forbidden_pattern.search(normalized):
        raise ValueError("Unsafe SQL detected.")
    # Catch dangerous INTO OUTFILE / INTO DUMPFILE / INTO @var patterns separately
    # to avoid false-positives on the standalone word "into" in legitimate contexts.
    if re.search(r"\binto\s+(outfile|dumpfile|@)", normalized, re.IGNORECASE):
        raise ValueError("Unsafe SQL detected.")
    if re.search(r"\b(information_schema|performance_schema|mysql|sys)\b", normalized, re.IGNORECASE):
        raise ValueError("System schemas are not allowed.")
    table_tokens = re.findall(r"\b(?:from|join)\s+`?([a-zA-Z_][a-zA-Z0-9_]*)`?", normalized, flags=re.IGNORECASE)
    for table_name in table_tokens:
        if table_name.lower() not in ALLOWED_TABLES:
            raise ValueError(f"Table '{table_name}' is not allowed.")
    if not re.search(r"\blimit\s+\d+\b", normalized, flags=re.IGNORECASE):
        normalized = f"{normalized} LIMIT {max_limit}"
    return normalized


def inject_class_scope(sql_query):
    from_match = re.search(
        r"\bfrom\s+`?cgpa_summary`?\b",
        sql_query,
        flags=re.IGNORECASE,
    )
    if not from_match:
        # Fallback for queries that don't include cgpa_summary directly:
        # scope by joining result reg_no against cgpa_summary.class_id.
        return (
            "SELECT scoped_q.* "
            "FROM ("
            f"{sql_query}"
            ") AS scoped_q "
            "JOIN cgpa_summary c ON c.reg_no = scoped_q.reg_no "
            "WHERE c.class_id = %s"
        )

    # Use unqualified class_id for robustness against malformed/keyword aliases.
    # In current schema, class_id exists only on cgpa_summary among allowed tables.
    scope_column = "class_id"
    tail_match = re.search(r"\b(group\s+by|having|order\s+by|limit)\b", sql_query, flags=re.IGNORECASE)
    split_idx = tail_match.start() if tail_match else len(sql_query)
    head = sql_query[:split_idx].rstrip()
    tail = sql_query[split_idx:]

    where_match = re.search(r"\bwhere\b", head, flags=re.IGNORECASE)
    if where_match:
        prefix = head[:where_match.end()]
        existing_conditions = head[where_match.end():].strip()
        if existing_conditions:
            head = f"{prefix} ({existing_conditions}) AND {scope_column} = %s"
        else:
            head = f"{head} {scope_column} = %s"
    else:
        head = f"{head} WHERE {scope_column} = %s"

    return f"{head} {tail}".strip()


def generate_select_sql(user_question):
    schema_description = """
Tables (Ramco IT, CSBS Dept, 3 semesters):

sem1_grades: reg_no BIGINT, student_name, sl_no,
  Subject grade/pts pairs: hs3152(Professional English I), ma3151(Matrices and Calculus),
  ph3151(Engineering Physics), cy3151(Engineering Chemistry), ge3151(Python Programming),
  ge3152(Heritage of Tamils), ge3171(Problem Solving Lab), bs3171(Physics & Chemistry Lab),
  ge3172(English Laboratory). Each has {code}_grade VARCHAR and {code}_pts FLOAT.
  failed_count INT, total_sum FLOAT, gpa FLOAT

sem2_grades: reg_no BIGINT, student_name, sl_no,
  Subject pairs: ad3251(Data Structures Design), ad3271(DS Design Lab),
  be3251(Basic Electrical & Electronics), ge3251(Engineering Graphics),
  ge3252(Tamils and Technology), ge3271(Engineering Practices Lab),
  ge3272(Communication Lab), hs3252(Professional English II),
  ma3251(Statistics & Numerical Methods), ph3256(Physics for Info Science).
  failed_count, total_sum, gpa, cgpa FLOAT

sem3_grades: reg_no BIGINT, student_name, sl_no,
  Subject pairs: ma3354(Discrete Mathematics), cs3351(Digital Principles & Comp Org),
  cw3301(Fundamentals of Economics), cs3391(Object Oriented Programming),
  ad3351(Design & Analysis of Algorithms), ad3491(Data Science & Analytics),
  cw3311(Business Communication Lab I), cs3381(OOP Laboratory),
  ge3361(Professional Development).
  failed_count, total_sum, gpa, cgpa FLOAT

cgpa_summary: reg_no BIGINT, student_name, sl_no, class_id VARCHAR,
  sem1_sum FLOAT, sem2_sum FLOAT, sem3_sum FLOAT, cgpa FLOAT, total_arrears INT

Notes: Grades are O/A+/A/B+/B/C/U. U=fail. Join on reg_no. Use cgpa_summary for CGPA and class scope.
"""
    prompts = [
        f"""Convert the question to a MySQL SELECT query for the schema below.
Return ONLY raw SQL text, no markdown, no explanations.
Rules:
- Output must start with SELECT.
- Use only listed tables/columns.
- For subject grades use {{code}}_grade, for points use {{code}}_pts.
- Join tables on reg_no when needed.
- Add LIMIT 200 unless user asks for a smaller limit.
Schema:
{schema_description}
Question: {user_question}
""",
        f"""You returned an empty/invalid query before. Try again.
Output exactly one valid MySQL SELECT query. No code fences. No commentary. No semicolon.
Schema:
{schema_description}
Question: {user_question}
""",
    ]
    last_raw = ""
    for prompt in prompts:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            temperature=0,
            messages=[
                {"role": "system", "content": "You are a precise MySQL query generator. Output SQL only."},
                {"role": "user", "content": prompt},
            ],
        )
        last_raw = (response.choices[0].message.content or "").strip()
        extracted = extract_sql_from_llm_output(last_raw)
        if extracted:
            return extracted
    raise ValueError(f"Failed to generate SQL: {last_raw[:180]}")


# ── Routes ────────────────────────────────────────────

@app.route("/login", methods=["GET"])
def login():
    if session.get("faculty_id"):
        return redirect(url_for("dashboard"))
    reset_token = (request.args.get("reset_token") or "").strip()
    return render_template("login.html", reset_token=reset_token)


@app.route("/login", methods=["POST"])
def login_post():
    client_ip = request.remote_addr or "unknown"
    payload = request.get_json(silent=True) or {}
    identifier = sanitize_auth_identifier(payload.get("faculty_code") or request.form.get("faculty_code") or "")
    identifier_key = _login_state_key("id", identifier)
    ip_key = _login_state_key("ip", client_ip)

    blocked_ip, retry_ip = _is_login_blocked(ip_key)
    blocked_id, retry_id = _is_login_blocked(identifier_key) if identifier else (False, 0)
    if blocked_ip or blocked_id:
        retry_after = max(retry_ip, retry_id)
        message = "Too many failed attempts. Try again later."
        if request.is_json:
            return jsonify({"error": message, "retry_after_seconds": retry_after}), 429
        return render_template("login.html", error=message), 429

    if not rate_limit(f"login_burst:{client_ip}", 20, 60):
        if request.is_json:
            return jsonify({"error": "Too many requests. Please slow down."}), 429
        return render_template("login.html", error="Too many requests. Please slow down."), 429

    faculty_code = identifier
    normalized_name_login = normalize_name_login(identifier)
    password = payload.get("password") or request.form.get("password") or ""

    if not faculty_code or not password:
        if request.is_json:
            return jsonify({"error": "Invalid credentials"}), 400
        return render_template("login.html", error="Invalid credentials."), 400

    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)
            cursor.execute(
                """
                SELECT fu.id, fu.faculty_code, fu.name, fu.password_hash, fu.is_active,
                       fu.is_admin
                FROM faculty_users fu
                WHERE (
                    fu.faculty_code = %s
                    OR fu.email = %s
                    OR LOWER(TRIM(fu.name)) = LOWER(TRIM(%s))
                    OR LOWER(TRIM(fu.name)) = LOWER(TRIM(%s))
                ) AND fu.is_active = 1
                LIMIT 1
                """,
                (faculty_code, faculty_code, faculty_code, normalized_name_login),
            )
            user_row = cursor.fetchone()
            class_map = None
            if user_row:
                cursor.execute(
                    """
                    SELECT class_id, class_name
                    FROM faculty_class_map
                    WHERE faculty_id = %s
                    ORDER BY class_id
                    LIMIT 1
                    """,
                    (user_row["id"],),
                )
                class_map = cursor.fetchone()
    except Exception as e:
        logger.error(f"login error: {e}")
        if request.is_json:
            return jsonify({"error": "Invalid credentials"}), 500
        return render_template("login.html", error="Invalid credentials."), 500

    if not user_row or not check_password_hash(user_row["password_hash"], password):
        logger.warning(f"Failed login attempt for: {faculty_code} from IP: {client_ip}")
        record_failed_login(ip_key)
        if identifier:
            record_failed_login(identifier_key)
        if request.is_json:
            return jsonify({"error": "Invalid credentials"}), 401
        return render_template("login.html", error="Invalid credentials."), 401

    if not class_map:
        record_failed_login(ip_key)
        if identifier:
            record_failed_login(identifier_key)
        if request.is_json:
            return jsonify({"error": "Invalid credentials"}), 403
        return render_template("login.html", error="Invalid credentials."), 403

    reset_login_attempts(ip_key)
    if identifier:
        reset_login_attempts(identifier_key)
    session.clear()
    session["faculty_id"] = int(user_row["id"])
    session["faculty_name"] = user_row["name"]
    session["faculty_code"] = user_row["faculty_code"]
    session["class_id"] = class_map["class_id"]
    session["class_name"] = class_map.get("class_name") or class_map["class_id"]
    session["is_admin"] = int(user_row.get("is_admin") or 0)

    if request.is_json:
        return jsonify({"message": "Login successful"})
    return redirect(url_for("dashboard"))


@app.route("/register-request", methods=["POST"])
def register_request():
    client_ip = request.remote_addr or "unknown"
    if is_ratelimited(f"register_req_ip:{client_ip}", 5, 900):
        return jsonify({"error": "Too many requests. Please try again later."}), 429

    payload = request.get_json(silent=True) or {}
    faculty_code = (payload.get("faculty_code") or "").strip()
    name = sanitize_name(payload.get("name") or "")
    email = normalize_email(payload.get("email") or "")
    password = payload.get("password") or ""
    class_id = sanitize_class_id(payload.get("class_id") or "")
    class_name = sanitize_name(payload.get("class_name") or class_id, max_len=120)

    if not FACULTY_CODE_RE.match(faculty_code or ""):
        return jsonify({"error": "Invalid faculty code format."}), 400
    if not name:
        return jsonify({"error": "Valid faculty name is required."}), 400
    if not EMAIL_RE.match(email or ""):
        return jsonify({"error": "Valid email is required."}), 400
    if not class_id:
        return jsonify({"error": "Valid class ID is required."}), 400
    strong, msg = validate_password_strength(password)
    if not strong:
        return jsonify({"error": msg}), 400

    from werkzeug.security import generate_password_hash
    pw_hash = generate_password_hash(password)

    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)

            # Prevent duplicate active users.
            cursor.execute(
                """
                SELECT 1 FROM faculty_users
                WHERE faculty_code = %s OR email = %s
                LIMIT 1
                """,
                (faculty_code, email),
            )
            if cursor.fetchone():
                return jsonify({"message": "Request received. If eligible, admin will contact you shortly."}), 200

            # Avoid duplicate pending requests.
            cursor.execute(
                """
                SELECT id FROM faculty_signup_requests
                WHERE status = 'pending' AND (faculty_code = %s OR email = %s)
                LIMIT 1
                """,
                (faculty_code, email),
            )
            pending = cursor.fetchone()
            if pending:
                return jsonify({"message": "Request already pending approval."}), 200

            cursor.execute(
                """
                INSERT INTO faculty_signup_requests
                (faculty_code, name, email, password_hash, requested_class_id, requested_class_name, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                """,
                (faculty_code, name, email, pw_hash, class_id, class_name or class_id),
            )
            _conn.commit()
        return jsonify({"message": "Registration request submitted for admin approval."}), 201
    except Exception as e:
        logger.error(f"register_request error: {e}")
        return jsonify({"error": "Unable to submit request right now."}), 500


@app.route("/forgot-password/request", methods=["POST"])
def forgot_password_request():
    client_ip = request.remote_addr or "unknown"
    if is_ratelimited(f"forgot_req_ip:{client_ip}", 6, 600):
        return jsonify({"error": "Too many requests. Please try again later."}), 429

    payload = request.get_json(silent=True) or {}
    identifier = sanitize_auth_identifier(payload.get("identifier") or "")
    generic_message = "If an account exists, a reset link/token has been issued."
    if not identifier:
        return jsonify({"message": generic_message}), 200
    if is_ratelimited(f"forgot_req_id:{identifier.lower()}", 4, 600):
        return jsonify({"message": generic_message}), 200

    debug_return_token = os.getenv("ALLOW_DEBUG_RESET_TOKEN", "false").lower() in ("1", "true", "yes")

    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)

            cursor.execute(
                """
                SELECT id, email
                FROM faculty_users
                WHERE is_active = 1 AND (faculty_code = %s OR email = %s)
                LIMIT 1
                """,
                (identifier, identifier),
            )
            row = cursor.fetchone()
            if not row:
                return jsonify({"message": generic_message}), 200

            token_plain = secrets.token_urlsafe(32)
            token_digest = hash_token(token_plain)
            expires_at = (_utcnow() + timedelta(minutes=20)).replace(tzinfo=None)

            cursor.execute(
                """
                INSERT INTO password_reset_tokens (faculty_id, token_hash, request_ip, expires_at)
                VALUES (%s, %s, %s, %s)
                """,
                (row["id"], token_digest, client_ip, expires_at),
            )
            # Keep token table lean and avoid replay windows.
            cursor.execute(
                """
                DELETE FROM password_reset_tokens
                WHERE (used_at IS NOT NULL AND used_at < (UTC_TIMESTAMP() - INTERVAL 2 DAY))
                   OR (expires_at < (UTC_TIMESTAMP() - INTERVAL 2 DAY))
                """
            )
            _conn.commit()

            email_sent = send_password_reset_email(row["email"], token_plain)
            if not email_sent:
                logger.warning("Password reset email not sent - SMTP unavailable or failed.")

        response = {"message": generic_message}
        if debug_return_token and app.debug:
            response["debug_reset_token"] = token_plain
        return jsonify(response), 200
    except Exception as e:
        logger.error(f"forgot_password_request error: {e}")
        return jsonify({"message": generic_message}), 200


@app.route("/forgot-password/reset", methods=["POST"])
def forgot_password_reset():
    client_ip = request.remote_addr or "unknown"
    if is_ratelimited(f"forgot_reset_ip:{client_ip}", 10, 600):
        return jsonify({"error": "Too many requests. Please try again later."}), 429

    payload = request.get_json(silent=True) or {}
    token_plain = (payload.get("token") or "").strip()
    new_password = payload.get("new_password") or ""
    if len(token_plain) < 20 or len(token_plain) > 256:
        return jsonify({"error": "Invalid token."}), 400

    strong, msg = validate_password_strength(new_password)
    if not strong:
        return jsonify({"error": msg}), 400

    token_digest = hash_token(token_plain)
    from werkzeug.security import generate_password_hash
    new_hash = generate_password_hash(new_password)

    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)
            cursor.execute(
                """
                SELECT id, faculty_id
                FROM password_reset_tokens
                WHERE token_hash = %s AND used_at IS NULL AND expires_at > UTC_TIMESTAMP()
                LIMIT 1
                """,
                (token_digest,),
            )
            token_row = cursor.fetchone()
            if not token_row:
                return jsonify({"error": "Invalid or expired token."}), 400

            cursor.execute(
                "UPDATE faculty_users SET password_hash = %s WHERE id = %s",
                (new_hash, token_row["faculty_id"]),
            )
            cursor.execute(
                "UPDATE password_reset_tokens SET used_at = UTC_TIMESTAMP() WHERE id = %s",
                (token_row["id"],),
            )
            # Invalidate all outstanding tokens for this user after a successful reset.
            cursor.execute(
                """
                UPDATE password_reset_tokens
                SET used_at = UTC_TIMESTAMP()
                WHERE faculty_id = %s AND used_at IS NULL
                """,
                (token_row["faculty_id"],),
            )
            _conn.commit()
        return jsonify({"message": "Password has been reset successfully."}), 200
    except Exception as e:
        logger.error(f"forgot_password_reset error: {e}")
        return jsonify({"error": "Unable to reset password."}), 500


def admin_required(view_fn):
    @wraps(view_fn)
    def wrapper(*args, **kwargs):
        if not session.get("faculty_id"):
            return unauthorized_response()
        # Check is_admin flag from DB
        try:
            with get_db_cursor() as (_conn, cursor):
                cursor.execute("SELECT is_admin FROM faculty_users WHERE id = %s", (session["faculty_id"],))
                row = cursor.fetchone()
                if not row or not row["is_admin"]:
                    if wants_json_response():
                        return jsonify({"error": "Admin access required"}), 403
                    return redirect(url_for("dashboard"))
        except Exception:
            return redirect(url_for("dashboard"))
        return view_fn(*args, **kwargs)
    return wrapper


@app.route("/admin")
@login_required
@admin_required
def admin_page():
    scope = current_scope()
    css_path = Path(app.static_folder) / "css" / "style.css"
    static_version = int(css_path.stat().st_mtime) if css_path.exists() else 0
    return render_template("admin.html", static_version=static_version, faculty_name=scope["faculty_name"], class_name=scope["class_name"])


# ── Admin API ──────────────────────────────────────────

@app.route("/api/admin/faculty", methods=["GET"])
@login_required
@admin_required
def admin_list_faculty():
    try:
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("""
                SELECT fu.id, fu.faculty_code, fu.name, fu.email, fu.is_active,
                       fu.created_at,
                       GROUP_CONCAT(fcm.class_id ORDER BY fcm.class_id SEPARATOR ',') AS class_ids,
                       GROUP_CONCAT(fcm.class_name ORDER BY fcm.class_id SEPARATOR ',') AS class_names
                FROM faculty_users fu
                LEFT JOIN faculty_class_map fcm ON fcm.faculty_id = fu.id
                GROUP BY fu.id
                ORDER BY fu.name
            """)
            faculty = cursor.fetchall()
        return jsonify({"faculty": faculty})
    except Exception as e:
        logger.error(f"admin_list_faculty: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/api/admin/faculty-requests", methods=["GET"])
@login_required
@admin_required
def admin_list_faculty_requests():
    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)
            cursor.execute(
                """
                SELECT id, faculty_code, name, email, requested_class_id, requested_class_name,
                       status, created_at, reviewed_at, reviewed_by, review_note
                FROM faculty_signup_requests
                WHERE status = 'pending'
                ORDER BY created_at ASC
                """
            )
            rows = cursor.fetchall()
        return jsonify({"requests": rows})
    except Exception as e:
        logger.error(f"admin_list_faculty_requests: {e}")
        return jsonify({"error": "Unable to load signup requests."}), 500


@app.route("/api/admin/faculty-requests/<int:request_id>/approve", methods=["POST"])
@login_required
@admin_required
@csrf_required
def admin_approve_faculty_request(request_id):
    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)
            ensure_class_catalog_table(cursor)
            cursor.execute(
                """
                SELECT id, faculty_code, name, email, password_hash, requested_class_id, requested_class_name, status
                FROM faculty_signup_requests
                WHERE id = %s
                LIMIT 1
                """,
                (request_id,),
            )
            req = cursor.fetchone()
            if not req:
                return jsonify({"error": "Request not found."}), 404
            if req["status"] != "pending":
                return jsonify({"error": "Only pending requests can be approved."}), 400

            cursor.execute(
                "SELECT id FROM faculty_users WHERE faculty_code = %s OR email = %s LIMIT 1",
                (req["faculty_code"], req["email"]),
            )
            if cursor.fetchone():
                cursor.execute(
                    """
                    UPDATE faculty_signup_requests
                    SET status = 'rejected', reviewed_at = UTC_TIMESTAMP(), reviewed_by = %s,
                        review_note = 'Duplicate faculty code or email'
                    WHERE id = %s
                    """,
                    (session["faculty_id"], request_id),
                )
                _conn.commit()
                return jsonify({"error": "A faculty user already exists with this code/email."}), 409

            cursor.execute(
                """
                INSERT INTO faculty_users (faculty_code, name, email, password_hash, is_active)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (req["faculty_code"], req["name"], req["email"], req["password_hash"]),
            )
            new_faculty_id = cursor.lastrowid

            class_id = sanitize_class_id(req.get("requested_class_id")) or "UNASSIGNED"
            class_name = sanitize_name(req.get("requested_class_name") or class_id, max_len=120) or class_id
            cursor.execute(
                """
                INSERT INTO class_catalog (class_id, class_name)
                VALUES (%s, %s)
                ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                """,
                (class_id, class_name),
            )
            cursor.execute(
                """
                INSERT INTO faculty_class_map (faculty_id, class_id, class_name)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                """,
                (new_faculty_id, class_id, class_name),
            )
            cursor.execute(
                """
                UPDATE faculty_signup_requests
                SET status = 'approved', reviewed_at = UTC_TIMESTAMP(), reviewed_by = %s
                WHERE id = %s
                """,
                (session["faculty_id"], request_id),
            )
            _conn.commit()
        return jsonify({"message": "Faculty request approved."}), 200
    except Exception as e:
        logger.error(f"admin_approve_faculty_request: {e}")
        return jsonify({"error": "Unable to approve request."}), 500


@app.route("/api/admin/faculty-requests/<int:request_id>/reject", methods=["POST"])
@login_required
@admin_required
@csrf_required
def admin_reject_faculty_request(request_id):
    payload = request.get_json(silent=True) or {}
    note = sanitize_name(payload.get("note") or "", max_len=120)
    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_auth_tables(cursor)
            cursor.execute(
                """
                UPDATE faculty_signup_requests
                SET status = 'rejected', reviewed_at = UTC_TIMESTAMP(), reviewed_by = %s, review_note = %s
                WHERE id = %s AND status = 'pending'
                """,
                (session["faculty_id"], note or "Rejected by admin", request_id),
            )
            if cursor.rowcount == 0:
                return jsonify({"error": "Pending request not found."}), 404
            _conn.commit()
        return jsonify({"message": "Faculty request rejected."}), 200
    except Exception as e:
        logger.error(f"admin_reject_faculty_request: {e}")
        return jsonify({"error": "Unable to reject request."}), 500


@app.route("/api/admin/faculty", methods=["POST"])
@login_required
@admin_required
@csrf_required
def admin_create_faculty():
    try:
        payload = request.get_json(silent=True) or {}
        faculty_code = (payload.get("faculty_code", "") or "").strip()
        name = sanitize_name(payload.get("name", ""))
        email = normalize_email(payload.get("email", ""))
        password = payload.get("password", "")
        class_ids = payload.get("class_ids", [])  # list of {class_id, class_name}
        is_active = int(bool(payload.get("is_active", True)))

        if not FACULTY_CODE_RE.match(faculty_code or "") or not name or not EMAIL_RE.match(email or "") or not password:
            return jsonify({"error": "faculty_code, name, email, password are required"}), 400

        strong, msg = validate_password_strength(password)
        if not strong:
            return jsonify({"error": msg}), 400

        from werkzeug.security import generate_password_hash
        pw_hash = generate_password_hash(password)

        with get_db_cursor() as (_conn, cursor):
            ensure_class_catalog_table(cursor)
            cursor.execute("SELECT id FROM faculty_users WHERE faculty_code=%s OR email=%s LIMIT 1", (faculty_code, email))
            if cursor.fetchone():
                return jsonify({"error": "Faculty with this code/email already exists"}), 409
            cursor.execute("""
                INSERT INTO faculty_users (faculty_code, name, email, password_hash, is_active)
                VALUES (%s, %s, %s, %s, %s)
            """, (faculty_code, name, email, pw_hash, is_active))
            faculty_id = cursor.lastrowid

            for c in class_ids:
                class_id = sanitize_class_id(c.get("class_id"))
                if class_id:
                    class_name = sanitize_name(c.get("class_name", class_id), max_len=120) or class_id
                    cursor.execute(
                        """
                        INSERT INTO class_catalog (class_id, class_name)
                        VALUES (%s, %s)
                        ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                        """,
                        (class_id, class_name),
                    )
                    cursor.execute("""
                        INSERT INTO faculty_class_map (faculty_id, class_id, class_name)
                        VALUES (%s, %s, %s)
                        ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                    """, (faculty_id, class_id, class_name))

            _conn.commit()

        return jsonify({"message": "Faculty created", "id": faculty_id}), 201
    except Exception as e:
        logger.error(f"admin_create_faculty: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/api/admin/faculty/<int:faculty_id>", methods=["PUT"])
@login_required
@admin_required
@csrf_required
def admin_update_faculty(faculty_id):
    try:
        payload = request.get_json(silent=True) or {}
        name = sanitize_name(payload.get("name", ""))
        email = normalize_email(payload.get("email", ""))
        password = payload.get("password")
        class_ids = payload.get("class_ids", [])
        is_active = int(bool(payload.get("is_active")))

        if not name or not EMAIL_RE.match(email or ""):
            return jsonify({"error": "Valid name and email are required"}), 400
        if password:
            strong, msg = validate_password_strength(password)
            if not strong:
                return jsonify({"error": msg}), 400

        with get_db_cursor() as (_conn, cursor):
            ensure_class_catalog_table(cursor)
            if password:
                from werkzeug.security import generate_password_hash
                cursor.execute("""
                    UPDATE faculty_users SET name=%s, email=%s, password_hash=%s, is_active=%s
                    WHERE id=%s
                """, (name, email, generate_password_hash(password), is_active, faculty_id))
            else:
                cursor.execute("""
                    UPDATE faculty_users SET name=%s, email=%s, is_active=%s
                    WHERE id=%s
                """, (name, email, is_active, faculty_id))

            # Replace all class mappings
            cursor.execute("DELETE FROM faculty_class_map WHERE faculty_id=%s", (faculty_id,))
            for c in class_ids:
                class_id = sanitize_class_id(c.get("class_id"))
                if class_id:
                    class_name = sanitize_name(c.get("class_name", class_id), max_len=120) or class_id
                    cursor.execute(
                        """
                        INSERT INTO class_catalog (class_id, class_name)
                        VALUES (%s, %s)
                        ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                        """,
                        (class_id, class_name),
                    )
                    cursor.execute("""
                        INSERT INTO faculty_class_map (faculty_id, class_id, class_name)
                        VALUES (%s, %s, %s)
                    """, (faculty_id, class_id, class_name))

            _conn.commit()

        return jsonify({"message": "Faculty updated"})
    except Exception as e:
        logger.error(f"admin_update_faculty: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/api/admin/faculty/<int:faculty_id>", methods=["DELETE"])
@login_required
@admin_required
@csrf_required
def admin_delete_faculty(faculty_id):
    try:
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("DELETE FROM faculty_users WHERE id=%s", (faculty_id,))
            _conn.commit()
        return jsonify({"message": "Faculty deleted"})
    except Exception as e:
        logger.error(f"admin_delete_faculty: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/api/admin/classes", methods=["GET"])
@login_required
@admin_required
def admin_list_classes():
    try:
        with get_db_cursor() as (_conn, cursor):
            ensure_class_catalog_table(cursor)
            cursor.execute(
                """
                SELECT cls.class_id,
                       COALESCE(cat.class_name, map_names.class_name, cls.class_id) AS class_name
                FROM (
                    SELECT DISTINCT class_id
                    FROM class_catalog
                    WHERE class_id IS NOT NULL AND class_id <> ''
                    UNION
                    SELECT DISTINCT class_id
                    FROM cgpa_summary
                    WHERE class_id IS NOT NULL AND class_id <> ''
                    UNION
                    SELECT DISTINCT class_id
                    FROM faculty_class_map
                    WHERE class_id IS NOT NULL AND class_id <> ''
                ) AS cls
                LEFT JOIN class_catalog AS cat
                    ON cat.class_id = cls.class_id
                LEFT JOIN (
                    SELECT class_id, MAX(class_name) AS class_name
                    FROM faculty_class_map
                    GROUP BY class_id
                ) AS map_names
                ON map_names.class_id = cls.class_id
                ORDER BY cls.class_id
                """
            )
            rows = cursor.fetchall()
        return jsonify({"classes": rows})
    except Exception as e:
        logger.error(f"admin_list_classes: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/api/admin/classes", methods=["POST"])
@login_required
@admin_required
@csrf_required
def admin_create_class():
    try:
        payload = request.get_json(silent=True) or {}
        class_id = sanitize_class_id(payload.get("class_id", ""))
        class_name = sanitize_name(payload.get("class_name", ""), max_len=120)
        if not class_id:
            return jsonify({"error": "Valid class_id is required"}), 400
        if not class_name:
            class_name = class_id

        with get_db_cursor() as (_conn, cursor):
            ensure_class_catalog_table(cursor)

            # Register in class master so it is reusable for all faculty.
            cursor.execute(
                """
                INSERT INTO class_catalog (class_id, class_name)
                VALUES (%s, %s)
                ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                """,
                (class_id, class_name),
            )

            # Also map class to current admin for immediate usage context.
            cursor.execute(
                """
                INSERT INTO faculty_class_map (faculty_id, class_id, class_name)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                """,
                (session["faculty_id"], class_id, class_name),
            )
            _conn.commit()

        return jsonify({"message": "Class created", "class_id": class_id}), 201
    except Exception as e:
        logger.error(f"admin_create_class: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/logout", methods=["POST"])
@login_required
@csrf_required
def logout():
    session.clear()
    if request.is_json:
        return jsonify({"message": "Logged out"})
    return redirect(url_for("login"))


@app.route("/me", methods=["GET"])
@login_required
def me():
    scope = current_scope()
    return jsonify({
        "faculty_id": scope["faculty_id"],
        "faculty_name": scope["faculty_name"],
        "class_id": scope["class_id"],
        "class_name": scope["class_name"],
    })


@app.route("/")
@login_required
def dashboard():
    css_path = Path(app.static_folder) / "css" / "style.css"
    js_path = Path(app.static_folder) / "js" / "dashboard.js"
    static_version = max(
        int(css_path.stat().st_mtime) if css_path.exists() else 0,
        int(js_path.stat().st_mtime) if js_path.exists() else 0,
    )
    scope = current_scope()
    # Check if current user is admin
    with get_db_cursor() as (_conn, cursor):
        cursor.execute("SELECT is_admin FROM faculty_users WHERE id = %s", (session["faculty_id"],))
        row = cursor.fetchone()
        is_admin = bool(row["is_admin"]) if row else False
    return render_template(
        "dashboard.html",
        static_version=static_version,
        faculty_name=scope["faculty_name"],
        class_name=scope["class_name"],
        is_admin=is_admin,
    )


@app.route("/risk_dashboard", methods=["GET"])
@login_required
def risk_dashboard():
    class_id = session["class_id"]
    cached = cache_get(f"risk_dashboard:{class_id}")
    if cached:
        return jsonify(json.loads(cached))
    try:
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("""
                SELECT c.reg_no, c.student_name, c.cgpa, c.total_arrears,
                    s1.gpa AS sem1_gpa, s1.failed_count AS sem1_failed,
                    s2.gpa AS sem2_gpa, s2.failed_count AS sem2_failed,
                    s3.gpa AS sem3_gpa, s3.failed_count AS sem3_failed
                FROM cgpa_summary c
                LEFT JOIN sem1_grades s1 ON c.reg_no = s1.reg_no
                LEFT JOIN sem2_grades s2 ON c.reg_no = s2.reg_no
                LEFT JOIN sem3_grades s3 ON c.reg_no = s3.reg_no
                WHERE c.class_id = %s
            """, (class_id,))
            students = cursor.fetchall()

            # Weak subjects in latest semester
            weak_subjects = []
            for code, name in SEM3_SUBJECTS.items():
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS fc
                    FROM sem3_grades s
                    JOIN cgpa_summary c ON c.reg_no = s.reg_no
                    WHERE s.{code}_grade = 'U' AND c.class_id = %s
                    """,
                    (class_id,),
                )
                row = cursor.fetchone()
                if row and row["fc"] > 0:
                    weak_subjects.append({"subject_name": name, "fail_count": row["fc"]})
            weak_subjects.sort(key=lambda x: x["fail_count"], reverse=True)
            weak_subjects = weak_subjects[:5]

            cursor.execute(
                "SELECT AVG(cgpa) AS avg_cgpa FROM cgpa_summary WHERE cgpa IS NOT NULL AND class_id = %s",
                (class_id,),
            )
            institution_cgpa = float(cursor.fetchone()["avg_cgpa"] or 0)

            low = moderate = high = 0
            detailed_results = []

            for s in students:
                reg_no = s["reg_no"]
                cgpa = float(s["cgpa"]) if s.get("cgpa") else 0
                arrears = int(s["total_arrears"]) if s.get("total_arrears") else 0

                gpa_list = [float(s[k]) for k in ["sem1_gpa", "sem2_gpa", "sem3_gpa"] if s.get(k) is not None]
                latest_gpa = gpa_list[-1] if gpa_list else cgpa
                trend = detect_trend(gpa_list)
                total_failed = sum(int(s.get(f"sem{i}_failed") or 0) for i in range(1, 4))

                reasons = []
                if cgpa < 6:
                    reasons.append(f"Low CGPA ({round(cgpa, 2)})")
                if latest_gpa < 5.5:
                    reasons.append(f"Low latest GPA ({round(latest_gpa, 2)})")
                if arrears > 2:
                    reasons.append(f"{arrears} total arrears")
                elif arrears > 0:
                    reasons.append(f"{arrears} arrear(s)")
                if trend == "declining":
                    reasons.append("GPA trend is declining")
                if total_failed > 4:
                    reasons.append(f"{total_failed} subjects failed across semesters")

                score = 0
                if cgpa < 5:
                    score += 35
                elif cgpa < 6:
                    score += 25
                elif cgpa < 7:
                    score += 12
                if latest_gpa < 5:
                    score += 20
                elif latest_gpa < 6:
                    score += 12
                elif latest_gpa < 7:
                    score += 5
                score += min(arrears * 10, 30)
                if trend == "declining":
                    score += 15
                elif trend == "fluctuating":
                    score += 5
                dropout_probability = min(score, 100)

                if dropout_probability >= 70:
                    category = "Critical"
                    high += 1
                elif dropout_probability >= 40:
                    category = "High"
                    moderate += 1
                else:
                    category = "Low"
                    low += 1

                detailed_results.append({
                    "student_id": int(reg_no),
                    "name": s["student_name"],
                    "department": DEPARTMENT_NAME,
                    "semester": 3,
                    "avg_gpa": round(cgpa, 2),
                    "failed_subjects": arrears,
                    "dropout_probability": dropout_probability,
                    "risk_category": category,
                    "trend": trend,
                    "reasons": reasons,
                })

            total_students = len(students)
            summary = {
                "total_students": total_students,
                "low_risk": low,
                "moderate_risk": moderate,
                "high_risk": high,
                "low_percentage": round((low / total_students) * 100, 2) if total_students else 0,
                "moderate_percentage": round((moderate / total_students) * 100, 2) if total_students else 0,
                "high_percentage": round((high / total_students) * 100, 2) if total_students else 0,
            }

            declining_count = sum(1 for r in detailed_results if r["trend"] == "declining")

            try:
                safe_student_name = sanitize_llm_input(s["student_name"], max_len=100)
                insight_prompt = f"""You are an academic analytics strategist for Ramco IT, CSBS department.
Institution: {summary['total_students']} students | Low Risk: {summary['low_risk']} | Moderate: {summary['moderate_risk']} | High: {summary['high_risk']}
Avg CGPA: {round(institution_cgpa, 2)} | Declining trend: {declining_count} students
Weak Subjects: {[sanitize_llm_input(w["subject_name"], max_len=50) for w in weak_subjects]}
Give: 1) Root cause 2) Most affected area 3) 3 faculty interventions 4) 1 long-term strategy 5) 1 early-warning recommendation. Be data-driven and concise."""
                insight_response = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[
                        {"role": "system", "content": "You generate structured academic strategy reports."},
                        {"role": "user", "content": insight_prompt}
                    ]
                )
                insight_text = insight_response.choices[0].message.content.strip()
            except Exception as e:
                logger.error(f"Groq API error: {e}")
                insight_text = "AI insights unavailable."

            response_data = {"summary": summary, "detailed_results": detailed_results, "insights": insight_text}
            cache_set(f"risk_dashboard:{class_id}", json.dumps(response_data), ttl=60)

        return jsonify(response_data)
    except Exception as e:
        logger.error(f"risk_dashboard error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/department_analytics", methods=["GET"])
@login_required
def department_analytics():
    try:
        class_id = session["class_id"]
        with get_db_cursor() as (_conn, cursor):
            semesters = []
            gpas = []
            pass_rates = []

            for sem_num, table, _ in ALL_SEM_INFO:
                cursor.execute(f"""
                    SELECT ROUND(AVG(gpa), 2) AS avg_gpa,
                           ROUND(SUM(CASE WHEN failed_count = 0 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS pass_rate
                    FROM {table} s
                    JOIN cgpa_summary c ON c.reg_no = s.reg_no
                    WHERE c.class_id = %s
                """, (class_id,))
                row = cursor.fetchone()
                semesters.append(f"Sem {sem_num}")
                gpas.append(float(row["avg_gpa"]) if row["avg_gpa"] else 0)
                pass_rates.append(float(row["pass_rate"]) if row["pass_rate"] else 0)

            result = {
                DEPARTMENT_NAME: {
                    "semesters": semesters,
                    "gpas": gpas,
                    "attendances": pass_rates,
                }
            }

        return jsonify({"departments": [DEPARTMENT_NAME], "data": result})
    except Exception as e:
        logger.error(f"department_analytics error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/backlog_predictions", methods=["GET"])
@login_required
def backlog_predictions():
    try:
        class_id = session["class_id"]
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("""
                SELECT c.reg_no, c.student_name, c.cgpa, c.total_arrears,
                    s1.gpa AS sem1_gpa, s1.failed_count AS sem1_failed,
                    s2.gpa AS sem2_gpa, s2.failed_count AS sem2_failed,
                    s3.gpa AS sem3_gpa, s3.failed_count AS sem3_failed
                FROM cgpa_summary c
                LEFT JOIN sem1_grades s1 ON c.reg_no = s1.reg_no
                LEFT JOIN sem2_grades s2 ON c.reg_no = s2.reg_no
                LEFT JOIN sem3_grades s3 ON c.reg_no = s3.reg_no
                WHERE c.class_id = %s
            """, (class_id,))
            students = cursor.fetchall()

            weak_map = {}
            cols = ", ".join(f"{code}_grade" for code in SEM3_SUBJECTS.keys())
            cursor.execute(
                f"""
                SELECT s.reg_no, {cols}
                FROM sem3_grades s
                JOIN cgpa_summary c ON c.reg_no = s.reg_no
                WHERE c.class_id = %s
                """,
                (class_id,),
            )
            for row in cursor.fetchall():
                weak = [name for code, name in SEM3_SUBJECTS.items() if row.get(f"{code}_grade") in ("U", "C")]
                if weak:
                    weak_map[row["reg_no"]] = weak[:3]

            predictions = []
            for s in students:
                reg_no = s["reg_no"]
                cgpa = float(s["cgpa"]) if s.get("cgpa") else 0
                arrears = int(s["total_arrears"]) if s.get("total_arrears") else 0
                gpa_list = [float(s[k]) for k in ["sem1_gpa", "sem2_gpa", "sem3_gpa"] if s.get(k) is not None]
                latest_gpa = gpa_list[-1] if gpa_list else cgpa

                declining = False
                if len(gpa_list) >= 2:
                    declines = sum(1 for i in range(1, len(gpa_list)) if gpa_list[i] < gpa_list[i - 1])
                    declining = declines >= len(gpa_list) // 2

                latest_failed = int(s.get("sem3_failed") or 0)

                score = 0
                if declining:
                    score += 15
                if latest_gpa < 4.5:
                    score += 30
                elif latest_gpa < 5.5:
                    score += 20
                elif latest_gpa < 6.5:
                    score += 10
                score += min(arrears * 10, 30)
                score += min(latest_failed * 8, 25)
                if cgpa < 5:
                    score += 15
                elif cgpa < 6:
                    score += 8
                backlog_probability = min(score, 100)

                risk = "High" if backlog_probability >= 65 else "Moderate" if backlog_probability >= 35 else "Low"

                predictions.append({
                    "student_id": int(reg_no),
                    "name": s["student_name"],
                    "department": DEPARTMENT_NAME,
                    "year": 1,
                    "latest_gpa": round(latest_gpa, 2),
                    "cgpa": round(cgpa, 2),
                    "total_arrears": arrears,
                    "failed_subjects": latest_failed,
                    "declining_gpa": declining,
                    "weak_subjects": weak_map.get(reg_no, []),
                    "backlog_probability": backlog_probability,
                    "risk": risk,
                })

            predictions.sort(key=lambda x: x["backlog_probability"], reverse=True)

        return jsonify({
            "predictions": predictions,
            "summary": {
                "total": len(predictions),
                "high_risk": sum(1 for p in predictions if p["risk"] == "High"),
                "moderate_risk": sum(1 for p in predictions if p["risk"] == "Moderate"),
                "low_risk": sum(1 for p in predictions if p["risk"] == "Low"),
            }
        })
    except Exception as e:
        logger.error(f"backlog_predictions error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/student_profile/<int:student_id>", methods=["GET"])
@login_required
def student_profile(student_id):
    reg_no = student_id
    try:
        class_id = session["class_id"]
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("SELECT * FROM cgpa_summary WHERE reg_no = %s AND class_id = %s", (reg_no, class_id))
            cgpa_row = cursor.fetchone()
            if not cgpa_row:
                return jsonify({"error": "Forbidden"}), 403

            all_grades = get_all_grades(cursor, reg_no)

            semesters = []
            gpas = []
            credit_sums = []
            for sem_num in [1, 2, 3]:
                if sem_num in all_grades:
                    semesters.append(f"Sem {sem_num}")
                    gpas.append(all_grades[sem_num]["gpa"] or 0)
                    credit_sums.append(all_grades[sem_num]["total_sum"])

            latest_sem = max(all_grades.keys()) if all_grades else 3
            radar_subjects = []
            radar_marks = []
            if latest_sem in all_grades:
                for g in all_grades[latest_sem]["grades"]:
                    radar_subjects.append(g["name"][:25])
                    radar_marks.append(g["marks"])

            total_failed = int(cgpa_row["total_arrears"]) if cgpa_row.get("total_arrears") else 0
            grade_dist = count_grade_distribution(all_grades)

            try:
                safe_student_name = sanitize_llm_input(cgpa_row["student_name"], max_len=100)
                ai_prompt = f"""You are an academic advisor. Analyze this student briefly (3-4 sentences).
Student: {safe_student_name} | CSBS Dept | Reg: {reg_no}
GPA Trend: {gpas} | CGPA: {cgpa_row.get("cgpa")} | Total Arrears: {total_failed}
Grade Distribution: {grade_dist}
Latest Subjects: {dict(zip(radar_subjects, radar_marks))}
Be specific and actionable."""
                ai_response = client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[
                        {"role": "system", "content": "You are a concise academic advisor."},
                        {"role": "user", "content": ai_prompt}
                    ]
                )
                recommendation = ai_response.choices[0].message.content.strip()
            except Exception:
                recommendation = "AI recommendation unavailable."

        return jsonify({
            "student": {
                "name": cgpa_row["student_name"],
                "department": DEPARTMENT_NAME,
                "year": 1,
                "gender": "-",
                "enrollment_year": 2024,
            },
            "semesters": semesters,
            "gpas": gpas,
            "semester_avgs": credit_sums,
            "radar_subjects": radar_subjects,
            "radar_marks": radar_marks,
            "failed_count": total_failed,
            "grade_distribution": grade_dist,
            "credit_sums": credit_sums,
            "cgpa": float(cgpa_row["cgpa"]) if cgpa_row.get("cgpa") else 0,
            "recommendation": recommendation,
        })
    except Exception as e:
        logger.error(f"student_profile error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/student_heatmap/<int:student_id>", methods=["GET"])
@login_required
def student_heatmap(student_id):
    reg_no = student_id
    try:
        class_id = session["class_id"]
        with get_db_cursor() as (_conn, cursor):
            if not is_student_in_scope(cursor, reg_no, class_id):
                return jsonify({"error": "Forbidden"}), 403
            all_grades = get_all_grades(cursor, reg_no)
            heatmap = {}
            for sem_num in sorted(all_grades.keys()):
                sem_label = f"Sem {sem_num}"
                heatmap[sem_label] = []
                for g in all_grades[sem_num]["grades"]:
                    heatmap[sem_label].append({
                        "subject": g["name"],
                        "total": g["marks"],
                        "internal": int(g["pts"]),
                        "external": 0,
                        "grade": g["grade"],
                    })

        return jsonify({"heatmap": heatmap})
    except Exception as e:
        logger.error(f"student_heatmap error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/simulate", methods=["POST"])
@login_required
@csrf_required
def simulate():
    faculty_id = session.get("faculty_id", "anon")
    if not rate_limit(f"simulate:{faculty_id}", 20, 60):
        return jsonify({"error": "Rate limit exceeded."}), 429
    try:
        payload = request.get_json(silent=True) or {}
        student_id = payload.get("student_id")
        if not student_id:
            return jsonify({"error": "student_id is required"}), 400

        attendance_change = float(payload.get("attendance_change", 0))
        gpa_change = float(payload.get("gpa_change", 0))
        failures_change = int(payload.get("failures_change", 0))

        class_id = session["class_id"]
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("""
                SELECT c.reg_no, c.student_name, c.cgpa, c.total_arrears,
                       s1.gpa AS sem1_gpa, s2.gpa AS sem2_gpa, s3.gpa AS sem3_gpa
                FROM cgpa_summary c
                LEFT JOIN sem1_grades s1 ON c.reg_no = s1.reg_no
                LEFT JOIN sem2_grades s2 ON c.reg_no = s2.reg_no
                LEFT JOIN sem3_grades s3 ON c.reg_no = s3.reg_no
                WHERE c.reg_no = %s AND c.class_id = %s
            """, (student_id, class_id))
            row = cursor.fetchone()

        if not row:
            return jsonify({"error": "Forbidden"}), 403

        gpas = [float(row[k]) for k in ("sem1_gpa", "sem2_gpa", "sem3_gpa") if row.get(k) is not None]
        baseline_gpa = round(sum(gpas) / len(gpas), 2) if gpas else float(row.get("cgpa") or 0)
        baseline_failed = int(row.get("total_arrears") or 0)
        baseline_attendance = attendance_proxy(baseline_gpa, baseline_failed)

        new_gpa = round(clamp(baseline_gpa + gpa_change, 0, 10), 2)
        new_attendance = round(clamp(baseline_attendance + attendance_change, 0, 100), 2)
        new_failed = max(0, baseline_failed + failures_change)

        before_score = calculate_simulation_risk(baseline_gpa, baseline_attendance, baseline_failed)
        after_score = calculate_simulation_risk(new_gpa, new_attendance, new_failed)
        impact = round(before_score - after_score, 2)

        return jsonify({
            "student": {
                "id": int(row["reg_no"]),
                "name": row["student_name"],
                "department": DEPARTMENT_NAME,
            },
            "before": {
                "gpa": baseline_gpa,
                "attendance": baseline_attendance,
                "failed": baseline_failed,
                "score": before_score,
                "category": simulation_category(before_score),
            },
            "after": {
                "gpa": new_gpa,
                "attendance": new_attendance,
                "failed": new_failed,
                "score": after_score,
                "category": simulation_category(after_score),
            },
            "impact": impact,
            "changes": {
                "gpa": gpa_change,
                "attendance": attendance_change,
                "failures": failures_change,
            }
        })
    except Exception as e:
        logger.error(f"simulate error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/query", methods=["POST"])
@login_required
@csrf_required
def query():
    client_ip = request.remote_addr or "unknown"
    faculty_id = session.get("faculty_id", "anon")
    if not rate_limit(f"query:{faculty_id}", 20, 60):
        return jsonify({"error": "Rate limit exceeded. Please wait."}), 429

    try:
        payload = request.get_json(silent=True) or {}
        user_question = payload.get("question")
        if not user_question:
            return jsonify({"error": "No question provided"}), 400

        # Sanitize user question BEFORE sending to LLM to prevent prompt injection
        user_question = sanitize_llm_input(user_question, max_len=300)
        if not user_question:
            return jsonify({"error": "Invalid question"}), 400

        generated_sql = generate_select_sql(user_question)
        sql_query = ensure_safe_select_sql(generated_sql)
        scoped_sql = inject_class_scope(sql_query)
        class_id = session["class_id"]

        with get_db_cursor() as (_conn, cursor):
            cursor.execute("SET SESSION MAX_EXECUTION_TIME=2000")
            if "%s" in scoped_sql:
                cursor.execute(scoped_sql, (class_id,))
            else:
                cursor.execute(scoped_sql)
            results = cursor.fetchall()

        explanation = ""
        try:
            result_preview = json.dumps(results[:5], default=str) if results else "No results"
            explain_prompt = f"""Query: [SQL statement - not shown for security]
User question: {sanitize_llm_input(user_question, max_len=200)}
Results (first 5): {result_preview}
Total rows: {len(results)}
Write a brief 2-3 sentence explanation of what this data shows. Be specific. Do not mention SQL."""
            explain_response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                temperature=0.3,
                messages=[
                    {"role": "system", "content": "You explain database results in plain English. Be concise."},
                    {"role": "user", "content": explain_prompt}
                ]
            )
            explanation = explain_response.choices[0].message.content.strip()
        except Exception as e:
            logger.warning(f"Explanation generation failed: {e}")

        return jsonify({"generated_sql": scoped_sql, "results": results, "explanation": explanation})
    except Exception as e:
        logger.error(f"query error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


# ── Upload Excel Routes ─────────────────────────────────

@app.route("/upload")
@login_required
def upload_page():
    scope = current_scope()
    css_path = Path(app.static_folder) / "css" / "style.css"
    static_version = int(css_path.stat().st_mtime) if css_path.exists() else 0
    with get_db_cursor() as (_conn, cursor):
        cursor.execute("SELECT is_admin FROM faculty_users WHERE id = %s", (session["faculty_id"],))
        row = cursor.fetchone()
        is_admin = bool(row["is_admin"]) if row else False
    return render_template(
        "upload.html",
        static_version=static_version,
        faculty_name=scope["faculty_name"],
        class_name=scope["class_name"],
        is_admin=is_admin,
    )


@app.route("/get_sheet_names", methods=["POST"])
@login_required
def get_sheet_names():
    try:
        if "file" not in request.files:
            return jsonify({"error": "No file provided"}), 400

        file = request.files["file"]
        filename = file.filename.lower()

        if filename.endswith(".csv"):
            return jsonify({"sheets": ["CSV Data (single sheet)"]})

        import pandas as pd
        import io

        # Read Excel file to get sheet names
        xl = pd.ExcelFile(file)
        sheets = xl.sheet_names

        return jsonify({"sheets": sheets})
    except Exception as e:
        logger.error(f"get_sheet_names error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


@app.route("/upload_excel", methods=["POST"])
@login_required
@csrf_required
def upload_excel():
    faculty_id = session.get("faculty_id", "anon")
    if not rate_limit(f"upload:{faculty_id}", 10, 60):
        return jsonify({"error": "Rate limit exceeded."}), 429
    try:
        if "file" not in request.files or "className" not in request.form:
            return jsonify({"error": "File and class name are required"}), 400

        file = request.files["file"]
        requested_class = request.form["className"].strip()

        if not requested_class:
            return jsonify({"error": "Class name is required"}), 400

        # Read file
        filename = file.filename.lower()
        if not any(filename.endswith(ext) for ext in ALLOWED_FILE_EXTENSIONS):
            return jsonify({"error": f"Invalid file type. Allowed: {', '.join(ALLOWED_FILE_EXTENSIONS)}"}), 400

        if filename.endswith(".csv"):
            import pandas as pd
            df = pd.read_csv(file)
            sheets_data = {"CSV Data": df}
        else:
            import pandas as pd
            xl = pd.ExcelFile(file)
            sheets_data = {}
            for sheet_name in xl.sheet_names:
                # Read raw to robustly detect real header rows in messy sheets.
                sheets_data[sheet_name] = pd.read_excel(xl, sheet_name=sheet_name, header=None)

        if not sheets_data:
            return jsonify({"error": "No sheets found in file"}), 400

        # Map sheets to tables
        table_data = {}
        for sheet_name, df in sheets_data.items():
            # Normalize sheet name for matching
            normalized = normalize_column_name(sheet_name)
            table_name = None

            for key, table in SHEET_TO_TABLE.items():
                if normalize_column_name(key) == normalized:
                    table_name = table
                    break

            if table_name is None:
                # Try partial matching
                for key, table in SHEET_TO_TABLE.items():
                    if normalize_column_name(key) in normalized or normalized in normalize_column_name(key):
                        table_name = table
                        break

            if table_name:
                table_data[table_name] = df
            else:
                logger.warning(f"Sheet '{sheet_name}' not mapped to any table")

        if not table_data:
            return jsonify({"error": "No recognized sheets found. Expected: Sem 1, Sem 2, Sem 3, Attendance, CGPA/Summary"}), 400

        with get_db_cursor() as (_conn, class_cursor):
            class_id = resolve_upload_class_id(class_cursor, requested_class)

            # Authorization: non-admin faculty can upload only for their mapped classes.
            class_cursor.execute("SELECT is_admin FROM faculty_users WHERE id = %s", (session["faculty_id"],))
            admin_row = class_cursor.fetchone()
            is_admin = bool(admin_row["is_admin"]) if admin_row else False
            if not is_admin:
                class_cursor.execute(
                    "SELECT 1 FROM faculty_class_map WHERE faculty_id = %s AND class_id = %s LIMIT 1",
                    (session["faculty_id"], class_id),
                )
                if not class_cursor.fetchone():
                    return jsonify({"error": f"You are not assigned to class '{class_id}'"}), 403

            # Ensure class exists in catalog and map admin to it for consistency.
            ensure_class_catalog_table(class_cursor)
            class_cursor.execute(
                """
                INSERT INTO class_catalog (class_id, class_name)
                VALUES (%s, %s)
                ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                """,
                (class_id, class_id),
            )
            if is_admin:
                class_cursor.execute(
                    """
                    INSERT INTO faculty_class_map (faculty_id, class_id, class_name)
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE class_name = VALUES(class_name)
                    """,
                    (session["faculty_id"], class_id, class_id),
                )

            tables_created = 0
            total_rows_inserted = 0
            sheet_stats = []

            for table_name, df in table_data.items():
                df = prepare_sheet_dataframe(df)
                if df.empty:
                    sheet_stats.append({"table": table_name, "rows": 0, "status": "skipped_empty"})
                    continue

                # Normalize column names
                df.columns = df.columns.str.strip()

                # Map common column variations
                column_map = {}
                for col in df.columns:
                    normalized = normalize_column_name(col)
                    if normalized in ("regno", "registerno", "registrationno"):
                        column_map[col] = "reg_no"
                    elif normalized in ("studentname", "student_name", "name"):
                        column_map[col] = "student_name"
                    elif normalized == "cgpa":
                        column_map[col] = "cgpa"
                    elif normalized.startswith("gpa") and "sem" not in normalized:
                        for sem in ["sem1", "sem2", "sem3"]:
                            if sem in normalized:
                                column_map[col] = f"{sem}_gpa"
                                break

                df = df.rename(columns=column_map)

                # Ensure required columns exist
                if "reg_no" not in df.columns:
                    first_col = df.columns[0]
                    df = df.rename(columns={first_col: "reg_no"})

                if "student_name" not in df.columns:
                    for col in df.columns:
                        if "name" in normalize_column_name(col):
                            df = df.rename(columns={col: "student_name"})
                            break

                # Sanitize dataframe columns strictly to prevent SQL injection 
                # from malicious excel headers.
                final_cols = []
                for idx, col in enumerate(df.columns):
                    s_col = sanitize_column_name(col)
                    if not s_col:
                        s_col = f"safe_col_{idx}"
                    # avoid collisions from sanitization
                    while s_col in final_cols:
                        s_col = f"{s_col}_dup"
                    final_cols.append(s_col)
                df.columns = final_cols

                # Add class_id column
                df["class_id"] = class_id

                # Normalize and validate register numbers.
                # This drops title/meta rows like "Class : II Year ...".
                df["reg_no"] = df["reg_no"].apply(extract_reg_no)
                df = df[df["reg_no"].notna()]
                if df.empty:
                    sheet_stats.append({"table": table_name, "rows": 0, "status": "skipped_no_valid_reg_no"})
                    continue

                # Ensure table exists with required base columns.
                class_cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS `{table_name}` (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        `reg_no` VARCHAR(100) NOT NULL,
                        `student_name` VARCHAR(255),
                        `class_id` VARCHAR(100) NOT NULL,
                        UNIQUE KEY `uk_reg_class` (`reg_no`, `class_id`)
                    )
                """)

                # Ensure all dataframe columns exist in table.
                class_cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
                existing_cols = {r["Field"] for r in class_cursor.fetchall()}

                for col in df.columns:
                    if col not in existing_cols:
                        class_cursor.execute(f"ALTER TABLE `{table_name}` ADD COLUMN `{col}` TEXT")
                        existing_cols.add(col)

                insert_cols = [col for col in df.columns if col in existing_cols and col != "id"]
                if "reg_no" not in insert_cols:
                    insert_cols.insert(0, "reg_no")
                if "student_name" not in insert_cols:
                    insert_cols.insert(1, "student_name")
                if "class_id" not in insert_cols:
                    insert_cols.insert(2, "class_id")

                # Replace class dataset atomically per table to avoid duplicates.
                class_cursor.execute(f"DELETE FROM `{table_name}` WHERE class_id = %s", (class_id,))

                placeholders = ", ".join(["%s"] * len(insert_cols))
                insert_sql = f"INSERT INTO `{table_name}` ({', '.join(f'`{c}`' for c in insert_cols)}) VALUES ({placeholders})"

                records = []
                for row in df[insert_cols].itertuples(index=False, name=None):
                    values = []
                    for idx, value in enumerate(row):
                        col = insert_cols[idx]
                        if pd.isna(value):
                            values.append(None)
                        elif col in ("reg_no", "student_name", "class_id"):
                            values.append(str(value).strip())
                        else:
                            values.append(str(value))
                    records.append(tuple(values))

                if records:
                    class_cursor.executemany(insert_sql, records)
                    total_rows_inserted += len(records)
                    sheet_stats.append({"table": table_name, "rows": len(records), "status": "inserted"})
                else:
                    sheet_stats.append({"table": table_name, "rows": 0, "status": "skipped_no_records"})

                tables_created += 1

            _conn.commit()

        return jsonify({
            "message": "Upload successful",
            "db_name": class_id,
            "tables_created": tables_created,
            "rows_inserted": total_rows_inserted,
            "sheet_stats": sheet_stats,
        })

    except Exception as e:
        logger.error(f"upload_excel error: {e}")
        return jsonify({"error": "An internal error occurred."}), 500


if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)

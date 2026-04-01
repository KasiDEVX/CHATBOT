from flask import Flask, request, jsonify, render_template
import mysql.connector
from mysql.connector import pooling
import os
from dotenv import load_dotenv
from groq import Groq
import json
import logging
import re
from contextlib import contextmanager
from pathlib import Path

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True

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
        r"\b(insert|update|delete|drop|alter|truncate|create|replace|grant|revoke|call|do|handler|outfile|dumpfile|load_file|into)\b",
        re.IGNORECASE,
    )
    if forbidden_pattern.search(normalized):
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

cgpa_summary: reg_no BIGINT, student_name, sl_no,
  sem1_sum FLOAT, sem2_sum FLOAT, sem3_sum FLOAT, cgpa FLOAT, total_arrears INT

Notes: Grades are O/A+/A/B+/B/C/U. U=fail. Join on reg_no. Use cgpa_summary for CGPA.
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

@app.route("/")
def dashboard():
    css_path = Path(app.static_folder) / "css" / "style.css"
    js_path = Path(app.static_folder) / "js" / "dashboard.js"
    static_version = max(
        int(css_path.stat().st_mtime) if css_path.exists() else 0,
        int(js_path.stat().st_mtime) if js_path.exists() else 0,
    )
    return render_template("dashboard.html", static_version=static_version)


@app.route("/risk_dashboard", methods=["GET"])
def risk_dashboard():
    cached = cache_get("risk_dashboard")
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
            """)
            students = cursor.fetchall()

            # Weak subjects in latest semester
            weak_subjects = []
            for code, name in SEM3_SUBJECTS.items():
                cursor.execute(f"SELECT COUNT(*) AS fc FROM sem3_grades WHERE {code}_grade = 'U'")
                row = cursor.fetchone()
                if row and row["fc"] > 0:
                    weak_subjects.append({"subject_name": name, "fail_count": row["fc"]})
            weak_subjects.sort(key=lambda x: x["fail_count"], reverse=True)
            weak_subjects = weak_subjects[:5]

            cursor.execute("SELECT AVG(cgpa) AS avg_cgpa FROM cgpa_summary WHERE cgpa IS NOT NULL")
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
                insight_prompt = f"""You are an academic analytics strategist for Ramco IT, CSBS department.
Institution: {summary['total_students']} students | Low Risk: {summary['low_risk']} | Moderate: {summary['moderate_risk']} | High: {summary['high_risk']}
Avg CGPA: {round(institution_cgpa, 2)} | Declining trend: {declining_count} students
Weak Subjects: {[w['subject_name'] for w in weak_subjects]}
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
            cache_set("risk_dashboard", json.dumps(response_data), ttl=60)

        return jsonify(response_data)
    except Exception as e:
        logger.error(f"risk_dashboard error: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/department_analytics", methods=["GET"])
def department_analytics():
    try:
        with get_db_cursor() as (_conn, cursor):
            semesters = []
            gpas = []
            pass_rates = []

            for sem_num, table, _ in ALL_SEM_INFO:
                cursor.execute(f"""
                    SELECT ROUND(AVG(gpa), 2) AS avg_gpa,
                           ROUND(SUM(CASE WHEN failed_count = 0 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS pass_rate
                    FROM {table}
                """)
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
        return jsonify({"error": str(e)}), 500


@app.route("/backlog_predictions", methods=["GET"])
def backlog_predictions():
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
            """)
            students = cursor.fetchall()

            weak_map = {}
            cols = ", ".join(f"{code}_grade" for code in SEM3_SUBJECTS.keys())
            cursor.execute(f"SELECT reg_no, {cols} FROM sem3_grades")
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
        return jsonify({"error": str(e)}), 500


@app.route("/student_profile/<int:student_id>", methods=["GET"])
def student_profile(student_id):
    reg_no = student_id
    try:
        with get_db_cursor() as (_conn, cursor):
            cursor.execute("SELECT * FROM cgpa_summary WHERE reg_no = %s", (reg_no,))
            cgpa_row = cursor.fetchone()
            if not cgpa_row:
                return jsonify({"error": "Student not found"}), 404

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
                ai_prompt = f"""You are an academic advisor. Analyze this student briefly (3-4 sentences).
Student: {cgpa_row["student_name"]} | CSBS Dept | Reg: {reg_no}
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
        return jsonify({"error": str(e)}), 500


@app.route("/student_heatmap/<int:student_id>", methods=["GET"])
def student_heatmap(student_id):
    reg_no = student_id
    try:
        with get_db_cursor() as (_conn, cursor):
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
        return jsonify({"error": str(e)}), 500


@app.route("/simulate", methods=["POST"])
def simulate():
    try:
        payload = request.get_json(silent=True) or {}
        student_id = payload.get("student_id")
        if not student_id:
            return jsonify({"error": "student_id is required"}), 400

        attendance_change = float(payload.get("attendance_change", 0))
        gpa_change = float(payload.get("gpa_change", 0))
        failures_change = int(payload.get("failures_change", 0))

        with get_db_cursor() as (_conn, cursor):
            cursor.execute("""
                SELECT c.reg_no, c.student_name, c.cgpa, c.total_arrears,
                       s1.gpa AS sem1_gpa, s2.gpa AS sem2_gpa, s3.gpa AS sem3_gpa
                FROM cgpa_summary c
                LEFT JOIN sem1_grades s1 ON c.reg_no = s1.reg_no
                LEFT JOIN sem2_grades s2 ON c.reg_no = s2.reg_no
                LEFT JOIN sem3_grades s3 ON c.reg_no = s3.reg_no
                WHERE c.reg_no = %s
            """, (student_id,))
            row = cursor.fetchone()

        if not row:
            return jsonify({"error": "Student not found"}), 404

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
        return jsonify({"error": str(e)}), 500


@app.route("/query", methods=["POST"])
def query():
    try:
        payload = request.get_json(silent=True) or {}
        user_question = payload.get("question")
        if not user_question:
            return jsonify({"error": "No question provided"}), 400

        generated_sql = generate_select_sql(user_question)
        sql_query = ensure_safe_select_sql(generated_sql)

        with get_db_cursor() as (_conn, cursor):
            cursor.execute("SET SESSION MAX_EXECUTION_TIME=2000")
            cursor.execute(sql_query)
            results = cursor.fetchall()

        explanation = ""
        try:
            result_preview = json.dumps(results[:5], default=str) if results else "No results"
            explain_prompt = f"""Query: {sql_query}
User question: {user_question}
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

        return jsonify({"generated_sql": sql_query, "results": results, "explanation": explanation})
    except Exception as e:
        logger.error(f"query error: {e}")
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    app.run(debug=debug_mode)

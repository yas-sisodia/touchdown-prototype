"""Builds a student's personal pre-arrival timeline from the rules table."""
from datetime import date, timedelta

from . import db


def semester_start(term: str, university: dict) -> date:
    """term looks like 'WS 2027/28' or 'SS 2027'."""
    kind, year = term.split()
    y = int(year[:4])
    mmdd = university["winter_start"] if kind == "WS" else university["summer_start"]
    m, d = (int(x) for x in mmdd.split("-"))
    return date(y, m, d)


def rules_for(conn, university_id: int) -> list[dict]:
    """General rules, with university-specific rules replacing those with the same step_key."""
    general = db.rows(conn, "SELECT * FROM rules WHERE university_id IS NULL")
    specific = db.rows(conn, "SELECT * FROM rules WHERE university_id = ?", (university_id,))
    by_key = {r["step_key"]: r for r in general}
    for r in specific:
        by_key[r["step_key"]] = r
    return sorted(by_key.values(), key=lambda r: -r["days_before_start"])


def create_student(conn, name, email, home_country, university_id, term) -> int:
    uni = db.one(conn, "SELECT * FROM universities WHERE id = ?", (university_id,))
    if uni is None:
        raise ValueError("unknown university")
    start = semester_start(term, uni)
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO students (name, email, home_country, university_id, term, start_date) VALUES (?,?,?,?,?,?)",
            (name, email, home_country, university_id, term, start.isoformat()))
        sid = cur.lastrowid
        for r in rules_for(conn, university_id):
            due = start - timedelta(days=r["days_before_start"])
            conn.execute("INSERT INTO student_tasks (student_id, rule_id, due_date) VALUES (?,?,?)",
                         (sid, r["id"], due.isoformat()))
    return sid


def status(task: dict, today: date) -> str:
    if task["done"]:
        return "done"
    due = date.fromisoformat(task["due_date"])
    if due < today:
        return "overdue"
    if (due - today).days <= 14:
        return "due_soon"
    return "upcoming"


def timeline(conn, student_id: int, today: date | None = None) -> dict:
    today = today or date.today()
    student = db.one(conn, """SELECT s.*, u.name AS university, u.city FROM students s
                              JOIN universities u ON u.id = s.university_id WHERE s.id = ?""", (student_id,))
    if student is None:
        return None
    tasks = db.rows(conn, """SELECT t.*, r.title, r.description, r.category, r.days_before_start,
                                    r.university_id AS rule_university
                             FROM student_tasks t JOIN rules r ON r.id = t.rule_id
                             WHERE t.student_id = ? ORDER BY t.due_date, t.id""", (student_id,))
    for t in tasks:
        t["status"] = status(t, today)
        t["days_left"] = (date.fromisoformat(t["due_date"]) - today).days
        t["after_arrival"] = t["days_before_start"] < 0
    done = sum(t["done"] for t in tasks)
    nxt = next((t for t in tasks if not t["done"]), None)
    return {"student": student, "tasks": tasks, "done": done, "total": len(tasks),
            "progress": round(100 * done / len(tasks)) if tasks else 0,
            "overdue": sum(t["status"] == "overdue" for t in tasks), "next": nxt}


def toggle_task(conn, task_id: int) -> dict | None:
    t = db.one(conn, "SELECT * FROM student_tasks WHERE id = ?", (task_id,))
    if t is None:
        return None
    with db.tx(conn):
        if t["done"]:
            conn.execute("UPDATE student_tasks SET done = 0, done_at = NULL WHERE id = ?", (task_id,))
        else:
            conn.execute("UPDATE student_tasks SET done = 1, done_at = datetime('now') WHERE id = ?", (task_id,))
    return db.one(conn, "SELECT * FROM student_tasks WHERE id = ?", (task_id,))

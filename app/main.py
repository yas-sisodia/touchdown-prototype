"""Touchdown prototype: web app and JSON API."""
import csv
import io
import os
from datetime import date

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import db, faq_engine, insights, journey, seed

HERE = os.path.dirname(__file__)

LABELS = {
    "visa_appointments": "Visa appointments", "blocked_account": "Blocked account", "accommodation": "Accommodation",
    "unclear_deadlines": "Unclear deadlines", "documents": "Documents", "insurance": "Health insurance",
    "consultancy": "Consultancy", "university_email": "University email", "whatsapp_groups": "WhatsApp groups",
    "youtube_blogs": "YouTube and blogs", "friends": "Friends and family",
    "researching": "Still researching", "offer_received": "Offer received", "visa_process": "In the visa process",
    "arrived": "Already arrived", "email_only": "Email only", "whatsapp": "WhatsApp", "crm": "CRM",
    "helpdesk_tickets": "Helpdesk tickets", "per_student": "Per student", "subscription": "Monthly subscription",
    "setup_plus_subscription": "Setup fee + subscription", "university": "University",
}
STATUS_TONE = {"done": ("ok", "Done"), "overdue": ("blocked", "Overdue"),
               "due_soon": ("approval", "Due soon"), "upcoming": ("neutral", "Upcoming")}


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="Touchdown prototype")
    conn = db.connect(db_path)
    db.init(conn)
    seed.seed(conn)
    app.state.conn = conn
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
    tpl = Jinja2Templates(directory=os.path.join(HERE, "templates"))
    tpl.env.globals.update(L=lambda k: LABELS.get(k, k.replace("_", " ").capitalize()), tone=STATUS_TONE)

    def page(request, name, active, **ctx):
        sample = db.scalar(conn, "SELECT COUNT(*) FROM survey_students WHERE synthetic = 1") > 0
        open_t = db.scalar(conn, "SELECT COUNT(*) FROM tickets WHERE status = 'open'")
        return tpl.TemplateResponse(request, name, {"active": active, "sample": sample,
                                                    "open_tickets": open_t, **ctx})

    def universities():
        return db.rows(conn, "SELECT * FROM universities ORDER BY name")

    # ---------- student side ----------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "home.html", "home", stats=insights.usage(conn))

    @app.get("/journey", response_class=HTMLResponse)
    def journey_form(request: Request):
        y = date.today().year
        terms = [f"SS {y + 1}", f"WS {y + 1}/{str(y + 2)[2:]}", f"SS {y + 2}"]
        students = db.rows(conn, """SELECT s.id, s.name, s.term, u.name AS university FROM students s
                                    JOIN universities u ON u.id = s.university_id ORDER BY s.id DESC LIMIT 8""")
        return page(request, "journey_form.html", "journey", universities=universities(), terms=terms,
                    students=students)

    @app.post("/journey")
    def journey_create(name: str = Form(...), email: str = Form(...), home_country: str = Form("India"),
                       university_id: int = Form(...), term: str = Form(...)):
        sid = journey.create_student(conn, name.strip(), email.strip(), home_country, university_id, term)
        return RedirectResponse(f"/journey/{sid}", status_code=303)

    @app.get("/journey/{sid}", response_class=HTMLResponse)
    def journey_view(request: Request, sid: int):
        tl = journey.timeline(conn, sid)
        if tl is None:
            raise HTTPException(404, "Student not found")
        return page(request, "journey.html", "journey", tl=tl)

    @app.post("/api/tasks/{task_id}/toggle")
    def task_toggle(task_id: int):
        t = journey.toggle_task(conn, task_id)
        if t is None:
            raise HTTPException(404)
        return t

    @app.get("/ask", response_class=HTMLResponse)
    def ask_page(request: Request, student: int | None = None):
        s = db.one(conn, """SELECT s.id, s.name, u.name AS university FROM students s
                            JOIN universities u ON u.id = s.university_id WHERE s.id = ?""", (student,)) if student else None
        suggestions = [f["question"] for f in db.rows(conn, "SELECT question FROM faqs WHERE university_id IS NULL LIMIT 4")]
        return page(request, "ask.html", "ask", student=s, suggestions=suggestions)

    class Ask(BaseModel):
        text: str
        student_id: int | None = None

    @app.post("/api/ask")
    def api_ask(body: Ask):
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "Empty question")
        return faq_engine.ask(conn, text[:500], body.student_id)

    # ---------- surveys ----------
    @app.get("/survey", response_class=HTMLResponse)
    def survey_page(request: Request, kind: str = "student", thanks: int = 0):
        return page(request, "survey.html", "survey", kind=kind, thanks=thanks)

    @app.post("/survey/student")
    def survey_student(home_country: str = Form(...), stage: str = Form(...), confusion: int = Form(...),
                       hours_spent: int = Form(...), top_pain: str = Form(...), channel: str = Form(...),
                       wtp_eur: int = Form(...), would_use: int = Form(...)):
        with db.tx(conn):
            conn.execute("INSERT INTO survey_students (home_country, stage, confusion, hours_spent, top_pain, channel,"
                         " wtp_eur, would_use) VALUES (?,?,?,?,?,?,?,?)",
                         (home_country, stage, confusion, hours_spent, top_pain, channel, wtp_eur, would_use))
        return RedirectResponse("/survey?kind=student&thanks=1", status_code=303)

    @app.post("/survey/institution")
    def survey_institution(org_type: str = Form(...), students_per_year: int = Form(...),
                           repetitive_hours_week: float = Form(...), share_repetitive_pct: int = Form(...),
                           current_tool: str = Form(...), wtp_month_eur: int = Form(...),
                           preferred_model: str = Form(...), interest: int = Form(...)):
        with db.tx(conn):
            conn.execute("INSERT INTO survey_institutions (org_type, students_per_year, repetitive_hours_week,"
                         " share_repetitive_pct, current_tool, wtp_month_eur, preferred_model, interest)"
                         " VALUES (?,?,?,?,?,?,?,?)",
                         (org_type, students_per_year, repetitive_hours_week, share_repetitive_pct, current_tool,
                          wtp_month_eur, preferred_model, interest))
        return RedirectResponse("/survey?kind=institution&thanks=1", status_code=303)

    # ---------- insights ----------
    @app.get("/insights", response_class=HTMLResponse)
    def insights_page(request: Request):
        return page(request, "insights.html", "insights", ins=insights.all_insights(conn))

    @app.get("/api/insights")
    def api_insights():
        return insights.all_insights(conn)

    # ---------- counsellor dashboard ----------
    @app.get("/admin", response_class=HTMLResponse)
    def admin(request: Request):
        tickets = db.rows(conn, """SELECT t.*, q.text, q.score, q.created_at AS asked_at, s.name AS student,
                                          u.name AS university
                                   FROM tickets t JOIN questions q ON q.id = t.question_id
                                   LEFT JOIN students s ON s.id = q.student_id
                                   LEFT JOIN universities u ON u.id = s.university_id
                                   ORDER BY t.status = 'answered', t.id DESC""")
        recent = db.rows(conn, """SELECT q.*, f.question AS matched FROM questions q
                                  LEFT JOIN faqs f ON f.id = q.matched_faq_id ORDER BY q.id DESC LIMIT 10""")
        students = db.rows(conn, """SELECT s.id, s.name, s.term, u.name AS university,
                                      SUM(t.done) AS done, COUNT(t.id) AS total,
                                      SUM(CASE WHEN t.done = 0 AND t.due_date < date('now') THEN 1 ELSE 0 END) AS overdue
                                    FROM students s JOIN universities u ON u.id = s.university_id
                                    LEFT JOIN student_tasks t ON t.student_id = s.id
                                    GROUP BY s.id ORDER BY s.id DESC""")
        return page(request, "admin.html", "admin", stats=insights.usage(conn), tickets=tickets,
                    recent=recent, students=students, universities=universities())

    @app.post("/admin/tickets/{tid}")
    def answer_ticket(tid: int, answer: str = Form(...), add_to_faq: str | None = Form(None),
                      tags: str = Form(""), university_id: str = Form("")):
        t = db.one(conn, "SELECT t.*, q.text FROM tickets t JOIN questions q ON q.id = t.question_id WHERE t.id = ?",
                   (tid,))
        if t is None:
            raise HTTPException(404)
        with db.tx(conn):
            conn.execute("UPDATE tickets SET status = 'answered', answer = ?, answered_at = datetime('now') WHERE id = ?",
                         (answer.strip(), tid))
            if add_to_faq:
                conn.execute("INSERT INTO faqs (university_id, question, answer, tags, source) VALUES (?,?,?,?, 'counsellor')",
                             (int(university_id) if university_id else None, t["text"], answer.strip(), tags))
        return RedirectResponse("/admin#tickets", status_code=303)

    @app.get("/admin/data", response_class=HTMLResponse)
    def admin_data(request: Request):
        faqs = db.rows(conn, """SELECT f.*, u.name AS university FROM faqs f
                                LEFT JOIN universities u ON u.id = f.university_id ORDER BY f.id DESC""")
        rules = db.rows(conn, """SELECT r.*, u.name AS university FROM rules r
                                 LEFT JOIN universities u ON u.id = r.university_id
                                 ORDER BY r.university_id IS NOT NULL, u.name, r.days_before_start DESC""")
        return page(request, "data.html", "data", faqs=faqs, rules=rules, universities=universities(),
                    tables=EXPORTS)

    @app.post("/admin/faqs")
    def add_faq(question: str = Form(...), answer: str = Form(...), tags: str = Form(""), university_id: str = Form("")):
        with db.tx(conn):
            conn.execute("INSERT INTO faqs (university_id, question, answer, tags, source) VALUES (?,?,?,?, 'counsellor')",
                         (int(university_id) if university_id else None, question.strip(), answer.strip(), tags))
        return RedirectResponse("/admin/data#faqs", status_code=303)

    @app.post("/admin/faqs/{fid}/delete")
    def delete_faq(fid: int):
        with db.tx(conn):
            conn.execute("DELETE FROM faqs WHERE id = ?", (fid,))
        return RedirectResponse("/admin/data#faqs", status_code=303)

    @app.post("/admin/universities")
    def add_university(name: str = Form(...), city: str = Form(...), winter_start: str = Form("10-01"),
                       summer_start: str = Form("04-01"), notes: str = Form("")):
        with db.tx(conn):
            conn.execute("INSERT INTO universities (name, city, winter_start, summer_start, notes) VALUES (?,?,?,?,?)",
                         (name.strip(), city.strip(), winter_start, summer_start, notes))
        return RedirectResponse("/admin/data#universities", status_code=303)

    @app.post("/admin/rules")
    def add_rule(step_key: str = Form(...), title: str = Form(...), description: str = Form(...),
                 category: str = Form(...), days_before_start: int = Form(...), university_id: str = Form("")):
        with db.tx(conn):
            conn.execute("INSERT INTO rules (university_id, step_key, title, description, category, days_before_start)"
                         " VALUES (?,?,?,?,?,?)", (int(university_id) if university_id else None,
                                                   step_key.strip().lower().replace(" ", "_"), title, description,
                                                   category, days_before_start))
        return RedirectResponse("/admin/data#rules", status_code=303)

    # ---------- data export ----------
    EXPORTS = ["survey_students", "survey_institutions", "questions", "tickets", "students", "student_tasks",
               "faqs", "rules", "universities"]

    @app.get("/api/export/{table}.csv")
    def export_csv(table: str):
        if table not in EXPORTS:
            raise HTTPException(404)
        cur = conn.execute(f"SELECT * FROM {table}")  # table name checked against the allowlist above
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([c[0] for c in cur.description])
        w.writerows(cur.fetchall())
        buf.seek(0)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{table}.csv"'})

    @app.get("/api/students/{sid}")
    def api_student(sid: int):
        tl = journey.timeline(conn, sid)
        if tl is None:
            raise HTTPException(404)
        return JSONResponse(tl)

    @app.get("/healthz")
    def health():
        return {"ok": True}

    return app


app = create_app()

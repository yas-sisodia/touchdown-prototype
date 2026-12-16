"""Touchdown prototype: web app and JSON API."""
import csv
import io
import os
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import assistant as ai_addon
from . import auth, db, faq_engine, insights, journey, reviews, seed, unisync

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


def open_database(db_path: str | None, firestore, tables: str = "", keys: dict | None = None) -> db.Connection:
    """Local: a SQLite file with demo accounts. Hosted: Firestore, one real admin and no demo accounts.
    tables and keys: extra tables of an add-on."""
    if firestore is None:
        conn = db.connect(db_path)
        db.init(conn)
        conn.executescript(tables)
        seed.seed(conn)
        auth.seed_users(conn)
        return conn
    from .cloud import FirestoreMirror
    conn = db.connect(":memory:")
    db.init(conn)
    conn.executescript(tables)
    mirror = FirestoreMirror(firestore, keys)
    if not mirror.load(conn):
        seed.seed(conn)
        mirror.upload_all(conn)
    mirror.attach(conn)
    auth.ensure_admin(conn, os.environ.get("ADMIN_EMAIL"), os.environ.get("ADMIN_PASSWORD"))
    return conn


def create_app(db_path: str | None = None, firestore=None, uni_sync: bool | None = None, with_reviews: bool | None = None,
               ai=None, embed=None) -> FastAPI:
    """The switches default to the environment. ai and embed replace DeepSeek and the vector model in tests."""
    website = None      # the university website add-on, when it is switched on
    assistant = None    # the AI add-on, which needs the website add-on

    @asynccontextmanager
    async def lifespan(app):
        if website:
            website.start()
        yield
        if website:
            website.shut_down()

    app = FastAPI(title="Touchdown prototype", lifespan=lifespan)
    if firestore is None and db_path is None and os.environ.get("TOUCHDOWN_STORE") == "firestore":
        from .cloud import firestore_client
        firestore = firestore_client()
    tables, keys = "", {}
    with_reviews = reviews.enabled() if with_reviews is None else with_reviews
    if with_reviews:
        tables, keys = reviews.SCHEMA, dict(reviews.KEYS)
    uni_sync = unisync.enabled() if uni_sync is None else uni_sync
    use_ai = uni_sync and (ai is not None or db_path is None and ai_addon.enabled())
    if uni_sync:
        from .unisync import service as uni
        tables, keys = tables + uni.SCHEMA, {**keys, **uni.KEYS}
    if use_ai:
        from .assistant import agent, deepseek, embed as vectors
        tables, keys = tables + agent.SCHEMA, {**keys, **agent.KEYS}
    conn = open_database(db_path, firestore, tables, keys)
    if uni_sync:
        website = uni.Service(conn)
        website.add_example()
    if use_ai:
        assistant = agent.Assistant(conn, website, ai or deepseek.DeepSeek(os.environ["DEEPSEEK_API_KEY"].strip()),
                                    embed or vectors.Embedder())
        website.after = assistant.prepare
    app.state.website, app.state.assistant = website, assistant
    app.state.conn = conn
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
    tpl = Jinja2Templates(directory=os.path.join(HERE, "templates"))
    tpl.env.globals.update(L=lambda k: LABELS.get(k, k.replace("_", " ").capitalize()), tone=STATUS_TONE,
                           demo_accounts=firestore is None, uni_sync=website is not None, use_ai=assistant is not None, with_reviews=with_reviews)

    @app.middleware("http")
    async def no_shared_cache(request: Request, call_next):
        """Pages are personal: no proxy or CDN may keep a copy."""
        response = await call_next(request)
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    # ---------- who is signed in ----------
    def current_user(request: Request) -> dict | None:
        if not hasattr(request.state, "user"):
            request.state.user = auth.user_for_token(conn, request.cookies.get(auth.COOKIE))
        return request.state.user

    def require(request: Request, *roles: str) -> dict:
        """The signed-in user, if their role is one of roles (any role when none are given)."""
        user = current_user(request)
        if user is None:
            raise auth.LoginRequired()
        if roles and user["role"] not in roles:
            raise auth.Forbidden()
        return user

    def can_see_student(user: dict, sid: int) -> bool:
        return user["role"] in auth.STAFF or user["student_id"] == sid

    @app.exception_handler(auth.LoginRequired)
    def login_required(request: Request, exc):
        if request.url.path.startswith("/api/") or request.method != "GET":
            return JSONResponse({"detail": "Log in first"}, status_code=401)
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?{urlencode({'next': nxt})}", status_code=303)

    @app.exception_handler(auth.Forbidden)
    def forbidden(request: Request, exc):
        if request.url.path.startswith("/api/") or request.method != "GET":
            return JSONResponse({"detail": "Not allowed for your role"}, status_code=403)
        return page(request, "forbidden.html", "", status_code=403)

    def page(request, name, active, status_code=200, **ctx):
        user = current_user(request)
        sample = db.scalar(conn, "SELECT COUNT(*) FROM survey_students WHERE synthetic = 1") > 0
        open_t = db.scalar(conn, "SELECT COUNT(*) FROM tickets WHERE status = 'open'")
        return tpl.TemplateResponse(request, name, {"active": active, "sample": sample, "user": user,
                                                    "open_tickets": open_t, **ctx}, status_code=status_code)

    def terms():
        y = date.today().year
        return [f"SS {y + 1}", f"WS {y + 1}/{str(y + 2)[2:]}", f"SS {y + 2}"]

    def universities():
        return db.rows(conn, "SELECT * FROM universities ORDER BY name")

    # ---------- log in, sign up, log out ----------
    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, next: str = ""):
        user = current_user(request)
        if user:
            return RedirectResponse(auth.safe_next(next, auth.home_for(user)), status_code=303)
        return page(request, "login.html", "login", next=next, error=None, email="")

    @app.post("/login")
    def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("")):
        user = auth.authenticate(conn, email, password)
        if user is None:
            return page(request, "login.html", "login", next=next, email=email,
                        error="That email and password don't match an account.", status_code=400)
        resp = RedirectResponse(auth.safe_next(next, auth.home_for(user)), status_code=303)
        auth.set_cookie(resp, auth.start_session(conn, user["id"]))
        return resp

    @app.get("/signup", response_class=HTMLResponse)
    def signup_page(request: Request):
        user = current_user(request)
        if user:
            return RedirectResponse(auth.home_for(user), status_code=303)
        return page(request, "signup.html", "signup", universities=universities(), terms=terms(),
                    error=None, form={})

    @app.post("/signup")
    def signup(request: Request, name: str = Form(...), email: str = Form(...), password: str = Form(...),
               confirm: str = Form(...), home_country: str = Form("India"), university_id: int = Form(...),
               term: str = Form(...)):
        email = auth.normalise_email(email)
        form = {"name": name, "email": email, "home_country": home_country, "university_id": university_id,
                "term": term}
        error = auth.validate(email, password)
        if not error and password != confirm:
            error = "The two passwords are not the same."
        if not error and not name.strip():
            error = "Enter your name."
        if not error and auth.get_by_email(conn, email):
            error = "There is already an account with this email. Log in instead."
        if not error and term not in terms():
            error = "Pick a semester from the list."
        if not error and not db.scalar(conn, "SELECT id FROM universities WHERE id = ?", (university_id,)):
            error = "Pick a university from the list."
        if error:
            return page(request, "signup.html", "signup", universities=universities(), terms=terms(),
                        error=error, form=form, status_code=400)
        sid = journey.create_student(conn, name.strip(), email, home_country, university_id, term)
        uid = auth.create_user(conn, name, email, password, "student", sid)
        resp = RedirectResponse(f"/journey/{sid}", status_code=303)
        auth.set_cookie(resp, auth.start_session(conn, uid))
        return resp

    @app.post("/logout")
    def logout(request: Request):
        auth.end_session(conn, request.cookies.get(auth.COOKIE))
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(auth.COOKIE, path="/")
        return resp

    # ---------- student side ----------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return page(request, "home.html", "home", stats=insights.usage(conn),
                    faqs=db.rows(conn, "SELECT question, answer FROM faqs WHERE university_id IS NULL AND source != 'counsellor'"
                                       " ORDER BY id LIMIT 6"),
                    rating=reviews.summary(conn) if with_reviews else None,
                    voices=reviews.published(conn, 3) if with_reviews else [])

    @app.get("/journey", response_class=HTMLResponse)
    def journey_form(request: Request):
        user = require(request)
        if user["role"] == "student":
            if user["student_id"]:
                return RedirectResponse(f"/journey/{user['student_id']}", status_code=303)
            raise auth.Forbidden()
        students = db.rows(conn, """SELECT s.id, s.name, s.term, u.name AS university FROM students s
                                    JOIN universities u ON u.id = s.university_id ORDER BY s.id DESC LIMIT 50""")
        return page(request, "journey_form.html", "journey", universities=universities(), terms=terms(),
                    students=students)

    @app.post("/journey")
    def journey_create(request: Request, name: str = Form(...), email: str = Form(...), home_country: str = Form("India"),
                       university_id: int = Form(...), term: str = Form(...)):
        require(request, *auth.STAFF)
        sid = journey.create_student(conn, name.strip(), email.strip(), home_country, university_id, term)
        return RedirectResponse(f"/journey/{sid}", status_code=303)

    @app.get("/journey/{sid}", response_class=HTMLResponse)
    def journey_view(request: Request, sid: int):
        if not can_see_student(require(request), sid):
            raise auth.Forbidden()
        tl = journey.timeline(conn, sid)
        if tl is None:
            raise HTTPException(404, "Student not found")
        return page(request, "journey.html", "journey", tl=tl)

    @app.post("/api/tasks/{task_id}/toggle")
    def task_toggle(request: Request, task_id: int):
        user = require(request)
        owner = db.scalar(conn, "SELECT student_id FROM student_tasks WHERE id = ?", (task_id,))
        if owner is None:
            raise HTTPException(404)
        if not can_see_student(user, owner):
            raise auth.Forbidden()
        t = journey.toggle_task(conn, task_id)
        if t is None:
            raise HTTPException(404)
        return t

    @app.get("/ask", response_class=HTMLResponse)
    def ask_page(request: Request, student: int | None = None):
        user = require(request)
        if user["role"] == "student":
            student = user["student_id"]
        s = db.one(conn, """SELECT s.id, s.name, u.name AS university FROM students s
                            JOIN universities u ON u.id = s.university_id WHERE s.id = ?""", (student,)) if student else None
        suggestions = [f["question"] for f in db.rows(conn, "SELECT question FROM faqs WHERE university_id IS NULL LIMIT 4")]
        mine = []
        if user["role"] == "student" and student:
            mine = db.rows(conn, """SELECT q.id, q.text, q.created_at, q.auto_answered, f.answer AS faq_answer,
                                           t.status, t.answer, t.answered_at, u.name AS counsellor
                                    FROM questions q LEFT JOIN faqs f ON f.id = q.matched_faq_id
                                    LEFT JOIN tickets t ON t.question_id = q.id
                                    LEFT JOIN users u ON u.id = t.answered_by
                                    WHERE q.student_id = ? ORDER BY q.id DESC LIMIT 20""", (student,))
            if website:
                website.decorate(mine)
        return page(request, "ask.html", "ask", student=s, suggestions=suggestions, mine=mine)

    class Ask(BaseModel):
        text: str
        student_id: int | None = None
        ai: bool = True         # the student may switch the AI off

    @app.post("/api/ask")
    def api_ask(request: Request, body: Ask):
        user = require(request)
        if user["role"] == "student":
            body.student_id = user["student_id"]
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "Empty question")
        if assistant and (hello := assistant.greeting(text)):
            return {"greeting": hello}
        return faq_engine.ask(conn, text[:500], body.student_id, assistant if assistant and body.ai else website)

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
        require(request, "admin")
        return page(request, "insights.html", "insights", ins=insights.all_insights(conn))

    @app.get("/api/insights")
    def api_insights(request: Request):
        require(request, "admin")
        return insights.all_insights(conn)

    # ---------- counsellor dashboard ----------
    @app.get("/admin", response_class=HTMLResponse)
    def admin(request: Request):
        require(request, *auth.STAFF)
        tickets = db.rows(conn, """SELECT t.*, q.text, q.score, q.created_at AS asked_at, s.name AS student,
                                          u.name AS university, us.name AS answered_by_name
                                   FROM tickets t JOIN questions q ON q.id = t.question_id
                                   LEFT JOIN users us ON us.id = t.answered_by
                                   LEFT JOIN students s ON s.id = q.student_id
                                   LEFT JOIN universities u ON u.id = s.university_id
                                   ORDER BY t.status = 'answered', t.id DESC""")
        recent = db.rows(conn, """SELECT q.*, f.question AS matched FROM questions q
                                  LEFT JOIN faqs f ON f.id = q.matched_faq_id ORDER BY q.id DESC LIMIT 10""")
        if website:
            website.decorate(recent)
        students = db.rows(conn, """SELECT s.id, s.name, s.term, u.name AS university,
                                      SUM(t.done) AS done, COUNT(t.id) AS total,
                                      SUM(CASE WHEN t.done = 0 AND t.due_date < date('now') THEN 1 ELSE 0 END) AS overdue
                                    FROM students s JOIN universities u ON u.id = s.university_id
                                    LEFT JOIN student_tasks t ON t.student_id = s.id
                                    GROUP BY s.id ORDER BY s.id DESC""")
        return page(request, "admin.html", "admin", stats=insights.usage(conn), tickets=tickets,
                    recent=recent, students=students, universities=universities())

    @app.post("/admin/tickets/{tid}")
    def answer_ticket(request: Request, tid: int, answer: str = Form(...), add_to_faq: str | None = Form(None),
                      tags: str = Form(""), university_id: str = Form("")):
        user = require(request, *auth.STAFF)
        t = db.one(conn, "SELECT t.*, q.text FROM tickets t JOIN questions q ON q.id = t.question_id WHERE t.id = ?",
                   (tid,))
        if t is None:
            raise HTTPException(404)
        with db.tx(conn):
            conn.execute("UPDATE tickets SET status = 'answered', answer = ?, answered_at = datetime('now'),"
                         " answered_by = ? WHERE id = ?", (answer.strip(), user["id"], tid))
            if add_to_faq:
                conn.execute("INSERT INTO faqs (university_id, question, answer, tags, source) VALUES (?,?,?,?, 'counsellor')",
                             (int(university_id) if university_id else None, t["text"], answer.strip(), tags))
        return RedirectResponse("/admin#tickets", status_code=303)

    @app.get("/admin/data", response_class=HTMLResponse)
    def admin_data(request: Request):
        require(request, "admin")
        faqs = db.rows(conn, """SELECT f.*, u.name AS university FROM faqs f
                                LEFT JOIN universities u ON u.id = f.university_id ORDER BY f.id DESC""")
        rules = db.rows(conn, """SELECT r.*, u.name AS university FROM rules r
                                 LEFT JOIN universities u ON u.id = r.university_id
                                 ORDER BY r.university_id IS NOT NULL, u.name, r.days_before_start DESC""")
        return page(request, "data.html", "data", faqs=faqs, rules=rules, universities=universities(),
                    tables=EXPORTS)

    @app.post("/admin/faqs")
    def add_faq(request: Request, question: str = Form(...), answer: str = Form(...), tags: str = Form(""), university_id: str = Form("")):
        require(request, "admin")
        with db.tx(conn):
            conn.execute("INSERT INTO faqs (university_id, question, answer, tags, source) VALUES (?,?,?,?, 'counsellor')",
                         (int(university_id) if university_id else None, question.strip(), answer.strip(), tags))
        return RedirectResponse("/admin/data#faqs", status_code=303)

    @app.post("/admin/faqs/{fid}/delete")
    def delete_faq(request: Request, fid: int):
        require(request, "admin")
        with db.tx(conn):
            conn.execute("DELETE FROM faqs WHERE id = ?", (fid,))
        return RedirectResponse("/admin/data#faqs", status_code=303)

    @app.post("/admin/universities")
    def add_university(request: Request, name: str = Form(...), city: str = Form(...), winter_start: str = Form("10-01"),
                       summer_start: str = Form("04-01"), notes: str = Form("")):
        require(request, "admin")
        with db.tx(conn):
            conn.execute("INSERT INTO universities (name, city, winter_start, summer_start, notes) VALUES (?,?,?,?,?)",
                         (name.strip(), city.strip(), winter_start, summer_start, notes))
        return RedirectResponse("/admin/data#universities", status_code=303)

    @app.post("/admin/rules")
    def add_rule(request: Request, step_key: str = Form(...), title: str = Form(...), description: str = Form(...),
                 category: str = Form(...), days_before_start: int = Form(...), university_id: str = Form("")):
        require(request, "admin")
        with db.tx(conn):
            conn.execute("INSERT INTO rules (university_id, step_key, title, description, category, days_before_start)"
                         " VALUES (?,?,?,?,?,?)", (int(university_id) if university_id else None,
                                                   step_key.strip().lower().replace(" ", "_"), title, description,
                                                   category, days_before_start))
        return RedirectResponse("/admin/data#rules", status_code=303)

    # ---------- user management (admin) ----------
    @app.get("/admin/users", response_class=HTMLResponse)
    def users_page(request: Request, error: str = "", ok: str = ""):
        me = require(request, "admin")
        users = db.rows(conn, """SELECT u.id, u.name, u.email, u.role, u.created_at, u.student_id,
                                        s.term, un.name AS university,
                                        (SELECT COUNT(*) FROM tickets t WHERE t.answered_by = u.id) AS answered
                                 FROM users u LEFT JOIN students s ON s.id = u.student_id
                                 LEFT JOIN universities un ON un.id = s.university_id
                                 ORDER BY CASE u.role WHEN 'admin' THEN 0 WHEN 'counsellor' THEN 1 ELSE 2 END, u.id""")
        return page(request, "users.html", "users", users=users, me=me, error=error, ok=ok)

    @app.post("/admin/users")
    def add_user(request: Request, name: str = Form(""), email: str = Form(...), password: str = Form(...),
                 role: str = Form(...)):
        require(request, "admin")
        email = auth.normalise_email(email)
        error = auth.validate(email, password)
        if not error and role not in auth.STAFF:
            error = "Students create their own account on the sign-up page."
        if not error and auth.get_by_email(conn, email):
            error = "There is already an account with this email."
        if error:
            return RedirectResponse(f"/admin/users?{urlencode({'error': error})}", status_code=303)
        auth.create_user(conn, name.strip() or email, email, password, role)
        return RedirectResponse(f"/admin/users?{urlencode({'ok': f'Account created for {email}.'})}",
                                status_code=303)

    @app.post("/admin/users/{uid}/role")
    def change_role(request: Request, uid: int, role: str = Form(...)):
        me = require(request, "admin")
        target = db.one(conn, "SELECT * FROM users WHERE id = ?", (uid,))
        if target is None:
            raise HTTPException(404)
        error = ""
        if uid == me["id"]:
            error = "You can't change your own role."
        elif role not in auth.STAFF or target["role"] == "student":
            error = "Only counsellor and admin accounts can switch roles."
        if error:
            return RedirectResponse(f"/admin/users?{urlencode({'error': error})}", status_code=303)
        with db.tx(conn):
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, uid))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))   # they log in again with the new role
        return RedirectResponse("/admin/users", status_code=303)

    # ---------- data export ----------
    EXPORTS = ["survey_students", "survey_institutions", "questions", "tickets", "students", "student_tasks",
               "faqs", "rules", "universities"]

    @app.get("/api/export/{table}.csv")
    def export_csv(request: Request, table: str):
        require(request, "admin")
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
    def api_student(request: Request, sid: int):
        if not can_see_student(require(request), sid):
            raise auth.Forbidden()
        tl = journey.timeline(conn, sid)
        if tl is None:
            raise HTTPException(404)
        return JSONResponse(tl)

    if website:
        uni.routes(app, website, page, require, assistant)
    if with_reviews:
        reviews.routes(app, conn, page, require, current_user)

    @app.get("/healthz")
    def health():
        return {"ok": True}

    return app


app = create_app()

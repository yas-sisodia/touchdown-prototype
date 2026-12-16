from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import auth, db, faq_engine, insights, journey
from app.main import create_app


ADMIN = ("admin@touchdown.test", "admin123")
COUNSELLOR = ("counsellor@touchdown.test", "counsel123")
STUDENT = ("aarav.demo@example.com", "student123")   # linked to demo student 1


def login(c, email, password):
    c.cookies.clear()
    r = c.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r


@pytest.fixture()
def anon(tmp_path):
    app = create_app(str(tmp_path / "test.db"))
    with TestClient(app) as c:
        c.conn = app.state.conn
        yield c


@pytest.fixture()
def client(anon):
    """Signed in as the demo admin, who may use every page."""
    login(anon, *ADMIN)
    return anon


def test_every_page_renders(client):
    for path in ["/", "/journey", "/journey/1", "/ask", "/ask?student=1", "/survey", "/survey?kind=institution",
                 "/insights", "/admin", "/admin/data", "/admin/users", "/healthz"]:
        r = client.get(path)
        assert r.status_code == 200, path


def test_seed_is_idempotent_and_flags_synthetic(client):
    from app import seed
    before = db.scalar(client.conn, "SELECT COUNT(*) FROM survey_students")
    seed.seed(client.conn)
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM survey_students") == before
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM survey_students WHERE synthetic = 0") == 0


def test_timeline_uses_university_override_and_dates(client):
    conn = client.conn
    uni = db.one(conn, "SELECT * FROM universities WHERE name LIKE 'Nordstadt%'")
    sid = journey.create_student(conn, "Test", "t@example.com", "India", uni["id"], "WS 2027/28")
    tl = journey.timeline(conn, sid, today=date(2027, 1, 1))
    titles = [t["title"] for t in tl["tasks"]]
    assert "Accept the offer and pay the Nordstadt semester fee" in titles
    assert "Accept the offer and pay the semester contribution" not in titles   # overridden
    fee = next(t for t in tl["tasks"] if "Nordstadt semester fee" in t["title"])
    assert fee["due_date"] == "2027-08-15"            # 47 days before 1 October
    assert tl["student"]["start_date"] == "2027-10-01"
    assert all(t["status"] == "upcoming" or t["status"] == "due_soon" for t in tl["tasks"])


def test_summer_term_start():
    uni = {"winter_start": "10-01", "summer_start": "03-15"}
    assert journey.semester_start("SS 2027", uni) == date(2027, 3, 15)
    assert journey.semester_start("WS 2027/28", uni) == date(2027, 10, 1)


def test_task_toggle_via_api(client):
    tid = db.scalar(client.conn, "SELECT id FROM student_tasks WHERE done = 0 LIMIT 1")
    r = client.post(f"/api/tasks/{tid}/toggle")
    assert r.json()["done"] == 1
    assert client.post(f"/api/tasks/{tid}/toggle").json()["done"] == 0


@pytest.mark.parametrize("q", ["How long does the visa take?", "where can i find a room", "do i need APS",
                               "blocked account amount", "when do I register my address"])
def test_routine_questions_are_answered(client, q):
    r = client.post("/api/ask", json={"text": q}).json()
    assert r["auto_answered"], (q, r)


@pytest.mark.parametrize("q", ["Is there a halal canteen on campus?", "Can I bring my scooter from India?"])
def test_unknown_questions_escalate(client, q):
    r = client.post("/api/ask", json={"text": q}).json()
    assert not r["auto_answered"] and r["ticket_id"]


def test_university_specific_answer_only_for_that_university(client):
    conn = client.conn
    rhein = db.scalar(conn, "SELECT id FROM universities WHERE name LIKE 'Rheinfeld%'")
    nord = db.scalar(conn, "SELECT id FROM universities WHERE name LIKE 'Nordstadt%'")
    s_r = journey.create_student(conn, "R", "r@example.com", "India", rhein, "WS 2027/28")
    s_n = journey.create_student(conn, "N", "n@example.com", "India", nord, "WS 2027/28")
    r = faq_engine.ask(conn, "how do I enrol", s_r)
    assert "Rheinfeld" in (r["answer"] or "")
    n = faq_engine.ask(conn, "how do I enrol", s_n)
    assert "Rheinfeld" not in (n["answer"] or "")


def test_counsellor_answer_becomes_faq_and_then_auto_answers(client):
    q = "Can my parents visit on a tourist visa during my first semester?"
    first = client.post("/api/ask", json={"text": "Can my parents come to visit me with a Schengen tourist visa?"}).json()
    assert not first["auto_answered"]
    r = client.post(f"/admin/tickets/{first['ticket_id']}", data={
        "answer": "Yes, parents can visit on a Schengen visitor visa; send them an invitation letter.",
        "add_to_faq": "on", "tags": "parents visit tourist schengen family", "university_id": ""},
        follow_redirects=False)
    assert r.status_code == 303
    again = client.post("/api/ask", json={"text": q}).json()
    assert again["auto_answered"] and "Schengen" in again["answer"]


def test_surveys_feed_insights(client):
    n0 = client.get("/api/insights").json()["students"]["n"]
    r = client.post("/survey/student", data={"home_country": "India", "stage": "offer_received", "confusion": 5,
                                             "hours_spent": 30, "top_pain": "visa_appointments",
                                             "channel": "consultancy", "wtp_eur": 50, "would_use": 5},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/api/insights").json()["students"]["n"] == n0 + 1
    r = client.post("/survey/institution", data={"org_type": "consultancy", "students_per_year": 120,
                                                 "repetitive_hours_week": 6, "share_repetitive_pct": 70,
                                                 "current_tool": "whatsapp", "wtp_month_eur": 90,
                                                 "preferred_model": "subscription", "interest": 4},
                    follow_redirects=False)
    assert r.status_code == 303


def test_pricing_tiers_are_sane(client):
    ins = client.get("/api/insights").json()["institutions"]
    assert ins["tiers"], "expected at least one tier"
    prices = [t["price"] for t in ins["tiers"]]
    assert prices == sorted(prices), "bigger institutions should not pay less"
    for t in ins["tiers"]:
        assert 0 < t["accept"] <= 100


def test_wilson_interval():
    lo, hi = insights.wilson(50, 100)
    assert 0.40 < lo < 0.41 and 0.59 < hi < 0.60
    assert insights.wilson(0, 0) == (0.0, 0.0)


def test_csv_export_and_allowlist(client):
    r = client.get("/api/export/survey_students.csv")
    assert r.status_code == 200 and r.text.splitlines()[0].startswith("id,created_at,synthetic")
    assert client.get("/api/export/sqlite_master.csv").status_code == 404


def test_admin_can_add_faq_rule_university(client):
    assert client.post("/admin/faqs", data={"question": "Is there a gym?", "answer": "Yes, the sports centre.",
                                            "tags": "gym sport fitness"}, follow_redirects=False).status_code == 303
    assert client.post("/api/ask", json={"text": "is there a gym on campus"}).json()["auto_answered"]
    assert client.post("/admin/universities", data={"name": "Test Uni", "city": "Ulm"},
                       follow_redirects=False).status_code == 303
    uid = db.scalar(client.conn, "SELECT id FROM universities WHERE name = 'Test Uni'")
    assert client.post("/admin/rules", data={"step_key": "Library card", "title": "Get a library card",
                                             "description": "At the front desk.", "category": "University",
                                             "days_before_start": -3, "university_id": str(uid)},
                       follow_redirects=False).status_code == 303
    r = client.post("/journey", data={"name": "U", "email": "u@example.com", "home_country": "India",
                                      "university_id": uid, "term": "WS 2027/28"}, follow_redirects=False)
    page = client.get(r.headers["location"]).text
    assert "Get a library card" in page


# ---------- accounts and roles ----------

def test_password_hashing():
    from app import auth
    h = auth.hash_password("correct horse")
    assert h.startswith("pbkdf2_sha256$") and "correct horse" not in h
    assert auth.verify_password("correct horse", h)
    assert not auth.verify_password("wrong", h)
    assert auth.hash_password("correct horse") != h          # salted


def test_signed_out_visitors_are_sent_to_login(anon):
    for path in ["/journey", "/journey/1", "/ask", "/admin", "/admin/data", "/admin/users", "/insights"]:
        r = anon.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login?next="), path
    assert anon.post("/api/ask", json={"text": "visa"}).status_code == 401
    assert anon.get("/api/export/faqs.csv").status_code == 401
    for path in ["/", "/login", "/signup", "/survey", "/healthz"]:
        assert anon.get(path).status_code == 200, path


def test_signup_creates_student_with_timeline_and_logs_in(anon):
    term = anon.get("/signup").text.split('<option selected>')[1].split("<")[0].strip()
    uni = db.scalar(anon.conn, "SELECT id FROM universities ORDER BY id LIMIT 1")
    r = anon.post("/signup", data={"name": "Meera", "email": "Meera@Example.com", "password": "s3cret-pass",
                                   "confirm": "s3cret-pass", "home_country": "India", "university_id": uni,
                                   "term": term}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/journey/")
    user = db.one(anon.conn, "SELECT * FROM users WHERE email = 'meera@example.com'")
    assert user["role"] == "student" and user["password_hash"] != "s3cret-pass"
    page = anon.get(r.headers["location"]).text
    assert "Meera's journey" in page
    # the same email can't sign up twice, and wrong passwords are rejected
    anon.cookies.clear()
    again = anon.post("/signup", data={"name": "M", "email": "meera@example.com", "password": "another-pass",
                                       "confirm": "another-pass", "university_id": uni, "term": term})
    assert again.status_code == 400 and "already an account" in again.text
    bad = anon.post("/login", data={"email": "meera@example.com", "password": "nope-nope"})
    assert bad.status_code == 400
    login(anon, "MEERA@example.com", "s3cret-pass")


def test_signup_validation(anon):
    uni = db.scalar(anon.conn, "SELECT id FROM universities ORDER BY id LIMIT 1")
    base = {"name": "X", "email": "x@example.com", "password": "longenough", "confirm": "longenough",
            "university_id": uni, "term": "WS 1999/00"}
    assert "semester" in anon.post("/signup", data=base).text
    assert "8 characters" in anon.post("/signup", data={**base, "password": "short", "confirm": "short"}).text
    assert "not the same" in anon.post("/signup", data={**base, "confirm": "different1"}).text
    assert db.scalar(anon.conn, "SELECT COUNT(*) FROM users WHERE email = 'x@example.com'") == 0


def test_student_sees_only_their_own_data(anon):
    login(anon, *STUDENT)
    assert anon.get("/journey", follow_redirects=False).headers["location"] == "/journey/1"
    assert anon.get("/journey/1").status_code == 200
    assert anon.get("/journey/2").status_code == 403
    assert anon.get("/api/students/2").status_code == 403
    other_task = db.scalar(anon.conn, "SELECT id FROM student_tasks WHERE student_id = 2 LIMIT 1")
    own_task = db.scalar(anon.conn, "SELECT id FROM student_tasks WHERE student_id = 1 LIMIT 1")
    assert anon.post(f"/api/tasks/{other_task}/toggle").status_code == 403
    assert anon.post(f"/api/tasks/{own_task}/toggle").status_code == 200
    for path in ["/admin", "/admin/data", "/admin/users", "/insights"]:
        assert anon.get(path).status_code == 403, path
    assert anon.post("/admin/tickets/1", data={"answer": "x"}).status_code == 403
    # a student can't ask on behalf of someone else
    r = anon.post("/api/ask", json={"text": "Is there a halal canteen on campus?", "student_id": 2}).json()
    assert db.scalar(anon.conn, "SELECT student_id FROM questions WHERE id = ?", (r["question_id"],)) == 1


def test_counsellor_resolves_query_and_student_sees_answer(anon):
    login(anon, *STUDENT)
    t = anon.post("/api/ask", json={"text": "Can I bring my pet cat to the dormitory?"}).json()
    assert t["ticket_id"]
    assert "Waiting for a counsellor" in anon.get("/ask").text
    login(anon, *COUNSELLOR)
    assert anon.get("/admin").status_code == 200
    assert anon.get("/journey/1").status_code == 200
    for path in ["/admin/data", "/admin/users", "/insights"]:
        assert anon.get(path).status_code == 403, path
    r = anon.post(f"/admin/tickets/{t['ticket_id']}", data={"answer": "Pets are not allowed in student halls."},
                  follow_redirects=False)
    assert r.status_code == 303
    assert "by Counsellor (demo)" in anon.get("/admin?show=solved").text
    login(anon, *STUDENT)
    page = anon.get("/ask").text
    assert "Pets are not allowed in student halls." in page and "Answered by Counsellor (demo)" in page


def test_admin_manages_staff_accounts(client):
    r = client.post("/admin/users", data={"name": "Priya", "email": "priya@touchdown.test",
                                          "password": "welcome123", "role": "counsellor"}, follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]
    r = client.post("/admin/users", data={"name": "S", "email": "s@touchdown.test", "password": "welcome123",
                                          "role": "student"}, follow_redirects=False)
    assert "error" in r.headers["location"]
    uid = db.scalar(client.conn, "SELECT id FROM users WHERE email = 'priya@touchdown.test'")
    client.post(f"/admin/users/{uid}/role", data={"role": "admin"})
    assert db.scalar(client.conn, "SELECT role FROM users WHERE id = ?", (uid,)) == "admin"
    me = db.scalar(client.conn, "SELECT id FROM users WHERE email = 'admin@touchdown.test'")
    r = client.post(f"/admin/users/{me}/role", data={"role": "counsellor"}, follow_redirects=False)
    assert "error" in r.headers["location"]
    login(client, "priya@touchdown.test", "welcome123")
    assert client.get("/admin/users").status_code == 200


def test_logout_ends_the_session(client):
    token = client.cookies.get(auth.COOKIE)
    client.post("/logout", follow_redirects=False)
    client.cookies.set(auth.COOKIE, token)      # replaying the old cookie must not work
    assert client.get("/admin", follow_redirects=False).status_code == 303


def test_login_redirect_stays_on_site(anon):
    r = anon.post("/login", data={"email": ADMIN[0], "password": ADMIN[1], "next": "//evil.example/x"},
                  follow_redirects=False)
    assert r.headers["location"] == "/admin"
    login(anon, *ADMIN)
    r = anon.post("/login", data={"email": ADMIN[0], "password": ADMIN[1], "next": "/admin/data"},
                  follow_redirects=False)
    assert r.headers["location"] == "/admin/data"

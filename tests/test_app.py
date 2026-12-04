from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import db, faq_engine, insights, journey
from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "test.db"))
    with TestClient(app) as c:
        c.conn = app.state.conn
        yield c


def test_every_page_renders(client):
    for path in ["/", "/journey", "/journey/1", "/ask", "/ask?student=1", "/survey", "/survey?kind=institution",
                 "/insights", "/admin", "/admin/data", "/healthz"]:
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

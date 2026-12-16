"""University websites: reading, scheduling, answering, adding, and switching the feature off."""
import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, faq_engine
from app.main import create_app
from app.unisync import fetch, match, service

ADMIN = {"email": "admin@touchdown.test", "password": "admin123"}
HOME = """<html><title>Test University</title><body><main><h1>Welcome</h1><a href="/en/application/">Application</a>
<a href="/en/fees/">Fees</a><a href="/en/secret-fees/">x</a><a href="https://other.example/fees">other</a></main>
<footer>Test University, Main Street 1, 12345 Neustadt</footer></body></html>"""
APPLICATION = """<html><title>Application | Test University</title><body><nav>Application deadline: menu text to ignore</nav><main>
<h1>Application</h1><h2>When is the application deadline?</h2><p>The application deadline is 15 July {year} for the winter semester.</p>
<div class="card"><span>RESTRICTED ADMISSION badge that belongs to Biology only</span><h3>Biology (B. Sc.)</h3><p>Application deadline: 1. March {year}, seven semesters</p></div>
<div class="card"><span>OPEN ADMISSION badge that belongs to Chemistry only</span><h3>Chemistry (B. Sc.)</h3><p>Application deadline: 9. April {year}, seven semesters</p></div>
</main></body></html>"""
FEES = """<html><title>Fees</title><body><main><h1>Fees</h1><h2>What fees do I have to pay?</h2>
<p>The semester contribution is {fee} € per semester and is paid before enrolment.</p></main></body></html>"""


class Web:
    """A pretend website."""
    def __init__(self):
        self.pages = {"/": HOME, "/en/application/": APPLICATION.replace("{year}", "2099"),
                      "/en/fees/": FEES.replace("{fee}", "199"), "/robots.txt": "User-agent: *\nDisallow: /en/secret-fees/"}
        self.asked, self.broken = [], None

    def __call__(self, request):
        self.asked.append(request.url.path)
        if self.broken:
            return httpx.Response(self.broken)
        body = self.pages.get(request.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, text=body, headers={"content-type": "text/plain" if "robots" in request.url.path else "text/html; charset=utf-8"})

    def site(self, url):
        return fetch.Site(url, transport=httpx.MockTransport(self), check=lambda u: None, delay=0)


@pytest.fixture()
def web():
    return Web()


def start(web, tmp_path=None, **kw):
    app = create_app(**(kw or {"db_path": str(tmp_path / "t.db")}), uni_sync=True)
    c = TestClient(app)          # not entered: the scheduler thread stays off and the tests call sync() themselves
    c.conn, c.service = app.state.conn, app.state.website
    c.service.new_site = web.site
    return c


@pytest.fixture()
def client(web, tmp_path):
    c = start(web, tmp_path)
    c.post("/login", data=ADMIN)
    return c


@pytest.fixture()
def uni(client):
    r = client.post("/admin/websites", data={"name": "Test University", "website": "www.test.example"}, follow_redirects=False)
    assert "ok=" in r.headers["location"], r.headers["location"]
    s = db.one(client.conn, "SELECT * FROM uni_sites WHERE url LIKE '%test.example%'")
    assert client.service.sync(s["id"]) is None
    return s


def student(c, university_id, email="meera@example.com"):
    c.cookies.clear()
    y = date.today().year
    r = c.post("/signup", data={"name": "Meera", "email": email, "password": "password1", "confirm": "password1",
                                "university_id": university_id, "term": f"WS {y + 1}/{str(y + 2)[2:]}"}, follow_redirects=False)
    assert r.status_code == 303, r.text


def ask(c, text):
    return c.post("/api/ask", json={"text": text}).json()


def test_switched_off_leaves_nothing_behind(tmp_path):
    app = create_app(str(tmp_path / "off.db"), uni_sync=False)
    c = TestClient(app)
    c.post("/login", data=ADMIN)
    assert "/admin/websites" not in c.get("/admin").text and c.get("/admin/websites").status_code == 404
    assert not db.rows(app.state.conn, "SELECT name FROM sqlite_master WHERE name LIKE 'uni\\_%' ESCAPE '\\'")


def test_switching_off_again_keeps_the_app_working(client, uni, tmp_path):
    student(client, uni["university_id"])
    assert ask(client, "What fees do I have to pay?")["website"]
    cookies = dict(client.cookies)
    c = TestClient(create_app(str(tmp_path / "t.db"), uni_sync=False), cookies=cookies)
    assert c.get("/ask").status_code == 200 and c.get("/journey").status_code == 200
    assert not ask(c, "What fees do I have to pay?")["website"]


def test_example_university_is_added_once(client, web, tmp_path):
    assert db.scalar(client.conn, "SELECT u.name FROM uni_sites s JOIN universities u ON u.id = s.university_id") == service.EXAMPLE["name"]
    client.post("/admin/websites/1/remove")
    again = start(web, tmp_path)
    assert db.scalar(again.conn, "SELECT COUNT(*) FROM uni_sites") == 0


def test_add_university_by_name_and_website(client, uni, web):
    u = db.one(client.conn, "SELECT * FROM universities WHERE id = ?", (uni["university_id"],))
    assert (u["name"], u["city"]) == ("Test University", "Neustadt")          # city read from the page footer
    pages = {p["url"] for p in db.rows(client.conn, "SELECT url FROM uni_pages WHERE site_id = ?", (uni["id"],))}
    assert pages == {"https://www.test.example/en/application/", "https://www.test.example/en/fees/"}
    assert "/en/secret-fees/" not in web.asked                                  # robots.txt
    assert client.get("/admin/websites").status_code == 200
    detail = client.get(f"/admin/websites/{uni['id']}?q=When is the application deadline?").text
    assert "15 July 2099" in detail and "menu text to ignore" not in detail


@pytest.mark.parametrize("name,site,message", [
    ("X", "", "website"), ("X", "ftp://a.example", "public website"), ("X", "http://user:pw@a.example", "public website"),
    ("X", "https://a.example:8040", "public website"), ("X", "localhost", "public website"),
    ("X", "www.test.example", "already used"), ("Test University", "new.example", "already has a website")])
def test_bad_input_is_explained_and_adds_nothing(client, uni, name, site, message):
    before = db.scalar(client.conn, "SELECT COUNT(*) FROM universities")
    with pytest.raises(fetch.SiteError, match=message):
        client.service.add(name, site)
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM universities") == before


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://169.254.169.254/", "http://10.0.0.5/", "http://[::1]/"])
def test_private_addresses_are_refused(url):
    with pytest.raises(fetch.SiteError, match="not a public website"):
        fetch.check_public(url)


def test_redirect_to_another_site_is_refused(web):
    web.pages = {}
    site = fetch.Site("https://a.example/", check=lambda u: None, delay=0, transport=httpx.MockTransport(
        lambda r: httpx.Response(302, headers={"location": "http://evil.example/"})))
    with pytest.raises(fetch.SiteError, match="different website"):
        site.get("https://a.example/")


def test_only_admins(client, uni):
    student(client, uni["university_id"])
    assert client.get("/admin/websites").status_code == 403
    assert client.post("/admin/websites", data={"name": "A", "website": "a.example"}).status_code == 403
    assert client.post(f"/admin/websites/{uni['id']}/remove").status_code == 403


def test_answer_then_update_then_counsellor(client, uni, web):
    student(client, uni["university_id"])
    r = ask(client, "What fees do I have to pay?")
    assert r["auto_answered"] and "199 €" in r["answer"]
    assert r["website"]["sections"][0]["url"] == "https://www.test.example/en/fees/"
    assert "199 €" in client.get("/ask").text

    web.pages["/en/fees/"] = FEES.replace("{fee}", "215")                     # the university changes its page
    client.service.sync(uni["id"])
    assert "215 €" in ask(client, "What fees do I have to pay?")["answer"]
    assert "199 €" in client.get("/ask").text                                  # what was said before stays on record
    assert json.loads(db.scalar(client.conn, "SELECT changes FROM uni_sites WHERE id = ?", (uni["id"],)))["changed"] == ["Fees"]

    r = ask(client, "Can I bring my horse to the campus stables?")
    assert not r["auto_answered"] and r["ticket_id"]


def test_badge_above_a_card_is_not_given_to_the_previous_one(client, uni):
    text = " ".join(p["sections"] for p in db.rows(client.conn, "SELECT sections FROM uni_pages"))
    for s in json.loads(db.scalar(client.conn, "SELECT sections FROM uni_pages WHERE url LIKE '%application%'")):
        assert not (s["heading"].startswith("Biology") and "OPEN ADMISSION" in s["text"]), s
    assert "seven semesters" in text


def test_not_helpful_goes_to_a_counsellor(client, uni):
    student(client, uni["university_id"])
    r = ask(client, "What fees do I have to pay?")
    t = client.post(f"/api/questions/{r['question_id']}/escalate").json()["ticket_id"]
    assert client.post(f"/api/questions/{r['question_id']}/escalate").json()["ticket_id"] == t     # clicked twice
    assert "Waiting for a counsellor" in client.get("/ask").text
    student(client, uni["university_id"], "other@example.com")
    assert client.post(f"/api/questions/{r['question_id']}/escalate").status_code == 404            # not their question
    client.cookies.clear()
    client.post("/login", data=ADMIN)
    assert "What fees do I have to pay?" in client.get("/admin").text


def test_order_counsellor_then_website_then_general_faq(client, uni):
    student(client, uni["university_id"])
    assert ask(client, "How long does the visa process take?")["matched_question"]      # only the FAQ knows
    assert ask(client, "What fees do I have to pay?")["website"]                         # the website beats a vague FAQ match
    with db.tx(client.conn):
        client.conn.execute("INSERT INTO faqs (question, answer, tags, source) VALUES ('What fees do I have to pay?',"
                            " 'Ask Ms Example.', 'fees', 'counsellor')")
    assert ask(client, "What fees do I have to pay?")["answer"] == "Ask Ms Example."      # people beat the website


def test_other_universities_never_see_it(client, uni):
    other = db.scalar(client.conn, "SELECT id FROM universities WHERE name LIKE 'Aalen%'")
    student(client, other)
    assert not ask(client, "When is the application deadline for Biology?")["website"]


def test_schedule(client, uni):
    s = client.service
    due = lambda: uni["id"] in s.due()
    def last(delta, error=None):
        s.tried.clear(); s.wanted.clear()
        with db.tx(client.conn):
            client.conn.execute("UPDATE uni_sites SET last_try = ?, error = ?, paused = 0 WHERE id = ?",
                                ((service.now() - delta).isoformat(), error, uni["id"]))
    last(timedelta(hours=23)); assert not due()
    last(timedelta(hours=25)); assert due()                    # also after the server was off for days
    last(timedelta(minutes=30), "down"); assert not due()
    last(timedelta(minutes=61), "down"); assert due()
    client.post(f"/admin/websites/{uni['id']}/pause"); assert not due()
    client.post(f"/admin/websites/{uni['id']}/update"); assert due()


def test_failed_visit_keeps_the_old_copy_until_it_is_too_old(client, uni, web):
    web.broken = 503
    assert client.service.sync(uni["id"])
    assert "Problem" in client.get("/admin/websites").text
    assert client.service.lookup("What fees do I have to pay?", uni["university_id"])
    with db.tx(client.conn):
        client.conn.execute("UPDATE uni_sites SET last_ok = ? WHERE id = ?",
                            ((service.now() - timedelta(days=15)).isoformat(), uni["id"]))
    assert client.service.lookup("What fees do I have to pay?", uni["university_id"]) is None


def test_site_that_suddenly_loses_its_pages_does_not_wipe_the_copy(client, uni, web):
    with db.tx(client.conn):
        for i in range(5):
            client.conn.execute("INSERT INTO uni_pages (site_id, url, title, digest, changed_at, sections) VALUES (?,?,?,'x','2026-01-01','[]')",
                                (uni["id"], f"https://www.test.example/{i}", f"P{i}"))
    assert "More than half" in client.service.sync(uni["id"])
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM uni_pages WHERE site_id = ?", (uni["id"],)) == 7


def test_scheduler_thread_reads_new_sites_by_itself(web, tmp_path, monkeypatch):
    import time
    c = start(web, tmp_path)
    c.service.add("Test University", "www.test.example")
    monkeypatch.setattr(c.service.stop, "wait", lambda t=None: None)
    with c:                                                    # runs the app's start and stop
        for _ in range(100):
            if db.scalar(c.conn, "SELECT COUNT(*) FROM uni_sites WHERE last_ok IS NOT NULL"):
                break
            time.sleep(0.05)
    assert db.scalar(c.conn, "SELECT COUNT(*) FROM uni_pages") >= 2 and not c.service.thread.is_alive()


def test_personal_and_unknown_questions_are_not_answered(client, uni):
    for q in ["Why was my application rejected?", "I paid the fees but got no confirmation", "Can you extend my application deadline?",
              "What is the application deadline for Medicine?", "asdf", "???"]:
        assert client.service.lookup(q, uni["university_id"]) is None, q


def test_dates_that_are_over():
    today = date(2026, 12, 16)
    assert service.all_dates_passed("Application deadline: 3. December 2026", today)
    assert not service.all_dates_passed("Deadline: 3. December 2026 or 15. January 2027", today)
    assert not service.all_dates_passed("15 July of each year", today)


def test_survives_a_restart_on_firestore(web, monkeypatch):
    pytest.importorskip("google.api_core")
    from tests.test_cloud import FakeFirestore
    monkeypatch.setenv("ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "long-secret")
    store = FakeFirestore()
    create_app(firestore=store, uni_sync=False)                # the site as it is online today
    c = start(web, firestore=store)
    sid = c.service.add("Test University", "www.test.example")
    c.service.sync(sid)
    uid = db.scalar(c.conn, "SELECT university_id FROM uni_sites WHERE id = ?", (sid,))
    student(c, uid)
    assert ask(c, "What fees do I have to pay?")["website"]
    c2 = start(web, firestore=store)
    for t in ("uni_sites", "uni_pages", "uni_answers", "universities", "questions"):
        assert db.rows(c2.conn, f"SELECT * FROM {t} ORDER BY 1") == db.rows(c.conn, f"SELECT * FROM {t} ORDER BY 1"), t
    assert c2.service.lookup("What fees do I have to pay?", uid)
    back = create_app(firestore=store, uni_sync=False)         # and back again
    assert db.scalar(back.state.conn, "SELECT COUNT(*) FROM universities WHERE id = ?", (uid,)) == 1


PROGRAMME = """<html><title>{name} | Test University</title><body><main><h1>{name}</h1><p>Language</p><p>{language}</p>
<p>Application deadline</p><p>{deadline}</p><p>Duration of Study</p><p>3 semester (Full time)</p></main></body></html>"""


def test_degree_programme_pages_only_answer_for_their_programme(client, web):
    web.pages["/"] = HOME.replace("</main>", "".join(f'<a href="/en/study-programmes/it/{p}/">x</a>' for p in (
        "master/data-analytics", "bachelor/robotics", "master/data-analytics/curriculum")) + "</main>")
    web.pages["/en/study-programmes/it/master/data-analytics/"] = PROGRAMME.format(name="Data Analytics", language="English", deadline="15.12.2099")
    web.pages["/en/study-programmes/it/bachelor/robotics/"] = PROGRAMME.format(name="Robotics", language="German", deadline="15.07.2099")
    client.post("/admin/websites", data={"name": "Test University", "website": "www.test.example"})
    s = db.one(client.conn, "SELECT * FROM uni_sites WHERE url LIKE '%test.example%'")
    assert client.service.sync(s["id"]) is None
    titles = {p["title"] for p in db.rows(client.conn, "SELECT title FROM uni_pages WHERE url LIKE '%programmes%'")}
    assert titles == {"Data Analytics (Master)", "Robotics (Bachelor)"}      # its curriculum page does not exist here (404)
    look = lambda q: json.dumps(client.service.lookup(q, s["university_id"]))
    assert "15.12.2099" in look("application deadline data analytics") and "15.07" not in look("application deadline data analytics")
    assert "15.12.2099" not in look("When is the application deadline?")


def new_student(c, email="lee@example.com", **more):
    c.cookies.clear()
    y = date.today().year
    return c.post("/signup", follow_redirects=False, data={"name": "Lee", "email": email, "password": "password1", "confirm": "password1",
        "university_id": "new", "term": f"WS {y + 1}/{str(y + 2)[2:]}", "uni_name": "Test University", "uni_website": "www.test.example", **more})


def test_lists_show_only_universities_with_a_website(client):
    client.cookies.clear()
    page = client.get("/signup").text
    assert "Aalen University" in page and "Nordstadt" not in page and "Another university" in page


def test_student_adds_a_university_at_sign_up(client):
    r = new_student(client)
    assert r.status_code == 303, r.text
    s = db.one(client.conn, "SELECT * FROM uni_sites WHERE url LIKE '%test.example%'")
    assert s["suggested"] == 1 and s["id"] in client.service.wanted
    assert "Test University" in client.get("/journey").text and "Test University" in client.get("/ask").text
    assert client.service.sync(s["id"]) is None
    assert "199" in ask(client, "What fees do I have to pay?")["answer"]
    client.cookies.clear()
    assert "Test University" not in client.get("/signup").text              # not for others until an admin agrees
    client.post("/login", data=ADMIN)
    assert "Added by a student" in client.get("/admin/websites").text
    client.post(f"/admin/websites/{s['id']}/confirm")
    client.cookies.clear()
    assert "Test University" in client.get("/signup").text


def test_second_student_with_the_same_university_shares_it(client):
    new_student(client)
    assert new_student(client, "kim@example.com", uni_name="Test Uni", uni_website="test.example/en").status_code == 303
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM uni_sites WHERE url LIKE '%test.example%'") == 1
    assert db.scalar(client.conn, "SELECT COUNT(DISTINCT university_id) FROM students WHERE name = 'Lee'") == 1


@pytest.mark.parametrize("more,message", [
    ({"uni_website": "localhost"}, "public website"), ({"uni_website": ""}, "website"), ({"uni_name": "1"}, "full name"),
    ({"email": "bad"}, "email"), ({"university_id": "1"}, "Pick a university"), ({"university_id": "x"}, "Pick a university")])
def test_wrong_details_add_nothing_and_keep_the_form(client, more, message):
    before = db.scalar(client.conn, "SELECT COUNT(*) FROM universities")
    r = new_student(client, **more)
    assert r.status_code == 400 and message in r.text and 'value="Lee"' in r.text
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM universities") == before


def test_students_cannot_add_endless_universities(client, monkeypatch):
    monkeypatch.setattr(service, "SUGGESTIONS_PER_DAY", 0)
    assert "tomorrow" in new_student(client).text


def test_staff_add_a_student_with_a_new_university(client):
    y = date.today().year
    data = {"name": "Lee", "email": "lee@example.com", "university_id": "new", "term": f"SS {y + 1}", "uni_name": "Test University", "uni_website": "localhost"}
    r = client.post("/journey", data=data)
    assert r.status_code == 400 and "public website" in r.text and 'value="Lee"' in r.text
    assert client.post("/journey", data={**data, "uni_website": "test.example"}).status_code == 200
    assert db.scalar(client.conn, "SELECT suggested FROM uni_sites WHERE url LIKE '%test.example%'") == 0

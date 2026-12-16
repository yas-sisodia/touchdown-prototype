"""Reviews: one per student, checked before they are shown, honest average, private wishes."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from test_cloud import FakeFirestore
from test_unisync import ADMIN, student

REVIEW = {"stars": 4, "text": "The timeline helped <me>", "topic": "design", "improve": "Bigger buttons please"}


@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "t.db"), uni_sync=False, with_reviews=True)
    c = TestClient(app)
    c.conn = app.state.conn
    return c


def admin(c):
    c.cookies.clear()
    c.post("/login", data=ADMIN)


def test_review_is_shown_after_the_check(client):
    assert "No reviews yet" in client.get("/reviews").text and "What students say" not in client.get("/").text
    student(client, 1)
    assert client.post("/reviews", data=REVIEW).status_code == 200
    client.cookies.clear()
    page = client.get("/reviews").text
    assert "The timeline helped" not in page and "1 rating" in page         # counts at once, text waits
    admin(client)
    assert "Bigger buttons please" in client.get("/reviews").text
    client.post("/admin/reviews/1", data={"status": "published", "reply": "Thank you"})
    client.cookies.clear()
    page = client.get("/reviews").text
    assert "The timeline helped &lt;me&gt;" in page and "Thank you" in page and "Meera" in page and "Bigger buttons" not in page
    assert "What students say" in client.get("/").text


def test_one_per_student_and_a_change_is_checked_again(client):
    student(client, 1)
    client.post("/reviews", data=REVIEW)
    mine = dict(client.cookies)
    admin(client)
    client.post("/admin/reviews/1", data={"status": "published"})
    client.cookies.clear()
    client.cookies.update(mine)
    client.post("/reviews", data={**REVIEW, "stars": 1, "text": "changed", "anonymous": "1"})
    r = db.rows(client.conn, "SELECT stars, status, anonymous FROM reviews")
    assert r == [{"stars": 1, "status": "new", "anonymous": 1}]
    client.post("/reviews/delete")
    assert not db.rows(client.conn, "SELECT id FROM reviews")


def test_hidden_still_counts_and_anonymous_has_no_name(client):
    for i, stars in enumerate((5, 1)):
        student(client, 1, f"s{i}@example.com")
        client.post("/reviews", data={**REVIEW, "stars": stars, "text": f"text{i}", "anonymous": "1"})
    admin(client)
    client.post("/admin/reviews/1", data={"status": "published"})
    client.post("/admin/reviews/2", data={"status": "hidden"})
    client.cookies.clear()
    page = client.get("/reviews").text
    assert "text0" in page and "text1" not in page and ">3.0<" in page and "Meera" not in page and "A student" in page


def test_rights_and_bad_input(client):
    assert client.post("/reviews", data=REVIEW, follow_redirects=False).status_code != 200
    student(client, 1)
    assert client.post("/reviews", data={**REVIEW, "stars": 6}).status_code == 400
    assert client.post("/reviews", data={**REVIEW, "topic": "x"}).status_code == 400
    client.post("/reviews", data=REVIEW)
    client.post("/admin/reviews/1", data={"status": "published"}, follow_redirects=False)
    assert db.scalar(client.conn, "SELECT status FROM reviews") == "new"
    admin(client)
    client.post("/reviews", data=REVIEW, follow_redirects=False)
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM reviews") == 1


def test_switched_off(tmp_path):
    app = create_app(str(tmp_path / "off.db"), uni_sync=False, with_reviews=False)
    c = TestClient(app)
    assert c.get("/reviews").status_code == 404 and "/reviews" not in c.get("/").text
    assert not db.scalar(app.state.conn, "SELECT COUNT(*) FROM sqlite_master WHERE name = 'reviews'")


def test_survives_a_restart_on_firestore(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "long-secret")
    store = FakeFirestore()
    c = TestClient(create_app(firestore=store, uni_sync=False, with_reviews=True))
    student(c, 1)
    c.post("/reviews", data=REVIEW)
    c = TestClient(create_app(firestore=store, uni_sync=False, with_reviews=True))
    assert "1 rating" in c.get("/reviews").text

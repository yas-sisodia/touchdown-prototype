"""Counsellors find, answer, correct, delete and restore questions."""
import pytest
from fastapi.testclient import TestClient

from app import db, faq_engine
from app.main import create_app
from test_cloud import FakeFirestore, start, store  # noqa: F401  (store is a fixture)

STUDENT, COUNSELLOR = ("aarav.demo@example.com", "student123"), ("counsellor@touchdown.test", "counsel123")


def login(c, who):
    c.cookies.clear()
    assert c.post("/login", data={"email": who[0], "password": who[1]}).status_code == 200


@pytest.fixture()
def c(tmp_path):
    c = TestClient(create_app(str(tmp_path / "t.db")))
    c.conn = c.app.state.conn
    c.conn.execute("DELETE FROM questions")
    c.conn.commit()
    login(c, STUDENT)
    c.ids = [c.post("/api/ask", json={"text": f"Can I bring my {pet} to the dormitory?"}).json()["ticket_id"] for pet in ("parrot", "hamster", "goldfish")]
    login(c, COUNSELLOR)
    return c


def act(c, action, *ids, show="open"):
    return c.post("/admin/queries", data={"action": action, "ids": list(ids), "show": show})


def test_solved_question_is_deleted_but_the_student_keeps_the_answer(c):
    c.post(f"/admin/tickets/{c.ids[0]}", data={"answer": "Pets are not allowed in halls."})
    assert "parrot" not in c.get("/admin").text.split("Latest questions")[0] and "parrot" in c.get("/admin?show=solved").text
    page = act(c, f"delete:{c.ids[0]}", show="solved").text
    assert "1 question was moved to the bin" in page
    assert "Pets are not allowed" in c.get("/admin?show=bin").text
    login(c, STUDENT)
    assert "Pets are not allowed in halls." in c.get("/ask").text


def test_delete_restore_and_delete_forever(c):
    assert "2 questions were moved" in act(c, "delete", *c.ids[:2]).text
    assert db.scalar(c.conn, "SELECT COUNT(*) FROM tickets WHERE status = 'open' AND deleted_at IS NULL") == 1
    assert 'nav-count">1<' in c.get("/admin").text
    act(c, f"restore:{c.ids[0]}", show="bin")
    act(c, "purge", *c.ids, show="bin")             # only what is in the bin can be deleted forever
    assert [t["id"] for t in db.rows(c.conn, "SELECT id FROM tickets ORDER BY id")] == [c.ids[0], c.ids[2]]
    act(c, f"delete:{c.ids[2]}")
    login(c, STUDENT)
    page = c.get("/ask").text
    assert "Closed without an answer" in page and "hamster" not in page


def test_all_solved_at_once(c):
    for i in c.ids[:2]:
        c.post(f"/admin/tickets/{i}", data={"answer": "Not allowed in the halls."})
    assert "2 questions were moved" in act(c, "all-solved", show="solved").text
    assert "goldfish" in c.get("/admin").text


def test_correcting_an_answer_also_corrects_the_faq(c):
    c.post(f"/admin/tickets/{c.ids[0]}", data={"answer": "Yes you may bring it.", "add_to_faq": "on"})
    page = c.post(f"/admin/tickets/{c.ids[0]}", data={"answer": "No, pets are not allowed.", "show": "solved"}).text
    assert "The answer was changed" in page
    assert [f["answer"] for f in db.rows(c.conn, "SELECT * FROM faqs WHERE question LIKE '%parrot%'")] == ["No, pets are not allowed."]
    c.post(f"/admin/tickets/{c.ids[0]}/reopen")
    assert "No, pets are not allowed." in c.get("/admin").text
    assert c.post(f"/admin/tickets/{c.ids[0]}", data={"answer": "   "}).status_code == 400


def test_test_text_never_becomes_an_faq_answer(c):
    page = c.post(f"/admin/tickets/{c.ids[0]}", data={"answer": "vghvgvh", "add_to_faq": "on"}).text
    assert "too short" in page and not db.scalar(c.conn, "SELECT COUNT(*) FROM faqs WHERE answer = 'vghvgvh'")
    c.conn.execute("INSERT INTO faqs (question, answer, source) VALUES ('Can I bring my zebra?', 'dfd', 'counsellor')")
    c.conn.commit()
    assert not faq_engine.ask(c.conn, "Can I bring my zebra?")["auto_answered"]     # nor does one from before


def test_search(c):
    part = lambda q: c.get("/admin", params={"q": q}).text.split("Latest questions")[0]
    assert "hamster" in part("hamst") and "parrot" not in part("hamst") and "Nothing found" in part("100%_")


def test_only_staff(c):
    login(c, STUDENT)
    assert act(c, "delete", *c.ids).status_code == 403
    assert c.post(f"/admin/tickets/{c.ids[0]}/reopen").status_code == 403
    assert c.get(f"/api/tickets/{c.ids[0]}/sources").status_code == 403
    login(c, COUNSELLOR)
    assert act(c, "drop", *c.ids).status_code == 400 and act(c, "delete:x").status_code == 400
    assert "Latest questions" in act(c, "delete").text      # nothing ticked


def test_bin_survives_a_restart_on_firestore(store):  # noqa: F811
    c = start(store)
    tid = db.scalar(c.conn, "SELECT id FROM tickets LIMIT 1")
    c.post("/login", data={"email": "boss@example.com", "password": "long-secret"})
    act(c, f"delete:{tid}")
    c2 = start(store)
    assert db.scalar(c2.conn, "SELECT deleted_at FROM tickets WHERE id = ?", (tid,))
    act(c, f"purge:{tid}")
    assert str(tid) not in store.data["tickets"]

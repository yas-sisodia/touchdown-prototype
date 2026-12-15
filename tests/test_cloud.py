"""Firestore storage, against a small in-memory stand-in for the Firestore client."""
import copy

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("google.api_core")
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable

from app import auth, db
from app.main import create_app


class Doc:
    def __init__(self, store, table, key):
        self.store, self.table, self.key = store, table, key

    def get(self):
        self.exists = self.key in self.store.data.get(self.table, {})
        return self

    def set(self, d):
        self.store.data.setdefault(self.table, {})[self.key] = copy.deepcopy(d)

    def to_dict(self):
        return copy.deepcopy(self.store.data[self.table][self.key])


class FakeFirestore:
    def __init__(self):
        self.data, self.down = {}, False

    def collection(self, table):
        store = self

        class Collection:
            def document(self, key):
                return Doc(store, table, key)

            def stream(self):
                return [Doc(store, table, k) for k in store.data.get(table, {})]
        return Collection()

    def batch(self):
        store, ops = self, []

        class Batch:
            def set(self, ref, d): ops.append(("set", ref, d))
            def create(self, ref, d): ops.append(("create", ref, d))
            def delete(self, ref): ops.append(("delete", ref, None))

            def commit(self):
                if store.down:
                    raise ServiceUnavailable("down")
                if any(op == "create" and ref.get().exists for op, ref, _ in ops):
                    raise AlreadyExists("taken")
                for op, ref, d in ops:
                    store.data[ref.table].pop(ref.key, None) if op == "delete" else ref.set(d)
        return Batch()


@pytest.fixture()
def store(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "long-secret")
    return FakeFirestore()


def start(store, **kw):
    app = create_app(firestore=store)
    c = TestClient(app, **kw)
    c.conn = app.state.conn
    return c


def sign_up(c, email="meera@example.com"):
    return c.post("/signup", follow_redirects=False, data={
        "name": "Meera", "email": email, "password": "password1", "confirm": "password1", "university_id": 1,
        "term": f"WS {db.scalar(c.conn, 'SELECT 2000 + strftime(?, ?) % 100 + 1', ('%Y', 'now'))}/"
                f"{db.scalar(c.conn, 'SELECT strftime(?, ?) % 100 + 2', ('%Y', 'now'))}"})


def test_account_login_and_changes_survive_a_restart(store):
    c = start(store)
    assert sign_up(c).status_code == 303
    page = c.get("/journey")
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    me = db.one(c.conn, "SELECT * FROM users WHERE email = 'meera@example.com'")
    task = db.scalar(c.conn, "SELECT id FROM student_tasks WHERE student_id = ? LIMIT 1", (me["student_id"],))
    assert c.post(f"/api/tasks/{task}/toggle").json()["done"] == 1
    c.post("/api/ask", json={"text": "Can I bring my scooter?"})

    c2 = start(store, cookies={auth.COOKIE: c.cookies.get(auth.COOKIE)})   # new container, same browser
    for t in ("users", "students", "student_tasks", "questions", "tickets", "survey_students", "faqs", "sessions"):
        q = f"SELECT * FROM {t} ORDER BY 1"
        assert db.rows(c2.conn, q) == db.rows(c.conn, q), t
    assert c2.get(f"/journey/{me['student_id']}").status_code == 200


def test_no_demo_accounts_but_own_admin(store):
    c = start(store)
    assert "admin123" not in c.get("/login").text
    assert c.post("/login", data={"email": "admin@touchdown.test", "password": "admin123"}).status_code == 400
    assert c.post("/login", data={"email": "boss@example.com", "password": "long-secret"}).status_code == 200
    assert len([u for u in start(store).app.state.conn.execute("SELECT * FROM users")]) == 1


def test_deletes_reach_firestore(store):
    c = start(store)
    with db.tx(c.conn):
        c.conn.execute("DELETE FROM universities WHERE id = (SELECT id FROM universities WHERE id NOT IN"
                       " (SELECT university_id FROM students) LIMIT 1)")
        c.conn.execute("DELETE FROM questions WHERE id = 8")   # its ticket goes with it
    for t in ("questions", "tickets", "universities", "rules"):
        assert len(store.data[t]) == db.scalar(c.conn, f"SELECT COUNT(*) FROM {t}"), t
    assert "8" not in store.data["questions"]


def test_nothing_is_kept_when_firestore_fails(store):
    c = start(store, raise_server_exceptions=False)
    store.down = True
    assert sign_up(c).status_code == 500
    assert db.scalar(c.conn, "SELECT COUNT(*) FROM students WHERE name = 'Meera'") == 0
    store.down = False
    assert sign_up(c).status_code == 303


def test_outdated_instance_never_overwrites(store):
    old, new = start(store, raise_server_exceptions=False), start(store)
    assert sign_up(new, "first@example.com").status_code == 303
    assert sign_up(old, "second@example.com").status_code == 500    # id clash: refused, then reloaded
    assert sign_up(old, "second@example.com").status_code == 303
    assert {"first@example.com", "second@example.com"} <= {u["email"] for u in store.data["users"].values()}


@pytest.mark.parametrize("value", ["", "~/touchdown-firebase-key.json", "{}"])
def test_wrong_key_gives_a_clear_message(monkeypatch, value):
    from app.cloud import firestore_client
    monkeypatch.setenv("FIREBASE_KEY", value)
    with pytest.raises(SystemExit, match="FIREBASE_KEY"):
        firestore_client()

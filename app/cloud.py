"""Keeps the data in Firestore when the app is hosted (TOUCHDOWN_STORE=firestore).

A free hosting container loses its disk on every restart, so there the SQLite database is only an in-memory working
copy. It is filled from Firestore on start, and every db.tx() writes its changed rows to Firestore *before* it
commits: if Firestore refuses, the change is rolled back and the user sees an error instead of losing data later.
Each table is a collection and each row is a document whose id is the primary key.

This is only correct with ONE running instance (Render's free plan never runs more).
"""
import json
import os

from google.api_core.exceptions import AlreadyExists

KEYS = {"universities": "id", "rules": "id", "students": "id", "student_tasks": "id", "faqs": "id", "questions": "id",
        "tickets": "id", "survey_students": "id", "survey_institutions": "id", "users": "id", "sessions": "token_hash"}
BATCH = 400   # Firestore's limit has long been 500 writes per batch


class FirestoreMirror:
    def __init__(self, client, more_keys=None):
        self.client = client
        self.keys = {**KEYS, **(more_keys or {})}     # add-ons bring their own tables
        self.state = client.collection("meta").document("state")

    def load(self, conn) -> bool:
        """Replace the working copy with what is in Firestore. False when Firestore has never been filled."""
        if not self.state.get().exists:
            return False
        data = {t: [d.to_dict() for d in self.client.collection(t).stream()] for t in self.keys}
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            for table, docs in data.items():
                known = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
                conn.execute(f"DELETE FROM {table}")
                for d in docs:
                    cols = [c for c in known if c in d]
                    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 [d[c] for c in cols])
            conn.execute("DROP TABLE IF EXISTS temp.changes")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
        return True

    def upload_all(self, conn) -> None:
        """First start: copy everything up. The marker goes last, so an interrupted upload is simply redone."""
        ops = [("set", t, r[k], dict(r)) for t, k in self.keys.items() for r in conn.execute(f"SELECT * FROM {t}")]
        self._write(ops)
        self.state.set({"seeded": True})

    def attach(self, conn) -> None:
        """From now on, record every changed row (also ones changed by ON DELETE rules)."""
        conn.execute("CREATE TEMP TABLE changes (seq INTEGER PRIMARY KEY, tbl TEXT, key, op TEXT)")
        for t, k in self.keys.items():
            for op, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
                conn.execute(f"CREATE TEMP TRIGGER IF NOT EXISTS ch_{t}_{op} AFTER {op} ON main.{t} BEGIN "
                             f"INSERT INTO changes (tbl, key, op) VALUES ('{t}', {row}.{k}, '{op}'); END")
        conn.commit()
        conn.mirror = self

    def flush(self, conn) -> None:
        """Called by db.tx just before the commit."""
        first = {}
        for c in conn.execute("SELECT tbl, key, op FROM changes ORDER BY seq"):
            first.setdefault((c["tbl"], c["key"]), c["op"])
        ops = []
        for (t, key), op in first.items():
            row = conn.execute(f"SELECT * FROM {t} WHERE {self.keys[t]} = ?", (key,)).fetchone()
            if row is None:
                ops.append(("delete", t, key, None))
            else:
                # create() fails if the id is taken, so an out-of-date copy can never overwrite someone's row
                ops.append(("create" if op == "INSERT" else "set", t, key, dict(row)))
        self._write(ops)
        conn.execute("DELETE FROM changes")

    def recover(self, conn, error) -> None:
        """After a rollback: an id clash means this copy is out of date (e.g. during a deploy), so read it again."""
        if isinstance(error, AlreadyExists):
            conn.mirror = None
            self.load(conn)
            self.attach(conn)

    def _write(self, ops) -> None:
        for i in range(0, len(ops), BATCH):
            batch = self.client.batch()
            for op, table, key, data in ops[i:i + BATCH]:
                ref = self.client.collection(table).document(str(key))
                batch.delete(ref) if op == "delete" else getattr(batch, op)(ref, data)
            batch.commit()


def firestore_client():
    """FIREBASE_KEY holds the contents of the service account key made by setup_firebase.sh."""
    from google.cloud import firestore
    try:
        key = json.loads(os.environ.get("FIREBASE_KEY", ""))
        ok = isinstance(key, dict) and "private_key" in key
    except ValueError:
        ok = False
    if not ok:   # never print the value: it may be a damaged but real key
        raise SystemExit("FIREBASE_KEY is empty or not the key file's content. It must start with { and end with }. "
                         "Copy it with: pbcopy < ~/touchdown-firebase-key.json")
    return firestore.Client.from_service_account_info(key)

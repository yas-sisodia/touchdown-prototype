"""Optional add-on: students rate Touchdown and say what to improve. Off with TOUCHDOWN_REVIEWS=0.

One review per student account. The average counts every review that was sent in, also ones an admin does not publish,
so it cannot be made to look better. The "what should we improve" part is only shown to staff.
"""
import os
from collections import Counter

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    stars INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    text TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',          -- what to improve: a key of TOPICS
    improve TEXT NOT NULL DEFAULT '',        -- private, for the team
    anonymous INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',      -- new | published | hidden
    reply TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
KEYS = {"reviews": "id"}
TOPICS = {"answers": "Answers to my questions", "timeline": "My timeline and deadlines", "counsellors": "Help from counsellors",
          "design": "Design and ease of use", "universities": "More universities", "other": "Something else"}


def enabled() -> bool:
    return os.environ.get("TOUCHDOWN_REVIEWS", "1").strip() != "0"


def summary(conn) -> dict:
    stars = [r["stars"] for r in db.rows(conn, "SELECT stars FROM reviews")]
    return {"n": len(stars), "average": round(sum(stars) / len(stars), 1) if stars else None,
            "counts": [(s, stars.count(s)) for s in range(5, 0, -1)]}


def published(conn, limit: int = 50) -> list[dict]:
    out = db.rows(conn, """SELECT r.id, r.stars, r.text, r.reply, r.created_at, r.anonymous, u.name, un.name AS university
                           FROM reviews r JOIN users u ON u.id = r.user_id LEFT JOIN students s ON s.id = u.student_id
                           LEFT JOIN universities un ON un.id = s.university_id
                           WHERE r.status = 'published' AND r.text != '' ORDER BY r.created_at DESC, r.id DESC LIMIT ?""", (limit,))
    for r in out:       # first name only, or none
        r["name"] = "A student" if r.pop("anonymous") else (r["name"].split() or ["A student"])[0]
    return out


def routes(app, conn, page, require, current_user):
    back = lambda note: RedirectResponse(f"/reviews?note={note}", status_code=303)

    @app.get("/reviews", response_class=HTMLResponse)
    def reviews_page(request: Request, note: str = ""):
        user = current_user(request)
        mine, everything, topics = None, [], []
        if user and user["role"] == "student":
            mine = db.one(conn, "SELECT * FROM reviews WHERE user_id = ?", (user["id"],))
        elif user and user["role"] == "admin":
            everything = db.rows(conn, """SELECT r.*, u.name, u.email FROM reviews r JOIN users u ON u.id = r.user_id
                                          ORDER BY r.status != 'new', r.id DESC""")
            topics = Counter(r["topic"] for r in everything if r["topic"]).most_common()
        return page(request, "reviews.html", "reviews", total=summary(conn), reviews=published(conn), mine=mine,
                    everything=everything, topics=topics, TOPICS=TOPICS, note=note)

    @app.post("/reviews")
    def save_review(request: Request, stars: int = Form(...), text: str = Form(""), topic: str = Form(""),
                    improve: str = Form(""), anonymous: str | None = Form(None)):
        user = require(request, "student")
        if not 1 <= stars <= 5 or topic and topic not in TOPICS:
            raise HTTPException(400, "Pick 1 to 5 stars")
        values = (stars, text.strip()[:1000], topic, improve.strip()[:1000], int(bool(anonymous)))
        with db.tx(conn):       # a changed review is checked again before it is shown
            if db.scalar(conn, "SELECT id FROM reviews WHERE user_id = ?", (user["id"],)):
                conn.execute("UPDATE reviews SET stars = ?, text = ?, topic = ?, improve = ?, anonymous = ?, status = 'new',"
                             " reply = '', created_at = datetime('now') WHERE user_id = ?", (*values, user["id"]))
            else:
                conn.execute("INSERT INTO reviews (stars, text, topic, improve, anonymous, user_id) VALUES (?,?,?,?,?,?)",
                             (*values, user["id"]))
        return back("saved")

    @app.post("/reviews/delete")
    def delete_review(request: Request):
        user = require(request, "student")
        with db.tx(conn):
            conn.execute("DELETE FROM reviews WHERE user_id = ?", (user["id"],))
        return back("deleted")

    @app.post("/admin/reviews/{rid}")
    def moderate(request: Request, rid: int, status: str = Form(...), reply: str = Form("")):
        require(request, "admin")
        if status not in ("published", "hidden") or not db.scalar(conn, "SELECT id FROM reviews WHERE id = ?", (rid,)):
            raise HTTPException(404)
        with db.tx(conn):
            conn.execute("UPDATE reviews SET status = ?, reply = ? WHERE id = ?", (status, reply.strip()[:1000], rid))
        return back("moderated")

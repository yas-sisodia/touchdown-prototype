"""The counsellors' list of student questions: find, answer, correct, delete, restore.

Deleting moves a question to the bin. The student keeps an answer that was already given; only "delete forever" removes it
for everyone.
"""
from urllib.parse import urlencode

from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import auth, db, faq_engine, insights

TABS = {"open": ("Open", "t.status = 'open' AND t.deleted_at IS NULL"),
        "solved": ("Solved", "t.status = 'answered' AND t.deleted_at IS NULL"),
        "bin": ("Bin", "t.deleted_at IS NOT NULL")}
DONE = {"answered": "The answer was sent. The student sees it under \"Questions I asked\".",
        "faq": "The answer was sent and added to the FAQ, so the assistant can use it for the next student.",
        "short": "The answer was sent. It was not added to the FAQ, because it is too short to help other students.",
        "changed": "The answer was changed. The student sees the new one.",
        "reopen": "The question is open again. The student keeps seeing that it is waiting for an answer."}
NUMBER = {"delete": "moved to the bin. You can restore from there.", "restore": "restored.", "purge": "deleted forever."}


def routes(app, conn, page, require, website, assistant):
    def back(show: str, q: str = "", **more):
        args = {"show": show if show in TABS else "open", **({"q": q} if q else {}), **more}
        return RedirectResponse(f"/admin?{urlencode(args)}#tickets", status_code=303)

    @app.get("/admin", response_class=HTMLResponse)
    def admin(request: Request, show: str = "open", q: str = "", done: str = "", n: int = 0):
        require(request, *auth.STAFF)
        show, q = show if show in TABS else "open", q.strip()[:100]
        source = """FROM tickets t JOIN questions q ON q.id = t.question_id
                    LEFT JOIN users us ON us.id = t.answered_by
                    LEFT JOIN students s ON s.id = q.student_id
                    LEFT JOIN universities u ON u.id = COALESCE(q.university_id, s.university_id)"""
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        find = """ AND (q.text LIKE :q ESCAPE '\\' OR COALESCE(t.answer, '') LIKE :q ESCAPE '\\'
                        OR COALESCE(s.name, '') LIKE :q ESCAPE '\\' OR COALESCE(u.name, '') LIKE :q ESCAPE '\\')"""
        tabs = [(key, name, db.scalar(conn, f"SELECT COUNT(*) {source} WHERE {where}{find}", {"q": like}))
                for key, (name, where) in TABS.items()]
        order = {"open": "t.id", "solved": "t.answered_at DESC, t.id DESC", "bin": "t.deleted_at DESC, t.id DESC"}[show]
        tickets = db.rows(conn, f"""SELECT t.*, q.text, q.score, q.created_at AS asked_at, s.name AS student,
                                           u.name AS university, us.name AS answered_by_name,
                                           CAST(julianday('now') - julianday(q.created_at) AS INTEGER) AS days
                                    {source} WHERE {TABS[show][1]}{find} ORDER BY {order} LIMIT 200""", {"q": like})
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
        message = DONE.get(done) or (f"{n} {'question was' if n == 1 else 'questions were'} {NUMBER[done]}" if done in NUMBER else "")
        return page(request, "admin.html", "admin", stats=insights.usage(conn), tickets=tickets, tabs=tabs, show=show, q=q,
                    message=message, can_search=assistant is not None, recent=recent, students=students,
                    universities=db.rows(conn, "SELECT * FROM universities ORDER BY name"))

    @app.post("/admin/queries")
    def change_many(request: Request, action: str = Form(...), ids: list[int] = Form([]), show: str = Form("open"), q: str = Form("")):
        """action: delete, restore, purge (for the ticked ids), the same with ":12" for one question, or all-solved."""
        require(request, *auth.STAFF)
        action, _, one = action.partition(":")
        if one:
            if not one.isdigit():
                raise HTTPException(400)
            ids = [int(one)]
        with db.tx(conn):
            if action == "all-solved":
                action = "delete"
                ids = [t["id"] for t in db.rows(conn, "SELECT id FROM tickets WHERE status = 'answered' AND deleted_at IS NULL")]
            if action not in NUMBER:
                raise HTTPException(400, "Unknown action")
            n = 0
            for tid in set(ids):
                if action == "delete":
                    n += conn.execute("UPDATE tickets SET deleted_at = datetime('now') WHERE id = ? AND deleted_at IS NULL", (tid,)).rowcount
                elif action == "restore":
                    n += conn.execute("UPDATE tickets SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL", (tid,)).rowcount
                else:       # only from the bin; the ticket goes with its question
                    n += conn.execute("DELETE FROM questions WHERE id = (SELECT question_id FROM tickets WHERE id = ?"
                                      " AND deleted_at IS NOT NULL)", (tid,)).rowcount
        return back(show, q, **({"done": action, "n": n} if n else {}))

    @app.post("/admin/tickets/{tid}")
    def answer_ticket(request: Request, tid: int, answer: str = Form(...), add_to_faq: str | None = Form(None),
                      tags: str = Form(""), university_id: str = Form(""), show: str = Form("open"), q: str = Form("")):
        """The first answer, or a correction of it. A correction also corrects the FAQ entry that came from the old answer."""
        user = require(request, *auth.STAFF)
        answer = answer.strip()
        if not answer:
            raise HTTPException(400, "The answer is empty")
        with db.tx(conn):
            t = db.one(conn, "SELECT t.*, q.text FROM tickets t JOIN questions q ON q.id = t.question_id WHERE t.id = ?", (tid,))
            if t is None:
                raise HTTPException(404)
            conn.execute("UPDATE tickets SET status = 'answered', answer = ?, answered_at = datetime('now'),"
                         " answered_by = ?, deleted_at = NULL WHERE id = ?", (answer, user["id"], tid))
            entry = db.scalar(conn, "SELECT id FROM faqs WHERE source = 'counsellor' AND question = ? AND answer = ?",
                              (t["text"], t["answer"])) if t["answer"] else None
            done = "changed" if t["status"] == "answered" else "answered"
            if entry:
                conn.execute("UPDATE faqs SET answer = ? WHERE id = ?", (answer, entry))
            elif add_to_faq and faq_engine.real_answer(answer):
                conn.execute("INSERT INTO faqs (university_id, question, answer, tags, source) VALUES (?,?,?,?, 'counsellor')",
                             (int(university_id) if university_id else None, t["text"], answer, tags))
                done = "faq"
            elif add_to_faq:
                done = "short"
        return back(show, q, done=done)

    @app.post("/admin/tickets/{tid}/reopen")
    def reopen(request: Request, tid: int):
        """Back to open; the old answer stays in the text field until a new one is sent."""
        require(request, *auth.STAFF)
        with db.tx(conn):
            if not conn.execute("UPDATE tickets SET status = 'open', deleted_at = NULL WHERE id = ?", (tid,)).rowcount:
                raise HTTPException(404)
        return back("open", done="reopen")

    @app.get("/api/tickets/{tid}/sources")
    def sources(request: Request, tid: int):
        """The closest texts on the university's website and in the FAQ. Searched on this server, nothing goes to the AI."""
        require(request, *auth.STAFF)
        t = db.one(conn, """SELECT q.text, COALESCE(q.university_id, s.university_id) AS uni FROM tickets t
                            JOIN questions q ON q.id = t.question_id LEFT JOIN students s ON s.id = q.student_id WHERE t.id = ?""", (tid,))
        if t is None or not assistant:
            raise HTTPException(404)
        found, _ = assistant.search(t["text"], t["uni"], 3)
        return {"sources": [{"heading": d["heading"], "path": d["path"], "url": d["url"], "text": d["text"][:900]} for d in found]}

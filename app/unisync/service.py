"""Keeps a copy of each university's website text up to date, answers from it, and the admin pages for it.

How a question is answered (see faq_engine.ask):
    1. FAQ entry written by a counsellor or for this university, or one that asks the same question
    2. the university's own website, when a section clearly answers it
    3. a general FAQ entry
    4. a counsellor
Students can also send a website answer on to a counsellor with one click.
"""
import hashlib
import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from html import unescape
from urllib.parse import urlencode, urljoin, urlsplit

import httpx
from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import auth, db, faq_engine
from . import fetch, match

log = logging.getLogger("uvicorn.error")

EVERY = timedelta(hours=24)
RETRY = timedelta(hours=1)      # after a failed visit
TOO_OLD = timedelta(days=14)    # no successful visit for this long: stop answering from the copy
POLL_SECONDS = 60
SUGGESTIONS_PER_DAY = 10        # universities that students may add, all together
EXAMPLE = {"name": "Aalen University (HS Aalen)", "city": "Aalen", "url": "https://www.hs-aalen.de/",
           # lectures: "mid-March" and "beginning of October" according to its website
           "winter_start": "10-01", "summer_start": "03-15"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS uni_sites (
    id INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL UNIQUE REFERENCES universities(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    last_try TEXT,                   -- UTC, ISO
    last_ok TEXT,
    error TEXT,
    changes TEXT NOT NULL DEFAULT '{}',   -- JSON: what the last visit that changed anything found
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    suggested INTEGER NOT NULL DEFAULT 0  -- 1: added by a student at sign-up, other students cannot pick it until an admin agrees
);
CREATE TABLE IF NOT EXISTS uni_pages (
    id INTEGER PRIMARY KEY,
    site_id INTEGER NOT NULL REFERENCES uni_sites(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    digest TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    sections TEXT NOT NULL           -- JSON: [{heading, context, text}]
);
-- What the student was shown, kept as it was: the website may change later.
CREATE TABLE IF NOT EXISTS uni_answers (
    question_id INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    answer TEXT NOT NULL             -- JSON, see Service.lookup
);
"""
KEYS = {"uni_sites": "id", "uni_pages": "id", "uni_answers": "question_id"}

MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november "
                                     "december".split(), 1)}
MONTHS |= {"januar": 1, "februar": 2, "märz": 3, "mai": 5, "juni": 6, "juli": 7, "oktober": 10, "dezember": 12}


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def age(iso: str | None) -> timedelta:
    return now() - datetime.fromisoformat(iso) if iso else timedelta.max


def dates_in(text: str) -> list[date]:
    """Every full date (day, month and year) that the text names."""
    found = []
    for d, m, y in re.findall(r"\b(\d{1,2})\.?\s+([A-Za-zä]+)\s+(20\d\d)\b", text):
        found.append((y, MONTHS.get(m.lower()), d))
    for m, d, y in re.findall(r"\b([A-Za-zä]+)\s+(\d{1,2}),?\s+(20\d\d)\b", text):
        found.append((y, MONTHS.get(m.lower()), d))
    found += [(y, m, d) for d, m, y in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)\b", text)]
    dates = []
    for y, m, d in found:
        try:
            dates.append(date(int(y), int(m or 0), int(d)))
        except ValueError:
            continue
    return dates


def all_dates_passed(text: str, today: date | None = None) -> bool:
    """True when the text names full dates and every one of them is over."""
    dates = dates_in(text)
    return bool(dates) and max(dates) < (today or date.today())


def find_city(html: str) -> str:
    """The town in the postal address ("73430 Aalen") that the page shows most often."""
    text = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)))
    found = re.findall(r"\b\d{5}\s+([A-ZÄÖÜ][a-zäöüß]{2,}(?:[ -](?:am|an der|im|in der)?[ -]?[A-ZÄÖÜ][a-zäöüß]{2,})?)", text)
    towns = [re.split(r"\s+(?:Germany|Deutschland|Tel|Telefon|Phone|Fax|Mail|Contact|Kontakt)\b", t)[0] for t in found]
    return max(set(towns), key=towns.count) if towns else ""


def valid_day(mmdd: str) -> bool:
    try:
        return bool(re.fullmatch(r"\d\d-\d\d", mmdd)) and bool(date(2027, int(mmdd[:2]), int(mmdd[3:])))
    except ValueError:
        return False


class Service:
    def __init__(self, conn, new_site=fetch.Site):
        self.conn, self.new_site = conn, new_site
        if "suggested" not in {r[1] for r in conn.execute("PRAGMA table_info(uni_sites)")}:      # an older database
            conn.execute("ALTER TABLE uni_sites ADD COLUMN suggested INTEGER NOT NULL DEFAULT 0")
            conn.commit()
        self.stop, self.wake = threading.Event(), threading.Event()
        self.running = None             # id of the site being read now
        self.wanted = set()             # sites an admin asked to read now
        self.indexes = {}               # university id -> (version, SiteIndex)
        self.tried = {}                 # site id -> when, also when the database could not be written
        self.thread = None
        self.after = None               # called after every round of the scheduler (the AI add-on makes its vectors)

    # ---------- schedule ----------
    def start(self):
        self.stop.clear()
        self.thread = threading.Thread(target=self._loop, name="unisync", daemon=True)
        self.thread.start()

    def shut_down(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=3)

    def _loop(self):
        """Times are kept in the database, so a server that was asleep or off catches up when it starts."""
        self.stop.wait(3)               # let the server answer its first visitors
        while not self.stop.is_set():
            try:
                for site_id in self.due():
                    if self.stop.is_set():
                        return
                    self.sync(site_id)
                if self.after:
                    self.after()
            except Exception:
                log.exception("unisync: unexpected error, trying again later")
            self.wake.wait(POLL_SECONDS)
            self.wake.clear()

    def due(self) -> list[int]:
        out = list(self.wanted)
        for s in db.rows(self.conn, "SELECT * FROM uni_sites WHERE paused = 0 ORDER BY last_try"):
            if time.monotonic() - self.tried.get(s["id"], -1e9) < RETRY.total_seconds():
                continue
            if s["id"] not in out and age(s["last_try"]) >= (RETRY if s["error"] else EVERY):
                out.append(s["id"])
        return out

    def request(self, site_id: int):
        self.wanted.add(site_id)
        self.wake.set()

    # ---------- one visit ----------
    def sync(self, site_id: int) -> str | None:
        """Reads the website and stores what changed. Returns the problem, if any; the old copy then stays in use."""
        self.running, error = site_id, None
        self.wanted.discard(site_id)
        self.tried[site_id] = time.monotonic()
        site = db.one(self.conn, "SELECT * FROM uni_sites WHERE id = ?", (site_id,))
        if site is None:
            self.running = None
            return None
        try:
            pages, kept = self._read(site)
            if self.stop.is_set():
                return None
            self._store(site, pages, kept)
        except fetch.SiteError as e:
            error = str(e)
        except httpx.HTTPError as e:
            error = f"The website did not respond ({type(e).__name__})."
        except Exception as e:
            log.exception("unisync: reading %s failed", site["url"])
            error = f"Reading the website failed ({type(e).__name__})."
        finally:
            self.running = None
        if error:
            log.warning("unisync: %s: %s", site["url"], error)
            with db.tx(self.conn):
                self.conn.execute("UPDATE uni_sites SET last_try = ?, error = ? WHERE id = ?",
                                  (now().isoformat(), error, site_id))
        return error

    def _read(self, site) -> tuple[dict, set]:
        """({address: (title, sections)}, addresses that failed for now and keep their old copy)"""
        visit = self.new_site(site["url"])
        pages, kept, texts = {}, set(), set()
        try:
            for url in visit.discover():
                if self.stop.is_set():
                    break
                try:
                    status, final, kind, html = visit.get(url)
                except (httpx.HTTPError, fetch.SiteError):
                    kept.add(url)
                    continue
                if status == 429 or status >= 500:
                    kept.add(url)
                elif status == 200 and kind in ("text/html", "application/xhtml+xml") and final not in pages:
                    title, sections = fetch.read_page(html)
                    title = fetch.programme_title(final, title)
                    # boxes repeated on every page ("Contact") are kept once
                    sections = [s for s in sections if (s["heading"], s["text"]) not in texts]
                    texts |= {(s["heading"], s["text"]) for s in sections}
                    if sections:
                        pages[final] = (title or final, sections)
        finally:
            visit.close()
        return pages, kept

    def _store(self, site, pages: dict, kept: set):
        old = {p["url"]: p for p in db.rows(self.conn, "SELECT * FROM uni_pages WHERE site_id = ?", (site["id"],))}
        if not pages:
            raise fetch.SiteError("No readable pages for students were found on this website.")
        if len(pages) + len(kept & set(old)) < len(old) / 2:
            raise fetch.SiteError("More than half of the known pages were missing, so the old copy was kept.")
        stamp = now().isoformat()
        new, changed = [], []
        gone = [u for u in old if u not in pages and u not in kept]
        with db.tx(self.conn):
            if db.scalar(self.conn, "SELECT id FROM uni_sites WHERE id = ?", (site["id"],)) is None:
                return                  # removed by an admin while we were reading
            for url, (title, sections) in pages.items():
                body = json.dumps(sections, ensure_ascii=False)
                digest = hashlib.sha256((title + body).encode()).hexdigest()
                if url not in old:
                    new.append(title)
                    self.conn.execute("INSERT INTO uni_pages (site_id, url, title, digest, changed_at, sections)"
                                      " VALUES (?,?,?,?,?,?)", (site["id"], url, title, digest, stamp, body))
                elif old[url]["digest"] != digest:       # unchanged pages cost no Firestore write
                    changed.append(title)
                    self.conn.execute("UPDATE uni_pages SET title = ?, digest = ?, changed_at = ?, sections = ? WHERE id = ?",
                                      (title, digest, stamp, body, old[url]["id"]))
            for url in gone:
                self.conn.execute("DELETE FROM uni_pages WHERE id = ?", (old[url]["id"],))
            changes = site["changes"]
            if new or changed or gone:
                changes = json.dumps({"at": stamp, "new": len(new), "changed": changed[:20],
                                      "gone": [old[u]["title"] for u in gone][:20]}, ensure_ascii=False)
            self.conn.execute("UPDATE uni_sites SET last_try = ?, last_ok = ?, error = NULL, changes = ? WHERE id = ?",
                              (stamp, stamp, changes, site["id"]))
        self.indexes.pop(site["university_id"], None)
        log.info("unisync: %s read, %d pages (%d new, %d changed, %d gone)", site["url"], len(pages), len(new),
                 len(changed), len(gone))

    # ---------- answering ----------
    def index(self, university_id: int):
        site = db.one(self.conn, """SELECT s.*, u.name AS university FROM uni_sites s
                                    JOIN universities u ON u.id = s.university_id WHERE s.university_id = ?""",
                      (university_id,))
        if site is None or site["paused"] or age(site["last_ok"]) > TOO_OLD:
            return None, None
        version = (site["id"], site["last_ok"])
        cached = self.indexes.get(university_id)
        if cached is None or cached[0] != version:
            sections = [{**s, "url": p["url"], "title": p["title"]}
                        for p in db.rows(self.conn, "SELECT * FROM uni_pages WHERE site_id = ? ORDER BY id", (site["id"],))
                        for s in json.loads(p["sections"])]
            cached = (version, match.SiteIndex(sections, f"{site['university']} {fetch.base_host(site['url']).split('.')[0]}"))
            self.indexes[university_id] = cached
        return site, cached[1]

    def lookup(self, text: str, university_id: int | None) -> dict | None:
        """What the university's website says about the question, or None."""
        site, index = self.index(university_id) if university_id else (None, None)
        found = index.answer(text) if index else None
        if not found:
            return None
        sections = [{"heading": s["heading"], "url": s["url"],
                     "path": " › ".join(dict.fromkeys(x for x in [s["title"], *s["context"].split(" > ")] if x != s["heading"] and x)),
                     "text": match.excerpt(s["text"], text, s["heading"])} for s in found["sections"]]
        return {"university": site["university"], "checked": site["last_ok"][:10], "score": found["score"],
                "passed": all_dates_passed("\n".join(s["text"] for s in sections)), "sections": sections}

    @staticmethod
    def faq_is_better(text: str, faq: dict | None) -> bool:
        """Written by a counsellor, written for this university, or asking the same question."""
        return bool(faq) and (faq["source"] == "counsellor" or bool(faq["university_id"]) or Service.same_question(text, faq))

    @staticmethod
    def same_question(text: str, faq: dict) -> bool:
        a, b = set(faq_engine.tokens(text)), set(faq_engine.tokens(faq["question"]))
        return len(a & b) >= 0.75 * len(a | b)

    judges_topic = False        # see scope.py

    def answer(self, text: str, university_id: int | None, faq: dict | None, student_id: int | None = None,
               may_ask: bool = False) -> dict | None:
        """Called by faq_engine.ask. faq is the entry it would answer with; None is returned when that one is better."""
        if self.faq_is_better(text, faq):
            return None
        try:
            return self.lookup(text, university_id)
        except Exception:
            log.exception("unisync: lookup failed")     # this add-on must never stop a question from being handled
            return None

    def record(self, question_id: int, found: dict):
        """Inside the transaction that stores the question."""
        self.conn.execute("INSERT INTO uni_answers (question_id, answer) VALUES (?,?)",
                          (question_id, json.dumps(found, ensure_ascii=False)))

    def decorate(self, questions: list[dict]) -> list[dict]:
        for q in questions:
            a = db.scalar(self.conn, "SELECT answer FROM uni_answers WHERE question_id = ?", (q["id"],))
            q["website"] = json.loads(a) if a else None
        return questions

    # ---------- adding a university ----------
    def add(self, name: str, website: str, city: str = "", winter: str = "10-01", summer: str = "04-01",
            visit: bool = True, suggested: bool = False) -> int:
        """Adds the university (or finds it by name) and its website; the scheduler then reads it."""
        name, city, url = " ".join(name.split()), city.strip(), fetch.normalise_url(website)
        if not name:
            raise fetch.SiteError("Enter the university's name.")
        if not valid_day(winter) or not valid_day(summer):
            raise fetch.SiteError("Enter the semester starts as month-day, for example 10-01.")
        for s in db.rows(self.conn, """SELECT s.url, u.name FROM uni_sites s
                                       JOIN universities u ON u.id = s.university_id"""):
            if fetch.base_host(s["url"]) == fetch.base_host(url):
                raise fetch.SiteError(f"This website is already used for {s['name']}.")
        uni = next((u for u in db.rows(self.conn, "SELECT * FROM universities") if u["name"].lower() == name.lower()), None)
        if uni and db.scalar(self.conn, "SELECT id FROM uni_sites WHERE university_id = ?", (uni["id"],)):
            raise fetch.SiteError(f"{uni['name']} already has a website. Remove that one first.")
        if visit:                       # find typing mistakes now, not in tonight's log
            url, city = self._first_visit(url, city or (uni or {}).get("city", ""))
        with db.tx(self.conn):
            uid = uni["id"] if uni else self.conn.execute(
                "INSERT INTO universities (name, city, winter_start, summer_start, notes) VALUES (?,?,?,?,?)",
                (name, city, winter, summer, "Answers come from " + fetch.base_host(url))).lastrowid
            sid = self.conn.execute("INSERT INTO uni_sites (university_id, url, suggested) VALUES (?,?,?)",
                                    (uid, url, int(suggested))).lastrowid
        self.request(sid)
        return sid

    def find_or_add(self, name: str, website: str, city: str = "", suggested: bool = True) -> int:
        """For the sign-up and student forms: the university's id. One that is already here is used as it is, never changed."""
        name, url = " ".join(name.split())[:150], fetch.normalise_url(website)
        if len(re.findall(r"[^\W\d_]", name)) < 3:
            raise fetch.SiteError("Enter the full name of your university.")
        for s in db.rows(self.conn, "SELECT university_id, url FROM uni_sites"):
            if fetch.base_host(s["url"]) == fetch.base_host(url):
                return s["university_id"]
        for u in db.rows(self.conn, "SELECT id, name FROM universities"):
            if u["name"].lower() == name.lower():
                if suggested:
                    return u["id"]
                break
        if suggested and db.scalar(self.conn, "SELECT COUNT(*) FROM uni_sites WHERE suggested = 1"
                                              " AND created_at > datetime('now', '-1 day')") >= SUGGESTIONS_PER_DAY:
            raise fetch.SiteError("Many universities were added today, so no more can be added right now. Please try again tomorrow.")
        sid = self.add(name, website, city[:80], suggested=suggested)
        return db.scalar(self.conn, "SELECT university_id FROM uni_sites WHERE id = ?", (sid,))

    def choices(self, own: int | None = None) -> list[dict]:
        """The universities for the drop-down lists: those with a website, and the student's own if they suggested it.
        All of them when no website is connected."""
        out = db.rows(self.conn, """SELECT u.*, s.suggested FROM universities u JOIN uni_sites s ON s.university_id = u.id
                                    WHERE s.suggested = 0 OR u.id = ? ORDER BY u.name""", (own,))
        return out or db.rows(self.conn, "SELECT * FROM universities ORDER BY name")

    def _first_visit(self, url: str, city: str) -> tuple[str, str]:
        site = self.new_site(url)
        try:
            status, final, _, html = site.get(url)
            if status != 200:
                raise fetch.SiteError(f"The website answered with error {status}. Check the address.")
            if not city:
                city = find_city(html)
            if not city:
                legal = next((u for u in fetch.read_links(html, final) if site.same_site(u)
                              and re.search(r"impress?um|imprint|legal", urlsplit(u).path, re.I)), None)
                city = find_city(site.get(legal)[3]) if legal else ""
        except httpx.HTTPError as e:
            raise fetch.SiteError(f"The website did not respond ({type(e).__name__}). Check the address.")
        finally:
            site.close()
        if not city:
            raise fetch.SiteError("The city could not be found on the website. Please fill it in.")
        return final, city

    def add_example(self):
        """HS Aalen, once: not again after an admin removed it."""
        if not db.scalar(self.conn, "SELECT COUNT(*) FROM uni_sites") and not db.scalar(
                self.conn, "SELECT COUNT(*) FROM universities WHERE name = ?", (EXAMPLE["name"],)):
            self.add(EXAMPLE["name"], EXAMPLE["url"], EXAMPLE["city"], EXAMPLE["winter_start"], EXAMPLE["summer_start"],
                     visit=False)


def routes(app, service: Service, page, require, assistant=None):
    """The admin pages, and the student's "ask a counsellor instead" button."""
    conn = service.conn
    back = lambda **q: RedirectResponse("/admin/websites" + (f"?{urlencode(q)}" if q else ""), status_code=303)

    def sites(where="", params=()):
        out = db.rows(conn, f"""SELECT s.*, u.name, u.city, COUNT(p.id) AS pages FROM uni_sites s
                                JOIN universities u ON u.id = s.university_id LEFT JOIN uni_pages p ON p.site_id = s.id
                                {where} GROUP BY s.id ORDER BY u.name""", params)
        for s in out:
            s["busy"] = service.running == s["id"] or s["id"] in service.wanted
            s["changes"] = json.loads(s["changes"])
            s["old"] = bool(s["last_ok"]) and age(s["last_ok"]) > TOO_OLD
            s["next"] = None if s["paused"] or not s["last_try"] else (
                datetime.fromisoformat(s["last_try"]) + (RETRY if s["error"] else EVERY)).isoformat()
        return out

    def one_site(sid: int) -> dict:
        found = sites("WHERE s.id = ?", (sid,))
        if not found:
            raise HTTPException(404)
        return found[0]

    @app.get("/admin/websites", response_class=HTMLResponse)
    def websites(request: Request, error: str = "", ok: str = "", name: str = "", website: str = ""):
        require(request, "admin")
        return page(request, "websites.html", "websites", sites=sites(), error=error, ok=ok, form={"name": name, "website": website},
                    assistant=assistant, answered=db.scalar(conn, "SELECT COUNT(*) FROM uni_answers"), hours=int(EVERY.total_seconds() // 3600))

    @app.post("/admin/websites")
    def add_website(request: Request, name: str = Form(...), website: str = Form(...), city: str = Form(""),
                    winter_start: str = Form("10-01"), summer_start: str = Form("04-01")):
        require(request, "admin")
        try:
            service.add(name, website, city, winter_start, summer_start)
        except fetch.SiteError as e:
            return back(error=str(e), name=name, website=website)
        return back(ok=f"{name.strip()} was added. Its website is being read now; this takes a few minutes.")

    @app.get("/admin/websites/{sid}", response_class=HTMLResponse)
    def website_detail(request: Request, sid: int, q: str = ""):
        require(request, "admin")
        site = one_site(sid)
        pages = db.rows(conn, "SELECT * FROM uni_pages WHERE site_id = ? ORDER BY title", (sid,))
        for p in pages:
            p["sections"] = json.loads(p["sections"])
        q = q.strip()[:500]
        found, ai_note = None, ""
        if q and assistant:
            try:
                found = assistant.think(q, site["university_id"])
                if not found.get("answer"):
                    found, ai_note = None, found["reason"] + (f' Refused answer: "{found["draft"]}"' if found.get("draft") else "")
            except Exception as e:
                ai_note = f"The AI could not be used: {e} Result without AI:"
                found = service.lookup(q, site["university_id"])
        elif q:
            found = service.lookup(q, site["university_id"])
        return page(request, "website.html", "websites", site=site, pages=pages, q=q, found=found, ai_note=ai_note,
                    assistant=assistant)

    @app.post("/admin/websites/{sid}/update")
    def update_website(request: Request, sid: int):
        require(request, "admin")
        one_site(sid)
        service.request(sid)
        return back()

    @app.post("/admin/websites/{sid}/pause")
    def pause_website(request: Request, sid: int):
        require(request, "admin")
        with db.tx(conn):
            conn.execute("UPDATE uni_sites SET paused = 1 - paused WHERE id = ?", (one_site(sid)["id"],))
        return back()

    @app.post("/admin/websites/{sid}/confirm")
    def confirm_website(request: Request, sid: int):
        """A university that a student added: from now on every student can pick it."""
        require(request, "admin")
        site = one_site(sid)
        with db.tx(conn):
            conn.execute("UPDATE uni_sites SET suggested = 0 WHERE id = ?", (sid,))
        return back(ok=f"{site['name']} is now in the list for all students.")

    @app.post("/admin/websites/{sid}/remove")
    def remove_website(request: Request, sid: int):
        require(request, "admin")
        site = one_site(sid)
        with db.tx(conn):
            conn.execute("DELETE FROM uni_sites WHERE id = ?", (sid,))
        return back(ok=f"The website of {site['name']} is no longer used. The university and its students are still there.")

    @app.get("/api/websites/busy")
    def busy(request: Request):
        require(request, "admin")
        return {"busy": service.running is not None or bool(service.wanted)}

    @app.post("/api/questions/{qid}/escalate")
    def escalate(request: Request, qid: int):
        """A website answer did not help: hand the question to a counsellor after all."""
        user = require(request)
        q = db.one(conn, "SELECT * FROM questions WHERE id = ?", (qid,))
        if q is None or user["role"] == "student" and q["student_id"] != user["student_id"]:
            raise HTTPException(404)
        with db.tx(conn):
            tid = db.scalar(conn, "SELECT id FROM tickets WHERE question_id = ?", (qid,))
            if tid is None:
                if not db.scalar(conn, "SELECT question_id FROM uni_answers WHERE question_id = ?", (qid,)):
                    raise HTTPException(404)
                conn.execute("UPDATE questions SET auto_answered = 0 WHERE id = ?", (qid,))
                conn.execute("DELETE FROM uni_answers WHERE question_id = ?", (qid,))
                tid = conn.execute("INSERT INTO tickets (question_id) VALUES (?)", (qid,)).lastrowid
        return {"ticket_id": tid}

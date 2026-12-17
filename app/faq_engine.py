"""FAQ matching without an AI model: TF-IDF + cosine similarity, pure Python.

Why no LLM: the offer scopes a live AI agent out until internal university data exists.
This engine answers routine questions from a curated FAQ base and escalates the rest
to a human counsellor, which is exactly the 'automate repetitive queries' goal.
"""
import math
import re
from collections import Counter

from . import db, scope

STOP = set("""a an the and or of to in on for at by with from is are was be been do does did i my me we you your it
this that these those can could should would will how what when where which who why if as about into than then so
much many any there their them have has had am not no yes get got need want please""".split())

# Light synonym folding so 'insurance'/'krankenversicherung' etc. meet.
SYN = {"krankenversicherung": "insurance", "insure": "insurance", "insured": "insurance",
       "sperrkonto": "blocked", "anmeldung": "registration", "register": "registration", "registering": "registration",
       "flat": "accommodation", "room": "accommodation", "housing": "accommodation", "dorm": "accommodation",
       "apartment": "accommodation", "rent": "accommodation", "wohnheim": "accommodation",
       "enroll": "enrolment", "enrol": "enrolment", "enrollment": "enrolment", "immatrikulation": "enrolment",
       "fee": "fees", "contribution": "fees", "semesterbeitrag": "fees", "pay": "payment", "paying": "payment",
       "embassy": "visa", "consulate": "visa", "appointment": "appointment", "vfs": "visa",
       "job": "work", "working": "work", "parttime": "work"}

THRESHOLD = 0.22        # below this, escalate to a counsellor
UNI_BONUS = 0.05        # prefer institution-specific answers
MIN_COVERAGE = 0.5      # the FAQ must contain at least half of what the question is about


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-zäöüß]+", text.lower()):
        if w in STOP or len(w) < 2:
            continue
        w = SYN.get(w, w)
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(SYN.get(w, w))
    return out


class FaqIndex:
    def __init__(self, faqs: list[dict]):
        self.faqs = faqs
        docs = []
        for f in faqs:
            # question and tags count double: they describe what the entry is about
            docs.append(tokens(f["question"]) * 2 + tokens(f["tags"]) * 2 + tokens(f["answer"]))
        n = len(docs)
        df = Counter(t for d in docs for t in set(d))
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
        self.vecs = [self._vec(d) for d in docs]

    def _vec(self, toks):
        tf = Counter(toks)
        v = {t: (1 + math.log(c)) * self.idf.get(t, 0.0) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def coverage(self, text: str, faq_index: int) -> float:
        """Share of the question's meaning (idf-weighted words) that the FAQ entry contains.
        Words the FAQ base has never seen get the highest weight: they are what makes the question new."""
        qt = set(tokens(text))
        if not qt:
            return 0.0
        top = max(self.idf.values(), default=1.0)
        w = {t: self.idf.get(t, top) for t in qt}
        doc = self.vecs[faq_index]
        return sum(x for t, x in w.items() if t in doc) / sum(w.values())

    def search(self, text: str, university_id: int | None = None, k: int = 3) -> list[tuple[float, dict]]:
        q = self._vec(tokens(text))
        scored = []
        for i, (f, v) in enumerate(zip(self.faqs, self.vecs)):
            if f["university_id"] is not None and f["university_id"] != university_id:
                continue  # never show another university's specific answer
            s = sum(w * v.get(t, 0.0) for t, w in q.items())
            if f["university_id"] is not None and s > 0:
                s += UNI_BONUS
            scored.append((s, f, i))
        scored.sort(key=lambda x: -x[0])
        return scored[:k]


def real_answer(text: str) -> bool:
    """False for "dfd" or "ok": too short to help the next student who asks."""
    return len(re.findall(r"\w+", text)) >= 3


def usable(faq: dict) -> bool:
    return faq["source"] != "counsellor" or real_answer(faq["answer"])


def load_index(conn) -> FaqIndex:
    return FaqIndex([f for f in db.rows(conn, "SELECT * FROM faqs") if usable(f)])


def ask(conn, text: str, student_id: int | None = None, website=None, university_id: int | None = None, may_ask: bool = False) -> dict:
    """Answer a question or escalate it. Always logs the question.
    website: the optional unisync.Service (answers from the university's website) or assistant.Assistant (with AI).
    university_id: which university the question is about, when it is not the student's own.
    may_ask: the AI may ask for one missing detail ({"clarify": question}); nothing is stored then."""
    if website is None or not website.judges_topic:     # no AI here: the simple rule decides what is about studying
        if scope.off_topic(conn, text):
            return {"greeting": scope.OFF}
    uni = university_id
    if student_id and uni is None:
        uni = db.scalar(conn, "SELECT university_id FROM students WHERE id = ?", (student_id,))
    index = load_index(conn)
    hits = index.search(text, uni)
    best_score, best, best_i = hits[0] if hits else (0.0, None, None)
    cover = index.coverage(text, best_i) if best is not None else 0.0
    # both checks: similar enough overall AND the entry covers most of what was asked
    auto = best is not None and best_score >= THRESHOLD and cover >= MIN_COVERAGE
    site = website.answer(text, uni, best if auto else None, student_id, may_ask) if website else None
    if site and site.get("clarify"):
        return {"clarify": site["clarify"]}
    if site and site.get("say"):
        return {"greeting": site["say"]}
    if site and site.get("escalate"):
        site, auto = None, False
    if site:
        auto, best, best_score, cover = True, None, site["score"], site["score"]
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO questions (student_id, university_id, text, matched_faq_id, score, auto_answered) VALUES (?,?,?,?,?,?)",
            (student_id, uni, text, best["id"] if best else None, round(best_score, 4), int(auto)))
        qid = cur.lastrowid
        ticket_id = None
        if site:
            website.record(qid, site)
        if not auto:
            ticket_id = conn.execute("INSERT INTO tickets (question_id) VALUES (?)", (qid,)).lastrowid
    return {
        "question_id": qid,
        "auto_answered": auto,
        "score": round(best_score, 3),
        "coverage": round(cover, 3),
        "answer": site.get("answer") or "\n\n".join(s["text"] for s in site["sections"]) if site else best["answer"] if auto else None,
        "matched_question": best["question"] if auto and best else None,
        "website": site,
        "ticket_id": ticket_id,
        "related": [{"question": f["question"], "score": round(s, 3)} for s, f, _ in hits[1:] if s > 0.1],
    }

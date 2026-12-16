"""Finds the website section that answers a question, or says that none does.

No AI model: the answer is always the university's own text with a link to it. Being wrong about a deadline is worse
than asking a counsellor, so a section must contain nearly everything the question is about, and its heading must name
the topic. Anything personal ("why was I rejected?") always goes to a counsellor.
"""
import math
import re
from collections import Counter

from ..faq_engine import STOP, tokens
from .fetch import PROGRAMME

MIN_COVERAGE = 0.8      # share of the question's meaning found anywhere in the section
MIN_HEADING = 0.4       # share of it found in the section's heading
# ... or less, when the section has every word and its heading is about little else ("application deadline" for a
# question about the application deadline for the summer semester)
MIN_HEADING_FULL, MIN_FOCUS = 0.3, 0.6
TIE = 0.97              # sections this close to the best one are equally good
MAX_TIES = 3            # more equally good sections than this: the question is too vague
EXCERPT = 1500          # long enough to keep a whole FAQ answer: exceptions often stand at the end

# One spelling per idea. Keys and values are in the form tokens() produces.
SAME = {
    "apply": "application", "applying": "application", "applied": "application", "applicant": "application",
    "admitted": "admission", "admission": "admission", "enrolled": "enrolment", "enrolling": "enrolment",
    "cost": "fees", "price": "fees", "tuition": "fees", "charge": "fees", "expensive": "fees",
    "dormitory": "accommodation", "dormitorie": "accommodation", "residence": "accommodation", "hall": "accommodation",
    "hostel": "accommodation", "living": "accommodation", "live": "accommodation", "stay": "stay",
    "deadline": "deadline", "until": "deadline", "latest": "deadline", "begin": "start", "begins": "start",
    "beginning": "start", "starting": "start", "commence": "start", "programme": "program", "course": "program",
    "degree": "program", "courses": "program", "certificate": "certificate", "proof": "certificate",
    "requirement": "requirement", "required": "requirement", "require": "requirement", "condition": "requirement",
    "prerequisite": "requirement", "qualification": "requirement", "grant": "scholarship", "stipend": "scholarship",
    "bachelor": "bachelor", "undergraduate": "bachelor", "master": "master", "postgraduate": "master", "msc": "master",
    "bsc": "bachelor", "opening": "open", "opened": "open", "opens": "open", "hour": "hours", "timing": "hours",
    "mail": "email", "phone": "telephone", "learning": "learn", "examination": "exam", "withdraw": "exmatriculation", "exmatriculate": "exmatriculation",
    "deregister": "exmatriculation", "canteen": "mensa", "cafeteria": "mensa", "lunchroom": "mensa",
    "reregister": "reregistration", "taught": "taught", "ielt": "english", "toefl": "english", "ielts": "english",
}
# Words that say nothing about the topic on a university's own website
FILLER = set("""university universities hochschule college institution student students study studies studying tell know
like find information info question answer please thanks thank hello hi about give have also available possible exactly
really just still take last date day time give long offer offered offers main general next non""".split())
# Questions about one person's case, or asking someone to do something
PERSONAL = re.compile(
    r"\b(reject(ed|ion)?|refus(ed|al)|denied|lost|stolen|mistake|wrong|complain(t)?|urgent(ly)?|sick|emergency|"
    r"haven'?t (received|got|heard)|have not (received|got|heard)|did ?n'?t (receive|get|arrive)|not (yet )?(received|arrived)|"
    r"no (reply|response)|still waiting|status of my|check my|my (application|visa|payment|documents?) (is|was|has|status)|"
    r"i (already )?(paid|sent|submitted|uploaded|missed|forgot|applied)|(can|could|will|would) you|"
    r"call me|contact me|help me)\b", re.I)


# The answer must be of the kind that was asked for
MONEY_Q = re.compile(r"\b(how much|costs?|price|fees? amount|rents?|expensive)\b", re.I)
MONEY_A = re.compile(r"€|\beuros?\b|\bEUR\b|do(es)? not charge", re.I)
WHEN_Q = re.compile(r"\b(when|deadlines?|until|how long|what (date|time)|hours)\b", re.I)
WHEN_A = re.compile(r"\d|\b(day|week|month|year|semester|january|february|march|april|may|june|july|august|september|october|"
                    r"november|december)s?\b", re.I)


POLITE = re.compile(r"\b(can|could|would|will) you (please |kindly )?(tell|explain|show|give|help|let|inform)( to)?( me| us)?\b|"
                    r"\bhelp me (to )?(understand|find|know)\b", re.I)


def personal(question: str) -> bool:
    return bool(PERSONAL.search(POLITE.sub(" ", question)))


def words(text: str) -> list[str]:
    text = re.sub(r"\buniversit(y|ies) of applied sciences?\b", "university", text, flags=re.I)
    text = re.sub(r"\bre-(?=regist|enrol)", "re", text.lower())
    text = re.sub(r"\b([bm])\.?\s?(sc|eng|a)\.", lambda m: {"b": " bachelor ", "m": " master "}[m[1]], text)
    out = []
    for t in tokens(text):
        t = SAME.get(t, t)
        if t not in FILLER:
            out.append(SAME.get(t, t))
    return out


# Pages about one special thing use everyday headings ("Application documents"). Their sections only count when the
# question names that thing, so that nobody applying for a degree gets the documents for a scholarship.
SPECIAL = set(words("scholarship deutschlandstipendium erasmus abroad doctorate phd school outage exchange thesis alumni "
                    "employee staff partner"))
SPECIAL_PATH = {"exchange", "erasmus", "staff", "partner"}      # the same, when it only shows in the page address


def names(asked: set, title: str) -> bool:
    """Does a question (its words) name this degree programme? "(Master)" in the title only has to fit when the question says one."""
    title = set(words(title))
    levels = {"bachelor", "master"}
    topic = title - levels - {"program", "curriculum", "module", "modul", "handbook"}
    return bool(topic) and topic <= asked and (not asked & levels or not title & levels or bool(asked & title & levels))


class SiteIndex:
    """sections: dicts with heading, context (headings above it), text, and anything else the caller wants back."""

    def __init__(self, sections: list[dict], name: str = ""):
        self.own_name = {t for t in words(re.sub(r"[^\w\s]", " ", name)) if t not in SAME.values()}
        self.sections = sections
        self.head = [set(words(s["heading"])) for s in sections]
        self.above = [set(words(s["context"])) for s in sections]
        self.body = [set(words(s["text"])) for s in sections]
        self.special = [(h | a | set(words(s.get("title", "")))) & SPECIAL
                        | set(re.findall(r"[a-z]+", s.get("url", "").lower().split("//")[-1].partition("/")[2])) & SPECIAL_PATH
                        for s, h, a in zip(sections, self.head, self.above)]
        self.programme = [bool(PROGRAMME.search(s.get("url", ""))) for s in sections]
        df = Counter(t for h, a, b in zip(self.head, self.above, self.body) for t in h | a | b)
        n = len(sections)
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}

    def search(self, question: str) -> list[tuple[float, float, float, int, float]]:
        """(rank, coverage, heading share, section number, focus), best first."""
        q = [t for t in dict.fromkeys(words(question)) if t not in self.own_name]
        if not q:
            return []
        money, when = MONEY_Q.search(question), WHEN_Q.search(question)
        unknown = max(self.idf.values(), default=1.0) + 1      # a word the site never uses is what makes it new
        w = {t: self.idf.get(t, unknown) for t in q}
        total = sum(w.values())
        out = []
        for i, (h, a, b) in enumerate(zip(self.head, self.above, self.body)):
            text = self.sections[i]["text"]
            special = self.special[i]
            if special and not special & set(q) or money and not MONEY_A.search(text) or when and not WHEN_A.search(text):
                continue
            if self.programme[i] and not names(set(q), self.sections[i].get("title", "")):
                continue
            everywhere = h | a | b
            cover = sum(x for t, x in w.items() if t in everywhere) / total
            if cover < 0.4:
                continue
            heading = sum(x for t, x in w.items() if t in h) / total
            near = sum(x for t, x in w.items() if t in a and t not in h) / total
            # a short, exact heading beats a long one that happens to contain the words
            focus = sum(self.idf.get(t, 1) for t in h if t in w) / (sum(self.idf.get(t, 1) for t in h) or 1)
            faq = 0.2 * focus if self.sections[i]["heading"].rstrip().endswith("?") else 0      # written to be an answer
            out.append((cover + heading + 0.3 * near + 0.5 * focus + faq, cover, heading, i, focus))
        return sorted(out, key=lambda x: (-x[0], x[3]))

    def answer(self, question: str) -> dict | None:
        """{score, sections: [...]} when the website answers the question, else None."""
        if personal(question):
            return None
        good = [x for x in self.search(question) if x[1] >= MIN_COVERAGE and
                (x[2] >= MIN_HEADING or x[1] > 0.999 and x[2] >= MIN_HEADING_FULL and x[4] >= MIN_FOCUS)]
        if not good:
            return None
        best, seen = [], set()
        for rank, cover, heading, i, _ in good:
            s = self.sections[i]
            if rank < good[0][0] * TIE:
                break
            if (s["heading"], s["text"]) not in seen:          # the same box often stands on several pages
                seen.add((s["heading"], s["text"]))
                best.append(s)
        if len(best) > MAX_TIES:
            if good[0][2] < 1 or len(set(words(question)) - self.own_name) < 2:
                return None
            best = best[:2]         # a clear topic covered in many places: the two closest are enough
        return {"score": round(good[0][1], 3), "sections": best}


def excerpt(text: str, question: str, heading: str = "", limit: int = EXCERPT) -> str:
    """The whole section when it is short, otherwise the run of lines that says most about the question."""
    if len(text) <= limit:
        return text
    q = set(words(question)) - set(words(heading))      # nothing left: the section is about just this, start at its top
    lines = [p for line in text.split("\n") for p in
             (re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ])", line) if len(line) > 300 else [line])]
    best, best_score = (0, 1), -1.0
    for a in range(len(lines)):
        size, found, b = 0, set(), a
        while b < len(lines) and (size + len(lines[b]) <= limit or b == a):
            size += len(lines[b]) + 1
            found |= q & set(words(lines[b]))
            b += 1
        if len(found) - 0.01 * a > best_score:
            best, best_score = (a, b), len(found) - 0.01 * a
    a, b = best
    out = "\n".join(lines[a:b])[:limit + 200]
    return ("… " if a else "") + out + (" …" if b < len(lines) else "")

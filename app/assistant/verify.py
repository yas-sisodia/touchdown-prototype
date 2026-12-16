"""Plain checks, no AI: does an answer contain anything that its sources do not?"""
import re
import unicodedata

MONTHS = "january february march april may june july august september october november december".split()


NOT_NEEDED = re.compile(r"\b(not|n't|never) (be |have to |apply|need|required|necessary|obliged)|\bno need\b|\bexempt|\bwithout (a|an|the|any)\b|\bsuspended\b|\bnot for (the|your)\b", re.I)
UNKNOWN = re.compile(r"\b(not|n't) (\w+ )?(stated|mentioned|given|listed|specified|say|state|mention|specify|include)\b|\binformation here\b"
                     r"|\bthe sources?\b|\bno (information|amount|gpa|date) (is|was)\b", re.I)


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[‘’‚`´]", "'", re.sub(r"[“”„«»]", '"', re.sub(r"[‐‑‒–—−]", "-", text)))
    return re.sub(r"\s+", " ", re.sub(r"(^|\n)\s*[-•*]\s+", " ", text)).strip()


def numbers(text: str) -> set[str]:
    """1,500 = 1.500 = 1500, 8:30 = 8.30, 01 = 1"""
    out = set()
    for n in re.findall(r"\d+(?:[.,:]\d+)*", unicodedata.normalize("NFKC", text)):
        if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", n):        # a date: its parts count one by one
            out |= {p.lstrip("0") or "0" for p in n.split(".")}
        else:
            n = re.sub(r"[.,]00$", "", n)
            out.add(re.sub(r"[.,:]", "", n).lstrip("0") or "0")
    return out


def months(text: str) -> set[str]:
    words = set(re.findall(r"[A-Za-z]+", text))
    found = {m for m in MONTHS if m != "may" and m in {w.lower() for w in words}}
    if re.search(r"\b(\d{1,2}(st|nd|rd|th|\.)?\s+(of\s+)?May|May\s+\d|(in|from|until|by|since|end of|mid-?|early|late)\s*May)\b", text):
        found.add("may")                    # not the verb
    short = {m[:3]: m for m in MONTHS}
    return found | {short[w.lower()] for w in words if w.lower() in short and w[0].isupper() and w.lower() != "may"}


def contacts(text: str) -> set[str]:
    return {x.lower().rstrip(".,)/") for x in re.findall(r"https?://\S+|www\.\S+|[\w.+-]+(?:@|\[at\])[\w-]+\.[\w.]+", text)}


def problem(answer: str, quotes: list[dict], sources: list[dict], question: str = "") -> str | None:
    """Why the answer must not be shown, or None. sources: [{heading, path, text}]; quotes: [{source: 1.., quote}]"""
    if not answer.strip():
        return "The answer is empty."
    if not quotes:
        return "There is no quote."
    cited = set()
    for q in quotes:
        n, text = q.get("source"), plain(str(q.get("quote", "")))
        if not isinstance(n, int) or not 1 <= n <= len(sources):
            return "A quote names a source that does not exist."
        s = sources[n - 1]
        if len(text) < 8 or text not in plain(s["heading"] + "\n" + s["text"]) and text not in plain(s["text"]) and text not in plain(s["path"]):
            return f"This quote is not word for word in source {n}: {str(q.get('quote'))[:120]}"
        cited.add(n - 1)
    basis = "\n".join(f"{sources[i]['path']}\n{sources[i]['heading']}\n{sources[i]['text']}" for i in cited)
    extra = numbers(answer) - numbers(basis) - numbers(question)
    if extra:
        return f"These numbers are not in the quoted sources: {', '.join(sorted(extra))}"
    extra = months(answer) - months(basis)
    if extra:
        return f"These months are not in the quoted sources: {', '.join(sorted(extra))}"
    if UNKNOWN.search(answer):
        return ("It talks about what the sources do not say. Leave that out, or return {\"answerable\": false} when that is what "
                "the student asked.")
    if re.search(r"\b(not|n't) (apply to you|need|required|necessary|have to)\b|\bno need\b|\bnot for (the|your)\b", answer, re.I) and not NOT_NEEDED.search(basis):
        return "It says that something is not needed or does not apply, but the quoted sources do not say that."
    place = re.search(r"\b(is|are|lies) (not )?(located |situated )?in (Baden|Bavaria|Berlin|Brandenburg|Bremen|Hamburg|Hesse|Lower Saxony"
                      r"|Mecklenburg|North Rhine|Rhineland|Saarland|Saxony|Schleswig|Thuringia)", answer)
    if place and plain(place[0]) not in plain(basis):
        return "It says in which state a university is or is not, but the quoted sources do not say that."
    known = contacts(basis.replace("[at]", "@"))
    extra = {c for c in contacts(answer.replace("[at]", "@")) if c not in known}
    if extra:
        return f"These addresses are not in the quoted sources: {', '.join(sorted(extra))}"
    return None


def time_problem(answer: str, some_date_is_over: bool) -> str | None:
    """Statements about today are only right when the app worked them out."""
    if re.search(r"\b(today|tomorrow|yesterday|(days?|weeks?|months?) (left|remaining|from now|ago))\b", answer, re.I):
        return "It says how far away a date is. Leave that out."
    if not some_date_is_over and re.search(r"\b(already|has|have|is|are) (now )?(passed|over|expired)\b", answer, re.I):
        return "It says a date is over that is not over."
    return None

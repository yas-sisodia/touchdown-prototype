"""Good places to learn a subject, as sources for the AI like any website page: it may recommend these and nothing else.

Also: which unanswered questions must go to a counsellor, because being wrong costs money, a deadline or a visa.
"""
import re

# Every link was opened on 2026-12-16.
LEARN = [   # (title, by whom and what, link)
    ("But what is a neural network?", "video by 3Blue1Brown: how AI learns, explained with pictures, for beginners", "https://www.youtube.com/watch?v=aircAruvnKk"),
    ("Elements of AI", "free online course for beginners, University of Helsinki: what AI is, no programming", "https://www.elementsofai.com/"),
    ("CS50's Introduction to Artificial Intelligence with Python", "free video course, Harvard: AI with programming", "https://cs50.harvard.edu/ai/"),
    ("Machine Learning Crash Course", "free course by Google: machine learning in practice", "https://developers.google.com/machine-learning/crash-course"),
    ("AI Campus", "free AI courses in English and German, supported by German universities", "https://ki-campus.org/en"),
    ("CS50's Introduction to Programming with Python", "free video course, Harvard: programming for beginners", "https://cs50.harvard.edu/python/"),
    ("freeCodeCamp", "free programming courses: web, Python, data", "https://www.freecodecamp.org/"),
    ("Learn German", "free German courses by Deutsche Welle, A1 to C1, with videos", "https://learngerman.dw.com/en/learn-german/s-9528"),
    ("vhs-Lernportal", "free German courses by the German adult education centres, A1 to B2", "https://www.vhs-lernportal.de/"),
    ("3Blue1Brown", "video channel: mathematics explained with pictures (linear algebra, calculus)", "https://www.youtube.com/@3blue1brown"),
    ("Purdue OWL", "how to cite and write academic texts in English", "https://owl.purdue.edu/owl/research_and_citation/resources.html"),
]

PATH = "Learning links checked by Touchdown"


def documents() -> list[dict]:
    return [{"heading": title, "text": what[0].upper() + what[1:] + ".", "context": "learn video course book tutorial", "path": PATH, "title": "",
             "url": url, "general": True} for title, what, url in LEARN]


# A wrong answer about these costs money, a deadline or a visa: never from general knowledge.
OFFICIAL = re.compile(r"\b(visas?|residence permit|permits?|embass(y|ies)|consulates?|fees?|tuition|semester contribution|deadlines?|appl(y|ying|ication|ications)|"
                      r"admissions?|admitted|enrol\w*|immatriculation|anmeldung|insurance|blocked account|sperrkonto|aps|taxe?s?|salary|"
                      r"legal|illegal|laws?|allowed|rent|rental|contract|deposit|scholarships?|grants?|certificates?|requirements?|required|"
                      r"numerus|ects|exam (date|registration)|doctor|medicine|medical|sick|pregnan\w*|depress\w*|suicid\w*)\b", re.I)

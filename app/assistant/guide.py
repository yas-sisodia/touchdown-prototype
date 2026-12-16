"""General facts about studying in Germany that no single university's website explains. Sources for the AI, with their links.

Every entry repeats what the linked official page said on CHECKED. Amounts change: check the links once a year, and whenever
one is changed here, change CHECKED too.
"""
CHECKED = "2026-12-16"

_S = "https://www.study-in-germany.com/en/"
GUIDE = [   # (heading, text, other words for it, link)
    ("Tuition fees in Germany for EU and non-EU students",
     "Whether you pay tuition fees at a German university depends on the federal state. In addition every "
     "student pays a semester fee to the university. The amount is on the university's website.",
     "cost price international student charges", _S + "plan-your-studies/preparation/funding/"),
    ("Tuition fees at public universities in the state of Baden-Württemberg (for example Aalen, Stuttgart, Heidelberg, Konstanz)",
     "Students who are not nationals of an EU or EEA state pay 1,500 euros per semester. "
     "Students from the EU and EEA do not pay this fee. Doctoral students do not pay it either. There are more exemptions.",
     "fees cost non-EU EU citizens",
     "https://mwk.baden-wuerttemberg.de/de/hochschulen-studium/studieren-in-bw/studienfinanzierung/"
     "gebuehren-fuer-internationale-studierende-und-zweitstudium/tuition-fees-for-international-students"),
    ("Living costs for students in Germany",
     "On average, a student needs between 900 and 1,200 euros a month to cover the living costs in Germany.",
     "how much money per month rent food cost of living budget", _S + "plan-your-studies/preparation/funding/"),
    ("Proof of financing for the visa: the amount",
     "Applicants have to prove that they have 11,904 euros at their disposal for one year. The amount can change: the German "
     "embassy or consulate in your country names the one that is valid for your application.",
     "blocked account sperrkonto how much money bank balance", _S + "plan-your-studies/requirements/proof-of-financing/"),
    ("How many hours international students may work",
     "Students with a residence permit for study purposes may work up to 140 full days or 280 half days per year. Days with up to "
     "four hours of work count as half days, days with more than four hours count as full days. During the lecture period the limit "
     "is 20 hours per week. Working more needs the approval of the foreigners' registration office (Ausländerbehörde).",
     "part-time job non-EU working hours mini job", "https://www.uni-heidelberg.de/en/international-students-jobs-and-internships-while-studying"),
    ("Scholarships for international students in Germany",
     "The DAAD offers scholarship programmes for German and international undergraduates, postgraduate students and researchers. "
     "Nobody has a general entitlement to a scholarship.",
     "funding grant stipend financial help", _S + "plan-your-studies/preparation/funding/"),
    ("Where to send the application for a degree programme",
     "Where you send your application depends on where you finished school and on the subject you want to study. It is one of "
     "three: the university itself, uni-assist, or hochschulstart (Stiftung für Hochschulzulassung). The university's website says "
     "which one. uni-assist costs 75 euros for the first application and 30 euros for each additional application in the same "
     "semester, per university.",
     "how to apply bachelor master admission", _S + "plan-your-studies/preparation/application/"),
    ("Application deadlines at German universities",
     "The requirements and deadlines vary from one university to another. The deadline for your programme is on your university's website.",
     "when until last date apply", _S + "plan-your-studies/preparation/application/"),
    ("German language skills for studying in Germany",
     "The language of instruction in most degree courses in Germany is German. Tests that prove German language skills are TestDaF and DSH. "
     "For programmes taught in English, German is usually not a requirement, but some universities decide differently: ask the university.",
     "do I need german level certificate english taught", _S + "plan-your-studies/requirements/language-skills/"),
    ("Extending a student visa or residence permit in Germany",
     "The foreigners' registration office (Ausländerbehörde) of the city you live in extends the residence permit for students. Apply in "
     "good time: Bremen, for example, asks for it no later than 8 weeks before the permit expires. Documents Bremen asks for: passport, "
     "biometric passport photo, certificate of enrolment, proof of financial support, proof of health insurance and proof of "
     "progress in the studies. Your own city's office has its own list.",
     "visa extension certificate renew expire prolong", "https://www.service.bremen.de/dienstleistungen/apply-for-an-extension-of-a-student-residence-permit-211126"),
    ("Broadcasting fee (Rundfunkbeitrag)",
     "The fee for radio and television is 18.36 euros per month per flat, not per person. In a shared flat only one resident has to "
     "register. In student halls it is usually paid per room.",
     "GEZ TV radio tax letter", "https://www.rundfunkbeitrag.de/welcome/english/students-and-apprentices"),
]


def documents() -> list[dict]:
    return [{"heading": h, "text": t, "context": words, "path": "Official information on studying in Germany", "title": "", "url": url,
             "general": True} for h, t, words, url in GUIDE]

"""Demo data: example universities, pre-arrival rules, FAQ base and SYNTHETIC survey answers.

Everything here is made up for the prototype. The universities are fictional and the rules are
examples of the usual India -> Germany steps; they must be checked against each partner
university before real use. Survey rows are flagged synthetic = 1 and shown as sample data.
"""
import random

from . import db, journey

UNIVERSITIES = [
    ("Nordstadt University of Applied Sciences", "Nordstadt", "10-01", "03-15",
     "Example partner. Enrolment by post; semester fee deadline 15 August for winter."),
    ("Rheinfeld Technical University", "Rheinfeld", "10-01", "04-01",
     "Example partner. Online enrolment portal; APS certificate checked at admission."),
    ("Suedbach University", "Suedbach", "09-15", "03-01",
     "Example partner. Earlier winter start; buddy programme on arrival."),
]

# step_key, title, description, category, days before semester start (negative = after arrival)
GENERAL_RULES = [
    ("aps", "Get the APS certificate",
     "Indian applicants need the APS certificate (Akademische Pruefstelle) before the visa application. "
     "Processing can take several weeks, so start straight after the offer letter.", "Documents", 160),
    ("accept_offer", "Accept the offer and pay the semester contribution",
     "Confirm your place in the university portal and pay the semester contribution so that the "
     "enrolment certificate (needed for the visa) can be issued.", "University", 130),
    ("blocked_account", "Open a blocked account",
     "Open a blocked account (Sperrkonto) and deposit the amount required for the visa. Check the current "
     "required amount on the German Missions in India website.", "Finance", 125),
    ("visa_appointment", "Book the visa appointment",
     "Book the national (study) visa appointment early: slots are often weeks away in peak season.",
     "Visa", 120),
    ("health_insurance", "Arrange health insurance",
     "Get travel health insurance for the first weeks and choose a statutory health insurer for enrolment.",
     "Insurance", 100),
    ("visa_submit", "Submit the visa application",
     "Bring the offer letter, APS certificate, blocked account confirmation, insurance and passport photos.",
     "Visa", 90),
    ("accommodation", "Secure accommodation",
     "Apply for student housing and keep a backup (short-term room) for the first month.", "Housing", 75),
    ("flight", "Book the flight", "Arrive at least one week before the semester starts.", "Travel", 45),
    ("documents_folder", "Prepare the arrival folder",
     "Originals and copies: passport with visa, offer letter, transcripts, insurance, blocked account letter, "
     "rental contract.", "Documents", 20),
    ("anmeldung", "Register your address (Anmeldung)",
     "Register at the local citizens' office within two weeks of moving in. You need the landlord's "
     "confirmation (Wohnungsgeberbestaetigung).", "After arrival", -10),
    ("enrolment", "Complete enrolment on campus",
     "Show your documents at the student office and collect your student ID.", "After arrival", -7),
    ("residence_permit", "Apply for the residence permit",
     "Book an appointment at the foreigners' office (Auslaenderbehoerde) before your visa expires.",
     "After arrival", -45),
]

UNI_RULES = {
    "Nordstadt University of Applied Sciences": [
        ("accept_offer", "Accept the offer and pay the Nordstadt semester fee",
         "Nordstadt needs the semester fee by 15 August (winter) or 15 February (summer); without it the "
         "enrolment certificate is not issued.", "University", 47),
        ("enrolment", "Send the signed enrolment form by post",
         "Nordstadt enrols by post: send the signed form and certified copies before arrival.", "University", 30),
    ],
    "Rheinfeld Technical University": [
        ("enrolment", "Complete online enrolment on the Rheinfeld portal",
         "Upload documents to the Rheinfeld portal; originals are checked in the first week.", "University", 21),
        ("orientation", "Join the international orientation week",
         "Rheinfeld runs an orientation week for international students the week before lectures.",
         "University", 7),
    ],
    "Suedbach University": [
        ("buddy", "Sign up for the Suedbach buddy programme",
         "A local student meets you on arrival and helps with the Anmeldung and bank account.", "University", 30),
    ],
}

GENERAL_FAQS = [
    ("What is the APS certificate and do I need it?",
     "The APS certificate verifies Indian academic documents. Indian applicants need it before applying for a "
     "German study visa. Apply right after you get the offer letter because processing takes several weeks.",
     "aps academic evaluation certificate documents verification"),
    ("How much money do I need in the blocked account?",
     "The visa requires proof of funds, usually through a blocked account. The required yearly amount is set by "
     "the German government and changes; check the current figure on the German Missions in India website "
     "before you transfer.", "blocked account sperrkonto money funds proof finance amount deposit"),
    ("How long does the visa process take?",
     "Plan for 6 to 12 weeks from booking the appointment to receiving the visa in peak season. Book the "
     "appointment as soon as you have the offer letter and APS certificate.",
     "visa time duration processing weeks how long"),
    ("Which documents do I need for the visa appointment?",
     "Typically: passport, offer letter, APS certificate, blocked account confirmation, health insurance, "
     "CV, motivation letter and passport photos. Your university page lists any extra documents.",
     "visa documents checklist appointment papers"),
    ("Do I need health insurance before I arrive?",
     "Yes. You need travel health insurance for the visa and the first weeks, and statutory or recognised "
     "private health insurance for enrolment.", "health insurance krankenversicherung coverage arrival"),
    ("When should I book my flight?",
     "After your visa is approved. Arrive at least a week before the semester starts so you can register "
     "your address and enrol.", "flight travel arrive date ticket"),
    ("How do I find accommodation?",
     "Apply for student housing (Studierendenwerk) as early as possible and look at shared flats. Keep a "
     "short-term room as a backup for the first month.", "accommodation housing room flat dorm rent wohnheim"),
    ("What is the Anmeldung and when do I do it?",
     "The Anmeldung registers your address with the city. Do it within two weeks of moving in; you need your "
     "passport and the landlord's confirmation.", "anmeldung registration address city office residence"),
    ("Can I work while studying?",
     "International students may work a limited number of days per year; the rules depend on your residence "
     "permit. Check the current limits on your permit and with the university's international office.",
     "work job part time working hours student"),
    ("How do I open a German bank account?",
     "After the Anmeldung you can open a current account at most banks; some online banks allow it before. "
     "Bring your passport, registration certificate and enrolment certificate.",
     "bank account open current giro"),
    ("What happens if my visa appointment is after the semester starts?",
     "Contact your university's international office straight away: many universities allow late arrival "
     "or can issue a letter to request an earlier appointment.", "visa late delay appointment semester start"),
    ("How do I pay the semester contribution from India?",
     "Pay by international bank transfer using the reference from your university portal. Allow up to a "
     "week for the transfer and keep the receipt for the visa file.",
     "semester contribution fees payment transfer pay"),
    ("Do I need a residence permit if I already have a visa?",
     "Yes. The study visa is usually valid for a few months; apply for the residence permit at the "
     "foreigners' office in your city before it expires.", "residence permit visa expire auslaenderbehoerde"),
]

UNI_FAQS = {
    "Nordstadt University of Applied Sciences": [
        ("When is the Nordstadt semester fee deadline?",
         "Nordstadt needs the semester fee by 15 August for the winter semester and 15 February for the summer "
         "semester. The enrolment certificate is issued only after payment.",
         "fees semester contribution deadline payment nordstadt"),
    ],
    "Rheinfeld Technical University": [
        ("How do I enrol at Rheinfeld?",
         "Rheinfeld enrols online: upload your documents to the Rheinfeld portal. The originals are checked "
         "during the orientation week.", "enrolment enrol portal online rheinfeld"),
    ],
}

PAINS = ["visa_appointments", "blocked_account", "accommodation", "unclear_deadlines", "documents", "insurance"]
CHANNELS = ["consultancy", "university_email", "whatsapp_groups", "youtube_blogs", "friends"]
STAGES = ["researching", "offer_received", "visa_process", "arrived"]
TOOLS = ["email_only", "whatsapp", "crm", "helpdesk_tickets"]
MODELS = ["per_student", "subscription", "setup_plus_subscription"]


def _synthetic_students(rng: random.Random, n: int):
    for _ in range(n):
        stage = rng.choices(STAGES, [2, 4, 3, 2])[0]
        confusion = min(5, max(1, round(rng.gauss(3.8, 0.9))))
        hours = max(2, int(rng.lognormvariate(3.0, 0.5)))           # median ~20 h
        pain = rng.choices(PAINS, [5, 3, 4, 4, 2, 1])[0]
        channel = rng.choices(CHANNELS, [4, 2, 3, 2, 2])[0]
        wtp = int(round(max(0, rng.gauss(45 + 8 * (confusion - 3), 20)) / 5) * 5)
        use = min(5, max(1, round(rng.gauss(3.4 + 0.3 * (confusion - 3), 0.9))))
        yield ("India", stage, confusion, hours, pain, channel, wtp, use)


def _synthetic_institutions(rng: random.Random, n: int):
    for _ in range(n):
        org = rng.choices(["consultancy", "university"], [3, 2])[0]
        size = int(rng.lognormvariate(5.2 if org == "consultancy" else 5.6, 0.7))   # ~180 / ~270 students
        share = int(min(85, max(20, rng.gauss(55, 12))))
        hours = round(max(2.0, size / 25 * rng.uniform(0.6, 1.4)), 1)
        tool = rng.choices(TOOLS, [4, 4, 2, 1])[0]
        wtp = int(round(max(30, rng.gauss(60 + size * 0.45, 60)) / 10) * 10)
        model = rng.choices(MODELS, [3, 4, 3] if org == "consultancy" else [1, 4, 4])[0]
        interest = min(5, max(1, round(rng.gauss(3.6, 0.9))))
        yield (org, size, hours, share, tool, wtp, model, interest)


DEMO_STUDENTS = [
    ("Aarav (demo)", "aarav.demo@example.com", "Nordstadt University of Applied Sciences", "WS 2027/28"),
    ("Diya (demo)", "diya.demo@example.com", "Rheinfeld Technical University", "SS 2027"),
    ("Kabir (demo)", "kabir.demo@example.com", "Suedbach University", "WS 2027/28"),
]

DEMO_QUESTIONS = [
    (0, "How long does the visa take?"),
    (0, "When do I have to pay the semester fee?"),
    (1, "how do i enrol at rheinfeld"),
    (1, "Can my parents visit me during the first semester on a tourist visa?"),
    (2, "Do I need travel insurance for the visa?"),
    (2, "Is there a halal canteen on campus?"),
    (None, "where do i find a room"),
    (None, "Can I bring my scooter from India?"),
]


def seed(conn, n_students: int = 140, n_institutions: int = 28, seed_value: int = 7) -> None:
    """Fill an empty database. Safe to call on every start: does nothing if data exists."""
    if db.scalar(conn, "SELECT COUNT(*) FROM universities"):
        return
    from .faq_engine import ask  # local import: avoids a cycle at module load
    rng = random.Random(seed_value)
    with db.tx(conn):
        uni_ids = {}
        for name, city, ws, ss, notes in UNIVERSITIES:
            uni_ids[name] = conn.execute(
                "INSERT INTO universities (name, city, winter_start, summer_start, notes) VALUES (?,?,?,?,?)",
                (name, city, ws, ss, notes)).lastrowid
        for r in GENERAL_RULES:
            conn.execute("INSERT INTO rules (university_id, step_key, title, description, category, days_before_start)"
                         " VALUES (NULL,?,?,?,?,?)", r)
        for uni, rules in UNI_RULES.items():
            for r in rules:
                conn.execute("INSERT INTO rules (university_id, step_key, title, description, category,"
                             " days_before_start) VALUES (?,?,?,?,?,?)", (uni_ids[uni], *r))
        for q, a, tags in GENERAL_FAQS:
            conn.execute("INSERT INTO faqs (university_id, question, answer, tags) VALUES (NULL,?,?,?)", (q, a, tags))
        for uni, faqs in UNI_FAQS.items():
            for q, a, tags in faqs:
                conn.execute("INSERT INTO faqs (university_id, question, answer, tags) VALUES (?,?,?,?)",
                             (uni_ids[uni], q, a, tags))
        conn.executemany(
            "INSERT INTO survey_students (synthetic, home_country, stage, confusion, hours_spent, top_pain, channel,"
            " wtp_eur, would_use) VALUES (1,?,?,?,?,?,?,?,?)", list(_synthetic_students(rng, n_students)))
        conn.executemany(
            "INSERT INTO survey_institutions (synthetic, org_type, students_per_year, repetitive_hours_week,"
            " share_repetitive_pct, current_tool, wtp_month_eur, preferred_model, interest)"
            " VALUES (1,?,?,?,?,?,?,?,?)", list(_synthetic_institutions(rng, n_institutions)))
    student_ids = [journey.create_student(conn, n, e, "India", uni_ids[u], t) for n, e, u, t in DEMO_STUDENTS]
    # tick off the first few steps for the demo students so the timeline shows progress
    for sid, k in zip(student_ids, (4, 2, 6)):
        for tid in db.rows(conn, "SELECT id FROM student_tasks WHERE student_id = ? ORDER BY due_date LIMIT ?", (sid, k)):
            journey.toggle_task(conn, tid["id"])
    for idx, text in DEMO_QUESTIONS:
        ask(conn, text, student_ids[idx] if idx is not None else None)

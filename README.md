# Touchdown prototype

A working prototype for **Touchdown**: pre-arrival guidance for international students, from offer letter to arrival.
Built by the InnoConsult AWP project team as part of the Touchdown consulting project.

> **Demo data only.** The universities are fictional, the pre-arrival rules are examples of the usual India → Germany
> steps, and the survey answers are synthetic (flagged `synthetic = 1` in the database and labelled "Sample data" in
> the app). Check every rule with the partner university and replace the survey data with real answers before drawing
> conclusions.

## The problem

After the offer letter, a student has to get through APS certification, a blocked account, health insurance, the
visa, housing, address registration and enrolment, each with its own deadline and each university with its own rules.
Students piece this together from WhatsApp groups and YouTube. Consultancies and international offices answer the
same questions by email again and again.

## The solution in this prototype

| Part | What it does | Where |
|---|---|---|
| **Personal timeline** | Student picks university and semester; every step gets a due date calculated from that university's semester start. University-specific rules replace the general ones. Steps can be ticked off. | `/journey` |
| **FAQ assistant** | Answers routine questions from a curated FAQ base (TF-IDF matching, no AI model). If the match is weak, or the FAQ covers less than half of what was asked, the question goes to a counsellor instead of guessing. University-specific answers are only shown to that university's students. | `/ask` |
| **Counsellor dashboard** | Escalated questions, students with overdue steps, latest questions. A counsellor's answer can be saved as a new FAQ entry with one tick, so the assistant answers it next time. | `/admin` |
| **Surveys** | Student survey and institution (consultancy / university) survey. Answers are stored and the insights update immediately. | `/survey` |
| **Insights** | Demand validation with 95% confidence intervals, pain points, current channels, willingness to pay, and a **B2B pricing proposal** per institution size with estimated hours saved and value. | `/insights` |
| **Data** | Edit universities, pre-arrival rules and FAQ answers; download every table as CSV for Excel or Python. | `/admin/data` |

This follows the offer's scope: a consulting website first, automation of repetitive queries, and a decision on a live
AI agent later, once survey results and internal university data are available.

### How the pricing proposal is calculated

Institutions are grouped into Starter (< 150 students per year), Growth (150-399) and Enterprise (400+). Each tier's
monthly price is the 40th percentile of that group's stated willingness to pay, so most of the group would accept it.
Hours saved = median weekly hours on pre-arrival questions × auto-answer rate × 4.33 weeks. The auto-answer rate is
measured from the assistant once 20 questions are logged (50% assumed before that). Value assumes €25 per counsellor hour.

## Run it

Needs Python 3.10 or newer. No GPU, no external services.

```powershell
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8040
```

Then open http://localhost:8040. On Windows you can also run `.\run.ps1`.

The database (`data/touchdown.db`, SQLite) is created and filled with demo data on first start. Delete the `data`
folder to reset it.

## Demo script (5 minutes)

1. **Overview** – the problem in one sentence and the live numbers.
2. **My journey** → open *Aarav (demo)*: timeline with real due dates for Nordstadt, including the university's own
   semester-fee deadline. Tick a step and watch the progress bar.
3. **Ask** (from Aarav's page) – ask "How long does the visa take?" (answered) and "Can I bring my scooter from India?"
   (sent to a counsellor).
4. **Counsellors** – answer the scooter question with *Add to FAQ* ticked. Go back to **Ask** and ask it again: now
   it is answered automatically.
5. **Survey** → fill in the institution survey, then **Insights**: the numbers and the pricing table update.
6. **Data** – download `survey_students.csv` to show the raw data.

## Project structure

```
app/
  main.py         routes and JSON API
  db.py           SQLite schema and helpers
  journey.py      personal timeline from the rules table
  faq_engine.py   TF-IDF matching, coverage check, escalation
  insights.py     survey statistics, Wilson intervals, pricing tiers
  seed.py         demo universities, rules, FAQs and synthetic surveys
  templates/      pages (Jinja)
  static/         stylesheet (design system from the team's Leash control panel)
tests/            pytest suite (19 tests)
```

JSON endpoints: `POST /api/ask`, `GET /api/insights`, `GET /api/students/{id}`, `POST /api/tasks/{id}/toggle`,
`GET /api/export/{table}.csv`.

## Tests

```powershell
python -m pytest -q
```

## Not in the prototype yet

- Log-in and roles (the counsellor pages are open in this demo).
- Email notifications for answered tickets and upcoming deadlines.
- Real partner-university rules and the real survey data.
- Hosting (it runs locally; any Python host works).

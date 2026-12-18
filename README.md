# Touchdown prototype

A working prototype for **Touchdown**: pre-arrival guidance for international students, from offer letter to arrival.
Built by the InnoConsult AWP project team as part of the Touchdown consulting project.

> **Demo data only.** The universities are fictional (except HS Aalen, whose public website is read as an example; there is
> no affiliation), the pre-arrival rules are examples of the usual India → Germany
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
| **FAQ assistant** | Answers routine questions from a curated FAQ base (TF-IDF matching; an AI assistant is optional, see below). If the match is weak, or the FAQ covers less than half of what was asked, the question goes to a counsellor instead of guessing. University-specific answers are only shown to that university's students. | `/ask` |
| **Counsellor dashboard** | Escalated questions, students with overdue steps, latest questions. A counsellor's answer can be saved as a new FAQ entry with one tick, so the assistant answers it next time (answers under three words are not used). Questions are sorted into open, solved and bin, can be searched, corrected, reopened and deleted one by one or together. Deleting a solved question keeps the student's answer. | `/admin` |
| **Surveys** | Student survey and institution (consultancy / university) survey. Answers are stored and the insights update immediately. | `/survey` |
| **Insights** | Demand validation with 95% confidence intervals, pain points, current channels, willingness to pay, and a **B2B pricing proposal** per institution size with estimated hours saved and value. | `/insights` |
| **Data** | Edit universities, pre-arrival rules and FAQ answers; download every table as CSV for Excel or Python. | `/admin/data` |

| **Accounts and roles** | Email + password log-in and student sign-up. Three views: **students** see only their own timeline and questions (with counsellor answers), **counsellors** answer and resolve escalated queries and see student timelines, **admins** also get insights, data, CSV export and staff accounts. | `/login`, `/signup`, `/admin/users` |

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
python -m uvicorn app.main:app --port 8040 --reload --reload-dir app
```

`--reload` restarts the server when the code changes. Without it, new pages answer `{"detail":"Not Found"}` until you
restart it yourself.

Then open http://localhost:8040. On Windows you can also run `.\run.ps1`.

The database (`data/touchdown.db`, SQLite) is created and filled with demo data on first start. Delete the `data`
folder to reset it.

## Host it for free (Firebase + Render)

No payment card. The data is stored in **Firestore** on Firebase's free Spark plan: one collection per table, visible in
the Firebase console. The Python app itself runs on **Render's** free plan, because Firebase only runs server code on
its paid plan.

1. Create a project at https://console.firebase.google.com (stay on Spark). Install the tools with
   `brew install --cask gcloud-cli` and `npm install -g firebase-tools`, then `gcloud auth login` and `firebase login`.
2. Run `./setup_firebase.sh YOUR-PROJECT-ID`. It creates the database and saves a key to `~/touchdown-firebase-key.json`.
3. Push this project to a GitHub repository.
4. On https://dashboard.render.com choose **New > Blueprint** and pick that repository. Render reads `render.yaml` and
   asks for `ADMIN_EMAIL`, `ADMIN_PASSWORD` (your own admin log-in, at least 8 characters) and `FIREBASE_KEY` (the whole
   content of the key file; copy it with `pbcopy < ~/touchdown-firebase-key.json`).

Render shows the public address. Every later push to GitHub updates the site. Good to know:

- The app sleeps after 15 minutes without visitors; the next visit then takes up to a minute. Nothing is lost.
- The demo accounts below do **not** exist there, because their passwords are public. Create counsellors at
  `/admin/users`. The demo students and sample survey answers are still filled in.
- The local `data/touchdown.db` is not uploaded.
- Edit data in the app, not in the Firebase console: the app keeps a working copy in memory and only reads the console's
  version when it restarts. Each start reads every row, and the free quota is limited per day, so this suits a demo,
  not thousands of students.

## University websites (optional, `app/unisync/`)

With `TOUCHDOWN_UNI_SYNC=1` Touchdown reads the public website of each connected university once every 24 hours and
answers that university's students from it. HS Aalen (https://www.hs-aalen.de/) is connected as the example.
Start it locally with `./start.sh` (runs in the background, stop with `./start.sh stop`) or `./run_local.sh` (in this terminal).

- **Add a university**: log in as admin, open **Websites**, enter its name and website. It is read within a minute and
  students can pick it at sign-up.
- **Lists** show only universities with a website. A new student (or staff adding one) can choose *Another university: add it* and give its name and website.
  One added by a student is used only for that student until an admin clicks *Show to all students* under Websites. Limit: 10 per day.
- **Degree programme pages** (language, deadline, admission, modules) are read too, at most 170 per university.
- **Order of answers**: FAQ entries from counsellors or for that university, then the website, then the general FAQ,
  then a counsellor. Under each website answer the student can click *Not helpful? Ask a counsellor*.
- **Without the AI assistant** (below), the answer is the university's own text with a link. Unclear and personal questions are not answered.
- **Safety**: robots.txt is respected, at most 70 pages per visit, one at a time. If a visit fails, the last good copy
  stays in use and it is tried again after an hour. A copy older than 14 days is no longer used.
- **Limits**: it works best with an English website; questions are matched in English. PDFs and pages that need
  JavaScript are not read. Timeline dates are not changed automatically, because a misread date could cost a student
  their place.
- **Hosted on Render's free plan** the app sleeps without visitors; an overdue visit is made when it wakes up.

**Going back**: start with `TOUCHDOWN_UNI_SYNC=0` (on Render: Environment > `TOUCHDOWN_UNI_SYNC` > `0`). The app then
works as before; the extra tables `uni_sites`, `uni_pages` and `uni_answers` are ignored. To remove the code too, go back
to the `main` branch: everything is on the branch `uni-website-sync`.

## AI assistant (optional, `app/assistant/`)

With a DeepSeek key, questions in normal language are answered from the university's website and the FAQ. Needs the
university websites feature.

1. Create a key at https://platform.deepseek.com/api_keys and add a small balance.
2. Local: put `DEEPSEEK_API_KEY=sk-...` in a file `.env` in this folder (git ignores it), then run `./run_local.sh`.
   On Render: Environment > `DEEPSEEK_API_KEY`.

How an answer is made:

1. **Search**: vector embeddings (`bge-small-en-v1.5`, runs inside the app, 66 MB) and word matching find the 8 closest sections.
2. **Write**: DeepSeek may use only those sections and must quote them word for word.
3. **Check by code**: every quote must exist, and every number, month, link and email address must be in the quoted sections.
   The app itself works out which dates are over.
4. **Check by a second AI call**: is everything supported, does it fit this student, is an important condition missing?

The topic policy is in `app/scope.py`: it only answers questions about the university, courses, admission and preparing for studies; anything else ("What is the capital of India?") is refused before anything is searched, without a ticket, also when the AI is off. Of a mixed question only the study part is answered. Questions
that the sources do not answer get "I do not have the required information" (with related pages of the university, if any); nothing comes from the AI's own knowledge.
It is a RAG system (retrieval-augmented generation): nothing is trained, its knowledge is the stored website text, so a new or changed page is known
after the next visit. `venv/bin/python tests/evaluate_rag.py` measures it with 71 real questions; run it after changing prompts or the search. A vague question is asked back once before anything goes to a counsellor. General facts about Germany come from official pages listed in
`app/assistant/guide.py`; check them once a year. A refused answer may be corrected twice. After that, or if the sources do not answer the question, a counsellor gets it. If
DeepSeek is down or has no balance, the app answers as it does without AI, and admins see the reason under **Websites**.
Admins can test questions there too. Limits: 40 AI answers per student and day, 600 in total (`agent.py`).

- **Privacy**: the question goes to DeepSeek, which processes data in China
  ([privacy policy](https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html)). Names, email addresses, phone
  and passport numbers are removed first, but a student can still write something personal. The question page says so, and
  students can switch the AI off there. Get the university's data protection officer to agree before real students use it.
- **Not perfect**: the checks make wrong answers unlikely, not impossible. Mistakes on the website itself can be repeated.
- **Off**: `TOUCHDOWN_AI=0`, or no key.

## Reviews (optional, `app/reviews.py`)

Students give 1 to 5 stars, a public text and a private wish for what to improve (one review per account, can be changed
or deleted). The stars count at once; the text is public after an admin publishes it under **Reviews**, where admins can
also reply and see the most wanted improvements. The overview shows the average and the latest three texts. The average
also counts reviews that are not published. **Off**: `TOUCHDOWN_REVIEWS=0`.

## Accounts

Passwords are hashed with PBKDF2-SHA256 (200,000 rounds, random salt). A log-in sets an HttpOnly session cookie
valid for 14 days; only a SHA-256 hash of the cookie token is stored. Students sign up themselves at `/signup`, which
also builds their timeline. Counsellor and admin accounts are created by an admin at `/admin/users`.

Demo accounts created on first start (remove them before real use):

| Role | Email | Password |
|---|---|---|
| Student (Aarav; also `diya.demo@` and `kabir.demo@`) | `aarav.demo@example.com` | `student123` |
| Counsellor | `counsellor@touchdown.test` | `counsel123` |
| Admin | `admin@touchdown.test` | `admin123` |

The overview and survey pages stay public so survey links work without an account.

## Demo script (5 minutes)

1. **Overview** – the problem in one sentence and the live numbers.
2. Log in as the demo student. **My journey** shows *Aarav (demo)*: timeline with real due dates for Nordstadt, including the university's own
   semester-fee deadline. Tick a step and watch the progress bar.
3. **My questions** (from Aarav's page) – ask "How long does the visa take?" (answered) and "Can I bring my scooter from India?"
   (sent to a counsellor).
4. Log out and log in as the counsellor. **Student queries** – answer the scooter question with *Add to FAQ* ticked. Go back to **Ask** and ask it again: now
   it is answered automatically, and Aarav sees the counsellor's answer under *Questions I asked*.
5. Log in as the admin. **Survey** → fill in the institution survey, then **Insights**: the numbers and the pricing table update.
6. **Data** – download `survey_students.csv` to show the raw data.

## Project structure

```
app/
  main.py         routes, role checks and JSON API
  auth.py         accounts, password hashing, sessions
  db.py           SQLite schema and helpers
  cloud.py        stores the data in Firestore when hosted
  journey.py      personal timeline from the rules table
  unisync/        optional: university websites (reader, matching, scheduler, admin pages)
  assistant/      optional: AI answers (vectors, DeepSeek, fact checks)
  reviews.py      optional: student reviews
  faq_engine.py   TF-IDF matching, coverage check, escalation
  insights.py     survey statistics, Wilson intervals, pricing tiers
  seed.py         demo universities, rules, FAQs and synthetic surveys
  templates/      pages (Jinja)
  static/         stylesheet (white and red #C8102E theme, colours are tokens at the top)
tests/            pytest suite (103 tests)
```

JSON endpoints: `POST /api/ask`, `GET /api/insights`, `GET /api/students/{id}`, `POST /api/tasks/{id}/toggle`,
`GET /api/export/{table}.csv`. All of them need a logged-in session cookie.

## Tests

```powershell
python -m pytest -q
```

## Not in the prototype yet

- Password reset and email verification.
- Email notifications for answered tickets and upcoming deadlines.
- Real partner-university rules and the real survey data.

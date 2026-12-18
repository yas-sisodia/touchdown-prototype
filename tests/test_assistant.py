"""The AI assistant with a pretend DeepSeek: only checked answers reach students, everything else goes to a counsellor."""
import hashlib
import json
import re
from datetime import date

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db, scope
from app.assistant import agent, deepseek, help as helpmod, verify
from app.main import create_app
from test_cloud import FakeFirestore
from test_unisync import ADMIN, Web, ask, student

GOOD = {"supported": True, "fits": True, "complete": True, "reason": ""}
FEE = "The semester contribution is 199 € per semester"


def embed(text):
    """Words that are the same give vectors that are close."""
    v = np.full(384, 1e-6, dtype=np.float32)
    for w in re.findall(r"[a-z]{4,}", text.lower()):
        v[int(hashlib.md5(w[:5].encode()).hexdigest(), 16) % 384] += 1
    return v / np.linalg.norm(v)


class Ai:
    """Quotes `quote` from whichever source has it and says `answer`."""
    def __init__(self):
        self.answer, self.quote, self.verdict, self.error, self.sent = "You pay 199 € per semester.", FEE, GOOD, None, []

    def ask(self, system, user, max_tokens=900):
        self.sent.append(user)
        if self.error:
            raise deepseek.AiError(self.error)
        if system == agent.CHECK:
            return self.verdict
        parts = re.split(r"\[Source (\d+)\]", user)
        n = next((int(a) for a, b in zip(parts[1::2], parts[2::2]) if self.quote in b), None)
        return {"answerable": True, "answer": self.answer, "quotes": [{"source": n, "quote": self.quote}]} if n else {"answerable": False}


def build(web, ai, **kw):
    app = create_app(uni_sync=True, ai=ai, embed=embed, **kw)
    c = TestClient(app)
    c.conn, c.service, c.assistant, c.ai = app.state.conn, app.state.website, app.state.assistant, ai
    c.service.new_site = web.site
    return c


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "CLOSE_ENOUGH", 0.15)
    c = build(Web(), Ai(), db_path=str(tmp_path / "t.db"))
    c.post("/login", data=ADMIN)
    c.post("/admin/websites", data={"name": "Test University", "website": "www.test.example"})
    site = db.one(c.conn, "SELECT * FROM uni_sites WHERE url LIKE '%test.example%'")
    assert c.service.sync(site["id"]) is None and c.assistant.prepare() == 2
    c.uni, c.site = site["university_id"], site["id"]
    student(c, c.uni)
    return c


Q = "how much semester contribution must I pay for my studies"


def test_checked_answer_with_its_source(client):
    r = ask(client, Q)
    w = r["website"]
    assert r["auto_answered"] and r["answer"] == "You pay 199 € per semester." and w["ai"]
    assert w["sections"][0]["url"] == "https://www.test.example/en/fees/" and w["sections"][0]["text"] == FEE
    page = client.get("/ask").text
    assert "You pay 199 € per semester." in page and "AI answer with source" in page and "DeepSeek" in page


@pytest.mark.parametrize("change", [
    {"answer": "You pay 299 € per semester."}, {"answer": "You pay 199 € until 15 July."}, {"answer": "Write to fees@uni.example, 199 €."},
    {"quote": "not in any source"}, {"verdict": {**GOOD, "supported": False}}, {"verdict": {**GOOD, "fits": False}},
    {"verdict": {**GOOD, "complete": False}}, {"verdict": {}}])
def test_anything_unproven_goes_to_a_counsellor(client, change):
    for k, v in change.items():
        setattr(client.ai, k, v)
    r = ask(client, Q)
    assert not r["auto_answered"] and r["answer"] is None and r["ticket_id"]


def test_the_apps_own_date_line_is_not_a_quote(client, monkeypatch):
    real = client.ai.ask
    def with_note(system, user, n=900):
        out = real(system, user, n)
        for q in out.get("quotes", []):
            q["quote"] += "\n(Already over: 15 December 2020)"
        return out
    monkeypatch.setattr(client.ai, "ask", with_note)
    assert ask(client, Q)["website"]["sections"][0]["text"] == FEE


def test_without_deepseek_the_app_works_as_before(client):
    client.ai.error = "The DeepSeek account has no balance left."
    r = ask(client, "What fees do I have to pay?")
    assert r["auto_answered"] and not r["website"].get("ai") and "199" in r["answer"]
    client.cookies.clear()
    client.post("/login", data=ADMIN)
    assert "no balance left" in client.get("/admin/websites").text
    assert "could not be used" in client.get(f"/admin/websites/{client.site}?q=What fees do I have to pay?").text


def test_admin_can_try_a_question(client):
    client.cookies.clear()
    client.post("/login", data=ADMIN)
    url = f"/admin/websites/{client.site}?q={Q}"
    assert "You pay 199 € per semester." in client.get(url).text
    client.ai.verdict = {**GOOD, "complete": False, "reason": "leaves out the exception"}
    assert "leaves out the exception" in client.get(url).text
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM questions WHERE text = ?", (Q,)) == 0


def test_nothing_personal_is_sent(client):
    ask(client, "I am Meera, meera@example.com, +49 151 23456789, passport C01X00T47. How much semester contribution?")
    sent = " ".join(client.ai.sent)
    assert client.ai.sent and "semester contribution?" in sent
    assert not [x for x in ("Meera", "meera", "23456789", "C01X00T47") if x in sent]


def test_student_can_switch_the_ai_off(client):
    r = client.post("/api/ask", json={"text": "What fees do I have to pay?", "ai": False}).json()
    assert r["auto_answered"] and not r["website"].get("ai") and not client.ai.sent
    ask(client, "and the semester contribution?")       # the earlier question stays private
    assert "question just before" not in client.ai.sent[0]


def test_follow_up_question_knows_the_one_before(client):
    ask(client, Q)
    client.ai.sent.clear()
    ask(client, "and for the semester contribution?")
    assert f"question just before: {Q}" in client.ai.sent[1]


def test_greeting_is_not_a_ticket(client):
    n = db.scalar(client.conn, "SELECT COUNT(*) FROM questions")
    assert "Hi!" in ask(client, "Hello!")["greeting"] and "welcome" in ask(client, "thank you so much")["greeting"]
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM questions") == n


def test_daily_limit(client, monkeypatch):
    monkeypatch.setattr(agent, "PER_DAY", 1)
    assert ask(client, Q)["website"]["ai"]
    n = len(client.ai.sent)
    ask(client, Q)
    assert len(client.ai.sent) == n


def test_changed_page_gets_new_vectors(client):
    client.assistant.ai.quote, client.assistant.ai.answer = "The semester contribution is 222 € per semester", "It is 222 €."
    assert not ask(client, Q)["auto_answered"]
    web = client.service.new_site.__self__
    web.pages["/en/fees/"] = web.pages["/en/fees/"].replace("199", "222")
    assert client.service.sync(client.site) is None
    assert client.assistant.prepare() == 1 and client.assistant.prepare() == 0
    assert ask(client, Q)["answer"] == "It is 222 €."


def test_vectors_survive_a_restart_on_firestore(monkeypatch):
    monkeypatch.setattr(agent, "CLOSE_ENOUGH", 0.15)
    monkeypatch.setenv("ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "long-secret")
    store, web = FakeFirestore(), Web()
    c = build(web, Ai(), firestore=store)
    c.service.add("Test University", "www.test.example", visit=False)
    site = db.one(c.conn, "SELECT * FROM uni_sites WHERE url LIKE '%test.example%'")
    c.service.sync(site["id"])
    assert c.assistant.prepare() == 2 and len(store.data["ai_vectors"]) == 2
    again = build(web, Ai(), firestore=store)
    assert again.assistant.prepare() == 0
    assert again.assistant.think(Q, site["university_id"])["answer"] == "You pay 199 € per semester."


def test_off_without_a_key(tmp_path):
    app = create_app(str(tmp_path / "off.db"), uni_sync=True)
    assert app.state.assistant is None and not db.scalar(app.state.conn, "SELECT COUNT(*) FROM sqlite_master WHERE name = 'ai_vectors'")


SOURCE = [{"heading": "Fees", "path": "Fees", "text": "Non-EU students pay 1,500 euros per semester – due by 1. March 2099.\nMail: info[at]uni.example"}]


@pytest.mark.parametrize("answer,quote,ok", [
    ("You pay 1.500 € by 1 March 2099.", "Non-EU students pay 1,500 euros per semester - due by 1. March 2099.", True),
    ("You pay €1500. Write to info@uni.example.", "Non-EU students pay 1,500 euros", True),
    ("You may pay 1,500 €.", "Non-EU students pay 1,500 euros", True),
    ("You pay 1,600 €.", "Non-EU students pay 1,500 euros", False),
    ("Pay by 1 May 2099.", "Non-EU students pay 1,500 euros", False),
    ("See https://uni.example/fees", "Non-EU students pay 1,500 euros", False),
    ("You pay 1,500 €. Others do not need to pay.", "Non-EU students pay 1,500 euros", False),
    ("You pay 1,500 €. The rest is not stated here.", "Non-EU students pay 1,500 euros", False),
    ("EU students pay.", "EU students pay nothing", False), ("", "Non-EU students pay 1,500 euros", False)])
def test_fact_check(answer, quote, ok):
    assert (verify.problem(answer, [{"source": 1, "quote": quote}], SOURCE) is None) == ok


def test_only_the_app_judges_dates():
    y = date.today().year
    assert agent.over(f"Apply by 15. January {y - 1} or 3 May {y + 1}") == f"15 January {y - 1}"
    assert verify.time_problem("The deadline is today.", False) and verify.time_problem("It has already passed.", False)
    assert verify.time_problem("It has already passed.", True) is None and verify.time_problem("Pass over your form.", False) is None


def test_deepseek_client():
    replies = [httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}),
               httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"a": 1})}}], "usage": {"total_tokens": 7}}),
               httpx.Response(402)]
    ds = deepseek.DeepSeek("k", httpx.MockTransport(lambda r: replies.pop(0)))
    assert ds.ask("json", "x") == {"a": 1} and ds.tokens == 7       # blank text is tried again
    with pytest.raises(deepseek.AiError, match="balance"):
        ds.ask("json", "x")


def test_a_vague_question_is_asked_back_once(client, monkeypatch):
    monkeypatch.setattr(client.ai, "ask", lambda s, u, n=900: {"answerable": False, "ask": "Which semester do you mean?"})
    n = db.scalar(client.conn, "SELECT COUNT(*) FROM questions")
    assert ask(client, "contribution deadline semester") == {"clarify": "Which semester do you mean?"}
    assert db.scalar(client.conn, "SELECT COUNT(*) FROM questions") == n
    r = client.post("/api/ask", json={"text": "winter", "first": "contribution deadline semester"}).json()
    assert r["ticket_id"]
    assert db.scalar(client.conn, "SELECT text FROM questions ORDER BY id DESC") == "contribution deadline semester (winter)"


def test_asking_back_must_not_contain_facts(client, monkeypatch):
    monkeypatch.setattr(client.ai, "ask", lambda s, u, n=900: {"answerable": False, "ask": "Did you know it is 500 €?"})
    assert ask(client, "contribution deadline semester")["ticket_id"]


def test_other_universities_never_mix(client):
    docs = client.assistant._pool(None)[1]
    assert not [d for d in docs if "Nordstadt" in d["heading"] + d["text"]] and [d for d in docs if d.get("general")]


def test_a_student_may_ask_about_another_university_in_the_list(client):
    r = client.post("/api/ask", json={"text": Q, "university_id": 4}).json()        # HS Aalen, not read in tests
    assert r["not_connected"] and not r["auto_answered"]
    assert client.post("/api/ask", json={"text": Q, "university_id": 1}).status_code == 400     # demo data, not in the list
    page = client.get("/ask").text
    assert "Aalen University" in page and "Nordstadt" not in page


def test_learning_tips_come_from_the_checked_links(client, monkeypatch):
    title, what, url = helpmod.LEARN[0]
    def write(system, user, n=900):
        if system != agent.WRITE:
            return GOOD
        number = int(re.findall(r"\[Source (\d+)\](?=[^\[]*" + re.escape(title) + ")", user)[0])
        return {"answerable": True, "answer": f'Start with "{title}".', "quotes": [{"source": number, "quote": title}]}
    monkeypatch.setattr(client.ai, "ask", write)
    r = ask(client, "best video about how a neural network learns")
    assert r["auto_answered"] and [x["url"] for x in r["website"]["sections"]] == [url]


def test_no_answer_shows_the_closest_pages_and_invents_nothing(client, monkeypatch):
    monkeypatch.setattr(client.ai, "ask", lambda s, u, n=900: {"answerable": False, "answer": "Invented!", "kind": "information", "closest": [1, 99, "x", True]})
    r = ask(client, "what is the student union contribution used for on campus")
    w = r["website"]
    assert w["near"] and r["answer"] == agent.NEAR and len(w["sections"]) == 1 and not r["ticket_id"] and "Invented" not in str(r)
    assert "Closest pages, no answer" in client.get("/ask").text
    assert client.post(f"/api/questions/{r['question_id']}/escalate").status_code == 200        # a counsellor is one click away


@pytest.mark.parametrize("text,out", [("is my semester contribution and tuition refundable", {"kind": "information", "closest": [1]}),     # official: never without a person
                                      ("what about the student union contribution", {"kind": "information", "closest": "x"}),
                                      ("what about the student union contribution", {"kind": "earlier", "closest": [1]}),
                                      ("what about the student union contribution", {"closest": [1]})])
def test_unanswered_questions_still_reach_a_counsellor(client, monkeypatch, text, out):
    monkeypatch.setattr(client.ai, "ask", lambda s, u, n=900: {"answerable": False, **out})
    assert ask(client, text)["ticket_id"]


def test_off_topic_makes_no_ticket(client, monkeypatch):
    monkeypatch.setattr(client.ai, "ask", lambda s, u, n=900: {"kind": "off"})
    assert "only answer questions about the university" in ask(client, "who wins the football match")["greeting"]


def test_the_state_of_a_university_is_not_invented():
    source = [{"heading": "Fees in Baden-Württemberg", "path": "x", "text": "Students pay 1,500 euros in Baden-Württemberg."}]
    quotes = [{"source": 1, "quote": "Students pay 1,500 euros in Baden-Württemberg."}]
    assert "state" in verify.problem("Nordstadt is not in Baden-Württemberg.", quotes, source)
    assert verify.problem("Students pay 1,500 euros in Baden-Württemberg.", quotes, source) is None


def test_counsellor_finds_texts_without_the_ai(client):
    client.ai.quote = "no source has this"
    tid = ask(client, Q)["ticket_id"]
    client.ai.sent.clear()
    client.cookies.clear()
    client.post("/login", data=ADMIN)
    found = client.get(f"/api/tickets/{tid}/sources").json()["sources"]
    assert any("199" in s["text"] for s in found) and not client.ai.sent


def test_curriculum_page_comes_first_only_when_asked_what_is_taught(client):
    from app.unisync import match
    base = "https://x.example/study-programmes/it/master/data-analytics/"
    docs = [{"heading": "Data Analytics", "context": "", "text": "Language English, application deadline 15 May", "title": "Data Analytics (Master)", "url": base, "path": "", "programme": True},
            {"heading": "1st semester", "context": "Data Analytics", "text": "Modules: Statistics, Databases", "title": "Data Analytics - Curriculum (Master)", "url": base + "curriculum/", "path": "", "programme": True}]
    client.assistant._pool = lambda uni: (0, docs, np.array([embed(d["title"] + d["text"]) for d in docs]), np.array([0, 1]), match.SiteIndex(docs, ""))
    first = lambda q: client.assistant.search(q, 1)[0][0]["heading"]
    assert first("which modules does data analytics have") == "1st semester"
    assert first("data analytics application deadline") == "Data Analytics"


CAPITAL = "what is the capital of india"


def judged(client, monkeypatch, **out):
    real, seen = client.ai.ask, []
    def ask_ai(system, user, n=900):
        seen.append(system)
        return out if system == scope.POLICY else real(system, user, n)
    monkeypatch.setattr(client.ai, "ask", ask_ai)
    return seen


def stored(client):
    return db.scalar(client.conn, "SELECT COUNT(*) FROM questions"), db.scalar(client.conn, "SELECT COUNT(*) FROM tickets")


def test_the_topic_is_checked_before_anything_is_searched(client, monkeypatch):
    seen, before = judged(client, monkeypatch, kind="off"), stored(client)
    assert ask(client, CAPITAL) == {"greeting": scope.OFF}
    assert seen == [scope.POLICY] and stored(client) == before


def test_only_the_study_part_of_a_mixed_question_is_answered(client, monkeypatch):
    judged(client, monkeypatch, kind="mixed", study_part=Q)
    r = ask(client, f"{CAPITAL} and {Q}")
    assert r["answer"] == scope.PART + "You pay 199 € per semester."
    assert not any(CAPITAL in x for x in client.ai.sent)


def test_the_ai_may_not_reword_a_mixed_question(client, monkeypatch):
    judged(client, monkeypatch, kind="mixed", study_part="Which visa do I need?")
    assert ask(client, f"{CAPITAL} and {Q}") == {"greeting": scope.OFF}


@pytest.mark.parametrize("text", [CAPITAL, "for my admission I need to know the capital of india", "who is the chancellor of germany",
                                  "how many states does germany have", "can you write me a poem", "best pizza recipe", "asdfgh"])
def test_the_topic_rule_also_holds_without_ai(client, text):
    before = stored(client)
    assert client.post("/api/ask", json={"text": text, "ai": False}).json() == {"greeting": scope.OFF}      # switched off by the student
    client.ai.error = "down"
    assert ask(client, text) == {"greeting": scope.OFF} and stored(client) == before


def test_questions_about_studying_pass_the_rule_without_ai(client):
    for row in db.rows(client.conn, "SELECT question AS t FROM faqs UNION SELECT title FROM rules"):
        assert not scope.off_topic(client.conn, row["t"]), row["t"]
    for text in ("why was I rejected", "I lost my passport", "wann ist die Bewerbungsfrist", "is cyber security offered for my studies",
                 "how do I find a room", "how much does HTW Berlin charge", "can I work 20 hours", "can my wife come with me", "what should a motivation letter contain", "is the city expensive", "I feel lonely here"):
        assert not scope.off_topic(client.conn, text), text

"""Turns survey answers and usage logs into the numbers the client needs:
demand validation, pain points, willingness to pay, and a B2B pricing proposal."""
import math
from collections import Counter
from statistics import mean, median

from . import db

COUNSELLOR_COST_EUR_H = 25   # assumption, shown on the page


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion k/n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - h) / d), min(1.0, (c + h) / d))


def quantile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def share(rows, pred):
    n = len(rows)
    k = sum(1 for r in rows if pred(r))
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else 0.0,
            "lo": round(100 * lo, 1), "hi": round(100 * hi, 1)}


def students(conn) -> dict:
    rs = db.rows(conn, "SELECT * FROM survey_students")
    if not rs:
        return {"n": 0}
    return {
        "n": len(rs),
        "synthetic": sum(r["synthetic"] for r in rs),
        "confused": share(rs, lambda r: r["confusion"] >= 4),
        "would_use": share(rs, lambda r: r["would_use"] >= 4),
        "hours_median": median(r["hours_spent"] for r in rs),
        "hours_mean": round(mean(r["hours_spent"] for r in rs), 1),
        "pains": Counter(r["top_pain"] for r in rs).most_common(),
        "channels": Counter(r["channel"] for r in rs).most_common(),
        "stages": Counter(r["stage"] for r in rs).most_common(),
        "confusion_hist": [sum(1 for r in rs if r["confusion"] == v) for v in range(1, 6)],
        "wtp": {"median": median(r["wtp_eur"] for r in rs),
                "q1": quantile([r["wtp_eur"] for r in rs], 0.25),
                "q3": quantile([r["wtp_eur"] for r in rs], 0.75),
                "zero": share(rs, lambda r: r["wtp_eur"] == 0)},
        "wtp_bins": _bins([r["wtp_eur"] for r in rs], [0, 20, 40, 60, 80, 100, 10_000],
                          ["0-19", "20-39", "40-59", "60-79", "80-99", "100+"]),
    }


def _bins(xs, edges, labels):
    out = [0] * (len(edges) - 1)
    for x in xs:
        for i in range(len(edges) - 1):
            if edges[i] <= x < edges[i + 1]:
                out[i] += 1
                break
    return list(zip(labels, out))


BANDS = [("Starter", 0, 150), ("Growth", 150, 400), ("Enterprise", 400, 10**9)]


def institutions(conn, auto_rate: float) -> dict:
    rs = db.rows(conn, "SELECT * FROM survey_institutions")
    if not rs:
        return {"n": 0}
    tiers = []
    for name, lo, hi in BANDS:
        band = [r for r in rs if lo <= r["students_per_year"] < hi]
        if not band:
            continue
        wtp = [r["wtp_month_eur"] for r in band]
        hours = [r["repetitive_hours_week"] for r in band]
        # price at the 40th percentile of stated WTP: most of the band says yes, room to upsell
        price = int(round(quantile(wtp, 0.4) / 10) * 10)
        saved_h_month = median(hours) * auto_rate * 4.33
        value = saved_h_month * COUNSELLOR_COST_EUR_H
        tiers.append({"name": name, "range": f"{lo}-{hi - 1}" if hi < 10**9 else f"{lo}+", "n": len(band),
                      "price": price, "wtp_median": median(wtp),
                      "accept": round(100 * sum(w >= price for w in wtp) / len(wtp)),
                      "hours_week": round(median(hours), 1), "saved_h_month": round(saved_h_month, 1),
                      "value_eur": round(value), "roi": round(value / price, 1) if price else None})
    return {
        "n": len(rs),
        "synthetic": sum(r["synthetic"] for r in rs),
        "by_type": Counter(r["org_type"] for r in rs).most_common(),
        "hours_median": median(r["repetitive_hours_week"] for r in rs),
        "share_median": median(r["share_repetitive_pct"] for r in rs),
        "interested": share(rs, lambda r: r["interest"] >= 4),
        "models": Counter(r["preferred_model"] for r in rs).most_common(),
        "tools": Counter(r["current_tool"] for r in rs).most_common(),
        "wtp_median": median(r["wtp_month_eur"] for r in rs),
        "tiers": tiers,
    }


def usage(conn) -> dict:
    q = db.one(conn, "SELECT COUNT(*) AS n, COALESCE(SUM(auto_answered),0) AS auto FROM questions")
    return {
        "students": db.scalar(conn, "SELECT COUNT(*) FROM students"),
        "questions": q["n"],
        "auto": q["auto"],
        "auto_rate": round(q["auto"] / q["n"], 3) if q["n"] else 0.0,
        "open_tickets": db.scalar(conn, "SELECT COUNT(*) FROM tickets WHERE status = 'open' AND deleted_at IS NULL"),
        "answered_tickets": db.scalar(conn, "SELECT COUNT(*) FROM tickets WHERE status = 'answered'"),
        "faqs": db.scalar(conn, "SELECT COUNT(*) FROM faqs"),
        "faqs_from_counsellors": db.scalar(conn, "SELECT COUNT(*) FROM faqs WHERE source = 'counsellor'"),
        "tasks_done": db.scalar(conn, "SELECT COUNT(*) FROM student_tasks WHERE done = 1"),
        "tasks_total": db.scalar(conn, "SELECT COUNT(*) FROM student_tasks"),
        "overdue": db.scalar(conn, "SELECT COUNT(*) FROM student_tasks WHERE done = 0 AND due_date < date('now')"),
    }


def all_insights(conn) -> dict:
    u = usage(conn)
    # the measured auto-answer rate from the FAQ bot feeds the time-saved estimate;
    # fall back to 50% until enough questions have been asked
    auto_rate = u["auto_rate"] if u["questions"] >= 20 else 0.5
    return {"usage": u, "students": students(conn), "institutions": institutions(conn, auto_rate),
            "auto_rate_used": auto_rate, "auto_rate_measured": u["questions"] >= 20,
            "counsellor_cost": COUNSELLOR_COST_EUR_H}

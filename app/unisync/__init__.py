"""Optional add-on: keeps a copy of university website text and answers student questions from it.

Off unless TOUCHDOWN_UNI_SYNC=1. The core app only touches it through the Service object made in main.py;
with the switch off, no table, page or background thread of this package exists.

    fetch.py    finds and downloads public pages, and splits them into headed sections
    match.py    decides whether a section answers a question confidently enough
    service.py  database tables, the scheduler thread, and the admin page
"""
import os


def enabled() -> bool:
    return os.environ.get("TOUCHDOWN_UNI_SYNC", "").strip().lower() in ("1", "true", "yes", "on")

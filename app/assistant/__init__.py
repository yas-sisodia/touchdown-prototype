"""Optional add-on: answers in plain words, written by DeepSeek from checked sources only.

On when DEEPSEEK_API_KEY is set (and TOUCHDOWN_AI is not 0) and the university websites add-on is on.

    embed.py     turns text into vectors with a small model that runs inside the app (DeepSeek has no embeddings)
    deepseek.py  one call to the DeepSeek API
    verify.py    checks in plain code that an answer says nothing its sources do not say
    agent.py     search, answer, check; and the vectors kept in the database
"""
import os


def enabled() -> bool:
    return bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()) and os.environ.get("TOUCHDOWN_AI", "1").strip() != "0"

"""One JSON answer from DeepSeek. https://api-docs.deepseek.com/"""
import json
import os

import httpx

URL = "https://api.deepseek.com/chat/completions"
MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
MEANING = {401: "DeepSeek does not accept the API key.", 402: "The DeepSeek account has no balance left.",
           429: "DeepSeek is receiving too many requests."}


class AiError(Exception):
    """The AI service could not be used; the message is meant for the admin."""


class DeepSeek:
    def __init__(self, key: str, transport=None):
        self.client = httpx.Client(headers={"Authorization": f"Bearer {key}"}, transport=transport,
                                   timeout=httpx.Timeout(12, connect=6))
        self.tokens = 0         # since the server started

    def ask(self, system: str, user: str, max_tokens: int = 900) -> dict:
        body = {"model": MODEL, "temperature": 0, "max_tokens": max_tokens, "thinking": {"type": "disabled"},
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        for attempt in (1, 2):      # DeepSeek documents that JSON mode sometimes returns blank text
            try:
                r = self.client.post(URL, json=body)
            except httpx.HTTPError as e:
                if attempt == 1:
                    continue
                raise AiError(f"DeepSeek did not respond ({type(e).__name__}).")
            if r.status_code != 200:
                if r.status_code >= 500 and attempt == 1:
                    continue
                raise AiError(MEANING.get(r.status_code, f"DeepSeek answered with error {r.status_code}."))
            try:
                data = r.json()
                self.tokens += data.get("usage", {}).get("total_tokens", 0)
                out = json.loads(data["choices"][0]["message"]["content"])
                if isinstance(out, dict):
                    return out
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        raise AiError("DeepSeek returned an unreadable answer.")

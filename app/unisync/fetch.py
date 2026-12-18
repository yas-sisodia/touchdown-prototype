"""Reads a university website politely: public pages only, robots.txt respected, one page at a time."""
import ipaddress
import re
import socket
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

AGENT = "UniInfoBot"
HEADERS = {"User-Agent": f"{AGENT}/0.1", "Accept-Language": "en,de;q=0.5"}
MAX_PAGES = 70
MAX_BYTES = 4_000_000
MAX_SITEMAPS = 12
DELAY = 0.4          # seconds between requests to the same site
MIN_TEXT, MAX_TEXT = 40, 4000

# What new international students ask about, as it appears in page addresses (English and German).
WANTED = {
    "international": 3, "applic": 4, "apply": 4, "bewerb": 4, "admission": 4, "zulassung": 4, "enrol": 4,
    "immatrikul": 4, "einschreib": 4, "accommod": 4, "housing": 4, "living": 4, "wohn": 4, "dorm": 4, "fee": 4,
    "gebuehr": 4, "beitrag": 3, "tuition": 4, "scholarship": 4, "stipend": 4, "semester": 3, "termine": 3,
    "deadline": 4, "fristen": 4, "visa": 4, "visum": 4, "insurance": 4, "versicherung": 4, "arrival": 4,
    "start-of-studies": 4, "studienstart": 4, "studienbeginn": 4, "language": 2, "sprach": 2, "advis": 2,
    "beratung": 2, "student-service": 4, "student-department": 2, "for/students": 3, "prospective": 3,
    "life-on-campus": 3, "mensa": 2, "canteen": 2, "library": 1, "exchange": 3, "erasmus": 2, "faq": 4,
    "portal": 2, "easy-read": -9, "contact": 1, "costs": 4, "financ": 2, "welcome": 3, "orientation": 3,
}
# News goes out of date, and people are not asked about.
UNWANTED = re.compile(r"/(person|people|staff|aktuelles|press|presse|research|forschung|news(?!/events?/)|"
                      r"search|suche|imprint|impressum|datenschutz|privacy|alumni|"
                      r"start-up-campus|calls-for-proposals|e-invoice|public-notifications|whistleblower[^/]*|easy-read)(/|$)", re.I)
# One page per degree programme: language, deadline, admission. They repeat the same headings with different answers, so they are
# kept apart from the other pages (see match.SiteIndex and Assistant.search).
PROGRAMME = re.compile(r"/(study-program(me)?s?|degree-program(me)?s?|courses-of-study|studienangebot|studiengaenge)/.+", re.I)
PROGRAMME_PARTS = re.compile(r"/(team|abstracts[^/]*|sign-up[^/]*|persons?|news|projects?|downloads?|testimonials?)(/|$)", re.I)
MAX_PROGRAMMES = 170
MAX_OTHERS = 160      # all other public pages (facilities, library, campus, events), shortest addresses first
LEVEL = re.compile(r"/(bachelor|master|part-time|further-education)s?/[^/]+", re.I)
FILES = re.compile(r"\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4|mp3|ics|css|js|xml)$", re.I)


class SiteError(Exception):
    """A problem the admin can understand and act on."""


def normalise_url(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        raise SiteError("Enter the university's website.")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urlsplit(raw)
        host, port = (p.hostname or "").lower(), p.port
    except ValueError:
        raise SiteError("That website address is not valid.")
    if p.scheme not in ("http", "https") or "." not in host or p.username or p.password or port not in (None, 80, 443):
        raise SiteError("Enter a public website address such as https://www.hs-aalen.de/")
    return urlunsplit((p.scheme, host, p.path or "/", "", ""))


def check_public(url: str) -> None:
    """Never let a website address point the server at the local computer or network."""
    host = urlsplit(url).hostname or ""
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise SiteError(f"The website {host} could not be found. Check the address.")
    if not found or not all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found):
        raise SiteError("That address is not a public website.")


def check_peer(response) -> None:
    """The same check for the address that was really connected to: the name may have pointed elsewhere a moment later."""
    stream = response.extensions.get("network_stream")
    peer = stream.get_extra_info("server_addr") if stream else None
    if peer and not ipaddress.ip_address(peer[0].split("%")[0]).is_global:
        raise SiteError("That address is not a public website.")


def base_host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


class Site:
    """One visit to one website."""

    def __init__(self, url: str, transport=None, check=check_public, delay: float = DELAY):
        self.url, self.host, self.check, self.delay = url, base_host(url), check, delay
        self.client = httpx.Client(headers=HEADERS, timeout=20, follow_redirects=False, transport=transport)
        self.robots = None
        self.last = 0.0

    def close(self):
        self.client.close()

    def same_site(self, url: str) -> bool:
        h = base_host(url)
        return urlsplit(url).scheme in ("http", "https") and (h == self.host or h.endswith("." + self.host))

    def get(self, url: str) -> tuple[int, str, str, str]:
        """(status, final address, content type, text). Every redirect step is checked like a new address."""
        for _ in range(6):
            if not self.same_site(url):
                raise SiteError(f"{url} leads to a different website.")
            if self.robots and not self.robots.can_fetch(AGENT, url):
                return 403, url, "", ""
            self.check(url)
            wait = self.last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                with self.client.stream("GET", url) as r:
                    check_peer(r)
                    if r.is_redirect:
                        url = urljoin(url, r.headers.get("location", ""))
                        continue
                    body = b""
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            return 413, url, "", ""
                    kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    return r.status_code, url, kind, body.decode(r.encoding or "utf-8", "replace")
            finally:
                self.last = time.monotonic()
        raise SiteError(f"{url} redirects too many times.")

    def discover(self) -> list[str]:
        """The most useful page addresses: from the sitemap plus the links on the start pages."""
        root = "{0.scheme}://{0.netloc}".format(urlsplit(self.url))
        robots = RobotFileParser()
        maps = []
        try:
            status, _, _, text = self.get(root + "/robots.txt")
            if status == 200:
                robots.parse(text.splitlines())
                maps = robots.site_maps() or []
            elif status in (401, 403):
                robots.disallow_all = True
            else:
                robots.parse([])
        except httpx.HTTPError as e:
            raise SiteError(f"The website did not respond ({type(e).__name__}).")
        self.robots = robots

        status, home, _, html = self.get(self.url)
        if status != 200:
            raise SiteError("The website does not allow automated reading." if status in (401, 403)
                            else f"The website answered with error {status}.")
        found = {home: None}
        starts = [(home, html)]
        links = read_links(html, home)
        english = next((u for u in links if self.same_site(u) and re.search(r"/(en|english)/?$", u)), None)
        if english and english != home:
            try:
                s, u, _, h = self.get(english)
                if s == 200:
                    starts.append((u, h))
            except (httpx.HTTPError, SiteError):
                pass
        for u, h in starts:
            found.update(dict.fromkeys(read_links(h, u)))

        queue, seen = list(dict.fromkeys(maps or [root + "/sitemap.xml"])), set()
        while queue and len(seen) < MAX_SITEMAPS:
            m = queue.pop(0)
            if m in seen or not self.same_site(m):
                continue
            seen.add(m)
            try:
                s, _, _, text = self.get(m)
                pages, more = read_sitemap(text) if s == 200 else ([], [])
            except (httpx.HTTPError, SiteError):
                continue
            found.update(dict.fromkeys(pages))
            queue += [x for x in more if not re.search(r"news|event|person|press", x, re.I)]

        urls = [u for u in found if self.usable(u)]
        # with an English section, the German twins of those pages would only add noise
        en = [u for u in urls if re.search(r"/en(/|$)", urlsplit(u).path)]
        if sum(relevance(u) > 0 for u in en) >= 5:
            urls = en
        if sum(relevance(u) > 0 for u in urls) < 10:      # no useful sitemap: look one level deeper
            for u in sorted(urls, key=relevance, reverse=True)[:8]:
                try:
                    s, final, kind, h = self.get(u)
                    if s == 200 and kind == "text/html":
                        urls += [x for x in read_links(h, final) if self.usable(x)]
                except (httpx.HTTPError, SiteError):
                    continue
        ranked = sorted((u for u in dict.fromkeys(urls) if relevance(u) > 0), key=lambda u: (-relevance(u), len(u)))
        programmes = [u for u in dict.fromkeys(urls) if PROGRAMME.search(u) and not PROGRAMME_PARTS.search(u)]
        others = [u for u in dict.fromkeys(urls) if u not in ranked[:MAX_PAGES] and u not in programmes and not PROGRAMME.search(u)]
        if en_only := [u for u in others if re.search(r"/en(/|$)", urlsplit(u).path)]:
            others = en_only
        return ranked[:MAX_PAGES] + sorted(programmes, key=len)[:MAX_PROGRAMMES] + sorted(others, key=len)[:MAX_OTHERS]

    def usable(self, url: str) -> bool:
        p = urlsplit(url)
        return (self.same_site(url) and not p.query and not FILES.search(p.path) and not UNWANTED.search(p.path)
                and self.robots.can_fetch(AGENT, url))


def programme_title(url: str, title: str) -> str:
    """"Computer Science" is both a bachelor's and a master's programme; the address says which."""
    level = LEVEL.search(urlsplit(url).path)
    level = level[1].lower().replace("-", " ") if level and PROGRAMME.search(url) else ""
    return f"{title} ({level.capitalize()})" if level and level not in title.lower() else title


def relevance(url: str) -> float:
    if PROGRAMME.search(url):
        return 0
    path = urlsplit(url).path.lower()
    score = sum(w for word, w in WANTED.items() if word in path)
    return score - 0.5 * path.strip("/").count("/") if score > 0 else 0


def read_sitemap(text: str) -> tuple[list[str], list[str]]:
    """(pages, further sitemaps)"""
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text:      # sitemaps need neither; avoids entity tricks
        return [], []
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return [], []
    locs = [e.text.strip() for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "loc" and e.text]
    return ([], locs) if root.tag.endswith("sitemapindex") else (locs, [])


def read_links(html: str, base: str) -> list[str]:
    out = {}
    for href in re.findall(r"""<a\s[^>]*?href\s*=\s*["']([^"'#]+)""", html, re.I):
        try:
            p = urlsplit(urljoin(base, href.replace("&amp;", "&").strip()))
        except ValueError:
            continue
        if p.scheme in ("http", "https") and p.hostname:
            out[urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, ""))] = None
    return list(out)


VOID = {"br", "img", "input", "hr", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "track"}
SKIP_TAGS = {"script", "style", "svg", "noscript", "template", "nav", "footer", "form", "aside", "dialog", "select",
             "iframe", "video", "audio"}
SKIP_CLASS = re.compile(r"breadcrumb|cookie|consent|sidebar|bottom-anchor|share|testimonial|swiper-button|search|"
                        r"skip-link|show-more|sr-only|visually-hidden", re.I)
# Boxes that stand on their own. What is in one must never be read as part of its neighbour: HS Aalen prints the "NC"
# badge above each programme's name, which would otherwise end up with the programme before it.
CARD = re.compile(r"(^|\s)[\w-]*(card|teaser|tile|slide|accordion-item)(\s|$)", re.I)
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {"p", "div", "li", "ul", "ol", "section", "article", "br", "table", "header", "dd", "dt", "button", "figure"}


class _Sections(HTMLParser):
    """Splits the page's main content into (headings, text) sections; tables become one line per row."""

    def __init__(self, only_main: bool):
        super().__init__(convert_charrefs=True)
        self.only_main = only_main
        self.stack = []             # (tag, is it skipped, headings above it if it is a card)
        self.title, self.in_title = "", False
        self.path = []              # [(level, heading)]
        self.heading = None         # text parts of the heading being read
        self.sections = [([], [])]
        self.cell, self.row, self.head = None, None, None

    def _on(self) -> bool:
        return (not any(s for _, s, _ in self.stack)
                and (not self.only_main or any(t == "main" for t, _, _ in self.stack)))

    def _section(self):
        self.sections.append(([t for _, t in self.path], []))

    def _write(self, s):
        if self.heading is not None:
            self.heading.append(s)
        elif self.cell is not None:
            self.cell.append(s)
        else:
            self.sections[-1][1].append(s)

    def handle_starttag(self, tag, attrs):
        if tag in BLOCKS and self._on() and not (tag == "br" and self.cell is not None):
            self._write(" " if self.heading is not None or self.cell is not None else "\n")
        if tag in VOID:
            return
        a = dict(attrs)
        skip = tag in SKIP_TAGS or ("hidden" in a and tag != "main") or bool(SKIP_CLASS.search(a.get("class") or ""))
        # <main> itself, and layout wrappers around it, must never be skipped because of a class name
        card = tag == "article" or (tag in BLOCKS | {"a"} and bool(CARD.search(a.get("class") or "")))
        self.stack.append((tag, skip and tag not in ("main", "body", "html"), self.path if card else None))
        if card and self.heading is None and self.cell is None:
            self._section()
        if tag == "title":
            self.in_title = not self.title
        if not self._on():
            return
        if tag in HEADINGS:
            self.heading = []
        elif tag == "table":
            self.head = None
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag == "li":
            self._write("- ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag not in [t for t, _, _ in self.stack]:
            return
        on = self._on()
        if tag in HEADINGS and self.heading is not None:
            text, level = clean(" ".join(self.heading)).replace("\n", " "), int(tag[1])
            self.heading = None
            if text:
                self.path = [(lv, t) for lv, t in self.path if lv < level] + [(level, text)]
                self._section()
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(clean(" ".join(self.cell)).replace("\n", " "))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self._end_row()
        while self.stack:
            closed, _, above = self.stack.pop()
            if above is not None and self.heading is None and self.cell is None:
                self.path = above
                self._section()
            if closed == tag:
                break
        if on and tag in BLOCKS:
            self._write(" " if self.heading is not None or self.cell is not None else "\n")

    def _end_row(self):
        row, self.row = self.row, None
        if not any(row):
            return
        if self.head is None and len(row) > 1:
            self.head = row
            if len(row) == 2:                       # two columns: "Monday: 09:30-12:00" needs no header
                self.sections[-1][1].append(f"\n{row[0]}: {row[1]}\n")
            return
        if len(row) > 2 and len(row) == len(self.head or []):
            cells = "; ".join(f"{h}: {c}" for h, c in zip(self.head[1:], row[1:]) if c)
        else:
            cells = "; ".join(c for c in row[1:] if c)
        line = f"{row[0]}: {cells}" if row[0] and cells else row[0] or cells
        self.sections[-1][1].append(f"\n{line}\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif data.strip() and self._on():
            self._write(re.sub(r"\s+", " ", data))


def clean(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\xad", "").replace("​", "")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"\s+", " ", line).strip()
        line = re.sub(r"\s+([.,;:!?)])", r"\1", line)
        if line in ("", "-"):
            if line == "-":
                lines.append("-")
            continue
        if lines and lines[-1] == "-":
            lines[-1] = "- " + line.removeprefix("- ")
        else:
            lines.append(line)
    return "\n".join(x for x in lines if x != "-")


def read_page(html: str) -> tuple[str, list[dict]]:
    """(page title, sections). Each section: heading, context (headings above it), text."""
    p = _Sections(only_main=bool(re.search(r"<main[\s>]", html, re.I)))
    p.feed(html)
    p.close()
    title = re.split(r"\s+[|·–]\s+", clean(p.title).replace("\n", " "))[0]
    out, seen = [], set()
    for heads, parts in p.sections:
        # download links such as "Brochure 9.86 MB PDF" hold no answer
        text = "\n".join(x for x in clean("".join(parts)).split("\n") if not re.search(r"\d\s?[KM]B\s?PDF|\bPDF\b.*\d\s?[KM]B", x))
        if len(text) < MIN_TEXT:
            continue
        heading = heads[-1] if heads else title
        key = (heading, text)
        if key not in seen:
            seen.add(key)
            out.append({"heading": heading[:300], "context": " > ".join(heads[:-1])[:500], "text": text[:MAX_TEXT]})
    return title[:300], out

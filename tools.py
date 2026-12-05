"""Инструменты Гайки для интернета: поиск (DuckDuckGo через ddgs) и чтение страниц.

Ограничений по сайтам нет. Чтение страниц защищено только от обращений во внутренние сети
(чтобы игрок не мог заставить бота стучаться в вашу домашнюю сеть).
"""
import ipaddress
import re
import socket
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

MAX_PAGE_CHARS = 12000
MAX_DOWNLOAD = 1_000_000
CACHE_TTL = 600
_CACHE = {}
_CACHE_LOCK = threading.Lock()
USER_AGENT = "Mozilla/5.0 (compatible; GaikaBot/1.0)"

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Поиск в интернете без ограничений. Запросы лучше по-английски, как названия в игре "
                "(anvil, bloomery, black bronze). Чтобы искать на конкретном сайте, передай site "
                "(например wiki.terrafirmagreg.team или github.com)."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "site": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_page",
            "description": "Читает содержимое веб-страницы (до ~12000 символов). Используй URL из результатов поиска или известных источников; читай первоисточники и проверяй версию.",
            "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        },
    },
]


def _cached(key, loader):
    now = time.time()
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item and now - item[0] < CACHE_TTL:
            return item[1]
    value = loader()
    with _CACHE_LOCK:
        _CACHE[key] = (now, value)
        # Не даём кэшу бесконечно расти.
        if len(_CACHE) > 200:
            for old_key, old_item in list(_CACHE.items()):
                if now - old_item[0] >= CACHE_TTL:
                    _CACHE.pop(old_key, None)
    return value


def _search(query, n=5):
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    return [(r.get("title", ""), r.get("href", ""), r.get("body", "")) for r in DDGS().text(query, max_results=n) or []]


def web_search(query, site=None):
    query = (query or "").strip()[:200]
    if not query:
        return "Пустой запрос."
    if site:
        query = "site:%s %s" % (site.strip(), query)
    try:
        rows = _cached(("search", query), lambda: _search(query))
    except Exception as exc:  # поиск не должен ронять бота
        return "Поиск сейчас недоступен: %s" % exc
    if not rows:
        return "Ничего не найдено. Попробуй другие слова или без site."
    return "\n".join(
        "%d. %s\n   %s\n   %s" % (i, title.strip(), url, re.sub(r"\s+", " ", snippet).strip()[:300])
        for i, (title, url, snippet) in enumerate(rows, 1)
    )


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "svg", "noscript", "nav", "footer"}
    BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "section", "article", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html):
    parser = _TextExtractor()
    parser.feed(html)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def is_public_host(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0]).is_global for info in infos)


def _fetch(url):
    for _ in range(4):  # редиректы ведём вручную, проверяя каждый адрес
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("нужна ссылка http или https")
        if not is_public_host(parts.hostname):
            raise ValueError("этот адрес недоступен")
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10, stream=True, allow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308):
            url = urljoin(url, resp.headers.get("Location", ""))
            resp.close()
            continue
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype and "text" not in ctype:
            raise ValueError("это не текстовая страница")
        data = resp.raw.read(MAX_DOWNLOAD, decode_content=True)
        resp.close()
        return data.decode(resp.encoding or "utf-8", "replace"), ctype
    raise ValueError("слишком много перенаправлений")


def read_page(url):
    url = (url or "").strip()
    try:
        body, ctype = _cached(("page", url), lambda: _fetch(url))
    except Exception as exc:
        return "Не удалось открыть страницу: %s" % exc
    text = html_to_text(body) if "html" in ctype else body
    if not text:
        return "Страница пустая."
    suffix = " …[обрезано]" if len(text) > MAX_PAGE_CHARS else ""
    return "Источник: %s\n%s%s" % (url, text[:MAX_PAGE_CHARS], suffix)

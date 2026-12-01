"""Read explicitly labeled terminology from title-matched public game pages."""

import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from typing import Any

from .game_wiki import game_title_matches


VERSION = 1
MAX_PAGE_BYTES = 1_500_000
_READING = r"[ぁ-ゖァ-ヺー][ぁ-ゖァ-ヺー\s]{0,35}"
_LABEL = r"[一-龯々ぁ-ゖァ-ヺー・]{1,30}"
_WITH_READING = re.compile(rf"({_LABEL})[（(]({_READING})[）)]")
_SECTION_ROLES = {
    "登場人物": "character", "登場キャラクター": "character", "キャラクター": "character",
    "幻魔": "enemy", "ロケーション": "location", "用語": "term",
}


class ReferencePage(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.japanese_wiki = ""
        self._role = ""
        self._tag = ""
        self._parts: list[str] = []
        self.terms: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        href = fields.get("href") or ""
        if fields.get("hreflang") == "ja" and urlsplit(href).netloc == "ja.wikipedia.org":
            self.japanese_wiki = "https:" + href if href.startswith("//") else href
        if not self._tag and tag in {"title", "h2", "h3", "dt", "p"}:
            self._tag = tag
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._tag:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != self._tag:
            return
        self._tag = ""
        text = " ".join("".join(self._parts).split())
        if tag == "title":
            if not self.title:
                self.title = text
        elif tag == "h2":
            self._role = ("mechanic" if text.startswith(("〖戦闘〗", "【戦闘】")) else
                          _SECTION_ROLES.get(text.removesuffix("[編集]").strip(), ""))
        elif tag == "h3" and self._role == "mechanic":
            for spelling in re.findall(rf"「({_LABEL})」", text):
                self.terms.append(dict(spelling=spelling, reading="", kind="mechanic", source_label=text))
        elif tag == "dt" and self._role:
            names = []
            for label in re.split(r"\s*[/／]\s*", text):
                match = _WITH_READING.fullmatch(label)
                if match:
                    names.append((match[1], "".join(match[2].split())))
                elif re.fullmatch(_LABEL, label):
                    names.append((label, ""))
            # A shared heading alone can mean alternate names or related
            # forms. Store the source label rather than asserting equivalence.
            for spelling, reading in names:
                self.terms.append(dict(spelling=spelling, reading=reading, kind=self._role,
                                       source_label=text))
        elif tag == "p":
            for match in re.finditer(rf"「({_LABEL})[（(]({_READING})[）)]」", text):
                self.terms.append(dict(spelling=match[1], reading="".join(match[2].split()), kind="term",
                                       source_label=match[0]))


def page_matches(title: str, page_title: str) -> bool:
    def normalize(value: str) -> str:
        return " ".join(re.sub(r"[:：]", " ", unicodedata.normalize("NFKC", value).casefold()).split())

    key = normalize(title)
    heading = normalize(page_title.removesuffix(" - Wikipedia"))
    return bool(key) and (
        game_title_matches(key, heading) or f"『{key}』" in heading or f"【{key}】" in heading
    )


def fetch_page(url: str) -> tuple[str, str]:
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
        raise ValueError("public references require an HTTPS URL")
    request = Request(url, headers={"User-Agent": "SubUtl/1.0 (personal editorial assistant)"})
    with urlopen(request, timeout=12) as response:
        payload = response.read(MAX_PAGE_BYTES + 1)
        final_url = response.geturl()
        if len(payload) > MAX_PAGE_BYTES or urlsplit(final_url).scheme != "https":
            raise ValueError("reference exceeded the public page fetch limits")
        return final_url, payload.decode(response.headers.get_content_charset() or "utf-8", errors="replace")


def lookup_reference_terms(title: str, sources: list[str] | None = None, *,
                           source_title: str = "") -> dict[str, Any]:
    """Fetch a small set of title-bound pages and retain source-specific readings."""
    pages: list[dict[str, str]] = []
    terms: dict[str, list[dict[str, str]]] = {}
    language = "ja" if re.search(r"[一-龯ぁ-ゖァ-ヺ]", title) else "en"
    wiki = f"https://{language}.wikipedia.org/wiki/{quote('_'.join(title.split()))}"
    queue = [(url, False) for url in dict.fromkeys(sources or [wiki])]
    fetched: set[str] = set()
    while queue and len(fetched) < 4:
        url, linked_translation = queue.pop(0)
        if url in fetched:
            continue
        fetched.add(url)
        try:
            final, html = fetch_page(url)
            page = ReferencePage()
            page.feed(html)
        except (OSError, ValueError) as exc:
            pages.append(dict(url=url, status="unavailable", detail=str(exc)[:180]))
            continue
        translated = linked_translation and final == url and urlsplit(final).hostname == "ja.wikipedia.org"
        if not translated and not any(page_matches(name, page.title) for name in (title, source_title) if name):
            pages.append(dict(url=final, title=page.title, status="title_mismatch"))
            continue
        pages.append(dict(url=final, title=page.title, status="complete"))
        if page.japanese_wiki and urlsplit(final).hostname == "en.wikipedia.org":
            queue.insert(0, (page.japanese_wiki, True))
        for term in page.terms:
            spelling = term["spelling"]
            if spelling not in terms and len(terms) >= 80:
                continue
            evidence = dict(term, source_url=final)
            if evidence not in terms.setdefault(spelling, []):
                terms[spelling].append(evidence)
    return {"version": VERSION, "game_title": title, "status": "complete" if terms else "unavailable",
            "sources": pages, "entries": [{"spelling": spelling, "evidence": evidence}
                                          for spelling, evidence in terms.items()]}

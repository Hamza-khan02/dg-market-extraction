"""HTML -> clean text.

``notice_text`` is the raw detail page (scripts, styles, menus and all). The cleaner
returns the visible text as an ordered list of *tokens*: one token per text block,
split at every tag except pure formatting tags. Label/value pages (NIC portals,
Find a Tender, Marches Online) become ``[label, value, label, value, ...]`` which is
what the rule extractors work on.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property

from lxml import etree, html as lxml_html

SKIP_TAGS = {"script", "style", "noscript", "head", "svg", "template", "iframe", "select", "option"}
# formatting tags that do not start a new token
MERGE_TAGS = {"b", "i", "u", "em", "strong", "font", "sup", "sub", "small", "big", "mark", "nobr"}

_WS = re.compile(r"\s+")
_FRAGMENT = re.compile(r"^\s*<(tr|td|th|tbody|thead)\b", re.I)


def _norm(text: str) -> str:
    return _WS.sub(" ", text.replace("\xa0", " ")).strip()


def parse_html(raw: str):
    """Parse a page or a fragment. Returns an lxml element (never ``None``)."""
    text = raw or ""
    if _FRAGMENT.match(text):
        text = f"<table>{text}</table>"     # IREPS stores bare <tr> rows
    if not text.strip():
        text = "<div></div>"
    try:
        return lxml_html.fromstring(text)
    except (etree.ParserError, ValueError):
        return lxml_html.fromstring(f"<div>{text}</div>")


def _tokens(root) -> list[str]:
    tokens: list[str] = []
    buf: list[str] = []

    def flush():
        if buf:
            text = _norm("".join(buf))
            if text:
                tokens.append(text)
            buf.clear()

    def walk(el):
        tag = el.tag
        if not isinstance(tag, str):            # comment / processing instruction
            return
        tag = tag.lower()
        if tag in SKIP_TAGS:
            return
        merge = tag in MERGE_TAGS
        if not merge:
            flush()
        if el.text:
            buf.append(el.text)
        for child in el:
            walk(child)
            if child.tail:
                buf.append(child.tail)
        if not merge:
            flush()

    walk(root)
    flush()
    return tokens


@dataclass
class CleanDoc:
    raw: str

    @cached_property
    def root(self):
        return parse_html(self.raw)

    @cached_property
    def tokens(self) -> list[str]:
        return _tokens(self.root)

    @cached_property
    def text(self) -> str:
        return "\n".join(self.tokens)

    @cached_property
    def _lower(self) -> list[str]:
        return [t.lower().rstrip(" :").strip() for t in self.tokens]

    # ---- label/value helpers -------------------------------------------------
    def index_of(self, label: str, start: int = 0, end: int | None = None, prefix: bool = False) -> int:
        """Index of the first token equal to ``label`` (case-insensitive, colon ignored)."""
        want = label.lower().rstrip(" :").strip()
        end = len(self._lower) if end is None else min(end, len(self._lower))
        for i in range(start, end):
            tok = self._lower[i]
            if tok == want or (prefix and tok.startswith(want)):
                return i
        return -1

    def after(self, label: str, start: int = 0, end: int | None = None, skip: tuple[str, ...] = (":",),
              prefix: bool = False) -> str | None:
        """The token that follows ``label``; ``None`` when the label is absent."""
        i = self.index_of(label, start, end, prefix)
        if i < 0:
            return None
        if prefix:
            rest = self.tokens[i][len(label.rstrip(" :")):].lstrip(" :").strip()
            if rest:
                return rest
        j = i + 1
        while j < len(self.tokens) and self.tokens[j] in skip:
            j += 1
        return self.tokens[j] if j < len(self.tokens) else None

    def between(self, start_label: str, end_labels: tuple[str, ...], start: int = 0) -> list[str]:
        """Tokens after ``start_label`` up to (not including) the first of ``end_labels``."""
        i = self.index_of(start_label, start)
        if i < 0:
            return []
        stops = {e.lower().rstrip(" :").strip() for e in end_labels}
        out = []
        for j in range(i + 1, len(self.tokens)):
            if self._lower[j] in stops:
                break
            out.append(self.tokens[j])
        return out


def clean_html(raw: str) -> CleanDoc:
    return CleanDoc(raw or "")

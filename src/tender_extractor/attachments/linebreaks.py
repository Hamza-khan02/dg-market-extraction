"""Rejoining text that a PDF wrapped across lines.

IREPS item descriptions wrap at the cell edge even inside a word ("maximum outer d" /
"iameter"), and the PDF has no space character at either end of the line, so the break
itself does not say whether a space belongs there. Each break is decided in this order:

1. Punctuation: after "sub-" or "/" no space; before "," "." ")" no space.
2. The line stops clearly short of the cell edge: the break was between words.
3. Digits on both sides: one number cut in two.
4. Letters on both sides: the more likely reading under an English word-frequency list
   (pyspellchecker), where a word found whole elsewhere in the same document counts as a
   common word. "d" + "iameter" -> "diameter"; "Discharge" + "capacity" -> two words.
5. Anything else: a space.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache

DOC_WORD_COUNT = 1000                  # a word seen whole in the document counts like a common word
UNKNOWN_CHAR_COST = math.log(100)      # an unknown word is less likely the longer it is
SHORT_LINE_CHARS = 2.0                 # a gap wider than this many characters = the line ended early

_LETTERS = r"[^\W\d_]+"
_TRAIL = re.compile(f"({_LETTERS})$")
_LEAD = re.compile(f"^({_LETTERS})")
_WORD = re.compile(_LETTERS)

# Indian procurement terms and British spellings missing from the (US) word list.
PROCUREMENT_WORDS = """
annexure annexures tenderer tenderers challan challans consignee consignees corrigendum corrigenda
lakh lakhs lacs crore crores upto specn drg qty nos borewell luminaire
authorised authorisation organisation organisations colour colours favour labour moulding
cancelled centre centres licence programme catalogue metre metres litre litres tonne tonnes
""".split()
PROCUREMENT_WORD_COUNT = 10000


@lru_cache(maxsize=1)
def _english() -> tuple[dict, float]:
    from spellchecker import SpellChecker

    frequency = SpellChecker(language="en", distance=1).word_frequency
    words = dict(frequency.dictionary)
    for word in PROCUREMENT_WORDS:
        words[word] = max(words.get(word, 0), PROCUREMENT_WORD_COUNT)
    return words, float(frequency.total_words)


def document_vocabulary(lines) -> Counter:
    """Words found whole in the document: inside a line, never at either end (where a word may be cut)."""
    vocab: Counter = Counter()
    for line in lines:
        for part in line.split()[1:-1]:
            vocab.update(word.lower() for word in _WORD.findall(part))
    return vocab


def _cost(word: str, vocab: Counter) -> float:
    words, total = _english()
    count = words.get(word, 0) + DOC_WORD_COUNT * vocab.get(word, 0)
    if count:
        return math.log(total / count)
    return math.log(total) + UNKNOWN_CHAR_COST * len(word)


def _by_punctuation(left: str, right: str) -> bool | None:
    """True = join, False = space, None = not decided by punctuation."""
    last, first = left[-1], right[0]
    before_last = left[-2] if len(left) >= 2 else " "
    second = right[1] if len(right) >= 2 else " "
    if last in "-/" and before_last.isalnum():                  # "sub-" | "division", "SSE/" | "EL"
        return True
    if last in "([":                                            # "(" | "5.5 KW)"
        return True
    if last in ",." and before_last.isdigit() and first.isdigit():   # "240," | "000"
        return True
    if first in ",.;:)]%":
        return True
    if first == "-" and second.isalnum():                       # "stand" | "-alone"
        return True
    if not (last.isalnum() and first.isalnum()):
        return False
    if last.islower() and first.isupper():                      # a word does not turn upper case midway
        return False
    return None


def _by_letters(left: str, right: str, vocab: Counter) -> bool:
    last, first = left[-1], right[0]
    if last.isdigit() and first.isdigit():
        return True
    if not (last.isalpha() and first.isalpha()):
        return False
    a, b = _TRAIL.search(left).group(1).lower(), _LEAD.match(right).group(1).lower()
    return _cost(a + b, vocab) < _cost(a, vocab) + _cost(b, vocab)


def joins(left: str, right: str, vocab: Counter, line_was_short: bool = False) -> bool:
    """True if the text after a line break continues the same word as the text before it."""
    left, right = left.rstrip(), right.lstrip()
    if not left or not right:
        return False
    decided = _by_punctuation(left, right)
    if decided is not None:
        return decided
    if line_was_short:
        return False
    return _by_letters(left, right, vocab)


def join_lines(lines: list[dict], right_edge: float, vocab: Counter) -> str:
    """Join the text lines of one table cell (pdfplumber line dicts with ``text``, ``x0``, ``x1``)."""
    text = ""
    previous = None
    for line in lines:
        piece = line["text"].strip()
        if not piece:
            continue
        if previous is None:
            text = piece
        else:
            char_width = (previous["x1"] - previous["x0"]) / max(len(previous["text"]), 1)
            short = right_edge - previous["x1"] > SHORT_LINE_CHARS * char_width
            text += ("" if joins(text, piece, vocab, short) else " ") + piece
        previous = line
    return text


def join_texts(left: str, right: str, vocab: Counter) -> str:
    """Join two pieces of one value split over a page break."""
    if not left:
        return right
    if not right:
        return left
    return left + ("" if joins(left, right, vocab) else " ") + right

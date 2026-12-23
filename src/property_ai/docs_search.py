"""Find the parts of the project's documents that match a question. Plain word matching (BM25); no AI and no index file."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "https://github.com/alishbidev/property-maintenance/blob/main"
MAX_SECTION_CHARS = 3500
# The test results of this search describe the test questions and their answers.
LEFT_OUT = frozenset({"docs/APP.md#test-results-of-the-documents-page"})
# What the data can't show. Always included: such questions often use other words than the documents do.
ALWAYS = frozenset({"docs/DATA_REPORT.md#can-it-answer-the-questions", "docs/RELEASE_CHECKLIST.md#known-limits"})
_FENCE = re.compile(r"```.*?```", re.S)
_COMMON = frozenset("a an and are as at be been but by can could did do does for from had has have how i if in into is it "
                    "its me my of on or our should so than that the their them then there these they this to was we were "
                    "what when where which who why will with would you your".split())


@dataclass(frozen=True)
class Section:
    path: str       # docs/BUSINESS_KPIS.md
    title: str      # the document's title
    heading: str
    anchor: str
    text: str

    @property
    def url(self) -> str:
        return f"{REPOSITORY}/{self.path}" + (f"#{self.anchor}" if self.anchor else "")

    @property
    def key(self) -> str:
        return f"{self.path}#{self.anchor}"

    @property
    def label(self) -> str:
        return self.title if self.heading == self.title else f"{self.title} → {self.heading}"


def _anchor(heading: str) -> str:
    """The link GitHub gives a heading."""
    plain = re.sub(r"\]\([^)]*\)", "", heading).lower()
    return re.sub(r"[^\w\- ]", "", plain).strip().replace(" ", "-")


def _pieces(text: str) -> list[str]:
    """Split a long section between paragraphs or table rows, so no single part crowds out the others."""
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if current and len(current) + len(line) > MAX_SECTION_CHARS:
            parts.append(current)
            current = ""
        current += line
    return [part.strip() for part in [*parts, current] if part.strip()]


def split_page(path: str, page: str) -> list[Section]:
    page = re.sub(r"```mermaid.*?```", "", page, flags=re.S)
    # Blank out code while looking for headings: a "# comment" in a command is not one.
    masked = _FENCE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), page)
    marks = [(m.start(), m.end(), m.group(1).strip()) for m in re.finditer(r"^#{1,4} (.+)$", masked, re.M)]
    title = marks[0][2] if marks else path
    sections = []
    for i, (_, end, heading) in enumerate(marks):
        body = page[end:marks[i + 1][0] if i + 1 < len(marks) else len(page)]
        sections += [Section(path, title, heading, _anchor(heading), piece) for piece in _pieces(body)]
    return sections


def load_sections(root: Path = ROOT) -> list[Section]:
    pages = [root / "README.md", *sorted((root / "docs").rglob("*.md"))]
    return [section for page in pages if page.exists()
            for section in split_page(page.relative_to(root).as_posix(), page.read_text(encoding="utf-8"))
            if not LEFT_OUT & {section.path, section.key}]


def _stem(word: str) -> str:
    """Make "cancelled", "cancellations" and "cancels" meet. Crude, but the same on both sides."""
    for ending in ("ations", "ation", "ings", "ing", "ies", "led", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[:-len(ending)].rstrip("l")
    return word


def words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", "")) if w not in _COMMON]


class DocsIndex:
    def __init__(self, sections: list[Section]):
        self.sections = sections

    @cached_property
    def _counts(self) -> list[Counter]:
        # Headings say what a section is about, so their words count three times.
        return [Counter(words(s.text) + 3 * words(s.heading) + words(s.title)) for s in self.sections]

    @cached_property
    def _spread(self) -> Counter:
        return Counter(word for counts in self._counts for word in counts)

    @cached_property
    def limits(self) -> list[Section]:
        return [s for s in self.sections if s.key in ALWAYS]

    def search(self, question: str, limit: int = 8) -> list[Section]:
        lengths = [sum(c.values()) for c in self._counts]
        average = sum(lengths) / max(len(lengths), 1)
        scored = []
        for i, counts in enumerate(self._counts):
            score = 0.0
            for word in set(words(question)):
                if found := counts[word]:
                    rarity = math.log(1 + (len(self.sections) - self._spread[word] + 0.5) / (self._spread[word] + 0.5))
                    score += rarity * found * 2.2 / (found + 1.2 * (0.25 + 0.75 * lengths[i] / average))
            if score > 0:
                scored.append((score, -i))
        best = [self.sections[-i] for _, i in sorted(scored, reverse=True)[:limit]]
        return best + [s for s in self.limits if s not in best]

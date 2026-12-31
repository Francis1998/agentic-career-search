"""Plain text of a posting's description, as kept in ``Job.raw["description"]``."""

from __future__ import annotations

import re
import unicodedata
from html import unescape
from html.parser import HTMLParser

MAX_DESCRIPTION_CHARS = 10_000
"""Characters of a posting's description kept in ``Job.raw["description"]``."""
_MAX_DESCRIPTION_HTML_CHARS = 200_000
_ESCAPED_TAG = re.compile(r"&(?:amp;)*lt;/?[a-z]", re.IGNORECASE)
_BLOCK_TAGS = frozenset(
    """
    p br li ul ol div section article table tr td th h1 h2 h3 h4 h5 h6 dl dt dd blockquote
    pre hr
    """.split()
)
_HIDDEN_TAGS = frozenset({"script", "style"})
_CDATA = "CDATA["


class _TextCollector(HTMLParser):
    """Collect visible text with a line break around every block element.

    It keeps no tree, so the time grows with the length of the markup, not its nesting.
    """

    def __init__(self) -> None:
        """Start with no text."""

        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Break the line at a block element; stop collecting inside scripts and styles."""

        del attrs
        if tag in _HIDDEN_TAGS:
            self._hidden = True
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        """Break the line after a block element; collect again after a script or style."""

        if tag in _HIDDEN_TAGS:
            self._hidden = False
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        """Keep visible text."""

        if not self._hidden:
            self.parts.append(data)

    def unknown_decl(self, data: str) -> None:
        """Keep the text of a CDATA section."""

        if data.startswith(_CDATA):
            self.handle_data(data[len(_CDATA) :])


def unescape_markup(markup: str) -> str:
    """Decode HTML that a feed escaped an unknown number of times (at most three)."""

    markup = markup[:_MAX_DESCRIPTION_HTML_CHARS]
    for _ in range(3):
        if not _ESCAPED_TAG.search(markup):
            break
        markup = unescape(markup)
    return markup


def printable(text: str) -> str:
    """Drop characters that JSON responses or PostgreSQL cannot carry.

    These are control characters other than white space, and unpaired surrogates.
    """

    return "".join(
        char for char in text if char.isspace() or unicodedata.category(char) not in ("Cc", "Cs")
    )


def description_text(markup: str) -> str:
    """Reduce a description's HTML to plain text, one line per paragraph or list item.

    Args:
        markup: HTML, not escaped as a whole (see :func:`unescape_markup`); only the first
            200,000 characters are read.

    Returns:
        The text without scripts, styles and blank lines, not yet cut to
        ``MAX_DESCRIPTION_CHARS``.
    """

    collector = _TextCollector()
    collector.feed(markup[:_MAX_DESCRIPTION_HTML_CHARS])
    collector.close()
    lines = (" ".join(line.split()) for line in printable("".join(collector.parts)).split("\n"))
    return "\n".join(line for line in lines if line)

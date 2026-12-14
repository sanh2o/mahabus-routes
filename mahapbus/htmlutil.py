"""A tiny tolerant HTML tree builder on top of :mod:`html.parser`.

The scraper only needs three things from HTML: find elements by class, read
their text, and list links. Rather than pull in a dependency (and this sandbox's
package index is not guaranteed), a compact tree builder is enough and is easy
to unit-test.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Iterator

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
#: Tags whose boundaries should never be treated as parents of each other.
AUTO_CLOSE = {"p", "li", "option", "tr", "td", "th"}


class Element:
    """A node in the parsed document."""

    __slots__ = ("tag", "attrs", "children", "parent", "_text")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None,
                 parent: "Element | None" = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list["Element | str"] = []
        self.parent = parent
        self._text: str | None = None

    # -- helpers ---------------------------------------------------------
    @property
    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def has_class(self, name: str) -> bool:
        return name in self.classes

    @property
    def text(self) -> str:
        """Collapsed descendant text."""
        if self._text is None:
            parts: list[str] = []
            self._collect_text(parts)
            self._text = " ".join(" ".join(parts).split())
        return self._text

    def _collect_text(self, parts: list[str]) -> None:
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag in ("script", "style"):
                continue
            else:
                child._collect_text(parts)

    def iter(self) -> Iterator["Element"]:
        for child in self.children:
            if isinstance(child, Element):
                yield child
                yield from child.iter()

    def find_all(self, tag: str | None = None,
                 class_: str | None = None,
                 class_prefix: str | None = None) -> list["Element"]:
        out = []
        for el in self.iter():
            if tag and el.tag != tag:
                continue
            if class_ and not el.has_class(class_):
                continue
            if class_prefix and not any(c.startswith(class_prefix) for c in el.classes):
                continue
            out.append(el)
        return out

    def find(self, tag: str | None = None,
             class_: str | None = None,
             class_prefix: str | None = None) -> "Element | None":
        found = self.find_all(tag, class_, class_prefix)
        return found[0] if found else None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.tag} class={' '.join(self.classes)!r} text={self.text[:40]!r}>"


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document")
        self.stack: list[Element] = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag in AUTO_CLOSE and self.stack[-1].tag == tag:
            self.stack.pop()
        element = Element(tag, {k: (v or "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(element)
        if tag not in VOID_TAGS:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        element = Element(tag, {k: (v or "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(element)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if data.strip():
            self.stack[-1].children.append(data)


def parse(html: str) -> Element:
    """Parse HTML into an :class:`Element` tree."""
    builder = _TreeBuilder()
    try:
        builder.feed(html)
        builder.close()
    except Exception:  # pragma: no cover - malformed markup is tolerated
        pass
    return builder.root


def text_content(html: str) -> str:
    """Visible text with whitespace collapsed."""
    return parse(html).text


def links(html: str, base: str | None = None) -> list[tuple[str, str]]:
    """``[(href, anchor_text), ...]`` for every ``<a href>``."""
    out: list[tuple[str, str]] = []
    for anchor in parse(html).find_all("a"):
        href = anchor.attrs.get("href", "").strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        if base and href.startswith("/"):
            href = base.rstrip("/") + href
        out.append((href, anchor.text))
    return out


def first_text(html: str, tag: str = "title") -> str:
    """Text of the first matching tag (handy for page titles)."""
    element = parse(html).find(tag)
    return element.text if element else ""


def table_rows(html: str) -> list[list[str]]:
    """All ``<tr>`` rows as lists of cell text."""
    rows: list[list[str]] = []
    for row in parse(html).find_all("tr"):
        cells = [c.text for c in row.children
                 if isinstance(c, Element) and c.tag in ("td", "th")]
        if cells:
            rows.append(cells)
    return rows


def label_value_pairs(html: str, row_class: str, name_class: str,
                      value_class: str) -> dict[str, str]:
    """Extract ``name : value`` rows that are rendered as sibling divs.

    Used for the zingbus route-details table, whose rows look like::

        <div class="...tableRow...">
          <div class="...tableRowName...">Distance</div>
          <div class="...separator...">:</div>
          <div class="...tableRowValue...">132 km</div>
        </div>
    """
    pairs: dict[str, str] = {}
    for row in parse(html).find_all(class_=row_class):
        name_el = row.find(class_=name_class)
        value_el = row.find(class_=value_class)
        if name_el and value_el:
            key = name_el.text.strip().rstrip(":").strip()
            if key and key not in pairs:
                pairs[key] = value_el.text.strip()
    return pairs


def dedupe(items) -> list[str]:
    """Order-preserving de-duplication, case-insensitive."""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item.strip())
    return out

    try:
        builder.feed(html)
        builder.close()
    except Exception:  # pragma: no cover - malformed markup is tolerated
        pass
    return builder.root

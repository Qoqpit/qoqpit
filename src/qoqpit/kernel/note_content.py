"""What a note may hold: HTML of a stated safe subset, with inline SVG for diagrams.

A note is shown in a frame that runs no script and loads nothing from another site, so
this check is not what keeps the person's page safe; it tells the agent at once, with the
reason, that what it wrote would not be shown as written. A write is refused when it holds
an element outside `ELEMENTS`, an event handler, a link to a script, or a resource from
outside the note: a picture, a font or a style that is not inline or a `data:` address.
"""

import re
from html.parser import HTMLParser

HTML = frozenset(
    {
        "html", "head", "body", "title", "meta", "style", "main", "article", "section", "header",
        "footer", "nav", "aside", "div", "span", "p", "br", "hr", "h1", "h2", "h3", "h4", "h5",
        "h6", "ul", "ol", "li", "dl", "dt", "dd", "table", "caption", "colgroup", "col", "thead",
        "tbody", "tfoot", "tr", "th", "td", "a", "abbr", "b", "bdi", "bdo", "blockquote", "cite",
        "code", "data", "del", "details", "dfn", "em", "figcaption", "figure", "i", "img", "ins",
        "kbd", "mark", "pre", "q", "s", "samp", "small", "strong", "sub", "summary", "sup",
        "time", "u", "var", "wbr", "picture", "label", "meter", "progress", "center", "font",
    }
)  # fmt: skip
SVG = frozenset(
    {
        "svg", "g", "defs", "symbol", "use", "title", "desc", "path", "rect", "circle",
        "ellipse", "line", "polyline", "polygon", "text", "tspan", "textpath", "marker",
        "lineargradient", "radialgradient", "stop", "pattern", "clippath", "mask", "filter",
        "fegaussianblur", "feoffset", "feblend", "fecolormatrix", "feflood", "fecomposite",
        "femerge", "femergenode", "fedropshadow", "image", "style", "a", "switch", "metadata",
    }
)  # fmt: skip
"""SVG's drawing elements; animation and `foreignObject` are left out, since they can
change a link or hold HTML outside the check."""
ELEMENTS = HTML | SVG
URL_ATTRIBUTES = frozenset(
    {"href", "xlink:href", "src", "srcset", "action", "formaction", "poster", "background"}
)
LINKS = re.compile(r"(https?:|mailto:|#)", re.IGNORECASE)
"""Where a link of the note may lead: another site, opened apart from the note, an
address to write to, or a part of the note."""
PICTURE = re.compile(r"data:image/(png|jpeg|gif|webp|svg\+xml)[;,]", re.IGNORECASE)
STYLE_URL = re.compile(r"url\(\s*(['\"]?)\s*([^)'\"]*)", re.IGNORECASE)
INVISIBLE = re.compile(r"[\x00-\x20\x7f]+")
MAX_CONTENT = 5_000_000
"""Characters at most in a note's content."""


def _local_url(value: str) -> bool:
    address = INVISIBLE.sub("", value)
    return address.startswith("#") or PICTURE.match(address) is not None


def _style_problem(css: str) -> str | None:
    if "@import" in css.lower():
        return "a style that imports another style sheet"
    for match in STYLE_URL.finditer(css):
        if not _local_url(match.group(2)):
            return f"a style that loads {match.group(2).strip()[:80]!r}"
    return None


class _Check(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self.style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._element(tag, attrs)
        self.style = tag == "style"

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._element(tag, attrs)

    def handle_endtag(self, _tag: str) -> None:
        self.style = False

    def handle_data(self, data: str) -> None:
        if self.style and (problem := _style_problem(data)):
            self.problems.append(problem)

    def _element(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ELEMENTS:
            self.problems.append(f"the element <{tag}>")
            return
        for name, value in attrs:
            if problem := self._attribute(tag, name, value or ""):
                self.problems.append(problem)

    def _attribute(self, tag: str, name: str, value: str) -> str | None:
        if name.startswith("on"):
            return f"the event handler {name} on <{tag}>"
        if name == "http-equiv":
            return "<meta http-equiv>, which can make the frame load another page"
        if name in URL_ATTRIBUTES:
            return _address_problem(tag, name, value)
        return _style_problem(value) if name == "style" or "url(" in value.lower() else None


def _address_problem(tag: str, name: str, value: str) -> str | None:
    address = INVISIBLE.sub("", value)
    if name in ("href", "xlink:href") and tag == "a" and LINKS.match(address):
        return None
    if _local_url(address) and name != "srcset":
        return None
    picture = "an outside image" if tag in ("img", "image") else "an outside resource"
    return f"{picture}: {name}={value.strip()[:80]!r} on <{tag}>"


def problems(content: str) -> list[str]:
    """What keeps `content` from being a note, each once and in order; empty when it is one."""
    if len(content) > MAX_CONTENT:
        return [f"more than {MAX_CONTENT:,} characters"]
    check = _Check()
    check.feed(content)
    check.close()
    return list(dict.fromkeys(check.problems))

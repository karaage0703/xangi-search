from html.parser import HTMLParser

_SKIPPED_TAGS = {"script", "style", "template", "noscript", "nav"}
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "caption",
    "dd",
    "details",
    "dialog",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hgroup",
    "hr",
    "li",
    "main",
    "menu",
    "ol",
    "p",
    "section",
    "summary",
    "table",
    "tbody",
    "tfoot",
    "thead",
    "title",
    "tr",
    "ul",
}


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.parts: list[str] = []
        self.skipped: list[str] = []
        self.preformatted = False

    def flush(self) -> None:
        text = "".join(self.parts)
        self.parts.clear()
        if not self.preformatted:
            text = " ".join(text.split())
        if text.strip():
            self.blocks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self.skipped.append(tag)
        if self.skipped:
            return
        if tag == "pre" and not self.preformatted:
            self.flush()
            self.preformatted = True
        elif tag == "br" and self.preformatted:
            self.parts.append("\n")
        elif not self.preformatted:
            if tag in _BLOCK_TAGS or tag == "br":
                self.flush()
            elif tag in {"td", "th"}:
                self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.skipped:
            if tag == self.skipped[-1]:
                self.skipped.pop()
            return
        if tag == "pre" and self.preformatted:
            self.flush()
            self.preformatted = False
        elif tag in _BLOCK_TAGS and not self.preformatted:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self.skipped:
            self.parts.append(data)


def extract_html_text(source: str) -> str:
    parser = _HTMLTextParser()
    parser.feed(source)
    parser.close()
    parser.flush()
    return "\n\n".join(parser.blocks)

import re
from html.parser import HTMLParser

from terracotta.dataset import GraphMessage

_BLOCK_TAGS = {"br", "div", "hr", "li", "p", "tr"}
_SKIP_CONTENT = {"blockquote", "head", "script", "style"}
_QUOTE_START = re.compile(
    r"^\s*(?:_{5,}\s*$|-{2,}\s*(?:original|forwarded) message\s*-{2,}"
    r"|From:[^\n]*\n\s*(?:Sent|Date):[^\n]*\n\s*To:"
    r"|On [^\n]+ wrote:\s*$|>)",
    re.IGNORECASE | re.MULTILINE,
)


class _MessageHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_CONTENT:
            self.hidden.append(tag)
        elif not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def message_text(message: GraphMessage) -> str:
    text = message.body.content
    if message.body.contentType.lower() == "html":
        parser = _MessageHTML()
        parser.feed(text)
        parser.close()
        text = "".join(parser.parts)
    quote = _QUOTE_START.search(text)
    return (text[: quote.start()] if quote else text).strip()

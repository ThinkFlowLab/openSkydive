"""Find quoted text in a request, in time that grows with its length also when quotes never close, and read what ``repr`` wrote."""
import ast
import re
from collections.abc import Iterator


def closed_quotes(lead: re.Pattern[str], quote: re.Pattern[str], text: str,
                  start: int) -> Iterator[tuple[re.Match[str], re.Match[str]]]:
    """Each ``lead`` that ends at a quote, with the quote. ``quote`` runs to the end of its line when nothing closes it."""
    read = start
    for before in lead.finditer(text, start):
        if before.end() < read:
            continue  # inside a quote, or in text that is known to have no closing mark
        if found := quote.match(text, before.end()):
            read = found.end()
            if found["closed"]:
                yield before, found


def unquoted(text: str) -> str | None:
    """The string that this Python literal writes, or None when it is no whole string."""
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None

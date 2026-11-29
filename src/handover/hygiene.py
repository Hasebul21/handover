"""Output hygiene: the one check for links, images, markup and control characters.

Text that a sender wrote must never carry a link, a Markdown image, an HTML tag or a control
character out of the system. Two actions exist, and each problem gets one:

- Control characters (including zero-width and direction-changing characters) are stripped.
  Nothing a person meant is lost, and a tab or a line break becomes a space.
- A link, a Markdown image or an HTML tag is rejected. Stripping it would leave a value the
  sender never wrote, so the field is treated as not given instead.

`problems` only reports, and `clean` applies the two actions. The functions return the kinds
of problem found (`url`, `link`, `image`, `html`, `control`), never the text, so a trace record can
name a kind without holding the value.
"""

import re
import unicodedata
from dataclasses import dataclass

URL_KIND = "url"
LINK_KIND = "link"
IMAGE_KIND = "image"
HTML_KIND = "html"
CONTROL_KIND = "control"
KINDS = (URL_KIND, LINK_KIND, IMAGE_KIND, HTML_KIND, CONTROL_KIND)

# A link: a scheme with `://`, a `www.` host, a scheme that runs code or carries data, or a
# protocol-relative `//host`.
URL = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]*://"
    r"|\bwww\."
    r"|\b(?:javascript|vbscript):"
    r"|\bdata:[\w/+.-]*[;,]"
    r"|\bmailto:\S"
    r"|(?:^|(?<=\s))//[\w-])"
)
# A bare host with a path and no scheme: `evil.example/x`, `evil.example:8080/x` or an IPv4
# address with a path. A host is dotted labels that end in two or more letters, so a version
# (`v1.2/v1.3`), a ratio (`3.5/5.0`), a time zone (`Asia/Dhaka`) and `and/or` stay clean. The
# file-style endings js, ts, jsx and tsx are not hosts, so `Node.js/TypeScript` stays clean. A real
# name such as `ASP.NET/Core` is rejected: that is the price, and a test lists it.
BARE_HOST = re.compile(
    r"(?i)(?<![\w.-])(?:"
    r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?!(?:js|ts|jsx|tsx)/)[a-z]{2,}"
    r"|\d{1,3}(?:\.\d{1,3}){3}"
    r")(?::\d{1,5})?/"
)
# A Markdown link, `[text](target)` or the reference form `[text][ref]`. An image has a `!` in
# front and is its own kind.
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]\n]+\](?:\([^)\n]+\)|\[[^\]\n]+\])")
# `![alt](target)` and the reference form `![alt][ref]`.
IMAGE = re.compile(r"!\[[^\]]*\]\s*[(\[]")
# An opening, closing or declaration tag: `<b>`, `</div>`, `<br/>`, `<!--`, `<?xml`.
HTML = re.compile(r"</?[A-Za-z][^<>]*>|<[!?]")
# Whitespace controls become a space. Every other control or format character is dropped.
SPACE_CONTROLS = "\t\n\r\x0b\x0c\x85\u2028\u2029"
LINE_BREAKS = "\n"


def _is_control(char: str) -> bool:
    return unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp")


def has_control(text: str, *, allow: str = "") -> bool:
    """True when the text holds a control or format character outside `allow`."""
    return any(_is_control(c) and c not in allow for c in text)


def problems(text: str, *, allow_controls: str = "") -> list[str]:
    """The kinds of problem in the text, in a fixed order. An empty list means it is clean."""
    found = []
    if URL.search(text) or BARE_HOST.search(text):
        found.append(URL_KIND)
    if MARKDOWN_LINK.search(text):
        found.append(LINK_KIND)
    if IMAGE.search(text):
        found.append(IMAGE_KIND)
    if HTML.search(text):
        found.append(HTML_KIND)
    if has_control(text, allow=allow_controls):
        found.append(CONTROL_KIND)
    return found


@dataclass(frozen=True)
class Cleaned:
    text: str | None  # the stripped text, or None when the text was rejected
    rejected: list[str]  # the kinds that made it unusable
    stripped: bool  # True when control characters were removed


def clean(text: str) -> Cleaned:
    """Strip control characters, or reject the text for a link, an image or a tag."""
    rejected = [k for k in problems(text) if k != CONTROL_KIND]
    if rejected:
        return Cleaned(None, rejected, False)
    if not has_control(text):
        return Cleaned(text, [], False)
    spaced = "".join(" " if c in SPACE_CONTROLS else c for c in text)
    kept = "".join(c for c in spaced if not _is_control(c))
    return Cleaned(re.sub(r" {2,}", " ", kept).strip(), [], True)

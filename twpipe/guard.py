"""Additional offline HTML checks. This is not an HTML sanitizer.

check_html(html, site_url, category) returns JSON-compatible error mappings.
Only root-relative /go/ASIN buttons or absolute URLs on the declared HTTP(S)
origin are accepted. Relative resources are local; data/blob/file resources
are rejected. CSS inspection is conservative and rejects escapes and @import.
Event handlers and direct Amazon links are rejected regardless of CSS classes.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .catalog import ASIN_RE

ALLOWED_CATEGORIES = frozenset({"Beauty", "Gadgets", "Home", "Buying Guides"})
_URL = re.compile(r"url\s*\(\s*(['\"]?)(.*?)\1\s*\)", re.I | re.S)
_RESOURCE_ATTRIBUTES = {
    "img": ("src",),
    "link": ("href",),
    "script": ("src", "href", "xlink:href"),
    "iframe": ("src",),
    "frame": ("src",),
    "embed": ("src",),
    "object": ("data", "codebase", "classid"),
    "video": ("src", "poster"),
    "audio": ("src",),
    "source": ("src",),
    "track": ("src",),
    "svg": ("src", "href", "xlink:href"),
    "form": ("action",),
    "input": ("src", "formaction"),
    "button": ("formaction",),
    "image": ("href", "xlink:href"),
    "use": ("href", "xlink:href"),
}


def _origin(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("site_url must declare an HTTP(S) origin")
    return (
        parsed.scheme.lower(), parsed.hostname.lower(),
        parsed.port or (443 if parsed.scheme.lower() == "https" else 80),
    )


def _amazon_link(value):
    # HTMLParser has already decoded character references.
    value = value.strip()
    # Browsers accept backslashes as URL separators for HTTP(S) links.
    value = value.replace("\\", "/")
    value = "".join(character for character in value if character not in "\t\r\n")
    try:
        hostname = urlsplit(value).hostname
    except ValueError:
        return False
    if not hostname:
        return False
    labels = hostname.casefold().rstrip(".").split(".")
    if len(labels) >= 2 and labels[-2:] in (["amzn", "to"], ["a", "co"]):
        return True
    # Include amazon.com, amazon.co.uk and their subdomains.
    return "amazon" in labels[:-1]


class _Guard(HTMLParser):
    def __init__(self, site_url):
        super().__init__(convert_charrefs=True)
        self.origin = _origin(site_url)
        self.errors = []
        self.in_style = False
        self.style_parts = []

    def error(self, code, detail):
        self.errors.append({
            "code": code, "detail": detail, "line": self.getpos()[0],
        })

    def local(self, value):
        value = value.strip()
        if not value or "\\" in value or any(ord(c) < 32 for c in value):
            return False
        try:
            parsed = urlsplit(value)
            if parsed.scheme or parsed.netloc:
                if parsed.scheme:
                    return _origin(value) == self.origin
                scheme = self.origin[0]
                return _origin(f"{scheme}:{value}") == self.origin
            return True
        except ValueError:
            return False

    def resource(self, value):
        if not self.local(value):
            self.error("external_resource", value)

    def css(self, value):
        value = re.sub(r"/\*.*?\*/", "", value, flags=re.S)
        if "\\" in value or re.search(r"@import\b", value, re.I):
            self.error("external_resource", "Unsupported CSS escape or @import")
        for match in _URL.finditer(value):
            self.resource(match.group(2))

    def button(self, href):
        if not self.local(href):
            return False
        parsed = urlsplit(href)
        if not (parsed.scheme or parsed.netloc) and not href.startswith("/go/"):
            return False
        return (
            parsed.path.startswith("/go/")
            and ASIN_RE.fullmatch(parsed.path[4:]) is not None
        )

    def handle_starttag(self, tag, attributes):
        # Validate each occurrence, including duplicate attributes.
        attrs = {}
        for key, value in attributes:
            value = value or ""
            if key in attrs:
                self.error("duplicate_attribute", f"{tag}: {key}")
            attrs[key] = value
            if key.startswith("on"):
                self.error("event_handler", f"{tag}: {key}")
            if key in _RESOURCE_ATTRIBUTES.get(tag, ()):
                self.resource(value)
            if tag == "object" and key == "archive":
                for resource in value.split():
                    self.resource(resource)
            if key in ("href", "xlink:href") and _amazon_link(value):
                self.error("invalid_affiliate_button", value)
            if key in ("srcset", "imagesrcset"):
                # Conservative comma-separated HTML srcset inspection.
                for candidate in value.split(","):
                    words = candidate.strip().split()
                    if words:
                        self.resource(words[0])
            if key == "style":
                self.css(value)
        if tag == "base":
            self.error("base_element", "Base URLs are unsupported")
        if tag == "a":
            classes = attrs.get("class", "").split()
            if "tw-aff-btn" in classes and not self.button(attrs.get("href", "")):
                self.error("invalid_affiliate_button", attrs.get("href", ""))
            if attrs.get("target", "").casefold() == "_blank":
                if "noopener" not in attrs.get("rel", "").casefold().split():
                    self.error("missing_noopener", attrs.get("href", ""))
        if tag == "iframe" and "srcdoc" in attrs:
            nested = _Guard(
                f"{self.origin[0]}://"
                f"{'[' + self.origin[1] + ']' if ':' in self.origin[1] else self.origin[1]}"
                f":{self.origin[2]}"
            )
            nested.feed(attrs["srcdoc"])
            nested.close()
            nested.finish()
            for error in nested.errors:
                self.error(error["code"], f"iframe srcdoc: {error['detail']}")
        if tag == "style":
            self.in_style = True
            self.style_parts = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag == "style":
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.in_style:
            self.style_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "style" and self.in_style:
            self.css("".join(self.style_parts))
            self.in_style = False
            self.style_parts = []

    def finish(self):
        if self.in_style:
            self.css("".join(self.style_parts))


def check_html(html, site_url, category):
    parser = _Guard(site_url)
    if category not in ALLOWED_CATEGORIES:
        parser.error("invalid_category", str(category))
    parser.feed(html)
    parser.close()
    parser.finish()
    return parser.errors

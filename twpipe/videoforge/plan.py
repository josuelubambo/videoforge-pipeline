"""Build JSON-compatible production plans without generating any media."""
from __future__ import annotations

import argparse
import json
from html.parser import HTMLParser


class _Sections(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections = []
        self.heading = None
        self.heading_parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag == "h2" and not self.hidden:
            self.heading = tag
            self.heading_parts = []

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        if tag == self.heading:
            heading = " ".join("".join(self.heading_parts).split())
            self.sections.append({"heading": heading, "text_parts": []})
            self.heading = None

    def handle_data(self, data):
        if self.hidden:
            return
        if self.heading:
            self.heading_parts.append(data)
        elif self.sections:
            self.sections[-1]["text_parts"].append(data)


def build_plan(article):
    """Accept explicit sections [{heading, text}] or extract H2 sections from HTML."""
    if not isinstance(article, dict):
        raise ValueError("article must be an object")
    title = article.get("title", "")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("article title must be nonempty")
    sections = article.get("sections")
    if sections is None:
        parser = _Sections()
        parser.feed(article.get("html", ""))
        parser.close()
        sections = [
            {
                "heading": section["heading"],
                "text": " ".join(" ".join(section["text_parts"]).split()),
            }
            for section in parser.sections
        ]
    if not isinstance(sections, list):
        raise ValueError("sections must be an array")
    scenes = []
    for index, section in enumerate(sections, 1):
        if not isinstance(section, dict):
            raise ValueError("Each section must be an object")
        heading = section.get("heading", "")
        text = section.get("text", "")
        if not isinstance(heading, str) or not isinstance(text, str):
            raise ValueError("Section heading and text must be strings")
        scenes.append({
            "id": f"scene-{index:03d}",
            "heading": heading,
            "script": text,
            "voice": {"provider": "local", "status": "unimplemented"},
            "visuals": {
                "source": "local_assets_only",
                "brief": f"PLACEHOLDER: visuals for {heading}",
            },
            "duration_seconds": None,
            "requires_editorial_review": True,
        })
    return {
        "schema_version": 1,
        "mode": "offline_reconstruction",
        "article_slug": article.get("slug", ""),
        "title": title,
        "stages": ["script", "voice", "visuals", "edit", "export"],
        "scenes": scenes,
        "publication": {"enabled": False},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("article_json")
    args = parser.parse_args(argv)
    with open(args.article_json, encoding="utf-8") as stream:
        article = json.load(stream)
    print(json.dumps(build_plan(article), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

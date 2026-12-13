"""Pairwise offline duplicate detection; one result per matching reason.

Each article is a mapping with slug, title, asins and optional html or text.
Results contain input indexes, slugs, reason and similarity score.
Empty titles, empty content and empty ASIN sets do not establish duplication.

Content comparisons use the first 20,000 normalized characters. If either
text exceeds that limit, the last 20,000 characters are also compared and
the minimum of both similarity scores is used. Each comparison requires
five-word shingle Jaccard similarity of at least 0.5. Two empty shingle
sets pass the filter so that short content can still be compared.

This bounded sampling does not inspect every character of long articles:
differences confined to an unsampled middle section may remain undetected.
"""
from __future__ import annotations

import itertools
import json
import re
import unicodedata
from difflib import SequenceMatcher
from html.parser import HTMLParser


_MAX_CONTENT_LENGTH = 20_000
_SHINGLE_SIZE = 5


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def normalize_text(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", value).strip()


def html_text(value):
    parser = _Text()
    parser.feed(value)
    parser.close()
    return normalize_text(" ".join(parser.parts))


def _asins(article):
    values = article.get("asins", [])
    if isinstance(values, str):
        values = json.loads(values)
    return frozenset(values)


def _content(article):
    if "text" in article:
        return normalize_text(article["text"])
    return html_text(article.get("html", ""))


def _shingles(text):
    words = text.split()
    return {
        hash(tuple(words[index:index + _SHINGLE_SIZE]))
        for index in range(len(words) - _SHINGLE_SIZE + 1)
    }


def _similar_shingles(first, second):
    if not first and not second:
        return True
    smaller, larger = sorted((len(first), len(second)))
    if smaller * 2 < larger:
        return False
    intersection = len(first & second)
    # intersection / union >= 0.5, without constructing the union.
    return intersection * 3 >= len(first) + len(second)


def _similarity(first, second, threshold):
    if not first or not second:
        return None
    # Textes longs : comparaison au niveau des MOTS (rapide) et sans autojunk, qui annule les scores des textes
    # répétitifs (mesuré : 0,0 au lieu de 1,0). Titres courts : comparaison au niveau des caractères.
    if isinstance(first, str) and isinstance(second, str) and max(len(first), len(second)) > 500:
        first, second = first.split(), second.split()
    matcher = SequenceMatcher(None, first, second, autojunk=False)
    if matcher.real_quick_ratio() < threshold:
        return None
    if matcher.quick_ratio() < threshold:
        return None
    score = matcher.ratio()
    return score if score >= threshold else None


def find_duplicates(articles):
    articles = list(articles)
    prepared = []
    for item in articles:
        content = _content(item)
        head = content[:_MAX_CONTENT_LENGTH]
        long_content = len(content) > _MAX_CONTENT_LENGTH
        tail = content[-_MAX_CONTENT_LENGTH:] if long_content else head
        head_shingles = _shingles(head)
        tail_shingles = _shingles(tail) if long_content else head_shingles
        prepared.append((
            normalize_text(item.get("title", "")),
            _asins(item),
            head,
            head_shingles,
            tail,
            tail_shingles,
            long_content,
        ))

    result = []
    for left, right in itertools.combinations(range(len(articles)), 2):
        a, b = articles[left], articles[right]
        (
            title_a, asins_a, head_a, head_shingles_a,
            tail_a, tail_shingles_a, long_a,
        ) = prepared[left]
        (
            title_b, asins_b, head_b, head_shingles_b,
            tail_b, tail_shingles_b, long_b,
        ) = prepared[right]
        matches = []
        if a.get("slug") and a.get("slug") == b.get("slug"):
            matches.append(("same_slug", 1.0))
        if asins_a and asins_a == asins_b:
            matches.append(("same_asins", 1.0))

        score = _similarity(title_a, title_b, 0.9)
        if score is not None:
            matches.append(("similar_title", score))

        compare_tail = long_a or long_b
        if (
            head_a and head_b
            and _similar_shingles(head_shingles_a, head_shingles_b)
            and (
                not compare_tail
                or _similar_shingles(tail_shingles_a, tail_shingles_b)
            )
        ):
            score = _similarity(head_a, head_b, 0.85)
            if score is not None and compare_tail:
                tail_score = _similarity(tail_a, tail_b, 0.85)
                score = None if tail_score is None else min(score, tail_score)
            if score is not None:
                matches.append(("similar_content", score))

        for reason, score in matches:
            result.append({
                "left": left, "right": right,
                "left_slug": a.get("slug"), "right_slug": b.get("slug"),
                "reason": reason, "score": score,
            })
    return result

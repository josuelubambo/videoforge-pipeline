"""Validate the native VIDEOFORGE storyboard before any rendering."""
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlencode, urlsplit

from . import media

CONTRACT = media.REGISTRY.with_name("STORYBOARD-CONTRAT.md")
DISCLOSURE = "Disclosure: This demo contains partner links."
BANNED_COPY = re.compile(
    r"[$€£]|\b(?:USD|dollars?|stars?|rated|on sale|price|I (?:tried|tested|used)|"
    r"we (?:tried|tested|used))\b", re.I
)
LIMIT = re.compile(r"\b(?:no|not|without|too|only|cannot|can't|incompatible|limited|less|but)\b", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)


@lru_cache(maxsize=1)
def schema_validator():
    from jsonschema import Draft202012Validator, FormatChecker

    schema = json.loads(CONTRACT.read_text(encoding="utf-8").split("```json\n", 1)[1].split("\n```", 1)[0])
    return Draft202012Validator(schema, format_checker=FormatChecker())


def load_storyboard(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def destination(product):
    url = product.get("guide_url", "")
    if not isinstance(url, str):
        return "guide_url_not_canonical"
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    route = unquote(parsed.path).casefold().split("/")
    if "go" in route or re.search(r"(?:^|\.)amazon\.", host) or host == "amzn.to":
        return "forbidden_destination"
    if host.endswith((".example", ".invalid", ".test")) or host in {"example.com", "example.org", "example.net"}:
        return "example_domain"
    if (host not in {"media-demo.org", "www.media-demo.org"} or parsed.scheme != "https"
            or parsed.netloc != host or parsed.query or parsed.fragment
            or not re.fullmatch(r"/[a-z0-9]+(?:-[a-z0-9]+)*/", parsed.path)):
        return "guide_url_not_canonical"
    return None


def guide_destination(product):
    error = destination(product)
    if error:
        raise ValueError(error)
    return product["guide_url"] + "?" + urlencode(product["utm"])


def citation_present(claim, guide, url):
    quote = claim.get("source_quote")
    return claim.get("source_url") == url and isinstance(quote, str) and bool(quote.strip()) and quote in guide


def editorial_error(scenes, guide, url):
    claims = [claim for scene in scenes for claim in scene["claims"]]
    if any(BANNED_COPY.search(text) for text in (
        [scene["approved_text"] for scene in scenes] + [claim["text"] for claim in claims]
    )):
        return "price_rating_or_trial"
    for scene in scenes:
        if scene["role"] == "tradeoff" and not (
            LIMIT.search(scene["approved_text"]) and any(
                citation_present(claim, guide, url) and LIMIT.search(claim["source_quote"])
                for claim in scene["claims"]
            )
        ):
            return "tradeoff_unsourced"
    if any(not claim.get("source_quote") or claim.get("source_url") != url for claim in claims):
        return "claim_unsourced"
    if any(not citation_present(claim, guide, url) for claim in claims):
        return "quote_not_verbatim"
    product = scenes[1]
    name = product["approved_text"]
    if "..." in name or "…" in name or not any(
        name.casefold().startswith(claim["source_quote"].rstrip(".").casefold())
        for claim in product["claims"]
    ):
        return "product_name_truncated"
    features = [tuple(c["source_quote"] for c in s["claims"]) for s in scenes if s["role"] == "feature"]
    if len(features) != len(set(features)):
        return "duplicate_feature"
    for scene in scenes:
        quotes = " ".join(c["source_quote"] for c in scene["claims"])
        copy = " ".join([scene["approved_text"], *(c["text"] for c in scene["claims"])])
        # Ignore model tokens such as IP67. Handle size words and numeric notation.
        pattern = re.compile(r"(?<![\w])(?:" + NUMBER.pattern + r")(?![\w])", re.I)
        if set(pattern.findall(copy.lower())) - set(pattern.findall(quotes.lower())):
            return "number_not_in_source"
    return None


def validate_storyboard(document, context):
    """Return the first hard refusal, or an admissible technical draft."""
    try:
        context = {**context, "registry": [*media.load_registry(), *context.get("registry", [])]}
        return _validate(document, context)
    except (AttributeError, KeyError, TypeError, ValueError):
        return result("storyboard_schema")


def result(code=None, holds=()):
    return dict(decision="refuse" if code else "accept", codes=[code] if code else [],
                publishable=False, holds=list(holds))


def _validate(document, context):
    product = document["product"]
    if error := destination(product):
        return result(error)
    disclosure = document.get("disclosure")
    if not disclosure:
        return result("disclosure_absent")
    if disclosure.get("text") != DISCLOSURE:
        return result("disclosure_text")
    if disclosure.get("overlay_start") != 0 or context.get("frame0_disclosure") is False:
        return result("disclosure_not_on_first_frame")
    if disclosure.get("repeat_on_cta") is not True:
        return result("disclosure_cta_missing")
    scenes = document["scenes"]
    roles = [scene["role"] for scene in scenes]
    if roles not in (["hook", "product"] + ["feature"] * count + ["tradeoff", "cta"] for count in (2, 3)):
        return result("scene_order")
    durations = [scene["duration"] for scene in scenes]
    if any(not 0 < d["min"] <= d["target"] <= d["max"] <= 24 for d in durations):
        return result("duration_bounds")
    if durations[0]["max"] > 3 or disclosure.get("spoken_start_max") != 3:
        return result("disclosure_late")
    if not 20 <= sum(Decimal(str(d["target"])) for d in durations) <= 24:
        return result("duration_out_of_range")
    segments = [s["narration"]["segment_id"] for s in [*scenes, disclosure]]
    scene_ids = {s["scene_id"] for s in scenes}
    if len(scene_ids) != len(scenes) or len(set(segments)) != len(segments):
        return result("duplicate_id")
    voice = document["voice"]
    effective_voices = context.get("segment_voices")
    if effective_voices is not None and (
        any(value != voice["voice_id"] for value in effective_voices.values())
        or set(effective_voices) != set(segments)
    ):
        return result("voice_mismatch")
    if voice["listening_validation"]["status"] in {"validated_by_ear", "rejected_by_ear"}:
        return result("listening_without_human_proof")
    if error := editorial_error(scenes, context["guide_text"], product["guide_url"]):
        return result(error)
    catalog = context.get("catalog", [])
    identified = bool(product["product_id"]) and any(
        row.get("product_id") == product["product_id"] and row.get("asin") == product["asin"]
        and row.get("variant") and (row.get("guide_url", product["guide_url"]) == product["guide_url"])
        and (row.get("product_name", scenes[1]["approved_text"]).rstrip(".").casefold()
             == scenes[1]["approved_text"].rstrip(".").casefold())
        for row in catalog
    )
    if product["product_id"] and not identified:
        return result("product_identity_mismatch")
    admitted_any = False
    authentic = False
    for scene in scenes:
        item = scene["media"]
        if item is None:
            continue
        error, admission = media.admission(item, context, product)
        if error:
            return result(error)
        area = item["crop"]["safe_zone"]
        if area["x"] + area["width"] > 1.000000001 or area["y"] + area["height"] > 1.000000001:
            return result("safe_zone_overflow")
        admitted_any |= admission is not None
        authentic |= admission is not None and item["depiction"] == "product"
    if error := next(schema_validator().iter_errors(document), None):
        return result("storyboard_schema:" + ("/".join(map(str, error.absolute_path)) or "document"))
    holds = ["listening_pending"]
    if not identified:
        holds.append("identity_unresolved")
    if not admitted_any or (not authentic and not context.get("fixture_compatibility", True)):
        holds.append("media_withheld")
    return result(holds=sorted(holds))

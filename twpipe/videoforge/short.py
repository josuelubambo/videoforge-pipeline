"""Proposed VIDEOFORGE Short engine. Dry-run unless --execute is explicit."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import uuid

from . import compose, provenance, qa, render_journal, rotation, subs, voice

HEALTH = (
    r"\b(?:cure|cures|cured|heal|heals|healed|healing|treat|treats|treatment|"
    r"diagnose|diagnosis|prevent disease|prevents disease|clinically proven|"
    r"fda approved|weight loss|lose weight|burn fat|burns fat|boost immunity|"
    r"boosts immunity|anti-aging|anti aging|miracle cure|guaranteed results|"
    r"guérit|guérir|soigne|soigner|traitement|diagnostique|clinique|perte de poids|"
    r"maigrir|brûle les graisses|miracle|résultats garantis)\b"
)
UNIT_GROUPS = (
    ("ms", "millisecond", "milliseconds"),
    ("s", "sec", "secs", "second", "seconds"),
    ("min", "mins", "minute", "minutes"),
    ("h", "hr", "hrs", "hour", "hours"),
    ("kg", "kilogram", "kilograms"),
    ("g", "gram", "grams"),
    ("mg", "milligram", "milligrams"),
    ("lb", "lbs", "pound", "pounds"),
    ("oz", "ounce", "ounces"),
    ("ml", "milliliter", "milliliters", "millilitre", "millilitres"),
    ("l", "liter", "liters", "litre", "litres"),
    ("cl", "centiliter", "centiliters", "centilitre", "centilitres"),
    ("mm", "millimeter", "millimeters", "millimetre", "millimetres"),
    ("cm", "centimeter", "centimeters", "centimetre", "centimetres"),
    ("m", "meter", "meters", "metre", "metres"),
    ("in", "inch", "inches"),
    ("ft", "foot", "feet"),
    ("gal", "gallon", "gallons"),
    ("qt", "quart", "quarts"),
    ("cup", "cups"),
    ("w", "watt", "watts"),
    ("v", "volt", "volts"),
    ("mah", "milliamperehour", "milliamperehours"),
    ("hz", "hertz"),
    ("khz", "kilohertz"),
    ("db", "decibel", "decibels"),
    ("day", "days"),
    ("week", "weeks"),
    ("month", "months"),
    ("year", "years"),
    ("pack", "packs"),
    ("piece", "pieces"),
)
UNITS = {alias: group[0] for group in UNIT_GROUPS for alias in group}
STOP = set("""
the and for this that with from your you are its has have into can
les des une est dans pour avec sur par aux cette ces qui que son ses
""".split())


APPROVED_DISCLOSURES = {
    "Disclosure: This demo contains partner links.",
}
NUMBER_WORDS = set((
    "zero one two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty "
    "thirty forty fifty sixty seventy eighty ninety hundred hundreds "
    "thousand thousands million millions billion billions dozen dozens "
    "half double triple twice"
).split())
NUMBER_ATOM = r"(?:\d+(?:[.,]\d+)?|" + "|".join(
    re.escape(word) for _, word in sorted(
        ((-len(word), word) for word in NUMBER_WORDS),
    )
) + r")"
NUMBER_EXPRESSION = NUMBER_ATOM + (
    r"(?:(?:[\s-]+|[\s-]+(?:and|et)[\s-]+)" + NUMBER_ATOM + r")*"
)
COMMERCIAL = (
    r"[$€£¥]|\b(?:usd|eur|gbp|xaf|cdf|fcfa|dollars?|euros?|bucks?|cents?"
    r"|price|discount|deal|sale|cheap|save|coupon|stars?|ratings?|rated"
    r"|reviews?|avis|étoiles?|réduction|remise)\b"
    r"|\bfree\s+shipping\b|\bpercent\s+off\b|%\s*off\b"
    r"|\d+(?:[.,]\d+)?\s*%"
    r"|(?<!\w)" + NUMBER_EXPRESSION
    + r"\s*(?:/|out\s+of|sur)\s*" + NUMBER_EXPRESSION + r"(?!\w)"
    r"|\d+(?:[.,]\d+)?\s*(?:usd|eur|gbp|xaf|cdf|fcfa|dollars?|euros?|bucks?|cents?)(?!\w)"
    r"|(?<![^\W\d_])(?:usd|eur|gbp|xaf|cdf|fcfa|dollars?|bucks?|euros?)\s*\d+(?:[.,]\d+)?"
)


def editorial_tokens(text):
    return set(re.findall(
        r"\d+(?:[.,]\d+)*|[^\W\d_]+", text.casefold(), re.UNICODE,
    ))


def negation_words():
    auxiliaries = {
        "is", "are", "was", "were", "do", "does", "did", "have", "has",
        "had", "can", "could", "will", "would", "shall", "should", "must",
        "might", "need", "dare", "ought",
    }
    forms = {
        "not", "no", "never", "none", "nothing", "nobody", "neither",
        "nor", "without", "minus", "hardly", "barely", "cannot",
        "can't", "cant", "won't", "wont", "shan't", "shant",
        "ain't", "aint",
    }
    for auxiliary in auxiliaries:
        forms.add(auxiliary + "n't")
        forms.add(auxiliary + "nt")
    return forms


def editorial_sequence(text):
    return re.findall(
        r"\d+(?:[.,]\d+)*|[^\W\d_]+(?:'[^\W\d_]+)?",
        text.casefold().replace("’", "'").replace("‘", "'"),
        re.UNICODE,
    )


def content_words(text):
    ignored = STOP | {
        "a", "an", "as", "at", "be", "been", "but", "by", "do", "does",
        "had", "he", "her", "his", "how", "i", "if", "in", "is", "it",
        "me", "my", "of", "on", "or", "our", "she", "so", "than", "their",
        "them", "then", "there", "these", "they", "those", "to", "up",
        "us", "was", "we", "were", "what", "when", "where", "which",
        "who", "will", "would",
    }
    return [
        word for word in editorial_sequence(text)
        if len(word) >= 3 and word not in ignored
    ]


def validate_negations(text, source):
    if re.search(r"[-−–]\s*\d", text):
        raise ValueError("Negation absent from source")
    negatives = negation_words()
    source_sentences = [
        editorial_sequence(sentence)
        for sentence in re.split(r"[.!?;\n]+", source)
    ]
    for sentence in re.split(r"[.!?;\n]+", text):
        words = editorial_sequence(sentence)
        for index, word in enumerate(words):
            if word not in negatives:
                continue
            # The negated object must follow the same negation in the source;
            # requiring three following words blocked a faithful real brief.
            following = content_words(" ".join(words[index + 1:]))[:1]
            if not following:
                raise ValueError("Negation absent from source")
            matched = False
            for available in source_sentences:
                for position, candidate in enumerate(available):
                    if candidate != word:
                        continue
                    cursor = position + 1
                    limit = min(len(available), position + 7)
                    for expected in following:
                        while cursor < limit and available[cursor] != expected:
                            cursor += 1
                        if cursor >= limit:
                            break
                        cursor += 1
                    else:
                        matched = True
                        break
                if matched:
                    break
            if not matched:
                raise ValueError("Negation absent from source")


def approved_ctas():
    return {
        "Read the full guide. Link in bio.",
        "Full guide in bio.",
        "See the full review. Link in bio.",
    }


def validate_commercial(text, source):
    # The fixed navigation CTA contains no product review assertion.
    if text in approved_ctas():
        return
    lowered = text.casefold()
    source_lowered = source.casefold()
    allowed_free = {"bpa free", "hands free", "mess free"}
    for match in re.finditer(r"\bfree\b", lowered):
        permitted = False
        for phrase in allowed_free:
            for occurrence in re.finditer(
                r"\b" + re.escape(phrase) + r"\b", lowered,
            ):
                if occurrence.start() <= match.start() < occurrence.end():
                    if re.search(
                        r"\b" + re.escape(phrase) + r"\b", source_lowered,
                    ):
                        permitted = True
        if not permitted:
            raise ValueError("Price, discount, rating or review claim refused")
    additional = (
        r"★|\b(?:savings|bargain|cashback|rebate|clearance|reduction)\b"
        r"|\bhalf[\s-]+off\b"
        r"|\b" + NUMBER_EXPRESSION + r"\s+percent\b"
    )
    if re.search(COMMERCIAL, text, re.I) or re.search(additional, text, re.I):
        raise ValueError("Price, discount, rating or review claim refused")
    for match in re.finditer(r"(?<![\w.,])\d+[.,]\d{2}(?![\w.,])", text):
        number = match[0]
        if number[-2:] in {"99", "95", "49"} or not re.search(
            r"(?<![\w.,])" + re.escape(number) + r"(?![\w.,])", source,
        ):
            raise ValueError("Price, discount, rating or review claim refused")


def validate_number_sequences(text, source):
    source_words = editorial_sequence(source)
    words = editorial_sequence(text)
    index = 0
    while index < len(words):
        if words[index] not in NUMBER_WORDS:
            index += 1
            continue
        end = index + 1
        while end < len(words) and words[end] in NUMBER_WORDS:
            end += 1
        sequence = words[index:end]
        if len(sequence) > 1 and not any(
            source_words[position:position + len(sequence)] == sequence
            for position in range(len(source_words) - len(sequence) + 1)
        ):
            raise ValueError("Number sequence absent from source")
        index = end


def quantity_pairs(text):
    units = "|".join(
        re.escape(alias) for _, alias in sorted(
            ((-len(alias), alias) for alias in UNITS),
        )
    )
    pattern = (
        r"(?<!\w)(" + NUMBER_ATOM + r')\s*('
        + units + r'|")(?!\w)'
    )
    dimensions = {"long", "wide", "tall", "deep", "thick", "high", "diameter"}
    pairs = set()
    for match in re.finditer(pattern, text, re.I):
        alias = match[2].casefold()
        if alias == "in":
            following = re.match(r"\s+([^\W\d_]+)", text[match.end():])
            if following and following[1].casefold() not in dimensions:
                continue
        unit = "in" if alias == '"' else UNITS[alias]
        pairs.add((match[1].casefold().replace(",", "."), unit))
    return pairs


def product_tokens(brief):
    """Product-name exemptions never authorize numbers or claim vocabulary."""
    excluded = NUMBER_WORDS | negation_words() | set(UNITS) | {
        "star", "stars", "free", "sale", "half", "note", "price", "prices",
        "pricing", "discount", "discounts", "deal", "deals", "save", "savings",
        "cheap", "bargain", "cashback", "rebate", "clearance", "coupon",
        "rating", "ratings", "rated", "review", "reviews", "percent",
        "dollar", "dollars", "euro", "euros", "buck", "bucks", "cent", "cents",
        "usd", "eur", "gbp", "xaf", "cdf", "fcfa", "shipping",
        "avis", "étoile", "étoiles", "etoile", "etoiles", "réduction",
        "reduction", "remise", "gratuit", "prix",
    }
    return {
        subs.normalized(word)
        for word in subs.tokens(brief["product_name"])
        if sum(character.isalpha() for character in word) >= 4
        and subs.normalized(word) not in excluded
        and not re.search(COMMERCIAL, subs.normalized(word), re.I)
    }


def validate_english(brief, segments):
    product = [
        subs.normalized(word)
        for word in subs.tokens(brief["product_name"])
    ]
    exempt = {
        subs.normalized(word)
        for word in subs.tokens(brief["product_name"])
        if sum(character.isalpha() for character in word) >= 4
    }
    # Only words that are not also English: "pour", "non" (non-slip), "son",
    # "par", "sans", "pas", "en", "et", "de", "que", "ce", "au" occur in
    # ordinary English product copy and blocked real pilot briefs.
    tools = {
        "le", "la", "les", "un", "une", "des", "est", "avec", "du", "dans",
        "sur", "aux", "cette", "ces", "qui", "ses", "vous", "votre", "jamais",
    }
    forbidden = tools | {
        "deux", "trois", "quatre", "cinq", "sept", "huit", "neuf", "dix",
        "vingt", "mille", "gratuit", "prix", "etoile", "etoiles", "reduction",
    }
    texts = [segment["text"] for segment in segments]
    for text in texts:
        words = [subs.normalized(word) for word in subs.tokens(text)]
        product_positions = set()
        if product:
            for position in range(len(words) - len(product) + 1):
                if words[position:position + len(product)] == product:
                    product_positions.update(
                        range(position, position + len(product)),
                    )
        french_context = any(
            word in tools and word not in exempt
            and position not in product_positions
            for position, word in enumerate(words)
        )
        for position, normalized in enumerate(words):
            if normalized in exempt or position in product_positions:
                continue
            if (
                normalized in forbidden
                or (normalized == "six" and french_context)
                or re.search(r"[àâäæçéèêëîïôöœùûüÿ]", normalized)
            ):
                raise ValueError("English text required")


def validate_editorial(text, source):
    if re.search(HEALTH, text, re.I):
        raise ValueError("Health claim refused")
    validate_negations(text, source)
    validate_commercial(text, source)
    available = editorial_tokens(source)
    for token in editorial_tokens(text):
        if (token[0].isdigit() or token in NUMBER_WORDS) and token not in available:
            raise ValueError(f"Number absent from source: {token}")
    validate_number_sequences(text, source)
    missing = quantity_pairs(text) - quantity_pairs(source)
    if missing:
        raise ValueError(f"Quantity absent from source: {sorted(missing)}")


def validate_brief(brief):
    if not isinstance(brief, dict):
        raise ValueError("Brief must be an object")
    if "music" in brief:
        raise ValueError("Music refused")
    for field in ("post_id", "asin", "product_name", "source_text", "disclosure"):
        if not isinstance(brief.get(field), str) or not brief[field].strip():
            raise ValueError(f"Missing {field}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}", brief["post_id"]):
        raise ValueError("Invalid post_id")
    if not re.fullmatch(r"[A-Z0-9]{10}", brief["asin"]):
        raise ValueError("Invalid ASIN")
    source = brief["source_text"].casefold()
    if brief["product_name"].casefold() not in source:
        raise ValueError("Product name absent from source")
    beats = brief.get("beats")
    if not isinstance(beats, list) or not 2 <= len(beats) <= 4:
        raise ValueError("Expected 2 to 4 beats")
    for field in ("hook", "cta"):
        if not isinstance(brief.get(field), dict):
            raise ValueError(f"{field} must be an object")
    segments = [brief["hook"], *beats, brief["cta"]]
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("Invalid segment")
        if not isinstance(segment.get("text"), str) or not segment["text"].strip():
            raise ValueError("Missing segment text")
    validate_english(brief, segments)
    subs.validate_listening_approvals(brief)
    # Preserve field-specific capacity errors before the exact disclosure check.
    compose.text_assets(brief)
    validate_editorial(brief["disclosure"], source)
    if brief["disclosure"] not in APPROVED_DISCLOSURES:
        raise ValueError("Unapproved disclosure")
    source_words = set(editorial_sequence(source))
    for index, segment in enumerate(segments):
        text = segment["text"]
        validate_editorial(text, source)
        if index == len(segments) - 1:
            if any(character.isdigit() for character in text) or (
                set(editorial_sequence(text)) & NUMBER_WORDS
            ):
                raise ValueError("Number absent from source: CTA numbers refused")
            if len(text.split()) > 10:
                raise ValueError("CTA must contain at most 10 words")
        speed = segment.get("speed", 1.0)
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or (
            not math.isfinite(speed) or not 0.9 <= speed <= 1.15
        ):
            raise ValueError("Invalid speed")
        if not isinstance(segment.get("voice", "af_heart"), str):
            raise ValueError("Invalid voice")
        if index < len(segments) - 1:
            words = set(content_words(text))
            source_overlap = len(words & source_words) / len(words) if words else 0
            threshold = 0.4 if index == 0 else 0.6
            if not words or source_overlap < threshold:
                if index == 0:
                    raise ValueError("Hook not grounded in source")
                raise ValueError("Beat not grounded in source")
    rotation.segment_voice(brief)
    if not isinstance(brief.get("multivoice_pilot", False), bool):
        raise ValueError("Invalid multivoice_pilot")
    # Validate every visual card before dry-run returns or rendering starts.
    compose.text_assets(brief)
    return {"warnings": []}


def atomic_json(path, value):
    import stat

    path = Path(path)
    raw = provenance.canonical(value) + b"\n"
    directory_fd = os.open(
        path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    temporary = "." + path.name + "." + uuid.uuid4().hex
    mode = 0o644
    replaced = False
    try:
        try:
            fd = os.open(
                path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory_fd,
            )
        except FileNotFoundError:
            fd = None
        if fd is not None:
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Unsafe output file")
                mode = stat.S_IMODE(info.st_mode)
                previous = stream.read()
            if previous == raw:
                return
            backup = path.name + ".backup-" + uuid.uuid4().hex
            backup_fd = os.open(
                backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                mode, dir_fd=directory_fd,
            )
            with os.fdopen(backup_fd, "wb") as stream:
                stream.write(previous)
                stream.flush()
                os.fsync(stream.fileno())
        fd = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            mode, dir_fd=directory_fd,
        )
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(
            temporary, path.name,
            src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
        )
        replaced = True
        os.fsync(directory_fd)
    except Exception:
        if replaced and path.name == "manifest.json":
            os.unlink(path.name, dir_fd=directory_fd)
        raise
    finally:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)


def relative_report(value, media, brief):
    """Replace runtime media paths with their brief-relative names."""
    names = [brief["hook"]["clip"], *[b["image"] for b in brief["beats"]]]
    replacements = {
        str(record["file"]): name for record, name in zip(media, names)
    }

    def visit(item):
        if isinstance(item, dict):
            return {key: visit(val) for key, val in item.items()}
        if isinstance(item, list):
            return [visit(val) for val in item]
        if isinstance(item, str):
            for absolute, relative in sorted(
                replacements.items(), key=lambda pair: len(pair[0]), reverse=True,
            ):
                item = item.replace(absolute, relative)
            return item
        return item

    return visit(value)


def preserve_rejected(staging, directory):
    import stat

    source = staging / "rendering.mp4"
    if not source.is_file():
        return
    destination = directory / "video.rejected.mp4"
    directory_fd = os.open(
        directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    try:
        try:
            fd = os.open(
                destination.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory_fd,
            )
        except FileNotFoundError:
            fd = None
        if fd is not None:
            with os.fdopen(fd, "rb") as previous:
                info = os.fstat(previous.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Unsafe rejected output")
                backup = destination.name + ".backup-" + uuid.uuid4().hex
                backup_fd = os.open(
                    backup,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    stat.S_IMODE(info.st_mode), dir_fd=directory_fd,
                )
                with os.fdopen(backup_fd, "wb") as stream:
                    while True:
                        chunk = previous.read(1024 * 1024)
                        if not chunk:
                            break
                        stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
        os.replace(source, destination.name, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def install_approved(artifacts, directory, manifest, *, brief, media):
    """Synchronize artifacts before publishing the final manifest."""
    import stat

    directory = Path(directory)
    directory_fd = os.open(
        directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    installed = []
    manifest_attempted = False
    try:
        for path in artifacts:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError(f"Unsafe staging artifact: {path.name}")
                os.fsync(stream.fileno())
            name = "video.mp4" if path.name == "rendering.mp4" else path.name
            try:
                os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError(f"Output collision: {name}")
            os.replace(path, name, dst_dir_fd=directory_fd)
            installed.append(name)
        os.fsync(directory_fd)
        manifest_attempted = True
        manifest_path = directory / "manifest.json"
        atomic_json(manifest_path, manifest)
        render_journal.record(
            directory / "video.mp4", manifest_path,
            expected_raw=provenance.canonical(manifest) + b"\n",
            storyboard_sha256=render_journal.fingerprint(provenance.canonical(brief)),
            media_sha256=(item["sha256"] for item in media),
        )
    except Exception:
        # Remove the publication marker before removing any installed artifact.
        # If removal fails, retain the artifacts and propagate the failure.
        if manifest_attempted:
            try:
                os.unlink("manifest.json", dir_fd=directory_fd)
            except FileNotFoundError:
                pass
        for name in reversed(installed):
            os.unlink(name, dir_fd=directory_fd)
        os.fsync(directory_fd)
        raise
    finally:
        os.close(directory_fd)


def executable(value, environment):
    candidate = value or os.environ.get(environment)
    if not candidate:
        raise RuntimeError(f"Missing {environment}")
    path = Path(candidate).absolute()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError(f"Executable unavailable for {environment}")
    return str(path)


def render_short(brief_path, output, *, execute=False, ffmpeg=None,
                 tts_python=None, models=None, threads=4, font=None,
                 storyboard_context=None, quality="preview", platform="default", technical_demo=False):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("threads must be an integer between 1 and 4")
    flag = os.environ.get("VIDEOFORGE_STORYBOARD_ENABLED", "0")
    if flag == "1":
        from . import storyboard_render

        if storyboard_context is None:
            raise ValueError("storyboard_context_required")
        if isinstance(storyboard_context, (str, Path)):
            storyboard_context = json.loads(
                storyboard_render.local_input(storyboard_context).read_text(encoding="utf-8")
            )
        def runtime():
            model_root = models or os.environ.get("TWPIPE_TTS_MODELS")
            if not model_root or not Path(model_root).is_dir():
                raise ValueError("storyboard_models_unavailable")
            return executable(ffmpeg, "TWPIPE_FFMPEG"), executable(
                tts_python, "TWPIPE_TTS_PYTHON"
            ), model_root

        return storyboard_render.render(
            brief_path, output, storyboard_context, execute=execute,
            binary=None, python=None, models=None, threads=threads, runtime=runtime,
            font=compose.resolve_font(font) if font else None, quality=quality, platform=platform,
        )
    if flag != "0":
        raise ValueError("storyboard_flag_invalid")
    if execute and not technical_demo:
        raise ValueError("PRODUCT_MEDIA_NOT_READY: no_exact_product_media")
    demo_status = {"purpose": "technical_demo", "commercial_status": "BLOCKED",
                   "publishable": False, "published": False,
                   "product_media_ready": {"status": "PRODUCT_MEDIA_NOT_READY", "ready": False,
                                           "reasons": ["historical_technical_demo"]}}
    brief_path = Path(brief_path).absolute()
    brief = json.loads(brief_path.read_text(encoding="utf-8"))
    editorial = validate_brief(brief)
    selected_font = compose.resolve_font(font)
    media = provenance.collect(brief, brief_path.parent)
    identity = provenance.fingerprint(brief, media)
    directory = Path(output).absolute()
    compose.filter_path(directory)
    compose.filter_path(selected_font)
    for ancestor in [directory, *directory.parents]:
        if ancestor.is_symlink():
            raise ValueError("Symbolic output directory refused")
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        if manifest_path.is_symlink():
            raise ValueError("Symbolic manifest refused")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("Existing output integrity failure")
        if manifest.get("input_sha256") != identity:
            raise ValueError("brief_different")
        if not isinstance(manifest.get("qa"), dict):
            raise ValueError("Existing output integrity failure")
        # The historical renderer produces technical demonstrations only.
        raise ValueError(render_journal.MISMATCH)
    state = directory / "input.json"
    if state.exists():
        if state.is_symlink():
            raise ValueError("Symbolic input state refused")
        if json.loads(state.read_text())["input_sha256"] != identity:
            raise ValueError("brief_different")
    if not execute:
        return {
            "dry_run": True, "input_sha256": identity,
            "editorial": editorial, "media": media,
            "steps": ["tts", "two_pass_loudnorm", "align", "compose", "qa"],
            "published": False,
        }
    binary = executable(ffmpeg, "TWPIPE_FFMPEG")
    interpreter = executable(tts_python, "TWPIPE_TTS_PYTHON")
    model_root = models or os.environ.get("TWPIPE_TTS_MODELS")
    if not model_root or not Path(model_root).is_dir():
        raise RuntimeError("Missing TWPIPE_TTS_MODELS")
    directory.mkdir(parents=True, exist_ok=True)
    # Exclusive lock is a file lock, never a service or daemon.
    import fcntl
    lock_path = directory / ".short.lock"
    import stat
    lock_fd = os.open(
        lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        lock_info = os.fstat(lock_fd)
        if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_nlink != 1:
            raise ValueError("Unsafe lock")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if manifest_path.exists():
            raise ValueError("Output completed concurrently; retry")
        if state.exists():
            if state.is_symlink():
                raise ValueError("Symbolic input state refused")
            if json.loads(state.read_text())["input_sha256"] != identity:
                raise ValueError("brief_different")
        atomic_json(state, {"input_sha256": identity})
        if (directory / "video.mp4").exists():
            raise ValueError("Uncommitted video present; manual recovery required")
        with tempfile.TemporaryDirectory(prefix=".short-", dir=directory) as tmp:
            staging = Path(tmp)
            try:
                records, seconds = voice.synthesize(
                    brief, staging, ffmpeg=binary, python=interpreter,
                    models=model_root, threads=threads,
                )
                for record in records:
                    record.update(natural_duration_seconds=record["duration_seconds"],
                                  ffmpeg_tempo=1.0)
                clip_probe = subprocess.run(
                    ["nice", "-n", "10", binary, "-hide_banner", "-nostdin",
                     "-threads", str(threads),
                     "-protocol_whitelist", "file", "-i", media[0]["file"]],
                    shell=False, capture_output=True, text=True, timeout=120,
                ).stderr
                clip_seconds = qa.parse_media_description(clip_probe)["duration_seconds"]
                if clip_seconds is None or not math.isfinite(clip_seconds) or clip_seconds <= 0:
                    raise ValueError("Hook clip duration invalid or unknown")
                text = " ".join(s["text"] for s in [
                    brief["hook"], *brief["beats"], brief["cta"],
                ])
                observations = subs.transcribe(
                    staging / "voice.wav", python=interpreter,
                    models=model_root, threads=threads,
                )
                approvals_used = []
                words, coverage = subs.align(
                    text, observations,
                    allowed_substitutions=product_tokens(brief),
                    listening_approvals=brief.get("listening_approvals", []),
                    approvals_used=approvals_used,
                )
                subtitle_words = subs.segment_words(words, brief, records)
                (staging / "subtitles.ass").write_text(
                    subs.ass(subtitle_words), encoding="utf-8",
                )
                for name, content in compose.text_assets(brief).items():
                    (staging / name).write_text(content, encoding="utf-8")
                render_command = compose.argv(
                    binary, media, records, staging, brief, threads=threads,
                    font=selected_font,
                )
                voice.run(render_command)
                result = qa.evaluate_short(
                    staging / "rendering.mp4", ffmpeg=binary, brief=brief,
                    media=media, voice_records=records, subtitles=words,
                    python=interpreter, models=model_root, threads=threads,
                    render_command=render_command,
                )
                for attempt in range(2):
                    checks = result.get("checks", {})
                    audio_checks = [checks.get(name) for name in (
                        "loudness", "true_peak",
                    )]
                    if not all(audio_checks) or all(
                        item["status"] == "ok" for item in audio_checks
                    ):
                        break
                    integrated, peak = [item["value"] for item in audio_checks]
                    if not all(
                        isinstance(v, (int, float)) and math.isfinite(v)
                        for v in (integrated, peak)
                    ):
                        break
                    voice.correct_encoded_audio(
                        staging / "rendering.mp4", ffmpeg=binary,
                        integrated=integrated, peak=peak, threads=threads,
                    )
                    result = qa.evaluate_short(
                        staging / "rendering.mp4", ffmpeg=binary, brief=brief,
                        media=media, voice_records=records, subtitles=words,
                        python=interpreter, models=model_root, threads=threads,
                        render_command=render_command,
                    )
                result = relative_report(result, media, brief)
                if not result["ok"]:
                    preserve_rejected(staging, directory)
                    atomic_json(directory / "qa-failed.json", result)
                    return {"dry_run": False, "qa": result, "published": False}
                # Revalidate inputs before committing the approved artifact.
                if provenance.fingerprint(
                    brief, provenance.collect(brief, brief_path.parent),
                ) != identity:
                    raise ValueError("Inputs changed during rendering")
                artifacts = list(staging.iterdir())
                for path in artifacts:
                    info = path.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError(f"Unsafe staging artifact: {path.name}")
                files = {p.name: provenance.digest(p) for p in artifacts
                         if p.name != "rendering.mp4"}
                sha = provenance.digest(staging / "rendering.mp4")
                files["video.mp4"] = sha
                manifest = {
                    "post_id": brief["post_id"], "input_sha256": identity,
                    "video_file": "video.mp4", "video_sha256": sha,
                    "duration_seconds": seconds, "width": 1080, "height": 1920,
                    "tempo": 1.0, "tempo_reason": "natural",
                    "files": files,
                    "inputs": relative_report(media, media, brief),
                    "voices": records,
                    "voice": {field: records[0][field] for field in (
                        "voice_id", "effective_voice", "engine", "model", "version",
                        "model_sha256", "selection_reason", "attempts", "fallbacks",
                        "listening_state", "status",
                    ) if field in records[0]},
                    "alignment_coverage": coverage, "qa": result,
                    "asr_model": getattr(observations, "asr_model", "UNKNOWN"),
                    "listening_approvals_used": approvals_used,
                    **demo_status,
                    "provenance": relative_report(media, media, brief),
                }
                install_approved(artifacts, directory, manifest, brief=brief, media=media)
                if {"engine", "effective_voice"} <= manifest["voice"].keys():
                    rotation.record_accepted(rotation.journal_path(), manifest)
                cleanup_warnings = []
                for name in ("video.rejected.mp4", "qa-failed.json"):
                    path = directory / name
                    try:
                        if path.is_symlink() or (
                            path.exists() and (
                                not path.is_file() or path.stat().st_nlink != 1
                            )
                        ):
                            raise ValueError("Unsafe diagnostic output")
                        path.unlink(missing_ok=True)
                    except (OSError, ValueError) as error:
                        cleanup_warnings.append({"file": name, "error": str(error)})
                return {
                    "dry_run": False, "qa": result, "manifest": manifest,
                    "cleanup_warnings": cleanup_warnings,
                }
            except Exception as error:
                if manifest_path.exists():
                    raise
                preserve_rejected(staging, directory)
                details = getattr(error, "details", {}) if isinstance(
                    error, voice.NarrationDurationError
                ) else {}
                atomic_json(directory / "qa-failed.json", relative_report({
                    "ok": False, "error": str(error), "published": False,
                    **details,
                }, media, brief))
                raise
    finally:
        os.close(lock_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief")
    parser.add_argument("output")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--technical-demo", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--ffmpeg")
    parser.add_argument("--tts-python")
    parser.add_argument("--models")
    parser.add_argument("--font")
    parser.add_argument("--storyboard-context", type=Path)
    parser.add_argument("--quality", choices=("preview", "master"), default="preview")
    parser.add_argument("--platform", default="default")
    args = parser.parse_args(argv)
    try:
        result = render_short(
            args.brief, args.output, execute=args.execute, threads=args.threads,
            ffmpeg=args.ffmpeg, tts_python=args.tts_python, models=args.models,
            font=args.font, storyboard_context=args.storyboard_context,
            quality=args.quality, platform=args.platform, technical_demo=args.technical_demo,
        )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result.get("qa", {"ok": True})["ok"] else 1
    except (ValueError, TypeError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(error.stderr if os.environ.get("VIDEOFORGE_STORYBOARD_ENABLED") == "1"
              and isinstance(error, subprocess.CalledProcessError) else str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

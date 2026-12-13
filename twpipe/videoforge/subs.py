"""Monotone alignment and highlighted ASS from the brief, never ASR wording."""
from __future__ import annotations

from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re

from .voice import run


def tokens(text):
    return re.findall(
        r"(?<!\w)\d+[.,]\d+(?!\w)|[^\W_]+(?:['’][^\W_]+)*",
        text, re.UNICODE,
    )


def normalized(word):
    from decimal import Decimal

    value = "".join(tokens(word)).casefold().replace("’", "'")
    # Preserve spelling here: numerical equivalence needs both sides.
    if re.fullmatch(r"\d+[.,]\d+", value):
        value = format(Decimal(value.replace(",", ".")), "f")
        value = value.rstrip("0").rstrip(".")
        if "." not in value:
            value += ".0"
    return value


PRICE_WORDS = frozenset({
    "dollar", "dollars", "buck", "bucks", "usd", "euro", "euros",
    "eur", "cent", "cents", "pound", "pounds", "price", "prices", "priced",
    "discount", "discounts", "discounted", "deal", "deals",
    "free", "gbp", "xaf", "cdf", "fcfa", "yen", "sale", "sales",
    "cheap", "cheaper", "cheapest", "save", "saves", "saving", "savings",
    "coupon", "coupons", "percent", "franc", "francs", "bargain", "bargains",
    "refund", "refunds", "cashback", "rebate", "rebates", "clearance",
})


def protected_word(word, *, prices=True):
    from .short import NUMBER_WORDS, UNITS

    value = normalized(word)
    return (
        is_negation(value)
        or value in NUMBER_WORDS
        or value in UNITS
        or any(character.isdigit() for character in value)
        or (prices and (value in PRICE_WORDS or value == "off"))
    )


def validate_listening_approvals(brief):
    """Validate human assertions without creating or inferring approvals."""
    approvals = brief.get("listening_approvals", [])
    if not isinstance(approvals, list) or len(approvals) > 2:
        raise ValueError("listening_approvals must contain at most two objects")
    spoken = [
        list(map(normalized, tokens(segment["text"])))
        for segment in [brief["hook"], *brief["beats"], brief["cta"]]
    ]
    seen = set()
    for approval in approvals:
        if not isinstance(approval, dict) or set(approval) != {
            "expected", "heard", "approved_by", "note",
        }:
            raise ValueError("Invalid listening approval fields")
        if any(
            not isinstance(approval[field], str)
            or not approval[field].strip()
            or len(approval[field]) > limit
            for field, limit in (
                ("expected", 120), ("heard", 120),
                ("approved_by", 120), ("note", 1000),
            )
        ):
            raise ValueError("Invalid listening approval text")
        expected = list(map(normalized, tokens(approval["expected"])))
        heard = list(map(normalized, tokens(approval["heard"])))
        if len(expected) != 1 or len(heard) != 1 or expected == heard:
            raise ValueError("Listening approvals require two distinct single words")
        if any(protected_word(word) for word in expected + heard):
            raise ValueError("Protected listening approval refused")
        if not any(expected[0] in segment for segment in spoken):
            raise ValueError("Listening approval expected word absent from speech")
        pair = (expected[0], heard[0])
        if pair in seen:
            raise ValueError("Duplicate listening approval")
        seen.add(pair)
    return approvals


def compound_observations(expected, observations):
    """Resolve exact spelling splits before contextual number equivalence."""
    actual = list(observations)
    expected_values = list(map(normalized, expected))
    actual_values = [normalized(item["word"]) for item in actual]
    matcher = SequenceMatcher(None, expected_values, actual_values, autojunk=False)
    result = []
    choices = [(1, 1)] + [
        (a, b)
        for a in range(1, 4)
        for b in range(1, 4)
        if (a, b) != (1, 1)
    ]
    names = (
        "zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
    ).split()
    numbers = {name: index for index, name in enumerate(names)}
    numbers.update({
        "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    })

    def number_value(words):
        if len(words) == 1:
            return numbers.get(words[0])
        if len(words) == 2:
            first = numbers.get(words[0])
            second = numbers.get(words[1])
            if first is None or second is None:
                return None
            if 1 <= first <= 9 and words[1] == "hundred":
                return first * 100
            if first >= 20 and first <= 90 and first % 10 == 0:
                if 1 <= second <= 9:
                    return first + second
        if (
            len(words) >= 3 and words[0] in names[1:10]
            and words[1] == "hundred"
        ):
            remainder = number_value(words[2:])
            if remainder is not None and 1 <= remainder < 100:
                return numbers[words[0]] * 100 + remainder
        return None

    def equivalent(left, right):
        lhs = "".join(left)
        rhs = "".join(right)
        # Exact alphabetic compounds preserve an existing negation in either
        # direction; alphanumeric compounds cannot hide a negation.
        if lhs == rhs:
            if any(is_negation(word) for word in left + right):
                # Explicit list (arbitration 16/11, Grok review): only
                # "cannot" <-> "can not" and the exact split "non" + word
                # (nonstick <-> non stick). "no thing", "no body",
                # "none such" never stand for a compound.
                split = left if len(left) > 1 else right
                whole = right if len(left) > 1 else left
                if len(whole) != 1 or not lhs.isalpha():
                    return False
                if split == ["can", "not"]:
                    return True
                return (
                    len(split) == 2 and split[0] == "non"
                    and len(split[1]) >= 4 and split[1] not in {"plus"}
                )
            return True
        if any(is_negation(word) for word in left + right):
            return False
        # Number names are compared only against one integer in digits.
        # They are never rewritten before checking spelling equivalence.
        for words, digits in ((left, right), (right, left)):
            if len(digits) == 1 and re.fullmatch(r"[0-9]+", digits[0]):
                value = number_value(words)
                if value is not None and value == int(digits[0]):
                    return True
        decimals = any(
            re.fullmatch(r"\d+\.\d+", word)
            for word in left + right
        )
        if not decimals:
            return False
        model = any(
            any(character.isalpha() for character in word)
            and any(character.isdigit() for character in word)
            for word in left + right
        )
        if not model:
            return False
        return lhs.replace(".", "").replace(",", "") == (
            rhs.replace(".", "").replace(",", "")
        )

    for operation, left, stop, right, end in matcher.get_opcodes():
        if operation != "replace":
            result.extend(actual[right:end])
            continue
        paths = {(stop, end): []}
        for i in range(stop, left - 1, -1):
            for j in range(end, right - 1, -1):
                if (i, j) == (stop, end):
                    continue
                for a, b in choices:
                    if i + a > stop or j + b > end:
                        continue
                    tail = paths.get((i + a, j + b))
                    if tail is None:
                        continue
                    lhs = expected_values[i:i + a]
                    rhs = actual_values[j:j + b]
                    if (a == b == 1 and lhs == rhs) or equivalent(lhs, rhs):
                        paths[(i, j)] = [(i, j, a, b), *tail]
                        break
        path = paths.get((left, right))
        if path is None:
            i, j = left, right
            path = []
            while i < stop and j < end:
                found = None
                for a, b in choices:
                    if i + a <= stop and j + b <= end and equivalent(
                        expected_values[i:i + a], actual_values[j:j + b],
                    ):
                        found = (i, j, a, b)
                        break
                if found is None:
                    path.append((i, j, 1, 1))
                    i += 1
                    j += 1
                else:
                    path.append(found)
                    i += found[2]
                    j += found[3]
            path.extend((i, j2, 0, 1) for j2 in range(j, end))
        for i, j, a, b in path:
            if a == 0 or (
                a == b == 1
                and not equivalent(expected_values[i:i + a], actual_values[j:j + b])
            ):
                result.extend(actual[j:j + b])
                continue
            start = actual[j]["start"]
            finish = actual[j + b - 1]["end"]
            lengths = [len(value) for value in expected_values[i:i + a]]
            total = sum(lengths)
            cursor = start
            cumulative = 0
            for offset, length in enumerate(lengths):
                cumulative += length
                boundary = start + (finish - start) * cumulative / total
                result.append({
                    **actual[j], "word": expected[i + offset],
                    "start": cursor, "end": boundary,
                })
                cursor = boundary
    return result


def alignment_diagnostic(expected, actual, matched_expected, matched_actual):
    """Return bounded normalized differences, never original ASR payloads."""
    matcher = SequenceMatcher(None, expected, actual, autojunk=False)
    differences = []
    for operation, left, stop, right, end in matcher.get_opcodes():
        if operation == "equal":
            continue
        missing = [
            word for index, word in enumerate(expected[left:stop], left)
            if index not in matched_expected
        ]
        extra = [
            word for index, word in enumerate(actual[right:end], right)
            if index not in matched_actual
        ]
        if missing or extra:
            differences.append(" ".join(missing) + "->" + " ".join(extra))
    return "; ".join(differences[:5])[:120]


def align(
    text, observations, *, minimum=1.0, allowed_substitutions=frozenset(),
    listening_approvals=(), approvals_used=None, mode="strict", required_product_indices=(),
):
    """Align strictly for subtitles; reread returns only measured matched words."""
    if mode not in {"strict", "reread"}:
        raise ValueError("Unknown alignment mode")
    if any(character in text for character in "$€£%★"):
        raise ValueError("alignment_unverified_claim: symbol")
    expected = tokens(text)
    if not expected:
        raise ValueError("alignment_missing_words: empty subtitle text")
    candidates = []
    for entry in observations:
        try:
            start, end = float(entry["start"]), float(entry["end"])
            word = entry["word"]
            if not isinstance(word, str):
                continue
            words = tokens(word)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not words or not all(map(math.isfinite, (start, end))):
            continue
        candidates.append((start, end, words))
    candidates = [
        item for _, _, item in sorted(
            (item[0], index, item) for index, item in enumerate(candidates)
        )
    ]
    actual = []
    last = 0.0
    for start, end, words in candidates:
        start = max(start, last)
        if end <= start:
            end = start + 0.02
        width = (end - start) / len(words)
        for index, word in enumerate(words):
            left = start + index * width
            right = end if index == len(words) - 1 else start + (index + 1) * width
            actual.append((word, left, right))
        last = end
    if not actual:
        raise ValueError("alignment_missing_words: No measured ASR timestamps")
    original_actual_count = len(actual)
    expanded = compound_observations(expected, [
        {"word": word, "start": start, "end": end}
        for word, start, end in actual
    ])
    actual = [(item["word"], item["start"], item["end"]) for item in expanded]
    actual_words = [word[0] for word in actual]
    expected_values = list(map(normalized, expected))
    actual_values = list(map(normalized, actual_words))
    matcher = SequenceMatcher(None, expected_values, actual_values, autojunk=False)
    matched = {}
    matched_actual = set()
    required = set(required_product_indices)
    for operation, left, stop, right, end in matcher.get_opcodes():
        if operation not in {"equal", "replace"} or stop-left != end-right:
            continue
        for i, j in zip(range(left, stop), range(right, end)):
            # ASR may write the same spoken final s as a possessive.
            if operation == "equal" or (
                i in required and len(expected_values[i]) >= 4
                and expected_values[i].endswith("s")
                and expected_values[i][:-1].isalpha()
                and actual_values[j] == expected_values[i][:-1] + "'s"
            ):
                matched[i] = actual[j][1:]
                matched_actual.add(j)
    missing_product = [expected[index] for index in required_product_indices if index not in matched]
    if missing_product:
        raise ValueError("product_name_unaligned:" + ",".join(missing_product))
    substitutions = validate_mapping(
        expected, actual_words, set(matched), matched_actual,
        allowed_substitutions=allowed_substitutions,
        listening_approvals=listening_approvals,
        approvals_used=approvals_used,
        mode=mode,
        original_actual_count=original_actual_count,
    )
    for expected_index, actual_index in substitutions:
        matched[expected_index] = actual[actual_index][1:]
    coverage = len(matched) / len(expected)
    if mode == "strict" and coverage != 1.0:
        raise ValueError("alignment_missing_words")
    result = {}
    previous_end = 0.0
    for index, word in enumerate(expected):
        if index not in matched:
            continue
        start, end = matched[index]
        start = max(start, previous_end)
        if end <= start:
            end = start + 0.02
        result[index] = {"word": word, "start": start, "end": end}
        previous_end = end
    displayed = []
    cursor = 0
    for original in text.split():
        count = len(tokens(original))
        if not count:
            if displayed:
                displayed[-1]["word"] += " " + original
            continue
        selected = [
            result[index] for index in range(cursor, cursor + count)
            if index in result
        ]
        if len(selected) == count:
            displayed.append({
                "word": original,
                "start": selected[0]["start"],
                "end": selected[-1]["end"],
            })
        else:
            displayed.extend(selected)
        cursor += count
    return displayed, coverage


def is_negation(word):
    value = normalized(word)
    if "n't" in value or value in {
        "not", "no", "never", "cannot", "without", "nothing", "nobody",
        "none", "neither", "nor", "hardly", "barely", "cant", "nt",
        "non", "nope", "nah", "nowhere", "minus",
    }:
        return True
    auxiliaries = {
        "do", "does", "did", "is", "are", "was", "were", "has", "have",
        "had", "can", "could", "should", "would", "must", "wo", "ai", "sha",
        "might", "need", "ought", "am", "dare", "may",
    }
    return (
        value.endswith("nt")
        and len(value[:-2]) >= 2
        and value[:-2] in auxiliaries
    )


def validate_mapping(
    expected, actual, matched_expected, matched_actual, *,
    allowed_substitutions=frozenset(), listening_approvals=(), approvals_used=None,
    mode="strict", original_actual_count=None,
):
    """Validate strict WAV coverage or bounded MP4 reread differences."""
    from .short import NUMBER_WORDS, UNITS

    if mode not in {"strict", "reread"}:
        raise ValueError("Unknown alignment mode")
    if any(character in word for word in expected for character in "$€£%★"):
        raise ValueError("alignment_unverified_claim: symbol")
    expected_values = list(map(normalized, expected))
    actual_values = list(map(normalized, actual))
    matcher = SequenceMatcher(None, expected_values, actual_values, autojunk=False)
    matched_expected = set(matched_expected)
    matched_actual = set(matched_actual)

    def number(value):
        return value in NUMBER_WORDS or any(
            character.isdigit() for character in value
        )

    def price(values, index):
        value = values[index]
        return value in PRICE_WORDS or (
            value == "off" and index > 0
            and (number(values[index - 1]) or values[index - 1] == "percent")
        )

    if any(
        re.fullmatch(r"\d+\.\d+", value)
        for index, value in enumerate(expected_values)
        if index not in matched_expected
    ):
        raise ValueError("alignment_unverified_claim: decimal")
    approved = {
        (normalized(item["expected"]), normalized(item["heard"])): item
        for item in listening_approvals
    }
    if any(
        is_negation(value)
        for index, value in enumerate(actual_values)
        if index not in matched_actual
    ):
        raise ValueError("alignment_extra_words: unmatched negation")
    if any(
        is_negation(value)
        for index, value in enumerate(expected_values)
        if index not in matched_expected
    ):
        raise ValueError("alignment_unverified_claim: negation")

    substitutions = []
    used = []
    for operation, left, stop, right, end in matcher.get_opcodes():
        if operation != "replace" or stop - left != end - right:
            continue
        bounded = (
            left > 0 and right > 0
            and stop < len(expected) and end < len(actual)
            and left - 1 in matched_expected and right - 1 in matched_actual
            and stop in matched_expected and end in matched_actual
        )
        proposed = []
        proposed_approvals = []
        for expected_index, actual_index in zip(range(left, stop), range(right, end)):
            a = expected_values[expected_index]
            b = actual_values[actual_index]
            if (
                expected_index in matched_expected
                or actual_index in matched_actual
                or protected_word(a) or protected_word(b)
                or price(expected_values, expected_index)
                or price(actual_values, actual_index)
            ):
                break
            approval = approved.get((a, b))
            product = (
                bounded and expected_index == actual_index
                and a in allowed_substitutions
                and len(a) >= 4 and a.isalpha()
                and SequenceMatcher(None, a, b).ratio() >= 0.6
            )
            if approval is None and not product:
                break
            proposed.append((expected_index, actual_index))
            if approval is not None:
                proposed_approvals.append(approval)
        else:
            substitutions.extend(proposed)
            used.extend(proposed_approvals)
    if len(substitutions) > len(expected) // 10:
        raise ValueError("alignment_extra_words: substitution limit")
    for expected_index, actual_index in substitutions:
        matched_expected.add(expected_index)
        matched_actual.add(actual_index)
    detail = alignment_diagnostic(
        expected_values, actual_values, matched_expected, matched_actual,
    )
    missing = set(range(len(expected))) - matched_expected
    extra = set(range(len(actual))) - matched_actual
    if mode == "reread":
        if any(number(actual_values[index]) for index in extra):
            raise ValueError("alignment_extra_words: unmatched number; " + detail)
        if any(price(actual_values, index) for index in extra):
            raise ValueError("alignment_extra_words: unmatched price word; " + detail)
        if any(price(expected_values, index) for index in missing):
            raise ValueError("alignment_missing_words: unmatched price word; " + detail)
        protected = {
            index for index, value in enumerate(expected_values) if number(value)
        }
        for index in tuple(protected):
            for neighbor in range(
                max(0, index - 2), min(len(expected_values), index + 3),
            ):
                if expected_values[neighbor] in UNITS:
                    protected.add(neighbor)
        if missing & protected:
            raise ValueError("alignment_missing_words: unmatched number/unit; " + detail)
        if not expected or len(matched_expected) * 10 < len(expected) * 9:
            raise ValueError("alignment_missing_words: " + detail)
        denominator = (
            len(actual) if original_actual_count is None else original_actual_count
        )
        if len(extra) * 10 > denominator:
            raise ValueError("alignment_extra_words: " + detail)
    else:
        if extra:
            raise ValueError("alignment_extra_words: " + detail)
        if missing:
            raise ValueError("alignment_missing_words: " + detail)
    if approvals_used is not None:
        for approval in used:
            if approval not in approvals_used:
                approvals_used.append(dict(approval))
    return substitutions


class Transcription(list):
    """List-compatible observations carrying the model reported by the helper."""

    def __init__(self, words, asr_model):
        super().__init__(words)
        self.asr_model = asr_model


def transcribe(audio, *, python, models, threads=4, model=None, hotwords=None):
    helper = Path(__file__).resolve().parents[2] / "tools/vf_align.py"
    command = [
        python, helper, audio, "--models", models, "--threads", str(threads),
    ]
    if model is not None:
        command.extend(["--model", model])
    if hotwords:
        command.extend(["--hotwords", hotwords])
    try:
        completed = run(command, timeout=300, threads=threads)
        words = json.loads(completed.stdout)
        if not isinstance(words, list):
            raise ValueError("Invalid ASR word list")
        reports = re.findall(
            r"^asr_model=([A-Za-z0-9_.-]+)$", completed.stderr, re.MULTILINE,
        )
        return Transcription(words, reports[-1] if reports else "UNKNOWN")
    except Exception as error:
        raise RuntimeError("Required offline word alignment unavailable") from error


def timestamp(seconds):
    # Flooring prevents centisecond rounding from overlapping adjacent events.
    centiseconds = int(seconds * 100)
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    sec, cs = divmod(remainder, 100)
    return f"{hours}:{minutes:02}:{sec:02}.{cs:02}"


def segment_words(words, brief, records):
    """Attach proposed segment boundaries using the measured speech durations."""
    segments = [brief["hook"], *brief["beats"], brief["cta"]]
    if len(segments) != len(records):
        raise ValueError("Segment record count mismatch")
    result = []
    cursor = 0
    offset = 0.0
    for index, (segment, record) in enumerate(zip(segments, records)):
        count = sum(bool(tokens(word)) for word in segment["text"].split())
        end = offset + record["duration_seconds"]
        for word in words[cursor:cursor + count]:
            result.append({
                **word, "segment": index, "segment_start": offset,
                "segment_end": end, "cta": index == len(segments) - 1,
            })
        cursor += count
        offset = end + 0.15
    if cursor != len(words):
        raise ValueError("Subtitle segment word count mismatch")
    return result


def display_word(word):
    cleaned = word.upper().replace("\\", "").replace("{", "").replace("}", "")
    return "".join(character for character in cleaned if character.isprintable())


def subtitle_groups(segment):
    """Keep each uppercase group within 16 characters; reject oversized words."""
    if any(len(display_word(item["word"])) > 16 for item in segment):
        raise ValueError("Subtitle word exceeds 16 characters")
    groups = []
    position = 0
    while position < len(segment):
        size = min(4, len(segment) - position)
        while size > 1 and len(" ".join(
            display_word(item["word"])
            for item in segment[position:position + size]
        )) > 16:
            size -= 1
        groups.append(segment[position:position + size])
        position += size
    return groups


def ass(words):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,84,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,400,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if not words:
        raise ValueError("Subtitle words required")
    segments = []
    previous_end = 0.0
    for word in words:
        start, end = word["start"], word["end"]
        if not all(map(math.isfinite, (start, end))) or (
            start < previous_end or end <= start
        ):
            raise ValueError("Subtitle overlap or invalid timing")
        previous_end = end
        if not segments or segments[-1][0]["segment"] != word.get("segment", 0):
            segments.append([])
        segments[-1].append({**word, "segment": word.get("segment", 0)})
    lines = []
    for segment in segments:
        if segment[0].get("cta", False):
            continue
        groups = subtitle_groups(segment)
        limit = segment[-1].get("segment_end", segment[-1]["end"]) + 0.10
        for group_index, group in enumerate(groups):
            group_end = (
                groups[group_index + 1][0]["start"]
                if group_index + 1 < len(groups) else limit
            )
            group_end = min(group_end, limit)
            for current, word in enumerate(group):
                start = word["start"]
                end = (group[current + 1]["start"]
                       if current + 1 < len(group) else group_end)
                if end <= start or timestamp(start) == timestamp(end):
                    raise ValueError("Subtitle word outside segment or ASS precision")
                displayed = []
                length = len(" ".join(display_word(item["word"]) for item in group))
                if length > 16:
                    raise ValueError("Subtitle group exceeds 16 characters")
                prefix = ""
                for index, item in enumerate(group):
                    text = display_word(item["word"])
                    colour = "&H0000FFFF&" if index == current else "&H00FFFFFF&"
                    displayed.append("{\\c" + colour + "}" + text)
                lines.append(
                    f"Dialogue: 0,{timestamp(start)},{timestamp(end)},Default,"
                    f"segment_{word['segment']},0,0,0,," + prefix
                    + " ".join(displayed)
                )
    return header + "\n".join(lines) + "\n"

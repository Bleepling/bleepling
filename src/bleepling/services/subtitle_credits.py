"""Detect repeated or implausibly stretched broadcast credits in Whisper word timings."""
import re


_CREDIT = re.compile(
    r"(?<!\S)(?:(?:untertitelung|untertitel) (?:im auftrag (?:des |der )?|des |der |von )?"
    r"|(?:©|copyright) )(?:zdf|ard|ndr|wdr|swr)(?: für funk)?(?: (?:19|20)\d{2})?(?!\S)"
)


def credit_ranges(words, *, whole_segment=False):
    """Return half-open word index ranges. A station name alone is never a match."""
    tokens = [str(w["word"]).strip().strip(".,:;!?–-„“\"()").casefold() for w in words]
    offsets = {}
    offset = 0
    for i, token in enumerate(tokens):
        offsets[offset] = i
        offset += len(token) + 1
    offsets[offset] = len(tokens)
    groups = []
    for match in _CREDIT.finditer(" ".join(tokens)):
        start, stop = offsets[match.start()], offsets[match.end() + 1]
        if groups and groups[-1][1] == start:
            groups[-1][1] = stop
            groups[-1][2] += 1
        else:
            groups.append([start, stop, 1])
    result = []
    for start, stop, count in groups:
        begin, end = words[start].get("start"), words[stop - 1].get("end")
        if begin is None or end is None or end - begin < 8 * count:
            continue
        if count == 1 and not (whole_segment and start == 0 and stop == len(words)):
            continue
        if stop < len(tokens) and tokens[stop] == "©":
            stop += 1
        result.append((start, stop))
    return result


def clean_credit_words(words, *, whole_segment=False):
    removed = credit_ranges(words, whole_segment=whole_segment)
    if not removed:
        return words
    kept = []
    pos = 0
    for start, stop in removed:
        kept.extend(words[pos:start])
        pos = stop
    kept.extend(words[pos:])
    return kept


def clean_credit_segments(segments):
    all_words = [word for seg in segments for word in seg.get("words") or []]
    kept = {id(w) for w in clean_credit_words(all_words)}
    result = []
    for seg in segments:
        words = seg.get("words") or []
        filtered = [w for w in clean_credit_words(words, whole_segment=True) if id(w) in kept]
        if len(filtered) == len(words):
            result.append(seg)
        elif filtered:
            result.append(dict(seg, words=filtered, start=filtered[0]["start"], end=filtered[-1]["end"],
                               text=" ".join(w["word"].strip() for w in filtered)))
    return result

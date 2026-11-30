"""Find people in local German transcripts and keep original Whisper word boundaries."""

import json
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
from threading import Lock

from bleepling.services.bleeping_service import BleepingService, CandidateEntry

MODEL_VERSION = "de_core_news_sm-3.8.0/v1"
_inference = Lock()


@lru_cache(maxsize=1)
def _model():
    try:
        import de_core_news_sm
    except ImportError as exc:
        raise RuntimeError(
            "Die lokale deutsche Namenserkennung fehlt. Bitte die Projektabhängigkeiten installieren."
        ) from exc
    return de_core_news_sm.load(
        exclude=["tagger", "morphologizer", "parser", "lemmatizer", "attribute_ruler", "senter"]
    )


def _passages(words, size=180, overlap=16):
    for base in range(0, len(words), size):
        first = max(0, base - overlap)
        stop = min(len(words), base + size + overlap)
        pieces = []
        offsets = []
        pos = 0
        for i in range(first, stop):
            token = words[i]["word"].strip()
            offsets.append(pos)
            pieces.append(token)
            pos += len(token)
            if i + 1 < stop:
                gap = "\n" if words[i + 1]["start"] - words[i]["end"] > 1.5 else " "
                pieces.append(gap)
                pos += 1
        yield "".join(pieces), (first, base, base + size, offsets)


def proposals(words, project, check=lambda: None):
    if not words:
        return []
    service = BleepingService()
    block, allow = service.load_lists(project)
    settings = service.load_settings(project)
    tokens = [service.clean_word(w["word"]) for w in words]
    norms = [service.normalize_name(t) for t in tokens]
    # Im selben Zeitabschnitt hat ein exakter Treffer aus der Projektliste Vorrang vor einem statistischen Vorschlag.
    spans = {}
    dictionary = defaultdict(list)
    for raw, status in ((block, "Bleep"), (allow, "Erlaubt")):
        for name in service._prepare_name_list(raw):
            parts = name.split()
            dictionary[parts[0]].append((parts, status))

    def continuous(i, j):
        return all(words[k]["start"] - words[k - 1]["end"] <= 1.5 for k in range(i + 1, j))

    for i, norm in enumerate(norms):
        for parts, status in dictionary.get(norm, ()):
            j = i + len(parts)
            if norms[i:j] == parts and continuous(i, j):
                spans[i, j] = status

    named = set()
    with _inference:
        model = _model()
        for doc, (first, lo, hi, offsets) in model.pipe(_passages(words), as_tuples=True, batch_size=8):
            check()
            for entity in doc.ents:
                if entity.label_ != "PER":
                    continue
                i = first + bisect_right(offsets, entity.start_char) - 1
                j = first + bisect_right(offsets, entity.end_char - 1)
                while i < j and tokens[i].casefold() in service.TITLE_WORDS:
                    i += 1
                if lo <= i < hi and i < j and continuous(i, j):
                    named.add((i, j))
    # Eine direkte Anrede kann einen Nachnamen kenntlich machen, den die automatische Erkennung übersehen hat.
    covered = {i for a, b in named for i in range(a, b)}
    for i in range(1, len(words)):
        if (
            i not in covered
            and tokens[i - 1].casefold() in {"herr", "herrn", "frau", "dr", "prof"}
            and continuous(i - 1, i + 1)
            and service._looks_like_name_token(tokens[i], strong=True)
            and tokens[i].casefold() not in service.TITLE_WORDS
        ):
            named.add((i, i + 1))
    inferred = sorted(named.difference(spans))
    entries = [CandidateEntry("", " ".join(tokens[a:b]), "", idx) for idx, (a, b) in enumerate(inferred)]
    for result in service.evaluate_candidates(
        entries, block, allow, settings["blocklist_threshold"], settings["allowlist_threshold"]
    ):
        spans[inferred[result.line_number]] = {"bleepen": "Bleep", "erlaubt": "Erlaubt"}.get(
            result.decision, "Offen"
        )
    return [
        (words[a]["start"], words[b - 1]["end"], " ".join(tokens[a:b]), status)
        for (a, b), status in sorted(spans.items())
        if words[b - 1]["end"] > words[a]["start"]
    ]


def update_plan(cat, key, rev, new):
    """Only replace untouched open suggestions. Hand edits remain available to Undo."""
    with cat.connection() as db:
        db.execute("BEGIN")
        before = [
            dict(row)
            for row in db.execute("SELECT * FROM mark WHERE rec=? AND revision=? ORDER BY id", (key, rev))
        ]
        history = [
            row[0]
            for row in db.execute(
                "SELECT previous FROM history WHERE rec=? AND revision=? ORDER BY id", (key, rev)
            )
        ]
        supplemental = {row[0] for row in db.execute(
            "SELECT mark_id FROM recheck_mark JOIN mark ON mark.id=mark_id WHERE rec=? AND revision=?", (key, rev)
        )}
    # Auch offene Treffer aus Nachprüfung oder Bearbeitungsverlauf bleiben beim erneuten Vorschlagslauf erhalten.
    touched = supplemental | {mid for raw in history for mid, _ in json.loads(raw)}
    protected = {(m["source_start"] if m["source_start"] is not None else m["start"],
                  m["source_end"] if m["source_end"] is not None else m["end"])
                 for m in before if m["status"] != "Offen" or m["id"] in touched}
    proposed = {(a, b, label): status for a, b, label, status in new if (a, b) not in protected}
    remove = []
    changes = []
    for row in before:
        ident = (row["start"], row["end"], row["label"])
        wanted = proposed.pop(ident, None)
        if row["id"] in touched or row["status"] != "Offen":
            continue
        if wanted is None:
            remove.append(row["id"])
        elif wanted != "Offen":
            changes.append((wanted, row["id"]))
    return before, history, remove, changes, [(*ident, status) for ident, status in proposed.items()]


def apply_plan(cat, key, rev, plan):
    before, history, remove, changes, add = plan
    with cat.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        current = cat.recording(key)
        if current["transcript"] != rev or cat.revision(current) != rev:
            raise ValueError("Die Tonquelle oder das Transkript hat sich geändert. Bitte neu prüfen.")
        if before != [
            dict(row)
            for row in db.execute("SELECT * FROM mark WHERE rec=? AND revision=? ORDER BY id", (key, rev))
        ] or history != [
            r[0]
            for r in db.execute(
                "SELECT previous FROM history WHERE rec=? AND revision=? ORDER BY id", (key, rev)
            )
        ]:
            raise ValueError(
                "Der Prüfstand hat sich inzwischen geändert. Bitte Vorschläge erneut aktualisieren."
            )
        db.executemany("DELETE FROM mark WHERE id=?", ((i,) for i in remove))
        db.executemany("UPDATE mark SET status=? WHERE id=?", changes)
        db.executemany(
            "INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
            ((key, rev, *m) for m in add),
        )
        db.execute(
            "INSERT OR REPLACE INTO preference VALUES(?,?)", (f"namensuche:{key}:{rev}", MODEL_VERSION)
        )

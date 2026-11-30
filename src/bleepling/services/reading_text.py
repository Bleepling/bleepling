"""Reading paragraphs keep their source interval independently of chapter titles."""
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from bleepling.services.time_service import format_time_point


@dataclass
class Paragraph:
    start: float
    end: float
    source: str
    signature: str
    body: str
    review: bool
    prior: str


def source_signature(words):
    return sha256(json.dumps([(w["start"], w["end"], w["text"]) for w in words],
                                      ensure_ascii=False).encode()).hexdigest()


def paragraphs(store, bounds=None, *, words=None, word_groups=None):
    saved = store.cat.rows("SELECT * FROM reading_edit WHERE rec=? AND revision=? ORDER BY start,end",
                           store.scope)
    edges = sorted({p[k] for p in saved for k in ("start", "end")})
    active_slots = set()
    for p in saved:
        active_slots.update(range(bisect_right(edges,p["start"]),bisect_right(edges,p["end"])))
    result = []
    group = []

    def finish():
        if not group:
            return
        start, end = group[0]["start"], max(w["end"] for w in group)
        source = " ".join(w["text"].strip() for w in group)
        signature = source_signature(group)
        midpoint = (group[0]["start"] + group[0]["end"]) / 2
        parents = [p for p in saved if p["start"] <= midpoint < p["end"]]
        parent = min(parents, key=lambda p: p["end"]-p["start"], default=None)
        valid = parent and parent["source_hash"] == signature
        result.append(Paragraph(start, end, source, signature, parent["body"] if valid else source,
                                bool(parent and not valid), parent["body"] if parent else ""))
        if word_groups is not None:
            word_groups.append(list(group))

    prior_slot = None
    for word in (store.words(bounds) if words is None else words):
        mid = (word["start"] + word["end"]) / 2
        if bounds and not bounds[0] <= mid < bounds[1]:
            continue
        slot = bisect_right(edges, mid)
        # Innerhalb eines gespeicherten Absatzes bleiben Pausen und Länge ohne Einfluss auf die Absatzgrenze.
        inside_edit = slot in active_slots
        if group and (slot != prior_slot or (not inside_edit and (
                word["start"] - group[-1]["end"] > 1.5 or word["start"] - group[0]["start"] >= 30))):
            finish()
            group = []
        group.append(word)
        prior_slot = slot
    finish()
    return result


def film_review_snapshot(store, film_id):
    from bleepling.services.omissions import kept_ranges, omissions
    film = next((c for c in store.cat.chapters(store.key) if c["id"] == film_id and c["is_film"]), None)
    if film is None:
        raise ValueError("Dieser Film steht nicht mehr zur Ausgabe bereit.")
    spans = kept_ranges(film["start"], film["end"], omissions(store.cat, store.key))
    rows, groups = [], []
    for span in spans:
        rows.extend(paragraphs(store, span, word_groups=groups))
    return spans, rows, groups


def film_break_key(store, film_id):
    return f"leseabsaetze:{store.key}:{store.revision}:{film_id}"


def reading_separators(rows, overrides, bodies=None):
    """Group timed passages for reading. Keep manual breaks and significant pauses."""
    result = []
    length = 0
    if bodies is None:
        bodies = [row.body for row in rows]
    for i, row in enumerate(rows):
        if i:
            previous = rows[i-1]
            sentence_end = re.search(r'[.!?…][”’»“"\')]*$', bodies[i-1].rstrip())
            separate = (row.start - previous.end >= 5 or (length >= 65 and sentence_end))
            separator = overrides.get(str(row.start), "\n\n" if separate else " ")
            if "\n" in separator:
                length = 0
            result.append(separator)
        else:
            result.append("")
        length += len(bodies[i].split())
    return result


def save_film_review(store, film_id, snapshot, bodies, bleep=None, *, layout=None):
    """Commit the edited paragraphs and optional audio decision together."""
    with store.cat.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rec = store.cat.recording(store.key)
        if (rec["transcript"] != store.revision or store.cat.revision(rec) != store.revision
                or film_review_snapshot(store, film_id) != snapshot):
            raise ValueError("Film oder Transkript wurde inzwischen geändert. Bitte die Endkontrolle erneut öffnen.")
        spans, rows, groups = snapshot
        if len(bodies) != len(rows):
            raise ValueError("Absatzzuordnung unvollständig.")
        if layout is not None:
            expected, updated = layout
            key = film_break_key(store, film_id)
            if json.loads(store.cat.pref(key, "{}")) != expected:
                raise ValueError("Die Absatzgestaltung wurde inzwischen geändert. Öffne die Endkontrolle erneut.")
            if updated != expected:
                db.execute("INSERT OR REPLACE INTO preference VALUES(?,?)", (key, json.dumps(updated)))
        if bleep:
            a, b = bleep
            if not any(left <= a < b <= right for left, right in spans):
                raise ValueError("Diese Tonstelle liegt außerhalb des Films.")
            store.confirm_bleep(a, b, transaction=db)
        for row, words, text in zip(rows, groups, bodies):
            masked = [dict(w, text="[Bleep]") if bleep and w["start"] < b and w["end"] > a
                      else w for w in words]
            signature = source_signature(masked)
            if text.strip() != row.body or row.review or signature != row.signature:
                db.execute("INSERT OR REPLACE INTO reading_edit VALUES(?,?,?,?,?,?)",
                           (*store.scope, row.start, row.end, signature, text.strip()))


def save_paragraph(store, para, text):
    with store.cat.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rec = store.cat.recording(store.key)
        if rec["transcript"] != store.revision or store.cat.revision(rec) != store.revision:
            raise ValueError("Die Tonzuordnung hat sich geändert. Öffne den Editor erneut.")
        current = paragraphs(store, (para.start, para.end))
        if len(current) != 1 or current[0] != para:
            raise ValueError("Der Absatz wurde inzwischen geändert. Bitte den Editor erneut öffnen.")
        db.execute("INSERT OR REPLACE INTO reading_edit VALUES(?,?,?,?,?,?)",
                   (*store.scope, para.start, para.end, para.signature, text.strip()))


def export_readings(store, films, folder):
    """Publish the entire selection in a fresh folder after validating every film."""
    documents = []
    with store.cat.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rec = store.cat.recording(store.key)
        if store.cat.revision(rec) != store.revision or rec["transcript"] != store.revision:
            raise ValueError("Bitte zuerst das aktuelle Transkript öffnen.")
        marks = store.cat.marks(*store.scope)
        from bleepling.services.omissions import omissions, kept_ranges
        removed = omissions(store.cat,store.key)
        for film in films:
            start, end = film["start"], film["end"]
            spans = kept_ranges(start,end,removed)
            if any(m["status"]=="Offen" and any(m["start"]<b and m["end"]>a for a,b in spans) for m in marks):
                raise ValueError(f"Im Film „{film['title']}“ sind noch Fundstellen offen (Schritt 4).")
            rows = [p for span in spans for p in paragraphs(store,span)]
            if not rows:
                raise ValueError(f"Der Film „{film['title']}“ enthält keine Transkriptwörter.")
            for row in rows:
                if row.review:
                    raise ValueError(f"Bitte in Schritt 5 in der Lesefassung den Film „{film['title']}“ "
                                     f"wählen und den Absatz bei {format_time_point(row.start)} prüfen und speichern.")
            title = escape(film["title"])
            body = "\n".join("<p>" + escape(line) + "</p>" for row in rows
                             for line in row.body.splitlines() if line.strip())
            html = (f'<!doctype html>\n<html lang="de"><head><meta charset="utf-8"><title>{title}</title>'
                    f'</head><body><h1>{title}</h1>\n{body}\n</body></html>\n')
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", film["title"])[:75].rstrip(" .")
            documents.append((f"{film['id']}-{name}.html", html))
    folder = Path(folder)
    target = folder / ("Lesefassungen-" + uuid4().hex[:8])
    with TemporaryDirectory(dir=folder) as work:
        staged = Path(work) / "html"
        staged.mkdir()
        for name, html in documents:
            (staged / name).write_text(html, encoding="utf-8")
        staged.rename(target)
    return target

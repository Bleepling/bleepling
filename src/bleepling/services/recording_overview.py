"""Summarize the films of each source recording for the recording picker."""
import json
import re
from collections import Counter
from pathlib import Path


def recording_order(rec):
    def natural(text):
        return tuple(int(part) if i % 2 else part.casefold()
                     for i, part in enumerate(re.split(r"(\d+)", text)))

    name = Path(rec["path"]).stem.replace("_", " ")
    # Nur ausdrücklich benannte Tageszeiten ordnen. Nummerierte Einzelaufnahmen
    # behalten ihre natürliche Reihenfolge, z. B. Teil 2 vor Teil 10.
    name = re.sub(r"\b(?:VM|Vormittag)\b", "Tageszeit A", name, flags=re.I)
    name = re.sub(r"\b(?:NM|Nachmittag)\b", "Tageszeit B", name, flags=re.I)
    return natural(rec["day"] or ""), natural(name), rec["id"]


def recording_overview(cat, rec):
    try:
        chapters = cat.chapters(rec["id"])
    except OSError:
        return [], [], "Quelldatei fehlt"
    films = [c for c in chapters if c["is_film"]]
    exports = completed_films(cat, rec, films)
    details = []
    for film in films:
        cid = film["id"]
        spec = exports.get(cid)
        card = json.loads(cat.pref(f"filmkarte:{rec['id']}:{cid}", "null"))
        state = "Ausgegeben" if spec else "Ausgabe offen"
        if spec and card:
            override = spec.get("card_override", {})
            if any(override.get(side) != {"path":card["path"], "seconds":card["seconds"]}
                   for side in ("intro","outro")) and ("card_text" in card or card["title"] == film["title"]):
                state = "Karte geändert"
        details.append((film["title"], bool(card), state))
    done = sum(state == "Ausgegeben" for _, _, state in details)
    if films:
        status = "Fertig" if done == len(films) else "In Arbeit"
    else:
        status = "In Arbeit" if chapters or rec["transcript"] else "Offen"
    return chapters, details, status


def completed_films(cat, rec, films):
    bounds = Counter((c["start"], c["end"]) for c in films)
    exports = {}
    jobs = cat.rows("SELECT spec FROM job WHERE rec=? AND kind='Ausgabe' AND state='Fertig' ORDER BY id DESC",
                    (rec["id"],)) if films else []
    for row in jobs:
        spec = json.loads(row["spec"])
        if spec.get("post_edit") or bool(spec.get("video")) != bool(rec["width"]):
            continue
        pair = (spec.get("start"), spec.get("end"))
        ident = spec.get("chapter_id")
        if not ident and ("chapter_id" in spec or bounds[pair] != 1):
            continue
        path = cat.project.root / spec["target"]
        if path.is_file() and (not spec.get("chapter_transcript") or path.with_suffix(".txt").is_file()):
            exports.setdefault((ident, pair), spec)
    result = {}
    for film in films:
        pair = (film["start"], film["end"])
        spec = exports.get((film["id"], pair)) or exports.get((None, pair))
        if spec:
            result[film["id"]] = spec
    return result

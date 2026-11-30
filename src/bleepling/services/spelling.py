"""Explicit spelling replacements and an opt-in, local dictionary for new transcripts."""
import re
import sqlite3
from bisect import bisect_left
from contextlib import closing
from difflib import SequenceMatcher
from pathlib import Path

from bleepling.services.reading_text import source_signature


def dictionary_path():
    return Path.home() / ".bleepling" / "schreibweisen.sqlite3"


def remembered():
    path = dictionary_path()
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        try:
            return dict(db.execute("SELECT old,new FROM spelling ORDER BY old"))
        except sqlite3.OperationalError:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='spelling'").fetchone():
                return {}
            raise


def forget(old):
    if dictionary_path().exists():
        with closing(sqlite3.connect(dictionary_path())) as db, db:
            db.execute("DELETE FROM spelling WHERE old=?", (old,))


HYPHENS = "-‐‑"
TOKEN = r"(?:\b(?:Dr|Prof)\.(?!\w)|[\w]+(?:[-.‐‑’'][\w]+)*)"
LEXEME = re.compile(TOKEN)


def joined_spelling(text):
    return re.sub(r"[^\S\r\n]*[-‐‑][^\S\r\n]*", "-", text.strip())


def spelling_key(text):
    return " ".join(joined_spelling(text).casefold().split())


def word_pattern(old, new):
    parts = joined_spelling(old).split()
    if not parts or not all(LEXEME.fullmatch(p) for p in parts):
        raise ValueError("Links bitte das erkannte Wort oder die Wortfolge eingeben. Getrennte Bindestriche sind erlaubt.")
    if not new.split() or not all(LEXEME.fullmatch(part) for part in new.split()):
        raise ValueError("Rechts bitte ein Wort oder eine Wortfolge eingeben, zum Beispiel Multiple Choice.")
    hyphen = r"[^\S\r\n]*[-‐‑][^\S\r\n]*"
    inner = r"[^\S\r\n]+".join(hyphen.join(map(re.escape,p.split("-"))) for p in parts)
    return re.compile(r"(?<![\w’'‐‑-])(?<!\w\.)" + inner + r"(?![\w’'‐‑-]|\.\w)", re.I)


def regular_plural(source, target):
    """Extend a shared noun ending only when the word or phrase has been respelled."""
    if source == target:
        return None
    # Bei diesen Endungen bleibt der Singularstamm erhalten. Keine Umlaute erraten und bei
    # mehrteiligen Ausdrücken vermeiden, die Endungen sämtlicher Wörter zu ändern.
    endings = (("frage", "n"), ("aufgabe", "n"), ("antwort", "en"),
               ("methode", "n"), ("regel", "n"), ("beispiel", "e"),
               ("modell", "e"), ("dokument", "e"),
               ("ung", "en"), ("heit", "en"), ("keit", "en"), ("schaft", "en"))
    for ending, suffix in endings:
        if source.casefold().endswith(ending) and target.casefold().endswith(ending):
            return source + suffix, target + suffix
    return None


def with_target_spellings(rules):
    """Explicit spellings take precedence over inferred plurals and target casing."""
    expanded = {}
    for source, target in rules.items():
        plural = regular_plural(source,target)
        if plural:
            old,new = plural
            expanded.setdefault(old.casefold(),new)
    expanded.update({source.casefold():target for source,target in rules.items()})
    targets = {target.casefold():target for target in expanded.values()}
    targets.update(expanded)
    return targets


def replacements(words, rules, field):
    """Match the longest rule first. Internal punctuation and long pauses separate phrases."""
    phrases, singles = {}, {}
    for source, target in rules.items():
        key = spelling_key(source)
        if " " not in key:
            singles[key] = target
        if " " in key or "-" in key:
            first = re.split(r"[ -]",key,maxsplit=1)[0]
            # Whisper kann jeden Bindestrich als eigenes Wort erfassen.
            limit = len(key.split()) + 2*key.count("-")
            phrases.setdefault(first, []).append((len(key),limit,word_pattern(source,target),target))
    for options in phrases.values():
        options.sort(key=lambda option: -option[0])
    index = 0
    while index < len(words):
        first = words[index][field]
        match = LEXEME.search(first)
        count = 1
        value = first
        if match and first != "[Bleep]":
            lead = re.split("[-‐‑]", match[0].casefold(),maxsplit=1)[0]
            for _,limit,pattern,target in phrases.get(lead, ()):
                combined = first
                found = False
                for size in range(1,min(limit,len(words)-index)+1):
                    if size > 1:
                        prev,w = words[index+size-2:index+size]
                        if (w[field] == "[Bleep]" or w["start"] <= prev["start"]
                                or w["start"] - prev["end"] > 1.5):
                            break
                        combined += " " + w[field]
                    hit = pattern.search(combined,match.start())
                    if (hit and hit.start()==match.start() and not LEXEME.search(combined[hit.end():])
                            and not combined[hit.end():].lstrip().startswith(tuple(HYPHENS))):
                        value = combined[:hit.start()] + target + combined[hit.end():]
                        count, found = size, True
                        break
                if found:
                    break
            else:
                value = LEXEME.sub(lambda m: singles.get(spelling_key(m[0]),m[0]),first)
        parts = value.split()
        if count > 1 and len(parts) == count and all(
                part.casefold() == words[index+offset][field].strip().casefold()
                for offset,part in enumerate(parts)):
            # Ändert sich bei einer Wortfolge nur die Groß- und Kleinschreibung, bleiben alle vorhandenen Wortzeitstempel erhalten.
            for offset, part in enumerate(parts):
                yield index + offset, 1, part
        else:
            yield index, count, value
        index += count


def learned_words(words, rules):
    if not rules:
        return words, []
    corrected, edits = [], []
    for i, size, value in replacements(words,with_target_spellings(rules),"word"):
        group = words[i:i+size]
        first, last = group[0], group[-1]
        end = max(w["end"] for w in group)
        corrected.append(dict(first,word=value,end=end))
        if size > 1 or value != first["word"]:
            original = " ".join(w["word"] for w in group)
            edits.append((first["start"],last["start"],end,original,value))
    return corrected, edits


def save_learned_edits(db, scope, edits):
    for a,last,b,original,value in edits:
        if a == last:
            db.execute("INSERT OR IGNORE INTO word_correction VALUES(?,?,?,?,?,?)", (*scope,a,b,original,value))
        elif not db.execute("SELECT 1 FROM phrase_edit WHERE rec=? AND revision=? AND start<=? AND last_start>=? "
                            "UNION ALL SELECT 1 FROM word_correction WHERE rec=? AND revision=? AND start BETWEEN ? AND ? "
                            "UNION ALL SELECT 1 FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' "
                            "AND start<? AND end>? LIMIT 1", (*scope,last,a,*scope,a,last,*scope,b,a)).fetchone():
            db.execute("INSERT INTO phrase_edit VALUES(?,?,?,?,?,?,?)", (*scope,a,last,b,original,value))


def replacement_plan(store, old, new):
    return batch_plan(store, {old: new})


def batch_plan(store, rules, *, selected=None, entries=None, draft_hits=None):
    rules = with_target_spellings(rules)
    ordered = sorted(rules, key=lambda source: -len(spelling_key(source)))
    patterns = [word_pattern(old, rules[old]).pattern for old in ordered]
    # Den Platzhalter für die Anonymisierung auch dann schützen, wenn „Bleep“ als Schreibweise gespeichert ist.
    pattern = re.compile("|".join([r"\[Bleep\]", *patterns]), re.IGNORECASE)
    targets = {spelling_key(old): rules[old] for old in ordered}

    def revised(match):
        return targets.get(spelling_key(match[0]), match[0])

    words = store.words()
    masked = store.cat.rows("SELECT start,end FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' "
                            "ORDER BY start", store.scope)
    mask_starts, mask_ends = [], []
    for mark in masked:
        mask_starts.append(mark["start"])
        mask_ends.append(max(mask_ends[-1],mark["end"]) if mask_ends else mark["end"])
    changes, after = [], []
    source_keys = {}
    def active(key):
        return selected is None or key in selected

    for i,size,value in replacements(words,rules,"text"):
        group = words[i:i+size]
        w = group[0]
        end = max(t["end"] for t in group)
        index = bisect_left(mask_starts,end)
        if size > 1 and index and mask_ends[index-1] > w["start"]:
            after.extend(group)
            continue
        if size > 1 or value != w["text"]:
            key = ("word", w["start"], end, w["original"])
            source_keys.update((n,key) for n in range(i,i+size))
            if entries is not None:
                context = " ".join(t["text"] for t in words[max(0,i-5):i+size+5])
                entries[key] = (w["start"], " ".join(t["text"] for t in group), value, context)
            if not active(key):
                after.extend(group)
                continue
            changes.append((w["start"],group[-1]["start"],end," ".join(t["original"] for t in group),value," ".join(t["text"] for t in group)))
        after.append(dict(w,text=value,end=end))
    midpoints = [(w["start"]+w["end"])/2 for w in words]
    new_midpoints = [(w["start"]+w["end"])/2 for w in after]
    drafts = []
    for row in store.cat.rows("SELECT * FROM reading_edit WHERE rec=? AND revision=? ORDER BY start,end", store.scope):
        a,b = (bisect_left(midpoints,row[k]) for k in ("start","end"))
        if row["source_hash"] != source_signature(words[a:b]):
            continue  # Eine ausstehende Prüfung der Anonymisierung oder der Abschnittsgrenzen muss offen bleiben.
        if any(a < boundary < b for a,_,b,_,_,_ in changes for boundary in (row["start"],row["end"])):
            continue
        if selected is None and entries is None:
            body = pattern.sub(revised,row["body"])
        else:
            body = select_draft_changes(row,words,a,b,source_keys,pattern,revised,active,entries,draft_hits)
        left,right = (bisect_left(new_midpoints,row[k]) for k in ("start","end"))
        signature = source_signature(after[left:right])
        if (row["body"],row["source_hash"]) != (body,signature):
            drafts.append((row["start"],row["end"],row["body"],row["source_hash"],body,signature))
    return changes,drafts


def select_draft_changes(row, words, a, b, source_keys, pattern, revised, active, entries, draft_hits):
    # Nur einander zugeordnete Wörter verknüpfen, die gleich oft vorkommen. Fügt die Redaktion eine Erwähnung
    # hinzu oder entfernt sie eine, braucht diese Änderung ein eigenes Kontrollkästchen.
    text = row["body"]
    source = [(m[0].casefold(), i) for i in range(a,b) for m in LEXEME.finditer(words[i]["text"])]
    tokens = list(LEXEME.finditer(text))
    starts = [m.start() for m in tokens]
    left = [t for t,_ in source]
    right = [m[0].casefold() for m in tokens]
    links = {}
    for x,y,n in SequenceMatcher(None,left,right,autojunk=False).get_matching_blocks():
        for offset in range(n):
            links[y+offset] = x+offset

    def replace(hit):
        new = revised(hit)
        if new == hit[0]:
            return hit[0]
        key = ("draft",row["start"],row["end"],hit.start())
        first,stop = bisect_left(starts,hit.start()),bisect_left(starts,hit.end())
        positions = [links.get(i) for i in range(first,stop)]
        if positions and None not in positions and positions == list(range(positions[0],positions[0]+len(positions))):
            keys = {source_keys.get(source[i][1]) for i in positions}
            if len(keys) == 1 and None not in keys and all(left.count(t)==right.count(t) for t in right[first:stop]):
                key = keys.pop()
        if entries is not None and key not in entries:
            context = text[max(0,hit.start()-45):hit.end()+45]
            entries[key] = (row["start"],hit[0],new,context)
        if draft_hits is not None:
            draft_hits.setdefault((row["start"],row["end"]), []).append((key,hit.start(),hit.end(),new))
        return new if active(key) else hit[0]

    return pattern.sub(replace,text)


def apply_replacement(store, old, new, plan, remember):
    apply_rules(store, {old:new}, plan, remember)


def apply_rules(store, rules, plan, remember=False, *, selected=None):
    with store.cat.connection() as db:
        if remember:
            attach_dictionary(db)
        db.execute("BEGIN IMMEDIATE")
        rec = store.cat.recording(store.key)
        if (rec["transcript"] != store.revision or store.cat.revision(rec) != store.revision
                or batch_plan(store,rules) != plan):
            raise ValueError("Der Prüfstand hat sich geändert. Bitte die Vorschau erneut öffnen.")
        if selected is not None:
            previewed = {(row[0],row[1]) for row in plan[1]}
            changes, drafts = batch_plan(store,rules,selected=selected)
            plan = changes, [row for row in drafts if (row[0],row[1]) in previewed]
        for a,last,b,original,value,_ in plan[0]:
            if a != last:
                nested = db.execute("SELECT last_start FROM phrase_edit WHERE rec=? AND revision=? AND start=?",
                                    (*store.scope,last)).fetchone()
                last_raw = nested[0] if nested else last
                db.execute("DELETE FROM phrase_edit WHERE rec=? AND revision=? AND start BETWEEN ? AND ?",
                           (*store.scope,a,last_raw))
                db.execute("INSERT INTO phrase_edit VALUES(?,?,?,?,?,?,?)",(*store.scope,a,last_raw,b,original,value))
                continue
            merged = db.execute("UPDATE phrase_edit SET text=? WHERE rec=? AND revision=? AND start=? AND end=?",
                                (value,*store.scope,a,b))
            if not merged.rowcount:
                db.execute("INSERT OR REPLACE INTO word_correction VALUES(?,?,?,?,?,?)",
                           (*store.scope,a,b,original,value))
        db.executemany("UPDATE reading_edit SET body=?,source_hash=? WHERE rec=? AND revision=? AND start=? AND end=?",
                       ((body,sig,*store.scope,a,b) for a,b,_,_,body,sig in plan[1]))
        if remember:
            save_dictionary_rules(db, rules)


def attach_dictionary(db):
    path = dictionary_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    db.execute("ATTACH DATABASE ? AS personal",(str(path),))


def save_dictionary_rules(db, rules):
    db.execute("CREATE TABLE IF NOT EXISTS personal.spelling(old TEXT PRIMARY KEY,new TEXT NOT NULL)")
    sources = {old.casefold() for old in rules}
    previous = [r[0] for r in db.execute("SELECT old FROM personal.spelling") if r[0].casefold() in sources]
    db.executemany("DELETE FROM personal.spelling WHERE old=?", ((k,) for k in previous))
    canonical = {value.casefold():value for value in rules.values()}
    for source, target in db.execute("SELECT old,new FROM personal.spelling").fetchall():
        wanted = canonical.get(target.casefold(),target)
        if wanted != target:
            db.execute("UPDATE personal.spelling SET new=? WHERE old=?", (wanted,source))
    db.executemany("INSERT INTO personal.spelling VALUES(?,?)",rules.items())

"""Provisional chapter starts on the recording timeline."""

import json
import re

from bleepling.services.spelling import attach_dictionary, save_dictionary_rules, word_pattern


# Eine Kapitelmarke setzt einen angekündigten Themenwechsel voraus. Bloßes Zögern verrät nichts über das Thema.
TRANSITION = re.compile(
    r"\b(?:kommen wir (?:nun |jetzt )?(?:zum|zur|zu unserem)|"
    r"wir kommen (?:nun |jetzt )?zu unserem nächsten thema|"
    r"(?:der|den|unserem|unseren|zum) nächsten (?:thema|themenblock|abschnitt)|"
    r"(?:beginnen|starten) wir mit|weiter geht es mit|"
    r"(?:jetzt|nun) (?:wollen|werden) wir uns (?:mit|der frage)|"
    r"zum abschluss (?:des|dieses|unseres)|nach der pause geht es weiter mit)\b", re.I
)


def suggested_starts(words):
    result = []
    for i, word in enumerate(words):
        if i and not words[i - 1]["text"].endswith((".", "!", "?")):
            if word["start"] - words[i - 1]["end"] < 0.65:
                continue
        if word["start"] < 30 or (result and word["start"] - result[-1][0] < 180):
            continue
        phrase = []
        for token in words[i:i + 18]:
            phrase.append(token["text"])
            if token["text"].endswith((".", "!", "?")):
                break
        snippet = " ".join(phrase)
        if TRANSITION.search(snippet):
            result.append((word["start"], snippet))
    return result


class CutMarkers:
    def __init__(self, cat, key, revision):
        self.cat, self.key, self.revision = cat, key, revision
        self.scope = (key, revision)

    def words(self, bounds=None):
        where = " AND start<? AND end>?" if bounds else ""
        args = (*self.scope,bounds[1],bounds[0]) if bounds else self.scope
        words = self.cat.rows(
            "SELECT start,end,text,original FROM edited_word WHERE rec=? AND revision=?" + where + " ORDER BY start,sequence", args
        )
        bleeps = self.cat.rows(
            "SELECT start,end FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' ORDER BY start",
            self.scope,
        )
        index = 0
        for word in words:
            while index < len(bleeps) and bleeps[index]["end"] <= word["start"]:
                index += 1
            if index < len(bleeps) and bleeps[index]["start"] < word["end"]:
                word["text"] = "[Bleep]"
        return words

    def correct_words(self, selected, replacement, *, project_spelling=None, personal_spelling=None):
        replacement = replacement.strip() if replacement is not None else None
        if replacement == "":
            raise ValueError("Bitte den korrigierten Wortlaut eingeben.")
        first, last = selected[0]["start"], selected[-1]["start"]
        with self.cat.connection() as db:
            if personal_spelling:
                _, source, target = personal_spelling
                word_pattern(source, target)
                attach_dictionary(db)
            db.execute("BEGIN IMMEDIATE")
            if self.revision != self.cat.revision(self.cat.recording(self.key)):
                raise ValueError("Die Tonzuordnung hat sich geändert.")
            current = [dict(r) for r in db.execute(
                "SELECT start,end,text,original FROM edited_word WHERE rec=? AND revision=? "
                "AND start BETWEEN ? AND ? ORDER BY start,sequence", (*self.scope, first, last))]
            # Die Auswahl stammt aus dem geöffneten Editor. Eine inzwischen geänderte Wortfolge erfordert eine neue Auswahl.
            if current != selected:
                raise ValueError("Die Auswahl hat sich geändert. Bitte das Transkript erneut öffnen.")
            end = max(w["end"] for w in current)
            if db.execute("SELECT 1 FROM review_mark WHERE rec=? AND revision=? AND start<? AND end>? "
                          "AND status='Bleep'", (*self.scope, end, first)).fetchone():
                raise ValueError("Diese Auswahl enthält eine übertönte Stelle.")
            merged = db.execute("SELECT last_start FROM phrase_edit WHERE rec=? AND revision=? AND start=?",
                                (*self.scope,last)).fetchone()
            last_raw = merged[0] if merged else last
            args = (*self.scope,first,last_raw)
            raw = list(db.execute("SELECT start,end,text FROM word WHERE rec=? AND revision=? "
                                  "AND start BETWEEN ? AND ? ORDER BY start,rowid", args))
            if not raw or len({r["start"] for r in raw}) != len(raw):
                raise ValueError("Diese Wörter haben keine eindeutigen Startzeiten.")
            db.execute("DELETE FROM phrase_edit WHERE rec=? AND revision=? AND start BETWEEN ? AND ?", args)
            db.execute("DELETE FROM word_correction WHERE rec=? AND revision=? AND start BETWEEN ? AND ?", args)
            original = " ".join(r["text"].strip() for r in raw)
            if personal_spelling:
                save_dictionary_rules(db, {source: target})
                # An existing override in this project must agree with the newly promoted rule.
                db.execute("UPDATE project_spelling SET target=? WHERE language=? AND source=?",
                           (target, personal_spelling[0], source))
            if project_spelling:
                db.execute("INSERT OR REPLACE INTO project_spelling VALUES(?,?,?)", project_spelling)
            if replacement is None or replacement == original:
                return
            if len(raw) == 1:
                db.execute("INSERT INTO word_correction VALUES(?,?,?,?,?,?)",
                           (*self.scope,first,end,raw[0]["text"],replacement))
            else:
                db.execute("INSERT INTO phrase_edit VALUES(?,?,?,?,?,?,?)",
                           (*self.scope,first,last_raw,end,original,replacement))

    def manual_bleeps(self, start, end):
        rows = self.cat.rows(
            "SELECT id,start,end FROM mark WHERE rec=? AND revision=? AND status='Bleep' "
            "AND label='Manueller Bleep' ORDER BY start,end", self.scope)
        selected, group = [], []
        right = -1
        for mark in rows:
            if group and mark["start"] > right + 0.000001:
                if group[0]["start"] < end and right > start:
                    selected.extend(group)
                group = []
            right = max(right, mark["end"])
            group.append(mark)
        if group and group[0]["start"] < end and right > start:
            selected.extend(group)
        return selected

    def last_manual_action(self, marks):
        if not marks:
            return None
        rows = self.cat.rows(
            "SELECT h.previous,e.action,(SELECT count(*) FROM edit_group g WHERE g.action=e.action) AS members FROM history h JOIN edit_group e ON e.history_id=h.id "
            "WHERE h.rec=? AND h.revision=? ORDER BY h.id DESC LIMIT 1", self.scope)
        if rows and rows[0]["members"] == 1:
            ids = {m["id"] for m in marks}
            edits = json.loads(rows[0]["previous"])
            if (any(mid in ids for mid, _ in edits)
                    and all(mid in ids or (prior and prior["label"] == "Manueller Bleep") for mid, prior in edits)):
                return rows[0]["action"]
        return None

    def find_phrase(self, phrase, after):
        def tokens(text):
            return re.findall(r"[^\W_]+", text.casefold())
        wanted = tokens(phrase)
        if not wanted:
            raise ValueError("Bitte gib einen Suchtext ein.")
        rows = self.cat.rows("SELECT start,end,text FROM edited_word WHERE rec=? AND revision=? "
                             "AND start>=? ORDER BY start,sequence", (*self.scope, after))
        stream = [(token, row) for row in rows for token in tokens(row["text"])]
        return [(row["start"], stream[i+len(wanted)-1][1]["end"])
                for i, (token, row) in enumerate(stream) if token == wanted[0]
                and [t for t, _ in stream[i:i+len(wanted)]] == wanted]

    def confirm_bleep(self, start, end, replace_manual=(), *, transaction=None):
        self.cat.validate_range(self.key, start, end)
        # Die zugrunde liegenden Markierungen verwenden, damit eine ausdrückliche Entscheidung auch bei einem ausgeschlossenen Namen greift.
        contained = self.cat.rows(
            "SELECT id,start,end,label FROM mark WHERE rec=? AND revision=? AND start>=? AND end<=?",
            (*self.scope, start, end),
        )
        edits = [(m["id"], m["start"], m["end"], m["label"], "Bleep") for m in contained
                 if m["id"] not in {old["id"] for old in replace_manual}]
        if not any(a == start and b == end for _, a, b, _, _ in edits):
            edits.append((None, start, end, "Manueller Bleep", "Bleep"))
        self.cat.edit_many({self.scope: edits}, replace_manual=replace_manual, transaction=transaction)

    def pending(self):
        return self.cat.rows(
            "SELECT * FROM cut_marker WHERE rec=? AND revision=? AND dismissed=0 ORDER BY start,id", self.scope
        )

    def chapter_edges(self):
        return self.cat.rows(
            "SELECT l.marker,l.chapter,l.edge,c.title FROM chapter_marker l "
            "JOIN chapter c ON c.id=l.chapter JOIN cut_marker m ON m.id=l.marker "
            "WHERE c.rec=m.rec AND m.rec=? AND m.revision=? AND m.dismissed=0 "
            "ORDER BY c.start,c.id,l.edge", self.scope
        )

    def add(self, entries, origin, *, manual_distance=0.001):
        count = 0
        with self.cat.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rec = self.cat.recording(self.key)
            if self.cat.revision(rec) != self.revision or (origin != "Manuell" and rec["transcript"] != self.revision):
                raise ValueError("Die Tonzuordnung oder das Transkript hat sich geändert. Öffne Schritt 5 erneut.")
            for point, title in entries:
                if not 0 <= point <= rec["duration"]:
                    raise ValueError("Die Marke muss innerhalb der Aufnahme liegen.")
                automatic = origin != "Manuell"
                distance = 45 if automatic else manual_distance
                exists = db.execute(
                    "SELECT 1 FROM cut_marker WHERE rec=? AND revision=? AND "
                    "((dismissed=0 AND abs(start-?)<=?) OR (? AND origin!='Manuell' AND abs(anchor-?)<=?))",
                    (*self.scope, point, distance, automatic, point, distance),
                ).fetchone()
                if not exists:
                    count += db.execute(
                        "INSERT OR IGNORE INTO cut_marker(rec,revision,anchor,start,title,origin) VALUES(?,?,?,?,?,?)",
                        (*self.scope, point, point, title, origin),
                    ).rowcount
        return count

    def move(self, marker, point):
        if not 0 <= point <= self.cat.recording(self.key)["duration"]:
            raise ValueError("Die Marke muss innerhalb der Aufnahme liegen.")
        with self.cat.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.cat.revision(self.cat.recording(self.key)) != self.revision:
                raise ValueError("Die Aufnahme hat sich geändert. Öffne Schritt 5 erneut.")
            if db.execute("SELECT 1 FROM cut_marker WHERE rec=? AND revision=? AND dismissed=0 AND id!=? "
                          "AND abs(start-?)<0.001", (*self.scope, marker, point)).fetchone():
                raise ValueError("An dieser Stelle liegt schon eine Marke.")
            changed = db.execute("UPDATE cut_marker SET start=?, anchor=CASE WHEN origin='Manuell' THEN ? ELSE anchor END "
                                 "WHERE rec=? AND revision=? AND id=? AND dismissed=0", (point,point,*self.scope,marker))
            if not changed.rowcount:
                raise ValueError("Diese Schnittmarke ist nicht mehr vorhanden.")
            for row in db.execute("SELECT c.id,c.start,c.end,l.edge FROM chapter_marker l JOIN chapter c "
                                  "ON c.id=l.chapter WHERE l.marker=? AND c.rec=?", (marker,self.key)).fetchall():
                if row["edge"] == "start" and point < row["end"]:
                    db.execute("UPDATE chapter SET start=? WHERE id=?", (point,row["id"]))
                elif row["edge"] == "end" and point > row["start"]:
                    db.execute("UPDATE chapter SET end=? WHERE id=?", (point,row["id"]))
                else:
                    raise ValueError("Die Änderung würde Kapitelanfang und Kapitelende vertauschen oder gleichsetzen.")

    def discard(self, marker):
        with self.cat.connection() as db:
            db.execute("DELETE FROM chapter_marker WHERE marker IN "
                       "(SELECT id FROM cut_marker WHERE rec=? AND revision=? AND id=?)", (*self.scope, marker))
            db.execute("DELETE FROM cut_marker WHERE rec=? AND revision=? AND id=? AND origin='Manuell'",
                       (*self.scope, marker))
            db.execute("UPDATE cut_marker SET dismissed=1 WHERE rec=? AND revision=? AND id=?", (*self.scope, marker))

"""Project-local media catalogue and durable, source-bound editing decisions."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
import unicodedata
import uuid
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from bleepling.services.media_service import MediaService
from bleepling.utils.file_types import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS

SCHEMA = """
CREATE TABLE IF NOT EXISTS asset (
 id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, size INTEGER, modified INTEGER,
 duration REAL NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL, sound INTEGER NOT NULL, codec TEXT);
CREATE TABLE IF NOT EXISTS recording (
 id INTEGER PRIMARY KEY REFERENCES asset(id), day TEXT DEFAULT '', speech INTEGER REFERENCES asset(id),
 output INTEGER REFERENCES asset(id), speech_offset REAL DEFAULT 0, output_offset REAL DEFAULT 0,
 position REAL DEFAULT 0, transcript TEXT DEFAULT '', last_output TEXT DEFAULT '', rendered TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS image_mask (
 id INTEGER PRIMARY KEY, rec INTEGER NOT NULL REFERENCES asset(id),
 start REAL NOT NULL, end REAL NOT NULL, x0 REAL NOT NULL, y0 REAL NOT NULL, x1 REAL NOT NULL, y1 REAL NOT NULL,
 CHECK(end>start AND x0>=0 AND x0<x1 AND x1<=1 AND y0>=0 AND y0<y1 AND y1<=1));
CREATE TABLE IF NOT EXISTS omission (
 id INTEGER PRIMARY KEY, rec INTEGER NOT NULL, source TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
 UNIQUE(rec,source,start), CHECK(end>start));
CREATE TABLE IF NOT EXISTS filler_hit (
 rec INTEGER, source TEXT, start REAL, end REAL, label TEXT, status TEXT DEFAULT 'Offen',
 PRIMARY KEY(rec,source,start));
CREATE TABLE IF NOT EXISTS filler_progress (
 rec INTEGER, source TEXT, position REAL, PRIMARY KEY(rec,source));
CREATE TABLE IF NOT EXISTS chapter (
 id INTEGER PRIMARY KEY, rec INTEGER, title TEXT, start REAL, end REAL, video_stamp TEXT);
CREATE TABLE IF NOT EXISTS cut_marker (
 id INTEGER PRIMARY KEY, rec INTEGER NOT NULL, revision TEXT NOT NULL,
 anchor REAL NOT NULL, start REAL NOT NULL, title TEXT NOT NULL, origin TEXT NOT NULL,
 dismissed INTEGER NOT NULL DEFAULT 0, UNIQUE(rec,revision,origin,anchor));
CREATE TABLE IF NOT EXISTS chapter_marker (
 chapter INTEGER NOT NULL, edge TEXT NOT NULL, marker INTEGER NOT NULL, PRIMARY KEY(chapter,edge));
CREATE TABLE IF NOT EXISTS mark (
 id INTEGER PRIMARY KEY, rec INTEGER, revision TEXT, start REAL, end REAL, label TEXT, status TEXT,
 UNIQUE(rec,revision,start,end,label));
CREATE TABLE IF NOT EXISTS recheck_mark (mark_id INTEGER PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS forget_recheck_mark AFTER DELETE ON mark BEGIN
 DELETE FROM recheck_mark WHERE mark_id=OLD.id;
END;
CREATE TABLE IF NOT EXISTS word (
 rec INTEGER, revision TEXT, start REAL, end REAL, text TEXT, norm TEXT);
CREATE INDEX IF NOT EXISTS word_time ON word(rec, revision, start);
CREATE INDEX IF NOT EXISTS word_name ON word(norm);
CREATE TABLE IF NOT EXISTS project_spelling (language TEXT, source TEXT, target TEXT NOT NULL, PRIMARY KEY(language,source));
CREATE TABLE IF NOT EXISTS word_correction (
 rec INTEGER, revision TEXT, start REAL, end REAL, original TEXT, replacement TEXT NOT NULL,
 PRIMARY KEY(rec,revision,start,end,original));
CREATE VIEW IF NOT EXISTS transcript_word AS
 SELECT w.rowid AS sequence,w.rec,w.revision,w.start,w.end,w.text AS original,
 coalesce(c.replacement,w.text) AS text FROM word w LEFT JOIN word_correction c
 ON (w.rec,w.revision,w.start,w.end,w.text)=(c.rec,c.revision,c.start,c.end,c.original);
CREATE TABLE IF NOT EXISTS phrase_edit (
 rec INTEGER, revision TEXT, start REAL, last_start REAL, end REAL, original TEXT, text TEXT,
 PRIMARY KEY(rec,revision,start));
CREATE VIEW IF NOT EXISTS edited_word AS
 SELECT w.sequence,w.rec,w.revision,w.start,coalesce(p.end,w.end) AS end,
 coalesce(p.original,w.original) AS original,coalesce(p.text,w.text) AS text
 FROM transcript_word w LEFT JOIN phrase_edit p ON p.rec=w.rec AND p.revision=w.revision
 AND p.start<=w.start AND p.last_start>=w.start WHERE p.start IS NULL OR p.start=w.start;
CREATE TABLE IF NOT EXISTS reading_edit (
 rec INTEGER, revision TEXT, start REAL, end REAL, source_hash TEXT, body TEXT,
 PRIMARY KEY(rec,revision,start,end));
CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY, rec INTEGER, revision TEXT, previous TEXT);
CREATE TABLE IF NOT EXISTS edit_group (history_id INTEGER PRIMARY KEY, action TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS edit_group_action ON edit_group(action);
CREATE TABLE IF NOT EXISTS name_exclusion (name_key TEXT PRIMARY KEY, label TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history_revision ON history(rec, revision);
CREATE VIEW IF NOT EXISTS review_mark AS
 SELECT m.* FROM mark m
 WHERE NOT EXISTS (SELECT 1 FROM name_exclusion x WHERE x.name_key=review_name(m.label))
    OR EXISTS (SELECT 1 FROM history h, json_each(h.previous) entry
               WHERE h.rec=m.rec AND h.revision=m.revision AND json_extract(entry.value,'$[0]')=m.id);
CREATE TABLE IF NOT EXISTS preference (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS job (id INTEGER PRIMARY KEY, kind TEXT, rec INTEGER, spec TEXT,
 state TEXT DEFAULT 'Wartet', progress REAL DEFAULT 0, detail TEXT DEFAULT '');
"""


def review_name(label):
    return unicodedata.normalize("NFC", " ".join(label.split()).casefold())


def pc_exclusion_path():
    return Path.home() / ".bleepling" / "namensausschluesse.sqlite3"


def pc_exclusions():
    path = pc_exclusion_path()
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path, timeout=15)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='name_exclusion'").fetchone():
            return []
        return [r[0] for r in db.execute("SELECT label FROM name_exclusion ORDER BY name_key")]


def probe(path):
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,duration:stream_disposition=attached_pic",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(
        command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, timeout=15
    )
    if proc.returncode:
        raise ValueError(f"Medium nicht lesbar: {path.name}")
    data = json.loads(proc.stdout)
    streams = data["streams"]
    video = next(
        (
            s
            for s in streams
            if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        {},
    )
    duration = float(data["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Ungültige Dauer: {path.name}")
    return (
        duration,
        video.get("width", 0),
        video.get("height", 0),
        int(any(s["codec_type"] == "audio" for s in streams)),
        video.get("codec_name", ""),
    )


def stamp(path):
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


class Catalogue:
    def __init__(self, project):
        self.project = project
        self.db = project.config_dir / "aufnahmen.sqlite3"
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            mark_columns = {row["name"] for row in db.execute("PRAGMA table_info(mark)")}
            for column in ("source_start", "source_end"):
                if column not in mark_columns:
                    db.execute(f"ALTER TABLE mark ADD COLUMN {column} REAL")
            if "is_film" not in {row["name"] for row in db.execute("PRAGMA table_info(chapter)")}:
                db.execute("ALTER TABLE chapter ADD COLUMN is_film INTEGER NOT NULL DEFAULT 1")
            if db.execute("INSERT OR IGNORE INTO preference VALUES('kapitelmarken-version','1')").rowcount:
                for row in db.execute("SELECT c.* FROM chapter c WHERE EXISTS "
                                      "(SELECT 1 FROM cut_marker m WHERE m.rec=c.rec AND m.dismissed=0)"):
                    try:
                        if row["video_stamp"] != stamp(self.path(row["rec"])):
                            continue
                        revision = self.revision(self.recording(row["rec"]))
                    except OSError:
                        continue
                    self.link_chapter(db, row["id"], row["rec"], revision, row["start"], row["end"])
            self._find_moved_videos(db)

    def _find_moved_videos(self, db):
        folder = self.project.output_video_dir.resolve()
        for row in db.execute("SELECT j.id,j.rec,j.spec,a.path FROM job j JOIN asset a ON a.id=j.rec "
                              "WHERE j.kind='Ausgabe' AND j.state='Fertig'"):
            spec = json.loads(row["spec"])
            if not spec.get("video") or not spec.get("target"):
                continue
            old = self.project.root / spec["target"]
            if old.parent.resolve() != folder or old.exists():
                continue
            target = folder / Path(row["path"]).stem / old.name
            if not target.is_file() or target.stat().st_size == 0:
                continue
            if spec.get("chapter_transcript") and not target.with_suffix(".txt").is_file():
                continue
            new_path = self.stored_path(target)
            db.execute("UPDATE recording SET last_output=? WHERE id=? AND last_output=?",
                       (new_path, row["rec"], spec["target"]))
            spec.update(target=new_path, export_dir=self.stored_path(target.parent))
            db.execute("UPDATE job SET spec=? WHERE id=?", (json.dumps(spec), row["id"]))

    def export_folder(self, rec, medium):
        base = self.project.output_video_dir if medium == "Video" else self.project.output_audio_dir
        saved = self.pref(f"exportordner:{medium}:{rec['id']}")
        if saved and (self.project.root / saved).is_dir():
            return self.project.root / saved
        named = base / Path(rec["path"]).stem
        if named.is_dir():
            return named
        legacy = self.pref(f"exportordner:{medium}")
        return self.project.root / legacy if legacy and (self.project.root / legacy).is_dir() else base

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        db.create_function("review_name", 1, review_name, deterministic=True)
        try:
            pc_names = {review_name(s) for s in pc_exclusions()}
            if pc_names:
                db.create_function("pc_excluded", 1, lambda s: review_name(s) in pc_names)
                db.execute("""CREATE TEMP VIEW review_mark AS SELECT m.* FROM main.review_mark m
                              WHERE NOT pc_excluded(m.label) OR EXISTS (
                              SELECT 1 FROM main.history h, json_each(h.previous) e WHERE h.rec=m.rec
                              AND h.revision=m.revision AND json_extract(e.value,'$[0]')=m.id)""")
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, args=()):
        with self.connection() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def change(self, sql, args=()):
        with self.connection() as db:
            return db.execute(sql, args).lastrowid

    def pref(self, key, default=""):
        rows = self.rows("SELECT value FROM preference WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def remember(self, key, value):
        self.change("INSERT OR REPLACE INTO preference VALUES (?,?)", (key, str(value)))

    def excluded_names(self):
        names = {review_name(s):s for s in pc_exclusions() + self.project_exclusions()}
        return [names[k] for k in sorted(names)]

    def project_exclusions(self):
        return [r["label"] for r in self.rows("SELECT label FROM name_exclusion ORDER BY name_key")]

    def allowed_name_suggestions(self, key):
        return self.rows("""
            WITH touched(id) AS (
                SELECT DISTINCT json_extract(e.value, '$[0]')
                FROM history h JOIN recording r ON r.id=h.rec AND r.transcript=h.revision,
                     json_each(h.previous) e WHERE h.rec=?
            )
            SELECT min(m.label) AS label, count(*) AS hits,
                   EXISTS (SELECT 1 FROM mark b WHERE b.rec=m.rec AND b.revision=m.revision
                           AND b.status='Bleep' AND review_name(b.label)=review_name(m.label)) AS mixed,
                   EXISTS (SELECT 1 FROM mark b WHERE b.rec=m.rec AND b.revision=m.revision
                           AND b.status='Offen' AND review_name(b.label)=review_name(m.label)) AS pending
            FROM mark m JOIN recording r ON r.id=m.rec AND r.transcript=m.revision
            JOIN touched ON touched.id=m.id
            WHERE m.rec=? AND m.status='Erlaubt' AND review_name(m.label)!=''
              AND NOT EXISTS (SELECT 1 FROM name_exclusion x WHERE x.name_key=review_name(m.label))
            GROUP BY review_name(m.label) ORDER BY review_name(m.label)
        """, (key, key))

    def add_exclusions(self, names):
        with self.connection() as db:
            db.executemany(
                "INSERT OR IGNORE INTO name_exclusion VALUES(?,?)",
                ((review_name(name), name.strip()) for name in names if name.strip()),
            )

    def save_exclusions(self, previous, revised, *, pc_changes=None):
        # Nur die bearbeiteten Einträge ändern, damit gleichzeitig hinzugefügte Einträge erhalten bleiben.
        with self.connection() as db:
            lists = [("main", previous, revised)]
            if pc_changes:
                path = pc_exclusion_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                db.execute("ATTACH DATABASE ? AS pc", (str(path),))
                db.execute("CREATE TABLE IF NOT EXISTS pc.name_exclusion (name_key TEXT PRIMARY KEY,label TEXT NOT NULL)")
                lists.append(("pc", *pc_changes))
            db.execute("BEGIN IMMEDIATE")
            for schema, old, new in lists:
                before = {review_name(name) for name in old}
                after = {review_name(name): name.strip() for name in new if name.strip()}
                db.executemany(f"DELETE FROM {schema}.name_exclusion WHERE name_key=?",
                               ((key,) for key in before - after.keys()))
                db.executemany(f"INSERT OR IGNORE INTO {schema}.name_exclusion VALUES(?,?)",
                               ((key, after[key]) for key in after.keys() - before))

    def stored_path(self, path):
        path = path.resolve()
        return (
            str(path.relative_to(self.project.root.resolve()))
            if path.is_relative_to(self.project.root.resolve())
            else str(path)
        )

    def path(self, asset_id):
        return self.project.root / self.rows("SELECT path FROM asset WHERE id=?", (asset_id,))[0]["path"]

    def add(self, path, copy=False):
        path = Path(path).resolve()
        if path.suffix.lower() not in AUDIO_EXTENSIONS | VIDEO_EXTENSIONS:
            return
        if copy:
            directory = (
                self.project.input_video_dir
                if path.suffix.lower() in VIDEO_EXTENSIONS
                else self.project.input_audio_dir
            )
            path = MediaService().copy_to_dir(path, directory)
        stored = self.stored_path(path)
        stat = path.stat()
        existing = self.rows("SELECT * FROM asset WHERE path=?", (stored,))
        if existing and (stat.st_size, stat.st_mtime_ns) == (existing[0]["size"], existing[0]["modified"]):
            return existing[0]["id"]
        info = probe(path)
        with self.connection() as db:
            db.execute(
                """INSERT INTO asset(path,size,modified,duration,width,height,sound,codec) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET size=excluded.size,modified=excluded.modified,duration=excluded.duration,
                width=excluded.width,height=excluded.height,sound=excluded.sound,codec=excluded.codec""",
                (stored, stat.st_size, stat.st_mtime_ns, *info),
            )
            key = db.execute("SELECT id FROM asset WHERE path=?", (stored,)).fetchone()[0]
            if path.suffix.lower() in VIDEO_EXTENSIONS:
                db.execute("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            return key

    def discover(self):
        errors = []
        known = [self.project.root / r["path"] for r in self.rows("SELECT path FROM asset")]
        for folder in (
            self.project.input_video_dir,
            self.project.input_audio_dir,
            self.project.transcription_wav_dir,
        ):
            if folder.exists():
                known.extend(p for p in folder.rglob("*") if p.is_file())
        for path in dict.fromkeys(known):
            if path.is_file():
                try:
                    self.add(path)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    errors.append(str(exc))
        return errors

    def relink(self, directory):
        """Match unique original name, size and modification time; retain asset IDs."""
        missing = [
            r for r in self.rows("SELECT * FROM asset") if not (self.project.root / r["path"]).is_file()
        ]
        names = {Path(r["path"]).name.casefold() for r in missing}
        found = {}
        for p in Path(directory).rglob("*"):
            if p.name.casefold() in names and p.is_file():
                s = p.stat()
                found.setdefault((p.name.casefold(), s.st_size, s.st_mtime_ns), []).append(p)
        count = 0
        for row in missing:
            options = found.get((Path(row["path"]).name.casefold(), row["size"], row["modified"]), [])
            if len(options) == 1:
                self.change("UPDATE asset SET path=? WHERE id=?", (self.stored_path(options[0]), row["id"]))
                count += 1
        return count

    def recordings(self):
        return self.rows("SELECT a.*,r.* FROM asset a JOIN recording r ON r.id=a.id ORDER BY r.day,a.path")

    def recording(self, key):
        return self.rows("SELECT a.*,r.* FROM recording r JOIN asset a ON a.id=r.id WHERE r.id=?", (key,))[0]

    def audio(self):
        return self.rows("SELECT * FROM asset WHERE width=0 AND sound=1 ORDER BY path")

    def suggestion(self, rec):
        candidates = [
            a for a in self.audio() if abs(a["duration"] - rec["duration"]) <= 2 and a["id"] != rec["id"]
        ]
        same = [a for a in candidates if Path(a["path"]).stem.casefold() == Path(rec["path"]).stem.casefold()]
        matches = same or candidates
        return matches[0] if len(matches) == 1 else None

    def configure(self, key, day, speech, output, speech_offset, output_offset):
        offsets = [float(v) for v in (speech_offset, output_offset)]
        if not all(math.isfinite(v) for v in offsets):
            raise ValueError("Der Versatz muss eine endliche Sekundenangabe sein.")
        for asset_id, shift in zip((speech, output), offsets):
            if asset_id is None and shift:
                raise ValueError("Der Originalton verwendet die Videozeit ohne Versatz.")
            if asset_id is not None and not any(r["id"] == asset_id for r in self.audio()):
                raise ValueError("Ungültige Tonquelle.")
        self.change(
            "UPDATE recording SET day=?,speech=?,output=?,speech_offset=?,output_offset=? WHERE id=?",
            (day.strip(), speech, output, *offsets, key),
        )

    def revision(self, rec):
        ids = [rec["id"], rec["speech"] or rec["id"]]
        cfg = self.project.read_settings()
        values = [(i, stamp(self.path(i))) for i in ids]
        values += [rec["speech_offset"], self.project.language, cfg["whisper_model"]]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:24]

    def position(self, key, seconds):
        self.change("UPDATE recording SET position=? WHERE id=?", (max(0, seconds), key))
        self.remember("active", key)

    def chapters(self, key):
        return self.rows(
            "SELECT * FROM chapter WHERE rec=? AND video_stamp=? ORDER BY start", (key, stamp(self.path(key)))
        )

    def rename_chapter(self, key, chapter_id, title):
        title = title.strip()
        if not title:
            raise ValueError("Bitte einen Filmtitel eingeben.")
        with self.connection() as db:
            if not db.execute("UPDATE chapter SET title=? WHERE id=? AND rec=? AND video_stamp=?",
                              (title, chapter_id, key, stamp(self.path(key)))).rowcount:
                raise ValueError("Dieser Film gehört nicht mehr zur aktuellen Aufnahme.")
            draft_key = f"schnittentwurf:{key}"
            row = db.execute("SELECT value FROM preference WHERE key=?", (draft_key,)).fetchone()
            draft = json.loads(row[0]) if row else []
            if len(draft) > 3 and draft[3] == chapter_id:
                draft[2] = title
                db.execute("UPDATE preference SET value=? WHERE key=?", (json.dumps(draft), draft_key))

    def set_chapter_film(self, key, chapter_id, enabled):
        with self.connection() as db:
            if not db.execute("UPDATE chapter SET is_film=? WHERE rec=? AND id=? AND video_stamp=?",
                              (int(enabled), key, chapter_id, stamp(self.path(key)))).rowcount:
                raise ValueError("Dieser Abschnitt gehört nicht mehr zur aktuellen Aufnahme.")

    def set_chapter_boundary(self, key, chapter_id, marker_id, revision, edge, *, title=None):
        if edge not in ("start", "end"):
            raise ValueError("Unbekannte Kapitelgrenze.")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rec = self.recording(key)
            if self.revision(rec) != revision:
                raise ValueError("Die Aufnahme hat sich geändert. Öffne Schritt 5 erneut.")
            marker = db.execute("SELECT start FROM cut_marker WHERE rec=? AND id=? AND revision=? AND dismissed=0",
                                (key, marker_id, revision)).fetchone()
            chapter = db.execute("SELECT start,end,title FROM chapter WHERE rec=? AND id=? AND video_stamp=?",
                                 (key, chapter_id, stamp(self.path(key)))).fetchone()
            if not chapter or not marker:
                raise ValueError("Kapitel oder Marke nicht mehr verfügbar. Öffne Schritt 5 erneut.")
            point = marker["start"]
            if edge == "start" and not 0 <= point < chapter["end"]:
                raise ValueError(f"Die Anfangsmarke muss vor dem gespeicherten Ende von „{chapter['title']}“ liegen.")
            if edge == "end" and not chapter["start"] < point <= rec["duration"]:
                raise ValueError(f"Die Endmarke muss nach dem gespeicherten Beginn von „{chapter['title']}“ liegen.")
            # Zeitpunkt und Verknüpfung zur Marke gehören zur selben Kapiteländerung und werden gemeinsam gespeichert.
            db.execute(f"UPDATE chapter SET {edge}=?,title=? WHERE id=?",
                       (point, chapter["title"] if title is None else title, chapter_id))
            db.execute("INSERT OR REPLACE INTO chapter_marker(chapter,edge,marker) VALUES(?,?,?)",
                       (chapter_id, edge, marker_id))
            return point

    def add_chapter(self, key, title, start, end, chapter_id=None, *, is_film=True):
        self.validate_range(key, start, end)
        if not title.strip():
            raise ValueError("Bitte einen Kapitelnamen angeben.")
        video_stamp = stamp(self.path(key))
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if chapter_id is not None:
                updated = db.execute(
                    "UPDATE chapter SET title=?,start=?,end=? WHERE id=? AND rec=? AND video_stamp=?",
                    (title.strip(), start, end, chapter_id, key, video_stamp),
                )
                if not updated.rowcount:
                    raise ValueError("Dieses Kapitel gehört nicht mehr zur aktuellen Aufnahme.")
            else:
                chapter_id = db.execute(
                    "INSERT INTO chapter(rec,title,start,end,video_stamp,is_film) VALUES(?,?,?,?,?,?)",
                    (key, title.strip(), start, end, video_stamp, int(is_film)),
                ).lastrowid
            db.execute("DELETE FROM chapter_marker WHERE chapter=?", (chapter_id,))
            if db.execute("SELECT 1 FROM cut_marker WHERE rec=? LIMIT 1", (key,)).fetchone():
                try:
                    revision = self.revision(self.recording(key))
                except OSError:
                    return chapter_id
                self.link_chapter(db, chapter_id, key, revision, start, end)
        return chapter_id

    @staticmethod
    def link_chapter(db, chapter_id, key, revision, start, end):
        for edge, point in (("start", start), ("end", end)):
            db.execute(
                "INSERT OR IGNORE INTO chapter_marker(chapter,edge,marker) "
                "SELECT ?,?,min(id) FROM cut_marker WHERE rec=? AND revision=? AND dismissed=0 "
                "AND abs(start-?)<=0.000500001 HAVING count(*)=1",
                (chapter_id, edge, key, revision, point),
            )

    def validate_range(self, key, start, end):
        if not 0 <= start < end <= self.recording(key)["duration"] + 0.001:
            raise ValueError("Der Bereich muss innerhalb der Aufnahme liegen und eine positive Dauer haben.")

    def marks(self, key, rev):
        return self.rows("SELECT * FROM review_mark WHERE rec=? AND revision=? ORDER BY start,id", (key, rev))

    def search_words(self, key, rev, terms, limit, open_only=False):
        # Ein Erkennungslauf speichert seine Wörter nach Zeitstempel geordnet in einer einzigen Transaktion.
        if not terms or len(terms) > 32:
            raise ValueError("Bitte eine Wortfolge mit höchstens 32 Wörtern eingeben.")
        # Eine Phrasenkorrektur kann die Wortanzahl ändern. Die Suche braucht dann die Wortfolge des bearbeiteten Transkripts.
        if self.rows("SELECT 1 FROM word_correction WHERE rec=? AND revision=? UNION ALL "
                     "SELECT 1 FROM phrase_edit WHERE rec=? AND revision=? LIMIT 1", (key,rev,key,rev)):
            from bleepling.services.bleeping_service import BleepingService
            normal = BleepingService().normalize_name
            rows = self.rows("SELECT start,end,text FROM edited_word WHERE rec=? AND revision=? "
                             "ORDER BY start,sequence", (key,rev))
            tokens = [(term,r["start"],r["end"]) for r in rows for term in normal(r["text"]).split()]
            marks = {(m["source_start"] if m["source_start"] is not None else m["start"],
                      m["source_end"] if m["source_end"] is not None else m["end"]): m for m in self.marks(key,rev)}
            hits = []
            for i,(term,start,_) in enumerate(tokens):
                if term != terms[0]:
                    continue
                group = tokens[i:i+len(terms)]
                if [entry[0] for entry in group] != terms:
                    continue
                end = group[-1][2]
                mark = marks.get((start,end))
                if not open_only or not mark or mark["status"] == "Offen":
                    hits.append(mark or dict(start=start,end=end,id=None,label=None,status=None))
                    if len(hits) >= limit:
                        break
            return hits
        joins = " ".join(
            f"JOIN word w{i} ON w{i}.rowid=w0.rowid+{i} AND w{i}.rec=w0.rec AND w{i}.revision=w0.revision"
            for i in range(1, len(terms))
        )
        conditions = " AND ".join(f"w{i}.norm=?" for i in range(len(terms)))
        last = f"w{len(terms) - 1}"
        status_filter = "AND (m.id IS NULL OR m.status='Offen')" if open_only else ""
        sql = f"""SELECT coalesce(m.start,w0.start) AS start,coalesce(m.end,{last}.end) AS end,m.id,m.label,m.status,m.source_end FROM word w0 {joins}
                  LEFT JOIN review_mark m ON m.id=(SELECT id FROM review_mark WHERE rec=w0.rec AND revision=w0.revision
                    AND coalesce(source_start,start) BETWEEN w0.start-.001 AND w0.start+.001 AND abs(coalesce(source_end,end)-{last}.end)<.001 ORDER BY id LIMIT 1)
                  WHERE w0.rec=? AND w0.revision=? AND {conditions} {status_filter} ORDER BY w0.start LIMIT ?"""
        return self.rows(sql, (key, rev, *terms, limit))

    def edit(self, key, rev, edits):
        """One transaction and undo step for an entire confirmed selection."""
        self.edit_many({(key, rev): edits})

    def edit_many(self, groups, *, replace_manual=(), transaction=None):
        action = uuid.uuid4().hex
        with (self.connection() if transaction is None else nullcontext(transaction)) as db:
            if transaction is None:
                db.execute("BEGIN IMMEDIATE")
            for (key, rev), edits in groups.items():
                rec = self.recording(key)
                if rev != self.revision(rec):
                    raise ValueError("Quelle geändert. Bitte die Ansicht aktualisieren.")
                before = []
                for expected in replace_manual:
                    old = db.execute("SELECT * FROM mark WHERE id=? AND rec=? AND revision=?",
                                     (expected["id"], key, rev)).fetchone()
                    if (not old or old["label"] != "Manueller Bleep" or old["status"] != "Bleep"
                            or (old["start"], old["end"]) != (expected["start"], expected["end"])):
                        raise ValueError("Der Bleep wurde inzwischen geändert. Bitte die Stelle erneut öffnen.")
                    before.append((old["id"], dict(old)))
                    db.execute("DELETE FROM mark WHERE id=?", (old["id"],))
                duration = rec["duration"]
                for mark_id, start, end, label, status, *source in edits:
                    if not 0 <= start < end <= duration + 0.001:
                        raise ValueError("Markierung außerhalb der Aufnahme.")
                    if status not in ("Offen", "Bleep", "Erlaubt"):
                        raise ValueError("Unbekannter Prüfstatus.")
                    if mark_id is None:
                        prior = db.execute(
                            "SELECT * FROM mark WHERE rec=? AND revision=? AND start=? AND end=? AND label=?",
                            (key, rev, start, end, label),
                        ).fetchone()
                        mark_id = prior["id"] if prior else None
                    else:
                        prior = db.execute(
                            "SELECT * FROM mark WHERE id=? AND rec=? AND revision=?", (mark_id, key, rev)
                        ).fetchone()
                        if not prior:
                            raise ValueError("Dieser Treffer gehört zu einem anderen Prüfstand.")
                    anchor_start, anchor_end = source or (start, end)
                    if prior:
                        anchor_start = prior["source_start"] if prior["source_start"] is not None else prior["start"]
                        anchor_end = prior["source_end"] if prior["source_end"] is not None else prior["end"]
                        # Older versions could save the adjusted Bleep as a second mark.
                        if status == "Bleep" and db.execute(
                            "SELECT 1 FROM mark WHERE rec=? AND revision=? AND start=? AND end=? AND label=? "
                            "AND status='Bleep' AND id<>?", (key, rev, start, end, label, mark_id)
                        ).fetchone():
                            start, end = prior["start"], prior["end"]
                        db.execute(
                            "UPDATE mark SET start=?,end=?,label=?,status=? WHERE id=?",
                            (start, end, label, status, mark_id),
                        )
                    else:
                        mark_id = db.execute(
                            "INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
                            (key, rev, start, end, label, status),
                        ).lastrowid
                    if (anchor_start, anchor_end) != (start, end):
                        db.execute("UPDATE mark SET source_start=?,source_end=? WHERE id=?",
                                   (anchor_start, anchor_end, mark_id))
                    before.append((mark_id, dict(prior) if prior else None))
                entry = db.execute(
                    "INSERT INTO history(rec,revision,previous) VALUES(?,?,?)", (key, rev, json.dumps(before))
                )
                db.execute("INSERT INTO edit_group VALUES(?,?)", (entry.lastrowid, action))

    def undo(self, key, rev, *, expected_action=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            h = db.execute(
                "SELECT * FROM history WHERE rec=? AND revision=? ORDER BY id DESC LIMIT 1", (key, rev)
            ).fetchone()
            if expected_action is not None and (not h or not db.execute(
                    "SELECT 1 FROM edit_group WHERE history_id=? AND action=?", (h["id"], expected_action)).fetchone()):
                raise ValueError("Der Prüfstand hat sich geändert. Bitte den Bleep erneut öffnen.")
            if not h:
                return
            related = db.execute(
                "SELECT h.* FROM history h JOIN edit_group e ON h.id=e.history_id WHERE e.action=(SELECT action FROM edit_group WHERE history_id=?)",
                (h["id"],),
            ).fetchall()
            for item in related or [h]:
                latest = db.execute(
                    "SELECT max(id) FROM history WHERE rec=? AND revision=?", (item["rec"], item["revision"])
                ).fetchone()[0]
                if latest != item["id"]:
                    raise ValueError(
                        "In dieser Gruppenauswahl gibt es neuere Änderungen. Nimm zuerst diese zurück."
                    )
            for h in related or [h]:
                for mark_id, prior in reversed(json.loads(h["previous"])):
                    db.execute("DELETE FROM mark WHERE id=?", (mark_id,))
                    if prior:
                        db.execute(
                            "INSERT INTO mark(id,rec,revision,start,end,label,status,source_start,source_end) VALUES(:id,:rec,:revision,:start,:end,:label,:status,:source_start,:source_end)",
                            {"source_start": None, "source_end": None, **prior},
                        )
                db.execute("DELETE FROM history WHERE id=?", (h["id"],))
                db.execute("DELETE FROM edit_group WHERE history_id=?", (h["id"],))

"""Source-time intervals and their mapping onto the shortened film timeline."""
from bleepling.services.recordings import stamp


def omissions(cat, key):
    return cat.rows("SELECT id,start,end FROM omission WHERE rec=? AND source=? ORDER BY start",
                    (key,stamp(cat.path(key))))


def add_omission(cat, key, start, end):
    return _save_bounds(cat, key, start, end)


def shift_boundary(cat, key, row, edge, milliseconds):
    if edge not in ("start", "end"):
        raise ValueError("Unbekannte Passagengrenze.")
    bounds = {name: row[name] for name in ("start", "end")}
    bounds[edge] += milliseconds / 1000
    return _save_bounds(cat, key, bounds["start"], bounds["end"], row)


def _save_bounds(cat, key, start, end, previous=None):
    start, end = round(start, 3), round(end, 3)
    cat.validate_range(key, start, end)
    source = stamp(cat.path(key))
    with cat.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        exclude_id = previous["id"] if previous else -1
        if db.execute("SELECT 1 FROM omission WHERE rec=? AND source=? AND start<? AND end>? AND id!=?",
                      (key, source, end, start, exclude_id)).fetchone():
            raise ValueError("Die Passage überschneidet sich mit einer bereits markierten Auslassung.")
        if previous:
            updated = db.execute("UPDATE omission SET start=?,end=? WHERE rec=? AND source=? AND id=? AND start=? AND end=?",
                                 (start, end, key, source, exclude_id, previous["start"], previous["end"]))
            if not updated.rowcount:
                raise ValueError("Die Passage wurde inzwischen geändert. Öffne Schritt 5 erneut.")
            return exclude_id
        return db.execute("INSERT INTO omission(rec,source,start,end) VALUES(?,?,?,?)",
                          (key, source, start, end)).lastrowid


def kept_ranges(start,end,removed):
    kept = []
    # Die Auslassungen müssen nach Beginn sortiert sein. Zwischen zwei Auslassungen bleibt nur die Lücke ab dem bisherigen Schnittende.
    cursor = start
    for row in removed:
        a,b = row["start"],row["end"]
        if b<=cursor or a>=end:
            continue
        if a>cursor:
            kept.append((cursor,a))
        cursor=max(cursor,b)
    if cursor<end:
        kept.append((cursor,end))
    return kept


def duration(spans):
    return sum(b-a for a,b in spans)


def film_time(point, spans):
    return sum(max(0,min(b,point)-a) for a,b in spans)


def slice_ranges(spans, start, end):
    """Map an interval of an already shortened film back onto its raw source."""
    result = []
    elapsed = 0
    for a,b in spans:
        left,right = max(0,start-elapsed), min(b-a,end-elapsed)
        if right>left:
            result.append((a+left,a+right))
        elapsed += b-a
    return result


def filter_cuts(graph, a, b, spans, video, video_input="[0:V:0]"):
    def expression(variable):
        def branch(lo,hi):
            left,right = spans[lo]
            if hi-lo==1:
                return f"gte({variable},{left-a:.6f})*lt({variable},{right-a:.6f})"
            mid=(lo+hi)//2
            return f"if(lt({variable},{spans[mid][0]-a:.6f}),{branch(lo,mid)},{branch(mid,hi)})"
        return branch(0,len(spans))
    # An den Samplepositionen trennen und nur die verbleibenden Tonabschnitte zusammenfügen.
    # Auch bei mehrstündigen Aufnahmen genügt dafür ein einziger, zeitlich begrenzter Dekodiervorgang.
    cuts = sorted({point for span in spans for point in span if a < point < b})
    bounds = [a, *cuts, b]
    points = "|".join(str(round((point-a)*48000)) for point in cuts)
    labels = "".join(f"[piece{i}]" for i in range(len(bounds)-1))
    graph += f";[aout]aresample=48000,atrim=end_sample={round((b-a)*48000)},asegment=samples={points}{labels}"
    keep = set(spans)
    audio = []
    for i,(left,right) in enumerate(zip(bounds,bounds[1:])):
        if (left,right) in keep:
            graph += f";[piece{i}]asetpts=N/SR/TB[keep{i}]"
            audio.append(f"[keep{i}]")
        else:
            graph += f";[piece{i}]anullsink"
    graph += ";"+"".join(audio)+f"concat=n={len(audio)}:v=0:a=1,apad[cut_audio]"
    if video:
        offsets=[]
        elapsed=0
        for left,right in spans:
            offsets.append(left-a-elapsed)
            elapsed+=right-left
        def shift(lo,hi):
            if hi-lo==1:
                return f"{offsets[lo]:.9f}"
            mid=(lo+hi)//2
            return f"if(lt(T,{spans[mid][0]-a:.6f}),{shift(lo,mid)},{shift(mid,hi)})"
        graph += (f";{video_input}trim=duration={b-a:.9f},settb=AVTB,setpts=PTS-STARTPTS,"
                  f"select='{expression('t')}',setpts='PTS-({shift(0,len(spans))})/TB'[cut_video]")
    return graph

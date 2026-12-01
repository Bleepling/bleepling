"""Permanent, source-relative image masks for the guided film export."""
from math import isfinite
import json
import re

import av


DEFAULT_STYLE = dict(fill="#000000", ink="#ffffff", label="Geschwärzt", size="Mittel")
STAMP_SIZES = {"Klein": .24, "Mittel": .44, "Groß": .68}


def validate_style(style):
    if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", style[k]) for k in ("fill", "ink")):
        raise ValueError("Bitte deckende Farben wählen.")
    if style["size"] not in STAMP_SIZES:
        raise ValueError("Bitte eine der drei Schriftgrößen wählen.")
    label = style["label"]
    if len(label) > 48 or any(not (c.isalnum() or c in " .!?–-/") for c in label):
        raise ValueError("Bis zu 48 Buchstaben, Ziffern, Leerzeichen oder . ! ? – - / sind möglich.")
    return style


def mask_style(cat):
    return validate_style({**DEFAULT_STYLE, **json.loads(cat.pref("image_mask_style", "{}"))})


def masks(cat, key):
    rows = cat.rows("SELECT id,start,end,x0,y0,x1,y1 FROM image_mask "
                    "WHERE rec=? ORDER BY start,id", (key,))
    if rows:
        style = mask_style(cat)
        for row in rows:
            row["style"] = style
    return rows


def save_mask(cat, key, start, end, rect):
    cat.validate_range(key, start, end)
    x0, y0, x1, y1 = rect
    if not (isfinite(start) and isfinite(end) and 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("Bitte ein Rechteck innerhalb des Videobildes wählen.")
    cat.change("INSERT INTO image_mask(rec,start,end,x0,y0,x1,y1) VALUES(?,?,?,?,?,?,?)",
               (key, start, end, *rect))


def video_origin(source):
    """The editor numbers frames from the video stream start, FFmpeg seeks from the container start."""
    with av.open(str(source)) as media:
        stream = media.streams.video[0]
        return float((stream.start_time or 0) * stream.time_base) - (media.start_time or 0) / av.time_base


def video_filters(items, start, end, origin=0):
    """Apply before resizing, title cards and cuts, in each input's seek-relative time."""
    filters = []
    for row in items:
        first = row["start"] + origin
        last = row["end"] + origin
        if last < start or first > end:
            continue
        x, y, right, bottom = (row[k] for k in ("x0", "y0", "x1", "y1"))
        style = validate_style(row.get("style", DEFAULT_STYLE))
        active = f"between(t,{first-start-.001:.6f},{last-start+.001:.6f})"
        # Round edges outwards, including when scaling to odd rectangle dimensions.
        filters.append(f"drawbox=x=floor(iw*{x}):y=floor(ih*{y}):"
                       f"w=ceil(iw*{right})-floor(iw*{x}):h=ceil(ih*{bottom})-floor(ih*{y}):"
                       f"color={style['fill']}:t=fill:enable='{active}'")
        label = style["label"]
        if not label:
            continue
        height_factor = (bottom-y)*STAMP_SIZES[style["size"]]
        width_factor = (right-x)/(len(label)*.75)
        filters.append(f"drawtext=text='{label}':expansion=none:fontsize='max(1,min(h*{height_factor},w*{width_factor}))':fontcolor={style['ink']}:"
                       f"x=w*{(x+right)/2}-tw/2:y=h*{(y+bottom)/2}-th/2:"
                       f"enable='{active}':alpha='gte(w*{right-x},tw+4)*gte(h*{bottom-y},th+4)'")
    return ",".join(filters)

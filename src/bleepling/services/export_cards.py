"""Compose still title cards around a bounded video and its redacted soundtrack."""
from fractions import Fraction
from math import gcd
import subprocess

from bleepling.services.recordings import stamp


def card_size(rec, width):
    w = width or 2 * round(rec["width"] / 2)
    return w, max(2, 2 * round(w * rec["height"] / rec["width"] / 2))


def image_hint(rec, scale):
    hint = "Karteneditor · Hintergrundbild: 1920 × 1080 Pixel (16:9), PNG oder JPEG."
    if rec and rec["width"]:
        width = int(scale.split()[0]) if scale.startswith(("1280 ", "1920 ")) else None
        w, h = card_size(rec, width)
        unit = gcd(w, h)
        hint += f" Videoausgabe · {w} × {h} Pixel ({w//unit}:{h//unit})."
    return hint


def add_cards(cmd, audio_graph, root, cards, expected, src, rec, width, length, *, video_input="[0:V:0]"):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries", "stream=avg_frame_rate",
         "-of", "default=nw=1:nk=1", str(src)], capture_output=True, check=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        fps = Fraction(result.stdout.decode().strip())
        if fps <= 0:
            raise ValueError
    except (ValueError, ZeroDivisionError):
        fps = Fraction(25)
    w, h = card_size(rec, width)
    normalize = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                 f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,fps={fps}")
    graph = [audio_graph, f"{video_input}trim=duration={length},setpts=PTS-STARTPTS,{normalize}[body]"]
    labels = ["[body]"]
    total = length
    intro = 0
    for side in ("intro", "outro"):
        if side not in cards:
            continue
        card = cards[side]
        path = root / card["path"]
        if not path.is_file() or stamp(path) != expected.get(side):
            raise ValueError("Das Titelbild wurde seit der Planung geändert. Bitte die Ausgabe neu einreihen.")
        # Auch die Stille vor dem Film richtet sich nach der auf ganze Videobilder gerundeten Kartendauer.
        frames = max(1, round(card["seconds"] * fps))
        duration = float(frames / fps)
        index = cmd.count("-i")
        cmd.extend(["-loop", "1", "-framerate", str(fps), "-t", str(duration), "-i", str(path)])
        graph.append(f"[{index}:v:0]{normalize},trim=end_frame={frames},setpts=PTS-STARTPTS[{side}]")
        if side == "intro":
            intro = duration
            labels.insert(0, "[intro]")
        else:
            labels.append("[outro]")
        total += duration
    graph.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[vout]")
    graph[0] = graph[0].removesuffix("[aout]") + "[redacted]"
    graph.append(f"[redacted]atrim=duration={length},asetpts=N/SR/TB[bodyaudio]")
    if intro:
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={intro}[lead]")
        graph.append("[lead][bodyaudio]concat=n=2:v=0:a=1,apad[aout]")
    else:
        graph.append("[bodyaudio]apad[aout]")
    return ";".join(graph), intro, total, float(fps)

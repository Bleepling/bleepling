"""Approximate sizes for slide recordings. CRF/CQ has no fixed video bitrate."""
import json
from statistics import median


def reference_rate(cat, rec):
    rates = []
    seen = set()
    for row in cat.rows("SELECT spec FROM job WHERE rec=? AND kind='Ausgabe' AND state='Fertig' ORDER BY id DESC",
                        (rec["id"],)):
        spec = json.loads(row["spec"])
        path = cat.project.root / spec["target"]
        if path in seen:
            continue
        seen.add(path)
        cfg = spec.get("render_settings")
        if not cfg or not spec["video"] or spec.get("post_edit"):
            continue
        cards = {**cfg.get("render_cards",{}), **spec.get("card_override",{})}
        seconds = sum(b-a for a,b in spec.get("spans",[(spec["start"],spec["end"])])) + sum(card["seconds"] for card in cards.values())
        if seconds < 30:
            continue
        try:
            total = path.stat().st_size * 8 / seconds / 1_000_000
        except OSError:
            continue
        bitrate = total - float(cfg["render_audio_bitrate"].rstrip("k")) / 1000
        if bitrate > 0:
            rates.append(bitrate / video_factor(rec["width"],rec["height"],cfg))
        if len(rates)>=5:
            break
    return median(rates) if rates else None


def video_factor(width,height,settings):
    scale = settings.get("render_scale","")
    output_width = int(scale.split()[0]) if scale.startswith(("1280 ", "1920 ")) else width
    pixels = output_width**2 * height / max(1,width)
    preset = {"ultrafast":1.8,"superfast":1.45,"veryfast":1.2,"fast":1.1,"slow":.94,"veryslow":.88}
    return max(.1,pixels/(1920*1080))**.8 * 2**((26-int(settings["render_quality"]))/6) * preset.get(settings["render_preset"],1)


def size_range(seconds, width, height, settings, video=True, reference=None):
    audio = float(settings["render_audio_bitrate"].rstrip("k")) / 1000
    low = high = audio
    if video:
        factor = video_factor(width,height,settings)
        low += (.7*reference if reference else .35) * factor
        high += (1.4*reference if reference else 2.5) * factor
    return (seconds * low * 1.02 / 8, seconds * high * 1.02 / 8)


def size_label(low, high):
    if high >= 1000:
        return f"{low/1000:.2f}–{high/1000:.2f} GB"
    return f"{low:.1f}–{high:.1f} MB" if high-low >= .1 else f"ca. {high:.1f} MB"

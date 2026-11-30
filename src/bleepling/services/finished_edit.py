"""Non-destructive trimming and title cards for a completed local export."""
import json
import subprocess

from bleepling.services.omissions import slice_ranges
from bleepling.services.export_cards import add_cards
from bleepling.services.recordings import probe, stamp
from bleepling.services.render_service import run_render_command
from bleepling.utils.file_io import staged_output


def inspect_movie(path):
    data = subprocess.check_output(["ffprobe","-v","error","-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,pix_fmt:chapter=start_time,end_time:chapter_tags=title",
        "-of","json",str(path)],timeout=20,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    info = json.loads(data)
    return float(info["format"]["duration"]),next(s for s in info["streams"] if s["codec_type"]=="video"),info.get("chapters",[])


def finish_copy(flow, job, source, target, start, end, cards, with_text, progress):
    cat = flow.cat
    spec = json.loads(job["spec"])
    signature = stamp(source)
    duration, video, chapters = inspect_movie(source)
    if not 0 <= start < end <= duration+.001:
        raise ValueError("Bitte Beginn und Ende innerhalb der fertigen Datei wählen.")
    if target.suffix.lower()!=".mp4" or target.exists() or (with_text and target.with_suffix(".txt").exists()):
        raise ValueError("Bitte einen neuen MP4-Dateinamen wählen.")
    old_cards = {**spec.get("render_settings",{}).get("render_cards",{}),**spec.get("card_override",{})}
    old_lead = spec.get("content_offset",old_cards.get("intro",{}).get("seconds",0))
    old_start,old_end = spec["start"],spec["end"]
    # Die Auswahl liegt in der Zeit des fertigen Films. Nach Abzug des Vorspanns lassen sich die ursprünglichen Aufnahmezeiten bestimmen.
    content_spans = slice_ranges(spec.get("spans",[(old_start,old_end)]),start-old_lead,end-old_lead)
    content_start = content_spans[0][0] if content_spans else old_start
    content_end = content_spans[-1][1] if content_spans else content_start
    rec = cat.recording(job["rec"])
    rev = cat.revision(rec)
    def check_text():
        if with_text and (rec["transcript"]!=rev or flow.export_state(job["rec"],spec.get("render_settings"))!=spec["state"]):
            raise ValueError("Der Transkript- oder Prüfstand hat sich geändert. Bitte den Film mit Text aus Schritt 6 ausgeben.")
    check_text()
    length = min(end,duration)-start
    cfg = cat.project.read_settings()
    cmd = ["ffmpeg","-v","error","-nostdin","-y","-progress","pipe:1","-ss",str(start),"-i",str(source)]
    graph = "[0:a:0]asetpts=PTS-STARTPTS,apad[aout]"
    lead = 0
    frame_rate = None
    if cards:
        stamps = {side:stamp(card["path"]) for side,card in cards.items()}
        graph,lead,total,frame_rate = add_cards(cmd,graph,cat.project.root,cards,stamps,source,video,None,length)
    else:
        total = length
    mono = cfg.get("render_channels")=="Mono"
    if mono:
        graph += ";[aout]aresample=ochl=mono[mono]"
    cmd += ["-filter_complex",graph,"-map","[vout]" if cards else "0:V:0","-map","[mono]" if mono else "[aout]"]
    cmd += ["-c:v","libx264","-threads","3","-pix_fmt","yuv420p","-preset",cfg["render_preset"],
                "-crf",str(cfg["render_quality"])]
    cmd += ["-c:a","aac","-b:a",cfg["render_audio_bitrate"],"-movflags","+faststart","-t",str(total),
            "-map_metadata","-1","-map_chapters","-1"]
    offset = lead+max(0,old_lead-start)
    with staged_output(target,text_sidecar=with_text) as pending:
        topics = [(max(start,float(c["start_time"]))-start+lead,min(end,float(c["end_time"]))-start+lead,
                   c.get("tags",{}).get("title","Kapitel")) for c in chapters if float(c["end_time"])>start and float(c["start_time"])<end]
        if topics:
            from bleepling.services.recording_workflow import map_topics
            map_topics(cmd,pending.parent,topics,0)
        run_render_command(cmd+[str(pending)],pending.parent,total,progress,flow.cancel,flow.set_proc,frame_rate=frame_rate)
        flow.check()
        actual = probe(pending)
        if not actual[1] or not actual[3] or abs(actual[0]-total)>.2 or stamp(source)!=signature:
            raise ValueError("Die Prüfung der Schnittkopie ist fehlgeschlagen.")
        if target.exists() or (with_text and target.with_suffix(".txt").exists()):
            raise ValueError("Der gewählte Dateiname ist inzwischen belegt.")
        check_text()
        if with_text:
            pending.with_suffix(".txt").write_text(flow.film_transcript(job["rec"],rev,content_spans,
                cat.marks(job["rec"],rev),offset),encoding="utf8")
    result = dict(spec,target=cat.stored_path(target),export_dir=cat.stored_path(target.parent),start=content_start,
                  end=content_end,spans=content_spans,content_offset=offset,chapter_transcript=with_text,post_edit=True)
    cat.change("INSERT INTO job(kind,rec,spec,state,progress,detail) VALUES('Ausgabe',?,?,'Fertig',100,'Nachschnitt')",
               (job["rec"],json.dumps(result,ensure_ascii=False)))
    return target

"""Seek directly into a recording and pipe a synchronised, redacted preview to VLC."""

import ctypes
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from bleepling.services.image_masks import video_filters, video_origin
from bleepling.services.render_service import aligned_bleep_filter, prepare_filter_command


class CutStream:
    def __init__(self, source, audio, offset, audio_duration, start, end, size, marks, spans=None, cards=None, masks=()):
        length = end - start
        origin = video_origin(source) if masks and size else 0
        audio_pos = start + offset
        silent = audio_duration <= 0 or audio_pos >= audio_duration or audio_pos + length <= 0
        args = ["ffmpeg", "-v", "error", "-nostdin"]
        if size:
            args += ["-ss", str(start), "-i", str(source)]
        audio_index = int(bool(size))
        if silent:
            args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        elif size and source == audio and offset == 0:
            audio_index = 0
        else:
            args += ["-ss", str(max(0, audio_pos)), "-i", str(audio)]
        self.temp = TemporaryDirectory(prefix="bleepling-vorschau-")
        try:
            video_map = "0:V:0"
            if spans or cards:
                # Die Abschnitte vor und nach dem Schnitt getrennt ansteuern. So braucht die Vorschau bei einer Stunde
                # Unterbrechung nur so lange wie bei einer Sekunde.
                args = ["ffmpeg","-v","error","-nostdin"]
                filters, labels = [], []
                length = sum(right-left for left,right in spans)
                for i,(left,right) in enumerate(spans):
                    seconds = right-left
                    pos = left+offset
                    vindex = args.count("-i")
                    if size:
                        args += ["-ss",str(left),"-t",str(seconds),"-i",str(source)]
                        masking = video_filters(masks, left, right, origin)
                        chain = masking + "," if masking else ""
                        filters.append(f"[{vindex}:V:0]{chain}setpts=PTS-STARTPTS[v{i}]")
                        labels.append(f"[v{i}]")
                    index = args.count("-i")
                    if pos>=audio_duration or pos+seconds<=0:
                        args += ["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
                        pos = 0
                    else:
                        args += ["-ss",str(max(0,pos)),"-i",str(audio)]
                    aligned = aligned_bleep_filter(index,pos,left,right,marks,stereo_preview=True)
                    filters.append(aligned.replace("[aligned]",f"[aligned{i}]").replace("[muted]",f"[muted{i}]")
                                   .removesuffix("[aout]")+f",atrim=duration={seconds},asetpts=N/SR/TB[a{i}]")
                    labels.append(f"[a{i}]")
                if spans:
                    filters.append("".join(labels)+f"concat=n={len(spans)}:v={int(bool(size))}:a=1"+
                                   ("[vjoined]" if size else "")+("[bodyaudio]" if cards else "[aout]"))
                if size and spans:
                    filters.append(f"[vjoined]scale={size[0]}:{size[1]},setsar=1[vout]")
                    video_map = "[vout]"
                if cards:
                    path, lead, tail = cards
                    parts = ["[vout][bodyaudio]"] if spans else []
                    for label, seconds in (("lead", lead), ("tail", tail)):
                        if seconds <= 0:
                            continue
                        index = args.count("-i")
                        args += ["-loop","1","-framerate","25","-t",str(seconds),"-i",str(path)]
                        w,h = size
                        filters.append(f"[{index}:v]scale={w}:{h}:force_original_aspect_ratio=decrease:"
                                       f"force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                                       f"setsar=1,format=yuv420p[{label}v]")
                        filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={seconds}[{label}a]")
                        parts.insert(0 if label=="lead" else len(parts), f"[{label}v][{label}a]")
                        length += seconds
                    filters.append("".join(parts)+f"concat=n={len(parts)}:v=1:a=1[joined][aout]")
                    filters.append("[joined]fps=25[withcards]")
                    video_map = "[withcards]"
                graph = ";".join(filters)
            else:
                graph = aligned_bleep_filter(audio_index,0 if silent else audio_pos,start,end,marks,stereo_preview=True)
                if masks and size:
                    masking = video_filters(masks, start, end, origin)
                    if masking:
                        graph += f";[0:V:0]{masking},scale={size[0]}:{size[1]},setsar=1[vout]"
                        video_map = "[vout]"
            args += ["-filter_complex",graph]
            if size:
                w, h = size
                args += [
                    "-map",
                    video_map,
                    *([] if video_map.startswith("[") else ["-vf", f"scale={w}:{h},setsar=1"]),
                    "-c:v",
                    "libx264",
                    "-threads",
                    "3",
                    "-preset",
                    "ultrafast",
                    "-tune",
                    "zerolatency",
                    "-pix_fmt",
                    "yuv420p",
                ]
            args += [
                "-map",
                "[aout]",
                "-c:a",
                "pcm_s16le",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-t",
                str(length),
                "-f",
                "nut",
                "-flush_packets",
                "1",
                "pipe:1",
            ]
            self.proc = subprocess.Popen(
                prepare_filter_command(args, Path(self.temp.name)),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                bufsize=0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except BaseException:
            self.temp.cleanup()
            raise

    def media(self, instance, vlc):
        @vlc.CallbackDecorators.MediaReadCb
        def read(_, buffer, count):
            try:
                data = self.proc.stdout.read(min(count, 65536))
                if data and buffer:
                    ctypes.memmove(buffer, data, len(data))
                return len(data)
            except (OSError, ValueError):
                return -1

        self.read_callback = read
        media = instance.media_new_callbacks(None, read, None, None, None)
        # FFmpeg liefert diesen lokalen Datenstrom schneller als in Echtzeit. Für die Wiedergabe zählen
        # die Zeitstempel beider Spuren, da die Ankunftszeiten der Pakete keinen Sendetakt vorgeben.
        media.add_option(":demux=avformat")
        media.add_option(":clock-synchro=0")
        media.add_option(":clock-jitter=0")
        media.add_option(":file-caching=500")
        return media

    def interrupt(self):
        # Zuerst den blockierten Leseaufruf von VLC freigeben, damit der Player anhalten kann.
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()

    def close(self):
        self.interrupt()
        self.proc.stdout.close()
        self.temp.cleanup()

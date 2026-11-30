"""Direct playback of an already exported file using the local VLC runtime."""
import sys
import tkinter as tk
from tkinter import ttk

from bleepling.services.time_service import format_time_point
from bleepling.utils.window_placement import AnchoredDialog


class OutputPlayer(AnchoredDialog):
    def __init__(self, owner, path, job=None):
        import vlc

        if not path.is_file():
            raise ValueError("Die fertige Datei ist am gespeicherten Ort nicht mehr vorhanden.")
        super().__init__(owner, kind="output_player")
        self.title("Ausgabe abspielen · " + path.name)
        self.geometry("840x540")
        self.vlc = vlc
        self.instance = self.player = self.media = self.timer = None
        self.dragging = False
        self.bind("<Destroy>",self.close_player,add="+")
        self.screen = tk.Frame(self,bg="black")
        self.screen.pack(fill="both",expand=True)
        self.position = ttk.Scale(self,from_=0,to=1000)
        self.position.pack(fill="x")
        self.position.bind("<ButtonPress-1>",self.begin_seek)
        self.position.bind("<B1-Motion>",self.move_seek)
        self.position.bind("<ButtonRelease-1>",self.end_seek)
        row = ttk.Frame(self)
        row.pack(fill="x",padx=6,pady=5)
        self.button = ttk.Button(row,text="Anhalten",command=self.toggle)
        self.button.pack(side="left")
        for jump in (-10,10):
            ttk.Button(row,text=f"{jump:+d} s",command=lambda n=jump:self.seek(n)).pack(side="left",padx=2)
        if job and path.suffix.lower() in (".mkv",".mp4"):
            def edit():
                from bleepling.tabs.finished_edit import edit_finished
                if self.player.is_playing():
                    self.player.set_pause(1)
                try:
                    edit_finished(self,catalogue,job,path,max(0,self.player.get_time())/1000)
                except Exception as exc:
                    from tkinter import messagebox
                    messagebox.showerror("Nachschnitt",str(exc),parent=self)
            catalogue = owner.cat
            ttk.Button(row,text="Nachschnitt / Titelkarten …",command=edit).pack(side="left",padx=6)
        self.time = ttk.Label(row)
        self.time.pack(side="right")
        self.bind("<space>",lambda e:self.toggle())
        self.bind("<Escape>",lambda e:self.destroy())
        try:
            self.instance = vlc.Instance("--no-video-title-show","--quiet")
            self.player = self.instance.media_player_new()
            self.media = self.instance.media_new_path(str(path))
            self.player.set_media(self.media)
            self.update_idletasks()
            window = self.screen.winfo_id()
            if sys.platform == "win32":
                self.player.set_hwnd(window)
            elif sys.platform == "darwin":
                self.player.set_nsobject(window)
            else:
                self.player.set_xwindow(window)
            if self.player.play() == -1:
                raise ValueError("Die Datei konnte nicht abgespielt werden.")
            self.tick()
        except Exception:
            self.destroy()
            raise

    def begin_seek(self,event):
        self.dragging = True
        return self.move_seek(event)

    def move_seek(self,event):
        self.position.set(max(0,min(1000,1000*event.x/max(1,self.position.winfo_width()))))
        return "break"

    def end_seek(self,event):
        self.move_seek(event)
        self.player.set_position(self.position.get()/1000)
        self.dragging = False
        return "break"

    def seek(self,seconds):
        self.player.set_time(max(0,min(self.player.get_length()-1,self.player.get_time()+1000*seconds)))

    def toggle(self):
        if self.player.is_playing():
            self.player.set_pause(1)
        else:
            if self.player.get_state()==self.vlc.State.Ended:
                self.player.stop()
            self.player.play()
        return "break"

    def tick(self):
        state = self.player.get_state()
        length = max(0,self.player.get_length())
        elapsed = length if state==self.vlc.State.Ended else max(0,self.player.get_time())
        if not self.dragging and length:
            self.position.set(1000*elapsed/length)
        self.time.configure(text="Wiedergabefehler" if state==self.vlc.State.Error else
                            f"{format_time_point(elapsed/1000)} / {format_time_point(length/1000)}")
        self.button.configure(text="Anhalten" if self.player.is_playing() else "Abspielen")
        self.timer = self.after(250,self.tick)

    def close_player(self,event):
        if event.widget is self:
            if self.timer:
                self.after_cancel(self.timer)
            if self.player:
                self.player.stop()
                self.player.release()
            if self.media:
                self.media.release()
            if self.instance:
                self.instance.release()

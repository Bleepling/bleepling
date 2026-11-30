"""Place each dialog once, against its owner on the owner's monitor."""
import ctypes
from ctypes import wintypes
import sys
import tkinter as tk


def placement(owner, work, size):
    left, top, right, bottom = work
    x1, y1, x2, y2 = owner
    w, h = min(size[0], right-left), min(size[1], bottom-top)
    gap = 6
    # Das darüberliegende Fenster über dem sichtbaren Teil des zugehörigen Fensters zentrieren.
    # Bei maximierten Fenstern können die Rahmen zum Ändern der Größe über den Arbeitsbereich hinausragen.
    x = (max(left,x1)+min(right,x2)-w)//2
    y = (max(top,y1)+min(bottom,y2)-h)//2
    if x2+gap+w <= right:
        x, y = x2+gap, y1
    elif x1-gap-w >= left:
        x, y = x1-gap-w, y1
    elif y2+gap+h <= bottom:
        y = y2+gap
    elif y1-gap-h >= top:
        y = y1-gap-h
    return max(left,min(x,right-w)), max(top,min(y,bottom-h)), w, h


def place_windows(dialog, owner, saved=None):
    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size",wintypes.DWORD),("monitor",wintypes.RECT),
                    ("work",wintypes.RECT),("flags",wintypes.DWORD)]

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetAncestor.argtypes = [wintypes.HWND,wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    user.MonitorFromWindow.argtypes = [wintypes.HWND,wintypes.DWORD]
    user.MonitorFromWindow.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
    user.GetWindowRect.argtypes = [wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    user.SetWindowPos.argtypes = [wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,
                                  ctypes.c_int,ctypes.c_int,wintypes.UINT]
    parent = user.GetAncestor(owner.winfo_id(),2)
    child = user.GetAncestor(dialog.winfo_id(),2)
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    frame, anchor = wintypes.RECT(), wintypes.RECT()
    monitor = user.MonitorFromWindow(parent,2)
    if saved:
        user.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
        user.MonitorFromRect.restype = wintypes.HANDLE
        x,y,w,h = saved
        previous = wintypes.RECT(x,y,x+w,y+h)
        monitor = user.MonitorFromRect(ctypes.byref(previous),0) or monitor
    if not (user.GetMonitorInfoW(monitor,ctypes.byref(info))
            and user.GetWindowRect(parent,ctypes.byref(anchor)) and user.GetWindowRect(child,ctypes.byref(frame))):
        return False
    def bounds(r):
        return r.left,r.top,r.right,r.bottom
    rect = placement(bounds(anchor),bounds(info.work),(frame.right-frame.left,frame.bottom-frame.top))
    if saved:
        rect = fit(saved,bounds(info.work))
    if rect[2] < frame.right-frame.left or rect[3] < frame.bottom-frame.top:
        # Tk gibt die Mindestgröße der Innenfläche an. Auf den Monitor muss das Fenster samt Rahmen passen.
        min_w, min_h = dialog.minsize()
        border_w = frame.right-frame.left-dialog.winfo_width()
        border_h = frame.bottom-frame.top-dialog.winfo_height()
        dialog.minsize(min(min_w,max(1,rect[2]-border_w)), min(min_h,max(1,rect[3]-border_h)))
    return user.SetWindowPos(child,None,*rect,0x0014)  # Fensteraktivierung und Stapelreihenfolge beibehalten.


def fit(rect, work):
    x,y,w,h = rect
    l,t,r,b = work
    w,h = min(w,r-l),min(h,b-t)
    return max(l,min(x,r-w)), max(t,min(y,b-h)), w,h


def current_rect(window):
    if sys.platform == "win32":
        user = ctypes.windll.user32
        user.GetAncestor.argtypes = [wintypes.HWND,wintypes.UINT]
        user.GetAncestor.restype = wintypes.HWND
        user.GetWindowRect.argtypes = [wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        r = wintypes.RECT()
        if user.GetWindowRect(user.GetAncestor(window.winfo_id(),2),ctypes.byref(r)):
            return [r.left,r.top,r.right-r.left,r.bottom-r.top]
    return [window.winfo_rootx(),window.winfo_rooty(),window.winfo_width(),window.winfo_height()]


def remember_window(window, owner, kind):
    prefs = getattr(window._root(),"view_settings",None)
    key = "window:"+kind
    saved = prefs.values.get(key,{}) if prefs else {}
    rect = saved.get("rect") if isinstance(saved,dict) else None
    if not (isinstance(rect,list) and len(rect)==4 and all(type(n) is int for n in rect)
            and rect[2]>0 and rect[3]>0):
        rect = None
    last = {}
    ready = False

    def capture(event=None):
        if ready and (event is None or event.widget is window):
            state = window.state()
            if state == "normal":
                last.update(rect=current_rect(window),maximized=False)
            elif state == "zoomed":
                last["maximized"] = True

    def place():
        nonlocal ready
        if owner is not window or rect:
            if sys.platform != "win32" or not place_windows(window,owner,rect):
                x,y = owner.winfo_rootx(),owner.winfo_rooty()
                left,top = owner.winfo_vrootx(),owner.winfo_vrooty()
                work = (left,top,left+owner.winfo_vrootwidth(),top+owner.winfo_vrootheight())
                position = fit(rect,work) if rect else placement(
                    (x,y,x+owner.winfo_width(),y+owner.winfo_height()),work,
                    (window.winfo_width(),window.winfo_height()))
                px,py,w,h = position
                window.geometry(f"{w}x{h}+{px}+{py}")
        ready = True
        capture()
        if rect and saved.get("maximized") and sys.platform == "win32":
            window.state("zoomed")

    def mapped(event):
        if event.widget is window:
            window.unbind("<Map>",binding)
            window.after_idle(place)
    binding = window.bind("<Map>",mapped,add="+")
    if prefs:
        window.bind("<Configure>",capture,add="+")
        def closed(event):
            if event.widget is window and "rect" in last:
                prefs.put(key,last.copy())
        window.bind("<Destroy>",closed,add="+")


class AnchoredDialog(tk.Toplevel):
    def __init__(self, master, *, kind=None):
        super().__init__(master)
        owner = master.winfo_toplevel()
        self.transient(owner)
        remember_window(self,owner,kind or type(self).__name__)

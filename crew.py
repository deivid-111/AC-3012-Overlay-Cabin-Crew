import json
import os
import queue
import ssl
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

APP_NAME = "AC 3012 Cabin Crew"
SERVER = os.environ.get("ACO_SERVER", "https://dashboard.aircanadaptfs.com").rstrip("/")
IS_WIN = sys.platform.startswith("win")

if IS_WIN:
    import ctypes
    import ctypes.wintypes
    user32 = ctypes.windll.user32
    user32.GetWindow.restype = ctypes.wintypes.HWND
    user32.GetWindow.argtypes = [ctypes.wintypes.HWND, ctypes.c_uint]
    user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

BG = "#16181d"
CARD = "#1f2229"
TEXT = "#f2f2f2"
MUTED = "#9aa0aa"
DIM = "#5b606a"
RED = "#d22630"
RED_DARK = "#a51d26"
BTN = "#2c3038"
BTN_HOVER = "#3a3f49"
GREEN = "#3fb37f"
GOLD = "#e0b07a"
WHITE = "#f2f2f2"


hotkey_state = {"count": 0, "failed": False}


def parse_iso(value):
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def hhmm(value):
    d = parse_iso(value)
    return d.strftime("%H:%M") if d else ""


def ago(value):
    d = parse_iso(value)
    if not d:
        return ""
    mins = int((datetime.now(timezone.utc) - d).total_seconds() // 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return str(mins) + " min ago"
    return str(mins // 60) + " h ago"


def make_ssl_context():
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


SSL_CONTEXT = make_ssl_context()


def config_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "AC3012CrewOverlay")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "config.json")


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except Exception:
        pass


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def api(key, method, path, body=None, timeout=15):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(SERVER + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("User-Agent", "AC3012CrewOverlay/1.0")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as r:
            raw = r.read().decode("utf-8", "replace") or "{}"
    except urllib.error.HTTPError as e:
        if e.code in (502, 503, 504, 520, 521, 522, 523, 524, 530):
            message = "The dashboard is offline right now. Try again in a minute."
        else:
            message = "Something went wrong (" + str(e.code) + ")"
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail")
            if isinstance(detail, str) and detail:
                message = detail
        except Exception:
            pass
        raise ApiError(e.code, message)
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, ssl.SSLError):
            raise ApiError(0, "Secure connection failed: " + str(getattr(reason, "reason", "") or reason))
        raise ApiError(0, "Can't reach the dashboard: " + str(reason))
    except TimeoutError:
        raise ApiError(0, "The dashboard took too long to answer. Try again.")
    except Exception as e:
        raise ApiError(0, "Can't reach the dashboard: " + str(e))
    try:
        data = json.loads(raw)
    except Exception:
        raise ApiError(0, "The dashboard isn't updated for the overlay yet.")
    return data if isinstance(data, dict) else {}


def hotkey_loop():
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x41):
        poll_hotkey()
        return
    msg = ctypes.wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        if msg.message == WM_HOTKEY:
            hotkey_state["count"] += 1


def poll_hotkey():
    VK_CONTROL = 0x11
    VK_SHIFT = 0x10
    VK_A = 0x41
    held = False
    while True:
        down = (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000 and user32.GetAsyncKeyState(VK_SHIFT) & 0x8000
                and user32.GetAsyncKeyState(VK_A) & 0x8000)
        if down and not held:
            hotkey_state["count"] += 1
        held = bool(down)
        time.sleep(0.03)


def already_running():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Local\\AC3012CrewOverlaySingleInstance")
    globals()["_instance_mutex"] = handle
    return ctypes.get_last_error() == 183


def show_running_window():
    h = user32.FindWindowW(None, APP_NAME)
    if h:
        user32.ShowWindow(h, 5)
        user32.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)


class Overlay:
    def __init__(self):
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG)
        self.root.geometry("+%d+%d" % self.start_position())
        self.results = queue.Queue()
        self.visible = True
        self.seen_hotkeys = 0
        self.drag_x = 0
        self.drag_y = 0
        self.view = None
        self.outer = None
        self.message = ""
        self.message_bad = False
        self.busy = False
        self.hotkey_busy = False
        self.noactivate = None
        self.event = None
        self.query = ""
        self.search_job = None
        self.search_seq = 0
        self.results_frame = None
        self.last_results = None
        if self.cfg.get("key"):
            self.show_loading()
            self.load_me()
        else:
            self.show_key()
        self.root.after(50, self.poll)
        self.root.after(1500, self.keep_on_top)

    def start_position(self):
        try:
            x = int(self.cfg.get("x", 40))
            y = int(self.cfg.get("y", 120))
        except (TypeError, ValueError):
            x, y = 40, 120
        if IS_WIN:
            left = user32.GetSystemMetrics(76)
            top = user32.GetSystemMetrics(77)
            width = user32.GetSystemMetrics(78)
            height = user32.GetSystemMetrics(79)
        else:
            left, top = 0, 0
            width = self.root.winfo_screenwidth()
            height = self.root.winfo_screenheight()
        if width <= 0 or height <= 0:
            return x, y
        if x < left or x > left + width - 120 or y < top or y > top + height - 60:
            return left + 40, top + 120
        return x, y

    def run_bg(self, fn, done):
        def work():
            try:
                result = fn()
                self.results.put((done, result, None))
            except ApiError as e:
                self.results.put((done, None, e))
            except Exception as e:
                self.results.put((done, None, ApiError(0, "Something went wrong: " + str(e))))
        threading.Thread(target=work, daemon=True).start()

    def key(self):
        return self.cfg.get("key", "")

    def call(self, method, path, body=None, timeout=15):
        key = self.key()
        return lambda: api(key, method, path, body, timeout)

    def handle_auth(self, err):
        if err and err.status == 401:
            self.cfg.pop("key", None)
            save_config(self.cfg)
            self.show_key(err.message)
            return True
        return False

    def frame(self):
        if self.outer is not None:
            self.outer.destroy()
        pad = (12, 10)
        self.outer = tk.Frame(self.root, bg=BG, padx=pad[0], pady=pad[1])
        self.outer.pack(fill="both", expand=True)
        return self.outer

    def header(self, parent, title, sub=None, links=()):
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x")
        t = tk.Label(head, text=title, fg=TEXT, bg=BG, font=("Segoe UI Semibold", 13))
        t.pack(side="left")
        drag = [head, t]
        if sub:
            s = tk.Label(head, text=sub, fg=MUTED, bg=BG, font=("Segoe UI", 10))
            s.pack(side="left", padx=(8, 0), pady=(3, 0))
            drag.append(s)
        self.make_link(head, "X", self.quit).pack(side="right")
        for text, cmd in reversed(links):
            self.make_link(head, text, cmd).pack(side="right", padx=(0, 6))
        for w in drag:
            w.bind("<ButtonPress-1>", self.start_drag)
            w.bind("<B1-Motion>", self.do_drag)
            w.bind("<ButtonRelease-1>", self.end_drag)
            w.configure(cursor="fleur")
        return head

    def make_link(self, parent, text, command):
        l = tk.Label(parent, text=text, fg=MUTED, bg=BG, font=("Segoe UI Semibold", 9), cursor="hand2", padx=3)
        l.bind("<Button-1>", lambda e: command())
        l.bind("<Enter>", lambda e: l.configure(fg=RED))
        l.bind("<Leave>", lambda e: l.configure(fg=MUTED))
        return l

    def make_button(self, parent, text, command, color=BTN, hover=BTN_HOVER, enabled=True):
        b = tk.Label(parent, text=text, fg=TEXT if enabled else DIM, bg=color, font=("Segoe UI", 9),
                     padx=10, pady=5, cursor="hand2" if enabled else "arrow")
        b.base_color = color
        b.enabled = enabled
        if enabled:
            b.bind("<Button-1>", lambda e: command())
            b.bind("<Enter>", lambda e: b.configure(bg=hover if b.base_color == color else b.base_color))
            b.bind("<Leave>", lambda e: b.configure(bg=b.base_color))
        return b

    def message_label(self, parent):
        self.msg_label = tk.Label(parent, text="", fg=MUTED, bg=BG, font=("Segoe UI", 9),
                                  anchor="w", justify="left", wraplength=300)
        self.msg_label.pack(fill="x", pady=(6, 0))
        self.show_message()

    def show_message(self):
        if getattr(self, "msg_label", None) is None or not self.msg_label.winfo_exists():
            return
        self.msg_label.configure(text=self.message, fg=RED if self.message_bad else MUTED)
        if self.message:
            self.msg_label.pack(fill="x", pady=(6, 0))
        else:
            self.msg_label.pack_forget()

    def set_message(self, text, bad=False):
        self.message = text or ""
        self.message_bad = bad
        self.show_message()

    def show_loading(self):
        self.view = "loading"
        outer = self.frame()
        self.header(outer, "Cabin crew")
        tk.Label(outer, text="Loading", fg=MUTED, bg=BG, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(8, 0))
        self.after_build(False)

    def show_key(self, error=""):
        self.view = "key"
        outer = self.frame()
        self.header(outer, "Cabin crew")
        tk.Label(outer, text="Paste your overlay key", fg=TEXT, bg=BG, font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x", pady=(8, 0))
        tk.Label(outer, text="Make one in the staff dashboard under Settings.", fg=MUTED, bg=BG,
                 font=("Segoe UI", 9), anchor="w", justify="left", wraplength=300).pack(fill="x", pady=(2, 8))
        row = tk.Frame(outer, bg=BG)
        row.pack(fill="x")
        self.key_entry = tk.Entry(row, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Consolas", 10),
                                  width=30, highlightthickness=1, highlightbackground=BTN, highlightcolor=RED)
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.key_entry.bind("<Return>", lambda e: self.save_key())
        self.make_button(row, "Paste", self.paste_key).pack(side="left", padx=(6, 0))
        bottom = tk.Frame(outer, bg=BG)
        bottom.pack(fill="x", pady=(8, 0))
        self.make_button(bottom, "Save", self.save_key, color=RED, hover=RED_DARK).pack(side="right")
        self.message = error
        self.message_bad = bool(error)
        self.message_label(outer)
        self.after_build(False)
        self.root.after(100, self.focus_key)

    def focus_key(self):
        try:
            self.root.focus_force()
            self.key_entry.focus_set()
        except Exception:
            pass

    def paste_key(self):
        try:
            text = self.root.clipboard_get().strip()
        except Exception:
            text = ""
        self.key_entry.delete(0, "end")
        self.key_entry.insert(0, text)

    def save_key(self):
        key = self.key_entry.get().strip()
        if not key:
            self.set_message("Paste your key first.", True)
            return
        self.cfg["key"] = key
        save_config(self.cfg)
        self.set_message("Checking your key")
        self.load_me()

    def load_me(self):
        self.run_bg(self.call("GET", "/api/overlay/me"), self.me_loaded)

    def me_loaded(self, data, err):
        if err:
            if self.handle_auth(err):
                return
            if self.view == "loading" or self.view == "key":
                self.show_retry(err.message)
            else:
                self.set_message(err.message, True)
            return
        self.username = data.get("username", "")
        self.event = data.get("event") or None
        self.show_crew()

    def show_retry(self, error):
        self.view = "retry"
        outer = self.frame()
        self.header(outer, "Cabin crew")
        self.message = error
        self.message_bad = True
        self.message_label(outer)
        bottom = tk.Frame(outer, bg=BG)
        bottom.pack(fill="x", pady=(8, 0))
        self.make_button(bottom, "Try again", self.retry, color=RED, hover=RED_DARK).pack(side="right")
        self.make_button(bottom, "Change key", self.change_key).pack(side="right", padx=(0, 6))
        self.after_build(True)

    def retry(self):
        self.show_loading()
        self.load_me()

    def change_key(self):
        self.cfg.pop("key", None)
        save_config(self.cfg)
        self.show_key()

    def dep(self):
        ids = [d.get("id") for d in (self.event or {}).get("deps", [])]
        saved = self.cfg.get("dep")
        if saved in ids:
            return saved
        return (self.event or {}).get("default_dep") or (ids[0] if ids else "")

    def set_dep(self, dep):
        if dep == self.dep():
            return
        self.cfg["dep"] = dep
        save_config(self.cfg)
        self.show_crew()
        self.run_search()

    def section(self, parent, text):
        tk.Label(parent, text=text.upper(), fg=MUTED, bg=BG, font=("Segoe UI Semibold", 8), anchor="w").pack(fill="x", pady=(12, 4))

    def dep_switch(self, parent):
        self.section(parent, "Departure")
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x")
        cur = self.dep()
        deps = (self.event or {}).get("deps", [])
        for i, d in enumerate(deps):
            on = d.get("id") == cur
            b = self.make_button(row, d.get("departs", ""), lambda x=d.get("id"): self.set_dep(x), color=WHITE if on else BTN,
                                 hover=WHITE if on else BTN_HOVER)
            if on:
                b.configure(fg=BG, font=("Segoe UI Semibold", 9))
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 2, 0))
            row.columnconfigure(i, weight=1, uniform="d")

    def show_crew(self):
        self.view = "crew"
        ev = self.event or {}
        outer = self.frame()
        self.header(outer, ev.get("number") or "Air Canada", (ev.get("from", "") + " to " + ev.get("to", "")) if ev.get("from") else None)
        if not ev.get("deps"):
            tk.Label(outer, text="There is no event flight right now.", fg=MUTED, bg=BG, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(8, 0))
            self.after_build(False)
            return
        self.dep_switch(outer)
        self.section(outer, "Check a passenger")
        self.search_entry = tk.Entry(outer, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Consolas", 10),
                                     width=34, highlightthickness=1, highlightbackground=BTN, highlightcolor=RED)
        self.search_entry.pack(fill="x", ipady=5)
        self.search_entry.insert(0, getattr(self, "query", ""))
        self.search_entry.bind("<KeyRelease>", self.search_typed)
        self.results_frame = tk.Frame(outer, bg=BG)
        self.results_frame.pack(fill="x")
        self.message = ""
        self.message_label(outer)
        bottom = tk.Frame(outer, bg=BG)
        bottom.pack(fill="x", pady=(8, 0))
        hint = "Hotkey busy, close with X" if self.hotkey_busy else "Ctrl+Shift+A to hide or show"
        tk.Label(bottom, text=hint, fg=RED if self.hotkey_busy else MUTED, bg=BG, font=("Segoe UI", 8)).pack(side="left")
        self.make_link(bottom, "Change key", self.change_key).pack(side="right")
        self.draw_results()
        self.after_build(False)
        self.root.after(100, self.focus_search)

    def focus_search(self):
        try:
            self.root.focus_force()
            self.search_entry.focus_set()
            self.search_entry.icursor("end")
        except Exception:
            pass

    def search_typed(self, event=None):
        self.query = self.search_entry.get().strip()
        if self.search_job is not None:
            self.root.after_cancel(self.search_job)
        self.search_job = self.root.after(300, self.run_search)

    def run_search(self):
        self.search_job = None
        q = getattr(self, "query", "")
        self.search_seq += 1
        if len(q) < 2:
            self.last_results = None
            self.draw_results()
            return
        seq = self.search_seq
        path = "/api/overlay/event/search?q=" + urllib.parse.quote(q) + "&dep=" + urllib.parse.quote(self.dep())
        self.run_bg(self.call("GET", path, timeout=10), lambda d, e, s=seq: self.search_done(d, e, s))

    def search_done(self, data, err, seq):
        if seq != self.search_seq:
            return
        if err:
            if self.handle_auth(err):
                return
            self.set_message(err.message, True)
            return
        self.set_message("")
        self.last_results = data.get("results") or []
        self.draw_results()

    def result_card(self, parent, color, title, tag, lines):
        card = tk.Frame(parent, bg=color)
        card.pack(fill="x", pady=(6, 0))
        body = tk.Frame(card, bg=CARD, padx=10, pady=6)
        body.pack(fill="x", padx=(3, 0))
        top = tk.Frame(body, bg=CARD)
        top.pack(fill="x")
        tk.Label(top, text=title, fg=TEXT, bg=CARD, font=("Segoe UI Semibold", 10)).pack(side="left")
        if tag:
            tk.Label(top, text=tag, fg=MUTED, bg=BTN, font=("Segoe UI", 7), padx=4).pack(side="left", padx=(6, 0))
        for line in lines:
            tk.Label(body, text=line, fg=MUTED, bg=CARD, font=("Segoe UI", 9), anchor="w", justify="left").pack(fill="x")
        return body

    def draw_results(self):
        f = self.results_frame
        if f is None or not f.winfo_exists():
            return
        for w in f.winfo_children():
            w.destroy()
        res = self.last_results
        if res is None:
            self.after_build(False)
            return
        if not res:
            self.result_card(f, RED, "Not booked", None, ["No booking for this Roblox or Discord name."])
        for r in res:
            joined = bool(r.get("joined"))
            sig = r.get("cabin") == "signature"
            color = GREEN if joined else (GOLD if sig else BTN)
            if r.get("matched") == "discord":
                title, tag, other = r.get("discord_name"), "Discord", "Roblox: " + str(r.get("roblox") or "")
            else:
                title, tag, other = r.get("roblox"), "Roblox", "Discord: " + str(r.get("discord_name") or "")
            cabin = r.get("cabin_name") or ""
            if r.get("seat"):
                cabin += ", seat " + r.get("seat")
            cabin += ", Group " + str(r.get("group") or "")
            lines = [other, cabin]
            if r.get("other_dep"):
                lines.append("Booked on the " + str(r.get("departs") or "") + " departure")
            if joined:
                lines.append("Joined" + (", marked by " + r.get("joined_by") if r.get("joined_by") else ""))
            else:
                lines.append("Ref " + str(r.get("ref") or ""))
            body = self.result_card(f, color, title, tag, lines)
            btns = tk.Frame(body, bg=CARD)
            btns.pack(fill="x", pady=(4, 0))
            if joined:
                self.make_link(btns, "Undo", lambda ref=r.get("ref"): self.mark(ref, False)).pack(side="left")
            else:
                self.make_button(btns, "Mark joined", lambda ref=r.get("ref"): self.mark(ref, True), color=RED, hover=RED_DARK).pack(side="left")
        self.after_build(False)

    def mark(self, ref, joined):
        if self.busy:
            return
        self.busy = True
        self.run_bg(self.call("POST", "/api/overlay/event/checkin/" + urllib.parse.quote(str(ref)), {"joined": joined}, timeout=15), self.mark_done)

    def mark_done(self, data, err):
        self.busy = False
        if err:
            if self.handle_auth(err):
                return
            self.set_message(err.message, True)
            return
        self.run_search()

    def start_drag(self, event):
        self.drag_x = event.x_root - self.root.winfo_x()
        self.drag_y = event.y_root - self.root.winfo_y()

    def do_drag(self, event):
        x = event.x_root - self.drag_x
        y = event.y_root - self.drag_y
        if x == self.root.winfo_x() and y == self.root.winfo_y():
            return
        self.root.geometry("+%d+%d" % (x, y))

    def end_drag(self, event):
        self.cfg["x"] = self.root.winfo_x()
        self.cfg["y"] = self.root.winfo_y()
        save_config(self.cfg)

    def hwnd(self):
        return user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()

    def after_build(self, noactivate):
        self.root.update_idletasks()
        self.apply_window_style(noactivate)

    def apply_window_style(self, noactivate=None):
        if noactivate is None:
            noactivate = bool(self.noactivate)
        self.noactivate = noactivate
        if not IS_WIN:
            self.root.lift()
            return
        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        h = self.hwnd()
        style = user32.GetWindowLongW(h, GWL_EXSTYLE) | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        if noactivate:
            style |= WS_EX_NOACTIVATE
        else:
            style &= ~WS_EX_NOACTIVATE
        user32.SetWindowLongW(h, GWL_EXSTYLE, style)
        self.force_top()

    def covered(self):
        h = self.hwnd()
        above = user32.GetWindow(h, 3)
        steps = 0
        while above and steps < 64:
            if user32.IsWindowVisible(above):
                return True
            above = user32.GetWindow(above, 3)
            steps += 1
        return False

    def force_top(self):
        if IS_WIN:
            HWND_TOPMOST = -1
            flags = 0x0001 | 0x0002 | 0x0010
            user32.SetWindowPos(self.hwnd(), HWND_TOPMOST, 0, 0, 0, 0, flags)
        else:
            self.root.lift()

    def keep_on_top(self):
        if self.visible:
            try:
                if not IS_WIN or self.covered():
                    self.force_top()
            except Exception:
                pass
        self.root.after(1500, self.keep_on_top)

    def toggle(self):
        if self.visible:
            self.root.withdraw()
            self.visible = False
        else:
            self.root.deiconify()
            self.root.update_idletasks()
            self.apply_window_style()
            self.visible = True

    def poll(self):
        if hotkey_state["failed"]:
            hotkey_state["failed"] = False
            self.hotkey_busy = True
            if self.view == "crew":
                self.show_crew()
        if hotkey_state["count"] != self.seen_hotkeys:
            self.seen_hotkeys = hotkey_state["count"]
            self.toggle()
        while True:
            try:
                done, result, err = self.results.get_nowait()
            except queue.Empty:
                break
            try:
                done(result, err)
            except Exception:
                pass
        self.root.after(50, self.poll)

    def quit(self):
        try:
            self.cfg["x"] = self.root.winfo_x()
            self.cfg["y"] = self.root.winfo_y()
            save_config(self.cfg)
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if IS_WIN:
        if already_running():
            show_running_window()
            sys.exit(0)
        threading.Thread(target=hotkey_loop, daemon=True).start()
    Overlay().run()

"""Claude Lights - always-on-top traffic-light panel for Claude Code sessions.

Claude Code hooks append the raw event JSON (one line each) to
~/.claude/lights/events.log via a plain `cat >>` (see install.py).  This panel
tails that log twice a second, runs the per-session state machine, and draws
one LED per live session:

  green          working   (Claude is mid-turn)
  green pulsing  finishing (wrap-up called, final message streaming)
  yellow         bg work   (turn ended, subagent / background command alive)
  red            your turn (stopped, waiting for you)
  red blinking   PERMISSION (blocked on a permission prompt)
  grey           stale     (no events for a long time)

Controls: drag header to move; sun/moon button flips the theme; click a
column header to sort (again to flip); right-click header for menu (theme, sort, beep,
reset position, quit); right-click a row to forget that session;
double-click a row to bring the Claude app to the front.
"""
import ctypes, json, os, re, time
import tkinter as tk

TASK_ID_RE = re.compile(r"<task-id>([^<]+)</task-id>")

ROOT = os.path.join(os.path.expanduser("~"), ".claude", "lights")
EVENTS = os.path.join(ROOT, "events.log")
SNAP = os.path.join(ROOT, "state.json")
CFG = os.path.join(ROOT, "panel.json")

TICK_MS = 500
STALE_BUSY = 20 * 60        # busy/finishing/background with no event -> stale
STALE_WAIT = 4 * 3600       # waiting/permission untouched -> stale
DROP_AFTER = 12 * 3600      # stale this long -> forgotten
BG_TTL = 30 * 60            # background command assumed finished after this
ROTATE_AT = 4 * 1024 * 1024
BG_TOOLS = {"Bash", "PowerShell"}

# Transcripts: ~/.claude/projects/<project>/<session_id>.jsonl. They give the
# sidebar title, model and context size, and let idle sessions that have not
# fired a hook since the panel started still show up.
PROJECTS = os.path.join(os.path.expanduser("~"), ".claude", "projects")
BOOT_WINDOW = 4 * 3600      # transcripts touched within this long count as live
SCAN_EVERY = 10             # seconds between transcript scans
RECENT = 90                 # transcript written < this many s ago -> "working"
CTX_WINDOW = 1_000_000      # Claude 5 family context window

# Theme colours: light / dark
THEMES = {
    "dark": dict(bg="#0a0e1a", card="#121826", border="#202b3f", text="#f1f5f9", muted="#94a3b8"),
    "light": dict(bg="#f5f8fc", card="#ffffff", border="#e2ebf4", text="#1a253c", muted="#5a6e85"),
}
LED = {
    "busy": ("#22c55e", "working"),
    "finishing": ("#22c55e", "finishing"),
    "background": ("#eab308", "bg work"),
    "waiting": ("#ef4444", "your turn"),
    "permission": ("#ef4444", "PERMISSION"),
    "stale": ("#475569", "stale"),
}
DIM = {"#22c55e": "#14532d", "#eab308": "#713f12", "#ef4444": "#7f1d1d"}


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def fmt_age(sec):
    sec = int(max(0, sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    return f"{sec // 3600}h{(sec % 3600) // 60:02d}"


BG_START_RE = re.compile(r'"backgroundTaskId":"([^"]+)"')
USAGE_RE = re.compile(r'"usage":\{"input_tokens":(\d+),"cache_creation_input_tokens":(\d+),'
                      r'"cache_read_input_tokens":(\d+)')
MODEL_RE = re.compile(r'"requestedModel":"([^"]+)"')


def parse_transcript(rec, data):
    """Feed newly appended transcript bytes into rec (title, ctx, model, bg tasks).

    Regex only: transcript lines can be megabytes (embedded screenshots), and
    json.loads on every line is what made the old tail read too slow to cover
    the whole file."""
    for ln in data.split("\n"):
        if not ln.startswith("{"):
            continue
        if "<task-id>" in ln:
            for m in TASK_ID_RE.finditer(ln):
                rec["finished"][m.group(1)] = 1
        m = BG_START_RE.search(ln)
        if m:
            rec["started"][m.group(1)] = 1
        if '"type":"custom-title"' in ln:
            try:
                t = json.loads(ln).get("customTitle")
                if t:
                    rec["title"] = t
            except Exception:
                pass
        elif '"type":"assistant"' in ln:
            m = USAGE_RE.search(ln)
            if m:
                rec["ctx"] = int(m.group(1)) + int(m.group(2)) + int(m.group(3))
                mm = MODEL_RE.search(ln)
                if mm:
                    rec["model"] = mm.group(1)


def read_transcript(path, rec):
    """Read whatever was appended since rec['off']; whole-line safe."""
    size = os.path.getsize(path)
    if size < rec.get("off", 0):            # rewritten: start over
        rec.update(off=0, started={}, finished={})
    if size == rec.get("off", 0):
        return False
    with open(path, "rb") as f:
        f.seek(rec.get("off", 0))
        chunk = f.read(size - rec.get("off", 0))
    cut = chunk.rfind(b"\n") + 1          # leave a partial last line for next time
    if cut == 0:
        return False
    parse_transcript(rec, chunk[:cut].decode("utf-8", "replace"))
    rec["off"] = rec.get("off", 0) + cut
    return True


def focus_claude():
    """Best effort: bring the first visible top-level window titled *Claude* forward."""
    try:
        u = ctypes.windll.user32
        found = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, buf, n + 1)
                    t = buf.value
                    if "Claude" in t and "Claude Lights" not in t:
                        found.append(hwnd)
            return True

        u.EnumWindows(EnumProc(cb), 0)
        if found:
            h = found[0]
            if u.IsIconic(h):
                u.ShowWindow(h, 9)
            u.SetForegroundWindow(h)
    except Exception:
        pass


# ---------------------------------------------------------------- state machine
class Tracker:
    def __init__(self, cfg):
        snap = load_json(SNAP, {})
        self.sessions = snap.get("sessions", {})
        self.offset = snap.get("offset", 0)
        self.buf = b""
        self.dirty = False
        self.cfg = cfg                      # cfg["ignored"]: sid -> transcript mtime when forgotten
        self.tx = snap.get("transcripts", {})   # path -> {off, started, finished, title, ctx, model}
        self.last_scan = 0

    def scan(self, now):
        """Merge transcript info; create entries for idle sessions hooks have not seen."""
        if now - self.last_scan < SCAN_EVERY:
            return
        self.last_scan = now
        ignored = self.cfg.setdefault("ignored", {})
        try:
            paths = [os.path.join(d, f) for d in (os.path.join(PROJECTS, p) for p in os.listdir(PROJECTS))
                     if os.path.isdir(d) for f in os.listdir(d) if f.endswith(".jsonl")]
        except OSError:
            return
        for path in paths:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if now - mtime > BOOT_WINDOW:
                continue
            sid = os.path.basename(path)[:-6]
            if ignored.get(sid) == mtime:
                continue
            s = self.sessions.get(sid)
            if s is None:
                s = self.sessions[sid] = {"sid": sid, "started": mtime, "state": "waiting",
                                          "changed": mtime, "bg": [], "hooked": False}
                self.dirty = True
            if not s.get("hooked"):          # no hook events yet: infer from transcript activity
                st = "busy" if now - mtime < RECENT else "waiting"
                if s["state"] != st:
                    s["state"], s["changed"] = st, (now if st == "busy" else mtime)
                    self.dirty = True
                s["updated"] = mtime
            rec = self.tx.setdefault(path, {"off": 0, "started": {}, "finished": {}})
            try:
                changed = read_transcript(path, rec)
            except OSError:
                continue
            if changed:
                if rec.get("title"):
                    s["label"] = rec["title"]
                if "ctx" in rec:
                    s["ctx"], s["model"] = rec["ctx"], rec.get("model")
                self.dirty = True
            if not rec["off"]:
                continue
            # Background commands: the transcript is the single source of truth
            # (it records both the launch and the completion notice). Hook
            # guesses only bridge the seconds until the next scan. Subagents
            # have no transcript marker, so they stay hook-tracked.
            agents = [b for b in s.get("bg", []) if b.get("kind") == "agent"]
            tasks = [{"kind": "bash", "ts": mtime, "id": tid}
                     for tid in rec["started"] if tid not in rec["finished"]]
            if s.get("bg") != agents + tasks:
                s["bg"] = agents + tasks
                self.dirty = True
            if s["state"] in ("waiting", "background"):
                st = "background" if s["bg"] else "waiting"
                if s["state"] != st:
                    s["state"], s["changed"] = st, now
                    self.dirty = True

    def poll(self, now):
        self.scan(now)
        try:
            size = os.path.getsize(EVENTS)
        except OSError:
            return
        if size < self.offset:            # log was rotated/truncated
            self.offset, self.buf = 0, b""
        if size > self.offset:
            with open(EVENTS, "rb") as f:
                f.seek(self.offset)
                chunk = f.read()
            self.offset += len(chunk)
            data = self.buf + chunk
            lines = data.split(b"\n")
            self.buf = lines.pop()        # partial last line, if any
            for ln in lines:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    self.apply(json.loads(ln.decode("utf-8", "replace")), now)
                except Exception:
                    pass
            self.dirty = True
        if size > ROTATE_AT and not self.buf:
            self.rotate()
        if self.dirty:
            save_json(SNAP, {"offset": self.offset, "sessions": self.sessions, "transcripts": self.tx})
            self.dirty = False

    def rotate(self):
        try:
            with open(EVENTS, "r+b") as f:
                f.truncate(0)
            self.offset = 0
            self.dirty = True
        except OSError:
            pass                           # an appender had it open; retry next tick

    def _set(self, s, state, now):
        if s.get("state") != state:
            s["state"], s["changed"] = state, now

    def apply(self, ev, now):
        sid = str(ev.get("session_id") or "unknown")[:64]
        name = ev.get("hook_event_name") or ""
        if name == "SessionEnd":
            self.sessions.pop(sid, None)
            return
        s = self.sessions.setdefault(sid, {"sid": sid, "started": now, "state": "waiting",
                                           "changed": now, "bg": []})
        s["hooked"] = True                # hooks drive state from here on
        cwd = ev.get("cwd")
        if cwd and "label" not in s:   # first-seen folder names the LED until the transcript title arrives
            s["cwd"] = cwd
            s["label"] = os.path.basename(cwd.rstrip("\\/")) or cwd
        s["updated"] = now
        s["last_event"] = name
        # TTL only for hook-guessed entries; transcript-confirmed ones (with an id) live until notified
        bg = [b for b in s["bg"] if b.get("id") or now - b.get("ts", now) < BG_TTL]

        if name == "SessionStart":
            self._set(s, "waiting", now)
        elif name == "UserPromptSubmit":
            self._set(s, "busy", now)
        elif name == "PreToolUse":
            tool = ev.get("tool_name") or ""
            inp = ev.get("tool_input") or {}
            self._set(s, "finishing" if tool == "mcp__ccd_turn__wrap_up" else "busy", now)
            if tool == "Agent":
                bg.append({"kind": "agent", "ts": now})
            elif tool in BG_TOOLS and isinstance(inp, dict) and inp.get("run_in_background"):
                bg.append({"kind": "bash", "ts": now, "desc": str(inp.get("description", ""))[:60]})
        elif name == "SubagentStop":
            for i, b in enumerate(bg):
                if b.get("kind") == "agent":
                    bg.pop(i)
                    break
        elif name == "Notification":
            kind = ev.get("notification_type") or ""
            msg = (ev.get("message") or "").lower()
            if kind == "permission_prompt" or "permission" in msg:
                self._set(s, "permission", now)
            elif kind == "idle_prompt":
                self._set(s, "background" if bg else "waiting", now)
            s["note"] = (ev.get("message") or "")[:120]
        elif name == "Stop":
            self._set(s, "background" if bg else "waiting", now)
        s["bg"] = bg

    def view(self, now):
        """Sessions with effective (stale-aware) state, oldest first."""
        out = {}
        for sid, s in list(self.sessions.items()):
            st = s.get("state", "waiting")
            if s.get("bg") and st != "permission":   # simple rule: background job alive -> yellow
                st = "background"
            idle = now - s.get("updated", now)
            # a background job stays yellow until its completion notice; only a
            # mid-turn session with no events for 20 min is suspect
            lim = STALE_BUSY if st in ("busy", "finishing") else STALE_WAIT
            if idle > lim:
                if idle > lim + DROP_AFTER:
                    self.forget(sid)
                    continue
                st = "stale"
            out[sid] = dict(s, _state=st, _age=now - s.get("changed", now))
        return dict(sorted(out.items(), key=lambda kv: kv[1].get("started", 0)))

    def forget(self, sid):
        if self.sessions.pop(sid, None) is not None:
            self.dirty = True
        # keep the transcript scan from resurrecting it until that transcript changes again
        for path in list(self.tx):
            if os.path.basename(path)[:-6] == sid:
                try:
                    self.cfg.setdefault("ignored", {})[sid] = os.path.getmtime(path)
                    save_json(CFG, self.cfg)
                except OSError:
                    pass


# ---------------------------------------------------------------- UI
# columns: key, header, width (chars), anchor, default sort direction (1 asc, -1 desc)
COLS = [
    ("color", "", 0, "w", 1),
    ("name", "Session", 26, "w", 1),
    ("state", "State", 11, "w", 1),
    ("context", "Ctx", 6, "e", -1),
    ("window", "Win", 5, "e", -1),
    ("time", "Time", 6, "e", -1),
]
SEVERITY = {"permission": 0, "waiting": 1, "background": 2, "finishing": 3, "busy": 4, "stale": 5}
HFONT = ("Segoe UI", 8, "bold")


class Panel:
    def __init__(self):
        self.cfg = load_json(CFG, {})
        self.theme = self.cfg.get("theme", "dark")
        self.beep = self.cfg.get("beep", True)
        self.sort = self.cfg.get("sort") or {"key": "color", "dir": 1}
        self.tracker = Tracker(self.cfg)
        self.phase = 0
        self.prev_states = {}
        self.rows = {}
        self.order = []
        self.empty = None

        self.root = tk.Tk()
        self.root.title("Claude Lights")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.94)
        geo = self.cfg.get("geometry")
        if geo:
            self.root.geometry(geo)
        else:
            self.root.update_idletasks()
            self.root.geometry(f"+{self.root.winfo_screenwidth() - 260}+8")

        self.frame = tk.Frame(self.root, padx=8, pady=6, highlightthickness=1)
        self.frame.pack(fill="both", expand=True)
        self.header = tk.Frame(self.frame)
        self.header.pack(fill="x")
        self.h_dot = tk.Canvas(self.header, width=12, height=12, highlightthickness=0)
        self.h_dot.pack(side="left", padx=(0, 6))
        self.h_lbl = tk.Label(self.header, text="Claude Lights", font=("Segoe UI", 9, "bold"), anchor="w")
        self.h_lbl.pack(side="left", fill="x", expand=True)
        self.h_theme = tk.Label(self.header, text="", font=("Segoe UI", 10), cursor="hand2", padx=4)
        self.h_theme.pack(side="right")
        self.h_cnt = tk.Label(self.header, text="", font=("Segoe UI", 9))
        self.h_cnt.pack(side="right", padx=(0, 4))

        # column headers: click to sort, click again to flip
        self.cols = tk.Frame(self.frame, padx=6)
        self.cols.pack(fill="x", pady=(6, 0))
        self.h_cols = {}
        for key, text, width, anchor, _ in COLS:
            if key == "color":
                w = tk.Canvas(self.cols, width=16, height=16, highlightthickness=0, cursor="hand2")
                w.pack(side="left", padx=(0, 8))
            else:
                w = tk.Label(self.cols, text=text, font=HFONT, anchor=anchor, width=width, cursor="hand2")
                w.pack(side="left")
            w.bind("<Button-1>", lambda e, k=key: self.set_sort(k))
            w.bind("<Button-3>", self.menu)
            self.h_cols[key] = w
        self.body = tk.Frame(self.frame)
        self.body.pack(fill="x", pady=(2, 0))

        for w in (self.header, self.h_dot, self.h_lbl, self.h_cnt):
            w.bind("<ButtonPress-1>", self.drag_start)
            w.bind("<B1-Motion>", self.drag_move)
            w.bind("<ButtonRelease-1>", self.drag_end)
            w.bind("<Button-3>", self.menu)
        self.h_theme.bind("<Button-1>", lambda e: self.toggle_theme())
        self.h_theme.bind("<Button-3>", self.menu)
        self.apply_theme()
        self.tick()

    # ---------- theme ----------
    def apply_theme(self):
        t = THEMES[self.theme]
        self.root.configure(bg=t["border"])
        self.frame.configure(bg=t["bg"], highlightbackground=t["border"])
        for w in (self.header, self.body, self.cols):
            w.configure(bg=t["bg"])
        self.h_dot.configure(bg=t["bg"])
        self.h_lbl.configure(bg=t["bg"], fg=t["text"])
        self.h_cnt.configure(bg=t["bg"], fg=t["muted"])
        # the button shows the theme you would switch TO
        self.h_theme.configure(bg=t["bg"], fg=t["muted"], text="☀" if self.theme == "dark" else "☽")
        for w in self.h_cols.values():
            w.configure(bg=t["bg"])
        self.draw_col_headers()
        for r in self.rows.values():
            self.style_row(r)

    def draw_col_headers(self):
        t = THEMES[self.theme]
        key, d = self.sort["key"], self.sort["dir"]
        arrow = "▴" if d > 0 else "▾"
        for k, text, _, _, _ in COLS:
            w = self.h_cols[k]
            active = k == key
            fg = t["text"] if active else t["muted"]
            if k == "color":
                w.delete("all")
                w.create_text(7, 8, text="●", fill=fg, font=("Segoe UI", 8))
                if active:
                    w.create_text(14, 9, text=arrow, fill=fg, font=("Segoe UI", 6))
            else:
                w.configure(fg=fg, text=text + (arrow if active else ""))

    def style_row(self, r):
        t = THEMES[self.theme]
        r["frame"].configure(bg=t["card"])
        r["led"].configure(bg=t["card"])
        r["name"].configure(bg=t["card"], fg=t["text"])
        for k in ("state", "ctx", "win", "age"):
            r[k].configure(bg=t["card"], fg=t["muted"])

    # ---------- drag / menu / sort ----------
    def drag_start(self, e):
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def drag_end(self, _):
        self.cfg["geometry"] = f"+{self.root.winfo_x()}+{self.root.winfo_y()}"
        save_json(CFG, self.cfg)

    def menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        other = "Aurora (light)" if self.theme == "dark" else "Voltage (dark)"
        m.add_command(label="Switch to " + other, command=self.toggle_theme)
        sm = tk.Menu(m, tearoff=0)
        for k, text, _, _, _ in COLS:
            sm.add_command(label=(text or "Colour") + ("  ✓" if k == self.sort["key"] else ""),
                           command=lambda k=k: self.set_sort(k))
        m.add_cascade(label="Sort by", menu=sm)
        m.add_command(label="Beep on red: " + ("on" if self.beep else "off"), command=self.toggle_beep)
        m.add_command(label="Forget stale sessions", command=self.forget_stale)
        m.add_command(label="Reset position", command=self.reset_pos)
        m.add_separator()
        m.add_command(label="Quit", command=self.root.destroy)
        m.tk_popup(e.x_root, e.y_root)

    def set_sort(self, key):
        if self.sort["key"] == key:
            self.sort["dir"] = -self.sort["dir"]
        else:
            self.sort = {"key": key, "dir": next(c[4] for c in COLS if c[0] == key)}
        self.cfg["sort"] = self.sort
        save_json(CFG, self.cfg)
        self.draw_col_headers()

    def sort_key(self, item):
        sid, s = item
        k = self.sort["key"]
        ctx = s.get("ctx") or 0
        if k == "color":
            return SEVERITY.get(s["_state"], 9)
        if k == "name":
            return (s.get("label") or sid).lower()
        if k == "state":
            return LED[s["_state"]][1]
        if k == "context":
            return ctx
        if k == "window":
            return ctx * 100 // CTX_WINDOW
        return s["_age"]

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.cfg["theme"] = self.theme
        save_json(CFG, self.cfg)
        self.apply_theme()

    def toggle_beep(self):
        self.beep = not self.beep
        self.cfg["beep"] = self.beep
        save_json(CFG, self.cfg)

    def reset_pos(self):
        self.root.geometry(f"+{self.root.winfo_screenwidth() - 260}+8")
        self.drag_end(None)

    def forget_stale(self):
        for sid, s in self.tracker.view(time.time()).items():
            if s["_state"] == "stale":
                self.tracker.forget(sid)

    # ---------- render ----------
    def ensure_row(self, sid):
        if sid in self.rows:
            return self.rows[sid]
        f = tk.Frame(self.body, padx=6, pady=3)
        f.pack(fill="x", pady=1)
        led = tk.Canvas(f, width=16, height=16, highlightthickness=0)
        led.pack(side="left", padx=(0, 8))
        wd = {c[0]: c[2] for c in COLS}
        name = tk.Label(f, font=("Segoe UI", 9), anchor="w", width=wd["name"])
        name.pack(side="left")
        state = tk.Label(f, font=("Segoe UI", 8), anchor="w", width=wd["state"])
        state.pack(side="left")
        ctx = tk.Label(f, font=("Segoe UI", 8), anchor="e", width=wd["context"])
        ctx.pack(side="left")
        win = tk.Label(f, font=("Segoe UI", 8), anchor="e", width=wd["window"])
        win.pack(side="left")
        age = tk.Label(f, font=("Segoe UI", 8), anchor="e", width=wd["time"])
        age.pack(side="left")
        r = {"frame": f, "led": led, "name": name, "state": state, "ctx": ctx, "win": win, "age": age}
        for w in r.values():
            w.bind("<Button-3>", lambda e, s=sid: self.tracker.forget(s))
            w.bind("<Double-Button-1>", lambda e: focus_claude())
        self.rows[sid] = r
        self.style_row(r)
        return r

    def tick(self):
        self.phase ^= 1
        now = time.time()
        try:
            self.tracker.poll(now)
        except Exception:
            pass
        data = self.tracker.view(now)
        for sid in list(self.rows):
            if sid not in data:
                self.rows.pop(sid)["frame"].destroy()
        counts = {}
        for sid, s in data.items():
            r = self.ensure_row(sid)
            st = s["_state"]
            counts[st] = counts.get(st, 0) + 1
            color, word = LED[st]
            if st in ("permission", "finishing") and self.phase:
                color = DIM[color]
            r["led"].delete("all")
            r["led"].create_oval(2, 2, 14, 14, fill=color, outline=color)
            r["name"].configure(text=(s.get("label") or sid[:8])[:26])
            nbg = len(s.get("bg") or [])
            r["state"].configure(text=word + (f" +{nbg}" if nbg else ""))
            r["age"].configure(text=fmt_age(s["_age"]))
            ctx = s.get("ctx")
            if ctx:
                pct = ctx * 100 // CTX_WINDOW
                cc = "#ef4444" if pct >= 90 else "#eab308" if pct >= 70 else THEMES[self.theme]["muted"]
                r["ctx"].configure(text=f"{ctx // 1000}k", fg=cc)
                r["win"].configure(text=f"{pct}%", fg=cc)
            else:
                r["ctx"].configure(text="")
                r["win"].configure(text="")
            prev = self.prev_states.get(sid)
            if (self.beep and prev in ("busy", "finishing", "background")
                    and st in ("waiting", "permission")):
                self.chime(st)
            self.prev_states[sid] = st
        for sid in list(self.prev_states):
            if sid not in data:
                del self.prev_states[sid]

        # keep rows in the chosen order; repack only when the order changes
        order = [sid for sid, _ in sorted(data.items(), key=self.sort_key, reverse=self.sort["dir"] < 0)]
        if order != self.order:
            for sid in order:
                self.rows[sid]["frame"].pack_forget()
            for sid in order:
                self.rows[sid]["frame"].pack(fill="x", pady=1)
            self.order = order

        live = sum(v for k, v in counts.items() if k != "stale")
        self.h_cnt.configure(text=f"{live} session" + ("" if live == 1 else "s"))
        self.h_dot.delete("all")
        if counts.get("permission") or counts.get("waiting"):
            hc = "#ef4444"
        elif counts.get("background"):
            hc = "#eab308"
        elif live:
            hc = "#22c55e"
        else:
            hc = THEMES[self.theme]["muted"]
        self.h_dot.create_oval(1, 1, 11, 11, fill=hc, outline=hc)

        if not data and self.empty is None:
            self.empty = tk.Label(self.body, text="no sessions yet", font=("Segoe UI", 8))
            self.empty.pack()
        if self.empty is not None:
            if data:
                self.empty.destroy()
                self.empty = None
            else:
                t = THEMES[self.theme]
                self.empty.configure(bg=t["bg"], fg=t["muted"])
        self.root.after(TICK_MS, self.tick)

    def chime(self, st):
        try:
            import winsound
            if st == "permission":
                winsound.Beep(880, 120)
                winsound.Beep(880, 120)
            else:
                winsound.Beep(660, 150)
        except Exception:
            pass


if __name__ == "__main__":
    os.makedirs(ROOT, exist_ok=True)
    Panel().root.mainloop()

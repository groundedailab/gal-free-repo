"""Claude Display bridge: reads Claude Lights' state and answers the wedgie over USB.

  pythonw bridge.py             run (install.py starts it at login)
  python bridge.py --status     print what it would send now, then exit

The wedgie asks every 0.5 s (firmware net.ask); each answer is also its heartbeat. All logic lives here.
Only one program can hold the port: stop this before using wedgie.py or wedgie.dev/connect.
"""
import glob
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CLAUDE = os.path.join(os.path.expanduser("~"), ".claude")
LIGHTS = os.path.join(CLAUDE, "lights")
STATE = os.path.join(LIGHTS, "state.json")
EVENTS = os.path.join(LIGHTS, "events.log")
LOG = os.path.join(LIGHTS, "display.log")
SETTINGS = os.path.join(HERE, "settings.json")
TEMP = tempfile.gettempdir()

VID = 0x2E8A
STALE_BUSY = 20 * 60        # the same limits as lights.py
STALE_WAIT = 4 * 3600
LIGHTS_DEAD = 30            # hook events this much newer than the state file: Claude Lights stopped
SETTLE = 20                 # a stop this recent can still alert: the reply may land a moment after the state
JOB_CHECK = 5               # seconds between looks at a background job's files
TAIL = 400_000              # bytes of transcript read for the last reply
MAX_ROWS = 32
READ_EVERY = 0.4
DEFAULTS = {"device_id": "", "text_size": 2, "night_brightness": 15, "night_from": "23:00", "night_to": "07:00",
            "blink_ms": 500, "back_to_glance_s": 30, "bg_fresh_min": 30, "bg_is_working": False, "bg_active_min": 3,
            "backend_min_s": 120, "backend_ignore": [], "backend_names": {}}

# Backend: long jobs found among the PC's processes (17-Nov-2026). A Claude job's own log can sit quiet for hours
# (a long backup's did), so the process itself is the proof it runs.
SCAN_EVERY = 15
MAX_JOBS = 12
TOOLS = {"rclone.exe", "ffmpeg.exe", "robocopy.exe", "7z.exe", "yt-dlp.exe", "restic.exe"}
SHELLS = {"bash.exe", "python.exe", "pythonw.exe", "node.exe", "powershell.exe", "pwsh.exe", "py.exe"}
SCRIPT = re.compile(r"""([^\s"'\\/]+\.(?:sh|py|ps1|js|mjs))\b""", re.I)
IGNORE = ["shell-snapshots", "servicenow-mcp", "claude-display", "claude-lights", "gateway.py", "WindowsApps",
          "Adobe", "chrome-native-host", "CLAUDE_CODE_SHELL", ".claude", "site-packages", "mcp"]


def log(msg):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 200_000:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def has_question(text):
    """A question mark in the reply's last paragraph, outside code and links."""
    paras = [p for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    return bool(paras) and "?" in re.sub(r"`[^`]*`|https?://\S+", "", paras[-1])


def is_person(j):
    """A message from the person, not a tool result coming back."""
    if j.get("type") != "user" or j.get("isMeta"):
        return False
    c = j.get("message", {}).get("content")
    return isinstance(c, str) or (isinstance(c, list) and any(isinstance(x, dict) and x.get("type") != "tool_result" for x in c))


def last_turn_asks(lines):
    """Did the last turn end with something for the person to answer? lines: transcript lines, oldest first."""
    text = None
    for ln in reversed(lines):
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        if is_person(j):
            break
        c = j.get("message", {}).get("content") if j.get("type") == "assistant" else None
        for item in reversed(c if isinstance(c, list) else []):
            if item.get("type") == "text" and text is None:
                text = item.get("text", "")
            elif item.get("type") == "tool_use":
                name = item.get("name", "")
                if name == "AskUserQuestion" or (name.endswith("wrap_up") and (item.get("input") or {}).get("ask")):
                    return True
    return has_question(text)


class Reader:
    """What state.json can't say: did Claude ask something, and is a background job really alive."""

    def __init__(self):
        self.paths, self.asks, self.jobs = {}, {}, {}

    def asked(self, sid):
        """Unknown counts as asked: a false "Your turn" costs a press, a false "Done" a missed question."""
        p = self.paths.get(sid)
        if not p:
            found = glob.glob(os.path.join(CLAUDE, "projects", "*", sid + ".jsonl"))
            if not found:
                return True
            p = self.paths[sid] = found[0]
        try:
            m = os.path.getmtime(p)
            hit = self.asks.get(sid)
            if hit and hit[0] == m:
                return hit[1]
            with open(p, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - TAIL))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return True
        v = last_turn_asks(lines)
        self.asks[sid] = (m, v)
        return v

    def active(self, sid, s, now, mins):
        """Claude Lights keeps a job until its finished notice, and old jobs often never get one: it even
        re-stamps their start time on every scan. So a job counts only if its own files moved lately: a
        command's output file (made when it starts), or a subagent's transcript. The session's own activity
        proves nothing (07-Nov: a day-old flag kept a finished session green). A long silent job drops out."""
        bg = s.get("bg") or []
        key = tuple(sorted(str(b.get("id") or b.get("kind")) for b in bg))
        at, old_key, newest = self.jobs.get(sid, (0, None, 0))
        if now - at >= JOB_CHECK or key != old_key:
            pats = [os.path.join(TEMP, "claude", "*", sid, "tasks", b["id"] + ".output") for b in bg if b.get("id")]
            if any(b.get("kind") == "agent" for b in bg):
                pats.append(os.path.join(CLAUDE, "projects", "*", sid, "subagents", "*.jsonl"))
            newest = 0
            for pat in pats:
                for p in glob.glob(pat):
                    try:
                        newest = max(newest, os.path.getmtime(p))
                    except OSError:
                        pass
            self.jobs[sid] = (now, key, newest)
        return now - newest <= mins * 60


def code(sid, s, now, cfg, reader):
    """One session's colour: p permission, g working, b background, w a question for you, d done, None stale.
    Unlike lights.py, a working session stays green with a background job alive."""
    st = s.get("state", "waiting")
    idle = now - s.get("updated", now)
    busy = st in ("busy", "finishing")
    bg = st == "background" or bool(s.get("bg"))
    if busy and idle <= STALE_BUSY:
        return "g"
    if st == "permission" and idle <= STALE_WAIT:
        return "p"
    if bg and cfg.get("bg_is_working") and reader.active(sid, s, now, cfg["bg_active_min"]):
        return "g"
    if idle > STALE_WAIT or (busy and not (bg and cfg.get("bg_is_working"))):
        return None
    if bg and not cfg.get("bg_is_working"):
        return "b"
    return "w" if reader.asked(sid) else "d"


def is_auto(s):
    """A scripted run in a temp folder (the email triage), not a session anyone opened."""
    return str(s.get("cwd") or "").lower().startswith(TEMP.lower())


def clean(s, n=30):
    return " ".join(str(s).encode("ascii", "ignore").decode().split())[:n]


def label(sid, s):
    return clean(s.get("label") or os.path.basename(str(s.get("cwd") or "").rstrip("\\/")) or sid[:8]) or sid[:8]


def is_night(cfg, when):
    t = when.strftime("%H:%M")
    a, b = cfg["night_from"], cfg["night_to"]
    return a <= t or t < b if a > b else a <= t < b


def job_name(name, cmd, ignore):
    """A script or a known long-running tool, else None. cmd: the joined command line."""
    n, low = (name or "").lower(), (cmd or "").lower()
    if any(i.lower() in low for i in ignore):
        return None
    if n in TOOLS:
        return n[:-4]
    if n in SHELLS:
        m = SCRIPT.findall(cmd or "")
        return os.path.splitext(m[-1])[0] if m else None
    return None


def group_jobs(procs, ignore):
    """procs: pid -> (ppid, name, cmd, started). One job per tree: the oldest matching ancestor names it,
    so `bash -c` > bash script > rclone is one backup, not three. Returns [(name, started)]."""
    cands = {pid: job_name(p[1], p[2], ignore) for pid, p in procs.items()}
    cands = {k: v for k, v in cands.items() if v}
    roots = set()
    for pid in cands:
        root, cur, seen = pid, pid, set()
        while True:
            ppid = procs[cur][0]
            if ppid not in procs or ppid in seen or ppid == cur or procs[ppid][3] > procs[cur][3]:
                break               # a parent younger than its child is a reused pid, not the parent
            seen.add(ppid)
            if ppid in cands:
                root = ppid
            cur = ppid
        roots.add(root)
    return [(cands[r], procs[r][3]) for r in roots]


class Backend:
    """Scans processes every SCAN_EVERY s on its own thread, so the wedgie never waits on it."""

    def __init__(self):
        self.jobs, self.ok = [], True

    def scan(self, cfg):
        import psutil
        procs = {}
        for p in psutil.process_iter(["pid", "ppid", "name", "cmdline", "create_time"]):
            i = p.info
            procs[i["pid"]] = (i["ppid"], i["name"], " ".join(i["cmdline"] or []), i["create_time"] or 0)
        self.jobs = group_jobs(procs, IGNORE + list(cfg.get("backend_ignore") or []))

    def start(self, src):
        import threading

        def loop():
            while True:
                try:
                    self.scan(src.cfg)
                    self.ok = True
                except Exception as e:
                    if self.ok:
                        log("backend scan: %s" % e)
                    self.ok = False
                time.sleep(SCAN_EVERY)
        threading.Thread(target=loop, daemon=True).start()


def backend_rows(jobs, now, cfg):
    """[[label, minutes running]], longest first; jobs younger than backend_min_s are left out."""
    names = cfg.get("backend_names") or {}
    same = {}                   # label -> [count, oldest start]: 4 bench runs are one row "4x GAL Bench" (17-Nov)
    for n, t in jobs:
        if now - t >= cfg["backend_min_s"]:
            k = clean(names.get(n) or n.replace("_", " "))
            c = same.setdefault(k, [0, t])
            c[0] += 1
            c[1] = min(c[1], t)
    rows = [[("%dx %s" % (c, k)) if c > 1 else k, int((now - t) // 60)] for k, (c, t) in same.items()]
    return sorted(rows, key=lambda r: -r[1])[:MAX_JOBS]


class Model:
    """Sessions in, the wedgie's answer out. Alerts fire on changes, because a state alone is useless here:
    a dozen idle sessions sit there all day, so "worst state wins" would stay red forever."""

    def __init__(self, reader=None):
        self.reader = reader or Reader()
        self.prev = None        # sid -> code at the last look; None until the first look sets the baseline
        self.on_job = set()     # sids green only because a background job is alive
        self.stops = {}         # sid -> alert id
        self.perms = {}         # sid -> alert id
        self.next_aid = 1
        self.ver = 0
        self.last = None

    def aid(self):
        self.next_aid += 1
        return self.next_aid - 1

    def see(self, sessions, now, cfg):
        cur = {sid: code(sid, s, now, cfg, self.reader) for sid, s in sessions.items()}
        cur = {sid: c for sid, c in cur.items() if c}
        on_job = {sid for sid, c in cur.items() if c == "g" and not (
            sessions[sid].get("state") in ("busy", "finishing") and now - sessions[sid].get("updated", now) <= STALE_BUSY)}
        if self.prev is not None:
            for sid, c in cur.items():
                was = self.prev.get(sid)
                s = sessions[sid]
                fresh = now - max(s.get("changed", 0), s.get("updated", 0)) <= SETTLE
                ended = was == "g" and sid in self.on_job     # green only for its job, and the job went quiet
                if c == "w" and was != "w" and (fresh or ended):
                    self.stops[sid] = self.aid()
                if c == "p" and was != "p":
                    self.perms[sid] = self.aid()
        else:
            self.perms = {sid: self.aid() for sid, c in cur.items() if c == "p"}
        self.stops = {k: v for k, v in self.stops.items() if cur.get(k) == "w"}
        self.perms = {k: v for k, v in self.perms.items() if cur.get(k) == "p"}
        self.prev, self.on_job = cur, on_job
        return cur

    def clear(self, aid):
        if aid:
            self.stops = {k: v for k, v in self.stops.items() if v > aid}

    def answer(self, sessions, now, cfg, lights_ok=True, when=None, jobs=()):
        sessions = {sid: s for sid, s in sessions.items() if not is_auto(s)}
        cur = self.see(sessions, now, cfg)

        def rank(sid):
            order = {"p": 0, "w": 2, "g": 3, "b": 4, "d": 5}[cur[sid]]
            if sid in self.stops:
                order = 1
            return (order, -sessions[sid].get("changed", 0))

        ids = sorted(cur, key=rank)[:MAX_ROWS]
        rows = []
        for sid in ids:
            s = sessions[sid]
            ctx = s.get("ctx") or 0
            rows.append([cur[sid], label(sid, s), int(max(0, now - s.get("changed", now)) // 60),
                         int(round(ctx / 10000)), int(round(ctx / 1000))])
        n = {c: sum(1 for v in cur.values() if v == c) for c in "pwgbd"}
        working = sum(1 for sid, c in cur.items() if c == "g" and sid not in self.on_job)   # mid-turn only
        back = backend_rows(jobs, now, cfg)
        fresh = sum(1 for sid, c in cur.items() if c == "b" and now - sessions[sid].get("updated", now) <= cfg["bg_fresh_min"] * 60)
        alert = None
        if not lights_ok:
            m = "x"
        elif self.perms:
            m = "p"
            sid = max(self.perms, key=self.perms.get)
            alert = [self.perms[sid], label(sid, sessions[sid]), len(self.perms) - 1, ids.index(sid) if sid in ids else 0]
        elif self.stops:
            m = "s"
            sid = max(self.stops, key=self.stops.get)
            alert = [self.stops[sid], label(sid, sessions[sid]), len(self.stops) - 1, ids.index(sid) if sid in ids else 0]
        elif n["g"] or back:
            m = "g"
        elif fresh:
            m = "y"
        else:
            m = "q"
        when = when or datetime.now()
        # c[4] working (mid-turn sessions), c[5] backend jobs; "k" the jobs. Extra keys: an old app ignores them.
        body = {"m": m, "c": [n["g"], n["w"] + n["p"], n["d"], n["b"], working, len(back)], "a": alert, "l": rows,
                "k": back,
                "s": {"k": cfg["text_size"], "cap": cfg["night_brightness"] if is_night(cfg, when) else 100,
                      "blink": cfg["blink_ms"], "back": cfg["back_to_glance_s"]}}
        if body != self.last:
            self.last = body
            self.ver += 1
        return dict(body, v=self.ver)


class Source:
    """state.json and settings.json, re-read at most every READ_EVERY seconds."""

    def __init__(self):
        self.sessions, self.cfg, self.read_at, self.cfg_at, self.lights_ok = {}, dict(DEFAULTS), 0, 0, True

    def refresh(self):
        t = time.time()
        if t - self.read_at < READ_EVERY:
            return
        self.read_at = t
        try:
            with open(STATE, encoding="utf-8") as f:
                self.sessions = json.load(f).get("sessions", {})
            self.lights_ok = os.path.getmtime(EVENTS) - os.path.getmtime(STATE) < LIGHTS_DEAD
        except (OSError, ValueError):
            pass                # mid-write or missing: keep the last good read
        try:
            m = os.path.getmtime(SETTINGS)
            if m != self.cfg_at:
                with open(SETTINGS, encoding="utf-8") as f:
                    self.cfg = dict(DEFAULTS, **json.load(f))
                self.cfg_at = m
                log("settings loaded")
        except (OSError, ValueError) as e:
            log("settings: %s" % e)


def find(device_id):
    from serial.tools import list_ports
    ports = [p for p in list_ports.comports() if p.vid == VID]
    if device_id:
        ports = [p for p in ports if (p.serial_number or "").lower().endswith(device_id.lower())]
    return ports[0].device if ports else None


def serve(port, model, src, back=None):
    import serial
    s = serial.Serial(port, 115200, timeout=0.05)
    log("connected %s" % port)
    try:
        s.write(b'{"type":"net"}\n')    # a host carries net from now on: unanswered questions come again
        buf = b""
        asks = other = shown = 0        # watch on the wedgie (09-Nov): anything but a screen request is logged
        since = time.time()
        while True:
            buf += s.read(4096)
            if len(buf) > 65536:        # no newline in 64 KB is not our app talking
                log("wedgie sent %d bytes with no line break; dropped" % len(buf))
                other += 1
                buf = b""
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    q = json.loads(line.decode("utf-8", "replace")) if b'"claude"' in line or b'"buddy"' in line else None
                except ValueError:
                    q = None
                if isinstance(q, dict) and q.get("type") == "net" and q.get("method") == "buddy":
                    asks += 1               # the Buddy app (infra/pico-buddy) only wants the local time
                    s.write((json.dumps({"type": "net", "rid": q.get("rid"), "data": {"t": list(datetime.now().timetuple()[:6])}}) + "\n").encode())
                    continue
                if not (isinstance(q, dict) and q.get("type") == "net" and q.get("method") == "claude"):
                    if line.strip():
                        other += 1
                        if shown < 20:
                            shown += 1
                            log("wedgie sent something else: %r" % line[:160])
                    continue
                asks += 1
                have, clear = (list(q.get("params") or [-1, 0]) + [0, 0])[:2]
                model.clear(clear if isinstance(clear, int) else 0)
                src.refresh()
                a = model.answer(src.sessions, time.time(), src.cfg, src.lights_ok, jobs=back.jobs if back else ())
                data = a if a["v"] != have or clear else {"v": a["v"]}
                s.write((json.dumps({"type": "net", "rid": q.get("rid"), "data": data}, separators=(",", ":")) + "\n").encode())
            if time.time() - since >= 3600:
                log("wedgie, last hour: %d screen requests, %d other messages" % (asks, other))
                asks = other = 0
                since = time.time()
    finally:
        s.close()


def only_one():
    """False if another bridge already runs (07-Nov: a second copy spent the evening failing to open the port)."""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        only_one.handle = k.CreateMutexW(None, False, "Local\\ClaudeDisplayBridge")   # held until exit
        return k.GetLastError() != 183                                                  # ERROR_ALREADY_EXISTS
    except (AttributeError, OSError):
        return True


def main():
    src, model, back = Source(), Model(), Backend()
    if "--status" in sys.argv:
        src.refresh()
        back.scan(src.cfg)
        print(json.dumps(model.answer(src.sessions, time.time(), src.cfg, src.lights_ok, jobs=back.jobs), indent=1))
        return
    if not only_one():
        log("another bridge is running; this one quits")
        return
    log("started")
    src.refresh()
    back.start(src)
    while True:
        src.refresh()
        port = find(src.cfg.get("device_id"))
        if port:
            try:
                serve(port, model, src, back)
            except Exception as e:      # unplugged, or another program took the port
                log("port: %s" % e)
        time.sleep(2)


if __name__ == "__main__":
    main()

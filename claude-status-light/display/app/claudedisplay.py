# Claude Display: the wedgie face of Claude Lights. bridge.py on the PC decides what is true; this file
# only draws it and reads the buttons. Messages ride the firmware's net.ask, so the firmware keeps answering
# USB and stays locked: this app needs no "usb": true.
#
#   green         back to Glance; clears a "just stopped" alert
#   red / press   go deeper: Glance, List, Detail (on an alert, straight to that session)
#   joystick      scroll sessions
#   greys         brighter, dimmer (remembered in /saves)
import gc
import time
from lcd import LCD, Keys, color
import net
import save
import ui

d = LCD()
keys = Keys()

BLACK = color(0, 0, 0)
YELLOW = color(255, 220, 0)
ROW = color(60, 60, 60)
BLUE = color(37, 99, 235)       # design token blue
WHITE, GREEN, RED, MUTED = ui.WHITE, ui.GREEN, ui.RED, ui.MUTED
COL = {"p": RED, "w": RED, "b": YELLOW, "g": GREEN, "d": MUTED, "k": BLUE}
WORD = {"p": "Permission", "w": "Your turn", "b": "Bg work", "g": "Working", "d": "Done", "k": "Backend"}
ROTATE_MS = 3000    # the Backend half shows each job in turn

ASK_MS = 500        # how often it asks the PC
RETRY_MS = 2000     # a question with no answer by now is asked again
LINK_MS = 10000     # no answer for this long: "No link"
TICK_MS = 30
GLANCE, LIST, DETAIL = 0, 1, 2

data = None         # the PC's last full answer
ver = -1
rid = None
asked = 0
last_ok = None
linked = False
clear = 0           # the alert to clear, sent with the next question
last_aid = 0

view = GLANCE
sel = 0
last_key = 0
light = 40
note_until = 0
note_dirty = False
blink_on = True
blink_at = 0
job_i = 0
job_at = 0
dirty = True


def setting(k, default):
    return data["s"].get(k, default) if data else default


def jobs():
    return data.get("k") or [] if data else []


def rows():
    """Sessions, then backend jobs as "k" rows."""
    return (data["l"] + [["k", j[0], j[1], 0, 0] for j in jobs()]) if data else []


def mode():
    if not linked:
        return "link"
    return data["m"] if data else "link"


def age(m):
    if m < 1:
        return "now"
    if m < 60:
        return "%dm" % m
    return "%dh %02dm" % (m // 60, m % 60)


def apply_light():
    d.backlight(min(light, setting("cap", 100)))


def lines(s, cols, n=2):
    return [x[:cols] for x in ui.wrap(s, cols)[:n]]


def square(x, y, c):
    d.fill_rect(x, y, 14, 14, c)


def hints(clearable):
    d.fill_rect(0, 198, 240, 42, BLACK)
    if clearable:
        square(14, 212, GREEN)
        d.big_text("clear", 34, 211, WHITE, 2)
        square(128, 212, RED)
        d.big_text("open", 148, 211, WHITE, 2)
    else:
        square(70, 212, RED)
        d.big_text("open", 90, 211, WHITE, 2)


def count_screen(bg, n, word, sub):
    d.fill(bg)
    d.center_text(str(min(n, 99)), 34, BLACK, 12)
    d.center_text(word, 146, BLACK, 3)
    d.center_text(sub, 200, BLACK, 2)


def alert_screen(bg, title, a, sub, clearable):
    d.fill(bg)
    d.center_text(title, 24, WHITE, 3)
    y = 70
    for t in lines(a[1], 15, 3):
        d.center_text(t, y, WHITE, 2)
        y += 24
    d.center_text(sub, 158, WHITE, 2)
    hints(clearable)


def short_age(m):
    return "%dm" % m if m < 60 else "%dh%02d" % (m // 60, m % 60)


def half(y, n, word, sub, bg, ink):
    d.fill_rect(0, y, 240, 120, bg if n else BLACK)
    if not n:
        ink = MUTED
    d.center_text(str(min(n, 99)), y + 8, ink, 6)
    d.center_text(word, y + 62, ink, 3)
    d.center_text(sub[:15], y + 94, ink, 2)


def alert_half(bg, title, a, sub):
    """An alert takes the top half only; Backend stays below."""
    d.fill_rect(0, 0, 240, 120, bg)
    d.center_text(title, 8, WHITE, 3)
    y = 40
    for t in lines(a[1], 15, 2):
        d.center_text(t, y, WHITE, 2)
        y += 22
    d.center_text(sub[:15], 94, WHITE, 2)


def draw_split(c, top=None):
    """Top: sessions mid-turn, or an alert. Bottom: long jobs on the PC (backups, renders, benches)."""
    work = c[4] if len(c) > 4 else c[0]
    k = jobs()
    if top:
        top()
    else:
        half(0, work, "Working", "%d ask  %d done" % (c[1], c[2]), GREEN, BLACK)
    if k:
        j = k[job_i % len(k)]
        sub = "%s %s" % (short_age(j[1]), j[0])
    else:
        sub = "none running"
    half(120, len(k), "Backend", sub, BLUE, WHITE)
    d.fill_rect(0, 119, 240, 2, BLACK)


def draw_glance():
    m = mode()
    c = data["c"] if data else (0, 0, 0, 0)
    if m in "gy" or (m == "q" and jobs()):
        draw_split(c)
    elif m == "s":
        a = data["a"]
        draw_split(c, lambda: alert_half(RED, "Your turn", a, "+%d more" % a[2] if a[2] else "has a question"))
    elif m == "p":
        draw_split(c, lambda: alert_half(RED if blink_on else BLACK, "Permission", data["a"], "needs you"))
    elif m == "q":
        d.fill(BLACK)
        d.center_text("All quiet", 108, MUTED, 2)
    else:
        d.fill(MUTED)
        d.center_text("No Lights" if m == "x" else "No link", 84, WHITE, 3)
        d.center_text("check PC", 130, WHITE, 2)


def draw_list():
    r = rows()
    k = setting("k", 2)
    d.fill(BLACK)
    d.big_text("%d sessions" % len(r), 8, 8, MUTED, 2)
    if not r:
        return
    n, h = (5, 41) if k == 2 else (3, 69)
    cols = (240 - 22) // (8 * k)
    top = max(0, min(sel - n // 2, len(r) - n))
    for i, s in enumerate(r[top:top + n]):
        y = 32 + i * h
        if top + i == sel:
            d.fill_rect(0, y, 240, h - 1, ROW)
        d.fill_rect(4, y + 4, 10, h - 9, COL[s[0]])
        d.big_text(s[1][:cols], 22, y + 5, WHITE, k)
        t = "running %s" % age(s[2]) if s[0] == "k" else "%s  %d%%" % (age(s[2]), s[3])
        if k == 2:
            d.text(t, 22, y + 26, MUTED)
        else:
            d.big_text(t, 22, y + 36, MUTED, 2)


def draw_detail():
    r = rows()
    if not r:
        return draw_list()
    s = r[min(sel, len(r) - 1)]
    k = setting("k", 2)
    bg = COL[s[0]]
    ink = WHITE if s[0] in "pwk" else BLACK
    d.fill(BLACK)
    d.fill_rect(0, 0, 240, 40, bg)
    d.big_text(WORD[s[0]], 8, 12, ink, 2)
    pos = "%d/%d" % (min(sel, len(r) - 1) + 1, len(r))
    d.big_text(pos, 232 - len(pos) * 16, 12, ink, 2)
    y = 46
    for t in lines(s[1], 240 // (8 * k) - 1, 3 if k == 2 else 2):
        d.big_text(t, 8, y, WHITE, k)
        y += 8 * k + 6
    d.big_text(age(s[2]), 8, 116, WHITE, 3)
    if s[0] == "k":
        d.big_text("running on PC", 8, 150, MUTED, 2)
        return
    p = s[3]
    d.big_text("Win %d%%" % p, 8, 150, WHITE, 2)
    d.fill_rect(8, 174, 224, 16, ROW)
    d.fill_rect(8, 174, 224 * min(p, 100) // 100, 16, RED if p >= 90 else YELLOW if p >= 70 else GREEN)
    d.big_text("%dk tokens" % s[4], 8, 206, MUTED, 2)


def draw(now):
    if view == LIST:
        draw_list()
    elif view == DETAIL:
        draw_detail()
    else:
        draw_glance()
    if time.ticks_diff(note_until, now) > 0:
        d.fill_rect(30, 96, 180, 44, BLACK)
        d.center_text("Light %d%%" % light, 110, WHITE, 2)
    d.show()


def poll(now):
    global rid, asked, data, ver, last_ok, linked, clear, last_aid, view, sel, dirty
    if rid is not None:
        try:
            v = net.answer(rid)
        except net.Error:
            v, rid = None, None
        if isinstance(v, dict):
            rid = None
            last_ok = now
            if v.get("m"):
                data = v
                ver = v["v"]
                dirty = True
                apply_light()
                gc.collect()
                a = v.get("a")
                aid = a[0] if a else 0
                if aid and aid != last_aid:
                    view = GLANCE       # a new alert takes over the screen
                last_aid = aid
    ok = last_ok is not None and time.ticks_diff(now, last_ok) < LINK_MS
    if ok != linked:
        linked = ok
        dirty = True
    if rid is None and time.ticks_diff(now, asked) >= ASK_MS or time.ticks_diff(now, asked) >= RETRY_MS:
        rid = net.ask({"chain": 0, "method": "claude", "params": [ver, clear]})
        asked = now
        clear = 0


def deeper():
    global view, sel
    if view == GLANCE:
        m = mode()
        if m in "sp" and data and data.get("a"):
            sel = data["a"][3]
            view = DETAIL
        else:
            view = LIST
    elif view == LIST and rows():
        view = DETAIL


def step(n):
    global sel
    r = rows()
    if r and view != GLANCE:
        sel = (sel + n) % len(r)


def on_key(k, now):
    global view, clear, rid, asked, light, note_until, note_dirty, last_key, dirty
    last_key = now
    dirty = True
    if k == "A":
        view = GLANCE
        if data and data.get("m") == "s":
            clear = data["a"][0]
            rid = None              # tell the PC now, not at the next tick
            asked = time.ticks_add(now, -ASK_MS)
    elif k in ("Y", "press"):
        deeper()
    elif k in ("B", "X"):
        light = max(5, min(100, light + (10 if k == "B" else -10)))
        apply_light()
        note_until = time.ticks_add(now, 1200)
        note_dirty = True
    elif k in ("up", "left"):
        step(-1)
    elif k == "down":
        step(1)
    elif k == "right":
        if view == DETAIL:
            step(1)
        else:
            deeper()


def tick(now):
    global dirty, view, blink_on, blink_at, note_dirty, job_i, job_at
    poll(now)
    if view == GLANCE and len(jobs()) > 1 and time.ticks_diff(now, job_at) >= ROTATE_MS:
        job_i += 1
        job_at = now
        dirty = True
    for k in keys.pressed():
        on_key(k, now)
    if view != GLANCE and time.ticks_diff(now, last_key) > setting("back", 30) * 1000:
        view = GLANCE
        dirty = True
    if mode() == "p" and view == GLANCE and time.ticks_diff(now, blink_at) >= setting("blink", 500):
        blink_on = not blink_on
        blink_at = now
        dirty = True
    if note_dirty and time.ticks_diff(note_until, now) <= 0:
        note_dirty = False
        dirty = True
        try:
            save.store("light", light)
        except (OSError, ValueError):
            pass
    if dirty:
        dirty = False
        draw(now)


def run():
    global light
    v = save.load("light", None)
    if isinstance(v, int):
        light = v
    apply_light()
    while True:
        tick(time.ticks_ms())
        time.sleep_ms(TICK_MS)

# Claude Display

Your Claude Code sessions on a wedgie (240x240 screen, about 23 mm wide). It shows the same sessions as
[Claude Lights](../lights/README.md), which must be running. Built 07-Nov-2026.

## Screens

| Screen | Meaning |
|---|---|
| Split: green top, blue bottom | Top **Working** = sessions mid-turn right now. Bottom **Backend** = long jobs running on the PC (backups, renders, benches), cycling through each with its run time, e.g. `8h00 Photo estate`. A half with nothing in it goes dark. Alerts below take the top half only; Backend stays |
| Red "Your turn" | A session stopped with a question for you; stays until you press green or it resumes |
| Blinking "Permission" | A session is blocked on a prompt; only answering it in Claude clears this |
| Yellow | Background jobs only, active in the last 30 minutes (only when `bg_is_working` is off) |
| "All quiet" | Nothing happening |
| Grey "No link" | The wedgie has had no answer from `bridge.py` for 10 s (PC asleep, bridge stopped, port taken) |
| Grey "No Lights" | Claude Lights has stopped updating |

Alerts fire on changes, not on current state. A dozen idle sessions sit there all day, so "worst state wins"
would stay red forever. Sessions already stopped when the bridge starts raise no alert.

A stopped session is **Your turn** if its last reply asked something, else **Done**: no alert, a grey row at the
bottom of the list, counted on Glance as "6 ask  13 done". A reply asks if it set a next-step question in the
app (`wrap_up`), used the question tool, or has a "?" in its last paragraph. That is a guess from the text: a
request with no question mark reads as Done, and a rhetorical question as Your turn. If the transcript can't be
read it counts as Your turn.

Scripted runs in a temp folder (the email triage) are hidden.

Green here means a session is really mid-turn. Claude Lights shows such a session yellow if it also has a
background job; the display doesn't.

## Controls

| Control | Action |
|---|---|
| Green | Back to Glance; clears "Your turn" alerts |
| Red or joystick press | Deeper: Glance, List, Detail. On an alert, straight to that session |
| Joystick | Scroll sessions |
| Top grey / lower grey | Brighter / dimmer (kept on the wedgie) |

List and Detail return to Glance after 30 s without a press. New alerts take over the screen.

## Settings

`settings.json`, picked up within a second, no reinstall:

| Key | Meaning |
|---|---|
| `device_id` | Last 6 of the board ID; blank = first wedgie found. Keeps a second unit out of it |
| `text_size` | `2` normal (15 characters a line, 5 rows) or `3` large (10 characters, 3 rows) |
| `night_brightness`, `night_from`, `night_to` | Brightness ceiling overnight |
| `blink_ms`, `back_to_glance_s`, `bg_fresh_min` | Permission blink, List/Detail timeout, how recent "yellow" must be |
| `bg_is_working` | `true` (on for testing since 07-Nov-2026): a session with a live background job counts as working, so a question alerts only when the job ends. The yellow screen never shows |
| `bg_active_min` | `3`: a background job counts as live only if its own files changed this recently (a command's output file, or a subagent's transcript). Claude Lights keeps old jobs flagged when no finished notice arrives, so neither the flag nor the session's activity is trusted. When a job goes quiet the session alerts if it asked something. A long silent job drops out early |

| `backend_min_s` | `120`: a job shows under Backend once it has run this long |
| `backend_names` | Script name → label, e.g. `"my_backup_script": "Nightly backup"`. Unnamed jobs show the script name |
| `backend_ignore` | Extra command-line text to leave out (always-on servers). MCP servers, Claude's own shells, Lights and this bridge are already left out |

**Backend (17-Nov-2026):** every 15 s the bridge lists the PC's processes and keeps scripts (`.sh .py .ps1 .js`)
and long-running tools (rclone, ffmpeg, robocopy, 7z, yt-dlp, restic). A tree counts once, named by its oldest
script, so `bash` > backup script > `rclone` is one "Nightly backup". It reads processes, not Claude's job
logs, because a job's log can sit quiet for hours while it runs. It sees this PC only, not the VPS or n8n.
List and Detail show Backend jobs as blue rows after the sessions.

## How it works

`app/claudedisplay.py` runs on the wedgie and only draws and reads buttons. It asks the PC for news every 0.5 s
using the firmware's `net.ask` with its own method name. `bridge.py` answers from `~/.claude/lights/state.json`
and holds all the logic. Each answer is also the heartbeat. Riding `net.ask` means the app doesn't need
`"usb": true`: the firmware keeps answering USB and stays locked.

Timing: state file about 0.5 s behind a session change, then up to 0.5 s to the wedgie. Names, tokens and Win %
refresh every 10 s, as in Claude Lights.

## Commands

```
python -m unittest test_bridge                                  # logic tests
python bridge.py --status                                       # what it would send now
python wedgie.py install "path/to/claude-status-light/display/app"   # needs a green press; stop the bridge first
python install.py                                               # start at login
python install.py --uninstall
```

`wedgie.py` comes from https://wedgie.dev/wedgie.py and is not kept here. Only one program can hold the port, so
stop the bridge before using `wedgie.py` or wedgie.dev/connect. Log: `~/.claude/lights/display.log`.

**Watch on the wedgie (09-Nov-2026):** the bridge answers screen requests (`method: "claude"`) and nothing else. Anything
else the wedgie sends is logged as `wedgie sent something else: ...` (first 20 per connection), and each hour
it logs `wedgie, last hour: N screen requests, M other messages`. M should stay 0. Check with
`Select-String ~/.claude/lights/display.log -Pattern 'something else|other messages'`.

## Limits

- Needs the USB cable and the PC awake. No sound, so Claude Lights keeps the beeps.
- It shows and clears; it approves nothing.
- An app installed this way isn't signed, so a thin red border stays on the screen. Don't use a unit running
  this as a Safe signer: any code on a wedgie can sign with its key.
- Holding both grey buttons while plugging in starts it without the app.

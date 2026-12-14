# Claude Lights

Always-on-top traffic-light panel showing every running Claude Code session
(desktop app and CLI), one LED each. Built 01-Nov-2026.

| LED | Meaning |
|---|---|
| green | working: Claude is mid-turn |
| green pulsing | finishing: wrap-up called, final message streaming (seconds away) |
| yellow `+n` | *n* background jobs alive (background commands, subagents), whatever else the session is doing |
| red | your turn: stopped, waiting for you (one beep) |
| red blinking | PERMISSION: blocked on a permission prompt (two beeps) |
| grey | stale: no events for 20 min while busy, or 4 h while waiting |

Header: dot = worst state across sessions, "Claude Lights", live-session
count, and a sun/moon button that flips between the Voltage (dark) and
Aurora (light) themes.

Columns: LED, Session (sidebar title), State, Ctx (tokens in context),
Win (% of the 1M window; amber from 70%, red from 90%), Time in the
current state. Click a column header to sort by it, click again to flip
the direction (the arrow marks the active column); the LED header sorts by
colour, red first. The sort is remembered.

## How it works

1. `install.py` adds hooks to `~/.claude/settings.json` for SessionStart,
   SessionEnd, UserPromptSubmit, Stop, SubagentStop, Notification and
   PreToolUse. Each hook is just `cat >> ~/.claude/lights/events.log`, so it
   costs ~20 ms and spawns no interpreter (a Python hook cost ~400 ms per
   tool call on this machine).
2. `lights.py` (tkinter, runs under `pythonw`) tails the log twice a second,
   runs the per-session state machine, and draws the LEDs. State is
   snapshotted to `~/.claude/lights/state.json`; the log is truncated at 4 MB.
3. Every 10 s it also scans `~/.claude/projects/*/<session>.jsonl` transcripts
   touched in the last 4 h: the sidebar title (`custom-title` entries), the
   model, and context size (input + cache tokens of the last assistant
   message, which matches the app's own usage card). A session with no hook
   events yet is shown from its transcript alone: green if written in the
   last 90 s, else red. Once a hook fires, hooks drive its state.
4. A `ClaudeLights.vbs` in the Startup folder launches the panel at login.

## Controls

- Drag the header to move (position remembered).
- Sun/moon button or right-click header: switch Aurora/Voltage theme. The
  right-click menu also has sort by, beep on/off, forget stale, reset
  position, quit.
- Right-click a row: forget that session. Double-click a row: bring the
  Claude app to the front.

## Known limits

- "5 minutes before the end" is not knowable; "finishing" fires on the
  wrap-up call, which is seconds to a minute before the turn ends.
- Background commands are read from the whole transcript, incrementally
  (position remembered in `state.json`): a tool result carrying
  `backgroundTaskId` starts one, a `<task-id>` completion notice ends it. A
  session stays yellow until that notice arrives, however long the job runs.
  If the session's process died with the job, no notice ever comes and the
  row stays yellow until the 4 h window passes (right-click to forget).
- Subagents are hook-tracked only (no transcript marker), so a panel restart
  forgets them until the next hook event. Commands launched *by* a subagent
  are not shown.
- An idle conversation you have closed still shows red until its transcript
  is 4 h old (right-click the row to forget it; it stays hidden until that
  transcript changes).
- Sessions closed without a SessionEnd event go grey after the stale window.

## Commands

```
python install.py              # wire hooks, Startup launcher, start panel
python install.py --uninstall  # remove hooks + launcher
pythonw lights.py              # run the panel by hand
```

Restarting it from inside a Claude session? Start it through Windows, or it closes when the Claude app
does (07-Nov-2026): `explorer.exe "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ClaudeLights.vbs"`.
`install.py` already does this.

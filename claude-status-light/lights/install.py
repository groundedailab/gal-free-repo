"""Claude Lights installer.

  python install.py            wire hooks, add Startup launcher, start the panel
  python install.py --uninstall  remove hooks + launcher (panel.json/state kept)

Hooks are a plain shell append (~20 ms, no interpreter spawn) so they add no
felt latency to tool calls. The panel (lights.py) does all the thinking.
"""
import json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
SETTINGS = os.path.join(HOME, ".claude", "settings.json")
ROOT = os.path.join(HOME, ".claude", "lights")
LOG = "$HOME/.claude/lights/events.log"
CMD = f'cat >> "{LOG}"; echo >> "{LOG}"'
EVENTS = ["SessionStart", "SessionEnd", "UserPromptSubmit", "Stop", "SubagentStop",
          "Notification", "PreToolUse"]
STARTUP = os.path.join(HOME, "AppData", "Roaming", "Microsoft", "Windows",
                       "Start Menu", "Programs", "Startup", "ClaudeLights.vbs")
PYTHONW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")


def is_ours(entry):
    return any(".claude/lights/events.log" in h.get("command", "") for h in entry.get("hooks", []))


def main(uninstall=False):
    os.makedirs(ROOT, exist_ok=True)
    d = json.load(open(SETTINGS, encoding="utf-8")) if os.path.exists(SETTINGS) else {}
    shutil.copy(SETTINGS, SETTINGS + ".bak-lights")
    hooks = d.setdefault("hooks", {})
    for ev in EVENTS:
        kept = [e for e in hooks.get(ev, []) if not is_ours(e)]
        if not uninstall:
            entry = {"hooks": [{"type": "command", "command": CMD, "timeout": 10}]}
            if ev == "PreToolUse":
                entry["matcher"] = ""
            kept.append(entry)
        if kept:
            hooks[ev] = kept
        else:
            hooks.pop(ev, None)
    if not hooks:
        d.pop("hooks", None)
    json.dump(d, open(SETTINGS, "w", encoding="utf-8"), indent=2)
    print(("removed" if uninstall else "wired") + f" hooks for {len(EVENTS)} events in {SETTINGS}")

    if uninstall:
        if os.path.exists(STARTUP):
            os.remove(STARTUP)
            print("removed", STARTUP)
        return
    lights = os.path.join(HERE, "lights.py")
    vbs = f'CreateObject("WScript.Shell").Run """{PYTHONW}"" ""{lights}""", 0, False\n'
    os.makedirs(os.path.dirname(STARTUP), exist_ok=True)
    with open(STARTUP, "w", encoding="utf-8") as f:
        f.write(vbs)
    print("startup launcher:", STARTUP)
    # Started through Explorer, not as our child: a panel started from a Claude session died with the
    # Claude app on 07-Nov-2026 (the app closes everything it started). Explorer's copy belongs to Windows.
    subprocess.run(["explorer.exe", STARTUP])
    print("panel started")


if __name__ == "__main__":
    main("--uninstall" in sys.argv)

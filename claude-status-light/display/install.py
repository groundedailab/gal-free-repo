"""Claude Display: start the bridge at login.

  python install.py              add the Startup launcher and start the bridge
  python install.py --uninstall  remove the launcher (stop any running bridge yourself)
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = os.path.join(HERE, "bridge.py")
PYTHONW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
LAUNCHER = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "ClaudeDisplay.vbs")


def main():
    if "--uninstall" in sys.argv:
        if os.path.exists(LAUNCHER):
            os.remove(LAUNCHER)
        print("removed", LAUNCHER)
        return
    with open(LAUNCHER, "w", encoding="utf-8") as f:
        f.write('CreateObject("WScript.Shell").Run """%s"" ""%s""", 0, False\n' % (PYTHONW, BRIDGE))
    # Started through Explorer, not as our child: a bridge started from a Claude session died with the
    # Claude app on 07-Nov (the app closes everything it started). Explorer's copy belongs to Windows.
    subprocess.run(["explorer.exe", LAUNCHER])
    print("launcher written and bridge started:", LAUNCHER)


if __name__ == "__main__":
    main()

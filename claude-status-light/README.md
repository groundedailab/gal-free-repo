# Claude status light

Run 5-6 Claude Code sessions at once and still know which one needs you.

- [`lights/`](lights/): an always-on-top panel on the PC, one LED per session (green working, red your turn, blinking red permission). Start here; the screen needs it.
- [`display/`](display/): the same status on a Raspberry Pi Pico with a 240x240 screen ([wedgie](https://wedgie.dev) kit, MicroPython), fed over USB by `bridge.py`.

Limits: the Pico stays plugged in by USB and the PC must be on. Windows-tested.
Put your own device id in `display/settings.json`.

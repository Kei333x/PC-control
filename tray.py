"""Icon in the notification area (next to the clock) and automatic start at sign-in.

- Icon: opens the dashboard, shows the Sentinel status, closes the monitor. When a new critical event appears
  (graphics driver reset, WHEA error, unexpected shutdown, blue screen) it shows a notification.
  Requires the pystray library; without it the monitor still works, just without the icon.
- Automatic start: "MonitorProcessi" value in HKCU\\...\\Run that launches pythonw monitor.py --no-browser --tray.
"""
import os
import sys
import threading
import winreg

import journal

HERE = os.path.dirname(os.path.abspath(__file__))
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "MonitorProcessi"


def _pythonw():
    exe = sys.executable
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.isfile(cand) else exe


def autostart_command():
    return f'"{_pythonw()}" "{os.path.join(HERE, "monitor.py")}" --no-browser --tray'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, RUN_NAME)
            return bool(v)
    except OSError:
        return False


def set_autostart(enable):
    journal.check()  # raises before touching the registry if the change could not be recorded
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enable:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass
    journal.add("settings", "Monitor automatic start " + ("enabled" if enable else "disabled"),
                autostart_command() if enable else "")
    return autostart_enabled()


def _icon_image(alert=False):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 14, fill=(47, 111, 237, 255))
    # three bars, like a small activity chart
    for i, h in enumerate((22, 36, 28)):
        x = 14 + i * 13
        d.rounded_rectangle((x, 50 - h, x + 9, 50), 3, fill=(255, 255, 255, 255))
    if alert:
        d.ellipse((40, 2, 62, 24), fill=(210, 60, 60, 255), outline=(255, 255, 255, 255), width=2)
    return img


def _toggle_autostart(icon):
    try:
        set_autostart(not autostart_enabled())
    except journal.JournalError as e:
        icon.notify(f"Nothing was changed. {e}"[:250], "PC-control")


class Tray:
    def __init__(self, open_dashboard, sentinel, on_exit):
        self.open_dashboard = open_dashboard
        self.sentinel = sentinel
        self.on_exit = on_exit
        self.icon = None
        self.alert = False

    def available(self):
        try:
            import pystray  # noqa: F401
            return True
        except ImportError:
            return False

    def _status_text(self, _item=None):
        s = self.sentinel.summary()
        if not s["ok"]:
            return "Health: event log not readable" if s["error"] else "Health: reading…"
        n = s["since_boot"]
        return "Health: no critical errors since startup" if not n else f"Health: {n} critical events since startup"

    def _notify(self, new):
        self.alert = True
        if self.icon:
            self.icon.icon = _icon_image(True)
            labels = sorted({e["label"] for e in new})
            try:
                self.icon.notify(f"{len(new)} new event{'' if len(new) == 1 else 's'}: {', '.join(labels)}. Open the System health tab.",
                                 "PC-control")
            except Exception:
                pass

    def run(self):
        """Blocks the calling thread (must run on the main thread)."""
        import pystray
        open_dash = lambda *_: (setattr(self, "alert", False), self.icon and setattr(self.icon, "icon", _icon_image(False)), self.open_dashboard())
        menu = pystray.Menu(
            pystray.MenuItem("Open PC-control", open_dash, default=True),
            pystray.MenuItem(self._status_text, None, enabled=False),
            pystray.MenuItem("Start with Windows", lambda *_: _toggle_autostart(self.icon), checked=lambda _i: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", lambda *_: self._quit()),
        )
        self.icon = pystray.Icon("MonitorProcessi", _icon_image(False), "PC-control", menu)
        self.sentinel.listeners.append(self._notify)
        self.icon.run()

    def _quit(self):
        if self.icon:
            self.icon.stop()
        threading.Timer(0.3, self.on_exit).start()

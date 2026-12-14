"""Icona nell'area di notifica (vicino all'orologio) e avvio automatico all'accesso.

- Icona: apre la dashboard, mostra lo stato della sentinella, chiude il monitor. Quando compare un nuovo evento
  critico (reset del driver video, errore WHEA, spegnimento improvviso, schermata blu) mostra una notifica.
  Richiede la libreria pystray; senza, il monitor funziona lo stesso, solo senza icona.
- Avvio automatico: voce "MonitorProcessi" in HKCU\\...\\Run che lancia pythonw monitor.py --no-browser --tray.
"""
import os
import sys
import threading
import webbrowser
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
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enable:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass
    journal.add("settings", "Avvio automatico del monitor " + ("attivato" if enable else "disattivato"),
                autostart_command() if enable else "")
    return autostart_enabled()


def _icon_image(alert=False):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 14, fill=(47, 111, 237, 255))
    # tre barre, come un piccolo grafico di attività
    for i, h in enumerate((22, 36, 28)):
        x = 14 + i * 13
        d.rounded_rectangle((x, 50 - h, x + 9, 50), 3, fill=(255, 255, 255, 255))
    if alert:
        d.ellipse((40, 2, 62, 24), fill=(210, 60, 60, 255), outline=(255, 255, 255, 255), width=2)
    return img


class Tray:
    def __init__(self, url, sentinel, on_exit):
        self.url = url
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
            return "Salute: in lettura…"
        n = s["since_boot"]
        return "Salute: nessun errore critico dall'avvio" if not n else f"Salute: {n} eventi critici dall'avvio"

    def _notify(self, new):
        self.alert = True
        if self.icon:
            self.icon.icon = _icon_image(True)
            labels = sorted({e["label"] for e in new})
            try:
                self.icon.notify(f"{len(new)} nuov{'o evento' if len(new) == 1 else 'i eventi'}: {', '.join(labels)}. Apri la scheda Salute del sistema.",
                                 "Monitor Processi")
            except Exception:
                pass

    def run(self):
        """Blocca il thread chiamante (va eseguito nel thread principale)."""
        import pystray
        open_dash = lambda *_: (setattr(self, "alert", False), self.icon and setattr(self.icon, "icon", _icon_image(False)), webbrowser.open(self.url))
        menu = pystray.Menu(
            pystray.MenuItem("Apri Monitor Processi", open_dash, default=True),
            pystray.MenuItem(self._status_text, None, enabled=False),
            pystray.MenuItem("Avvia con Windows", lambda *_: set_autostart(not autostart_enabled()), checked=lambda _i: autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Esci", lambda *_: self._quit()),
        )
        self.icon = pystray.Icon("MonitorProcessi", _icon_image(False), "Monitor Processi", menu)
        self.sentinel.listeners.append(self._notify)
        self.icon.run()

    def _quit(self):
        if self.icon:
            self.icon.stop()
        threading.Timer(0.3, self.on_exit).start()

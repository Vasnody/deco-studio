# SPDX-License-Identifier: MIT
import sys
import time
from pathlib import Path

import deco_bt as bt
import mapping as m
import profiles

AUTO = profiles.CONFIG.parent.parent / "autostart" / "xppen-deco-bt-profiles.desktop"
STAMP = "X-Deco-Studio-Managed=true"


def autostart(on):
    if AUTO.exists() and STAMP not in AUTO.read_text():
        raise ValueError("Файл автозапуска создан другой программой")
    if not on:
        AUTO.unlink(missing_ok=True)
        return
    path = str(Path(sys.argv[0]).resolve())
    if any(c in path for c in '"$%\\\n\x60'):
        raise ValueError("Для автозапуска установите пакет")
    line = '"/usr/bin/python3" "' + path + '" --watch'
    profiles.atomic(
        AUTO,
        "[Desktop Entry]\nType=Application\nName=XP-Pen · Профили\nExec="
        + line
        + "\nTerminal=false\nNoDisplay=true\n"
        + STAMP
        + "\n",
    )


class Runtime:
    def __init__(self, readonly=False):
        self.readonly = readonly or not bt.x11()
        self.x = bt.open_display() if bt.x11() else None
        self.blue = bt.BlueZ()
        self.config = profiles.Settings.load()
        self.screens = self.displays()
        self.note = ""
        self.tablet = None
        self.sync_at = 0
        self.next_try = 0
        self.geometry_at = time.monotonic() + 15
        self.deadline = 0
        self.applied = None
        self.last_class = ""
        self.initialized = profiles.CONFIG.exists()
        self.tick()

    def displays(self):
        return m.displays() if self.x else [profiles.Screen("", 0, 0, 1920, 1080)]

    def tick(self):
        now = time.monotonic()
        try:
            if self.tablet and not self.tablet.hid.exists():
                self.tablet = None
                self.sync_at = 0
                self.applied = None
                self.note = "Планшет отключён"
            if now >= self.geometry_at:
                self.geometry_at = now + 15
                self.screens = self.displays()
            if not self.tablet:
                if now < self.sync_at:
                    return True
                self.sync_at = now + 2
                if not any(Path("/sys/bus/hid/devices").glob(bt.ID_PREFIX + "*")):
                    return True
                self.tablet = bt.select_tablet(self.blue.objects())
                if not self.tablet:
                    return True
                self.next_try = now + 0.65 if self.initialized else 0
            if self.readonly or now < self.next_try:
                return True
            if not self.initialized:
                self.config.profiles[self.config.current] = m.live_profile(
                    self.x, self.tablet, self.screens
                )
                self.initialized = True
                return True
            if not profiles.CONFIG.exists():
                return True
            focus = m.active_class(self.x) if self.config.switch else ""
            if focus and focus.casefold() not in (
                "deco-studio",
                "xppen-deco-bt",
                "deco_bt.py",
                "xppen-deco-bt.pyz",
            ):
                self.last_class = focus
            name = self.config.choose(self.last_class)
            tag = (self.tablet.hid, tuple(self.screens), name)
            if self.applied != tag and now >= self.deadline:
                info = m.apply(
                    self.x, self.tablet, self.config.profiles[name], self.screens, fallback=True
                )
                self.note = info or ("Активен профиль «" + name + "»")
                self.applied = tag
        except Exception as e:
            self.note = str(e)
            self.next_try = now + 4
        return True

    def apply(self, new, selected):
        if self.readonly:
            raise ValueError("В этом сеансе доступна только проверка пера")
        new.validate()
        p = new.profiles[selected]
        self.screens = self.displays()
        if not p.mouse:
            p.target(self.screens)

        def commit():
            if self.config.auto != new.auto or new.auto and not AUTO.exists():
                autostart(new.auto)
            try:
                new.save()
            except Exception:
                if self.config.auto != new.auto:
                    autostart(self.config.auto)
                raise

        if self.tablet and self.tablet.hid.exists():
            warn = m.apply(self.x, self.tablet, p, self.screens, commit=commit)
            self.applied = (self.tablet.hid, tuple(self.screens), selected)
            self.note = warn or "Применено и сохранено"
            self.deadline = time.monotonic() + 1.2
        else:
            commit()
            self.applied = None
            self.note = "Сохранено. Профиль применится при подключении."
        self.config = new
        self.last_class = p.window if new.switch else ""
        self.initialized = True

    def close(self):
        if self.x:
            self.x.close()

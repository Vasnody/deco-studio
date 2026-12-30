# SPDX-License-Identifier: MIT
"""Profile storage, pressure curves and geometry, independent of GTK and X11."""

import dataclasses as dc
import json
import os
import re
import tempfile
from pathlib import Path

# Calibrated from the MW's USB report 7: 22999 and 14300, unlike BLE 32767².
SIZE = (230.0, 143.0)
FULL = (0, 0, 32767, 32767)
ROTATIONS = {"none": "0°", "cw": "90°", "half": "180°", "ccw": "270°"}
ASPECTS = {
    "free": "Вся выбранная область",
    "screen": "Пропорции экрана",
    "16:9": "16 : 9",
    "16:10": "16 : 10",
    "4:3": "4 : 3",
    "3:2": "3 : 2",
    "1:1": "Квадрат 1 : 1",
}
CURVES = {
    "Очень мягко": (3, 55, 26, 96),
    "Мягко": (12, 40, 44, 90),
    "Чуть мягче": (20, 35, 55, 78),
    "Линейно": (0, 0, 100, 100),
    "Чуть жёстче": (35, 20, 78, 55),
    "Жёстко": (40, 12, 90, 44),
    "Очень жёстко": (55, 3, 96, 26),
}
ACTIONS = {
    "3": "Правая кнопка",
    "2": "Средняя кнопка",
    "1": "Левая кнопка",
    "dblclick": "Двойной щелчок",
    "key ctrl z": "Отменить  ·  Ctrl+Z",
    "key ctrl shift z": "Повторить  ·  Ctrl+Shift+Z",
    "key e": "Ластик Krita  ·  E",
    "key b": "Кисть  ·  B",
    "key +space": "Панорама  ·  пробел",
    "key +ctrl": "Удерживать Ctrl",
    "key +shift": "Удерживать Shift",
    "key +alt": "Удерживать Alt",
    "key bracketleft": "Уменьшить кисть  ·  [",
    "key bracketright": "Увеличить кисть  ·  ]",
    "pan": "Прокрутка пером",
    "4": "Колесо вверх",
    "5": "Колесо вниз",
    "0": "Отключить",
    "custom": "Своё сочетание…",
}
KEYS = {
    k.lower(): k
    for k in (
        "space",
        "Tab",
        "Return",
        "Escape",
        "BackSpace",
        "Delete",
        "Insert",
        "Home",
        "End",
        "Page_Up",
        "Page_Down",
        "Left",
        "Right",
        "Up",
        "Down",
        "minus",
        "equal",
        "bracketleft",
        "bracketright",
        "comma",
        "period",
        "slash",
        "semicolon",
        "backslash",
        "grave",
        *[f"F{i}" for i in range(1, 25)],
    )
}
MODS = ("ctrl", "alt", "shift", "super")
ROT = ("cw", "ccw")
CONFIG = (
    Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    / "xppen-deco-bt"
    / "profiles.json"
)
CONFIG_MAX = 512 * 1024


def shortcut(s):
    if not isinstance(s, str) or len(s) > 70:
        raise ValueError("Недопустимое сочетание клавиш")
    bits = [k.lower().strip() for k in s.split("+")]
    mods = bits[:-1]
    if len(set(mods)) != len(mods) or not all(k in MODS for k in mods):
        raise ValueError("Модификаторы — Ctrl, Shift, Alt или Super")
    key = bits[-1]
    if not re.fullmatch("[a-z0-9]", key) and key not in KEYS:
        raise ValueError("Введите сочетание латиницей, например Ctrl+Shift+S или F6")
    return "key " + " ".join([*mods, KEYS.get(key, key)])


def action(value):
    if value.startswith("@"):
        return shortcut(value[1:])
    if value not in ACTIONS or value == "custom":
        raise ValueError("Выберите действие кнопки")
    return "button 1 1" if value == "dblclick" else value


@dc.dataclass(frozen=True)
class Screen:
    name: str
    x: int
    y: int
    w: int
    h: int
    primary: bool = False

    @property
    def title(self):
        head = self.name or "Все мониторы"
        return f"{head}  ·  {self.w} × {self.h}" + ("  ★" if self.primary else "")


def bounded(v, lo, hi):
    return max(lo, min(hi, v))


def number(v, lo, hi):
    return type(v) is int and lo <= v <= hi


def quad(quad):
    return isinstance(quad, (tuple, list)) and len(quad) == 4 and all(type(n) is int for n in quad)


def pressure(curve, x):
    # Find the parameter yielding measured input x on the cubic Bézier.
    if x <= 0 or x >= 1:
        return bounded(x, 0.0, 1.0)

    def cubic(t, a, b):
        return t * (3 * (1 - t) * ((1 - t) * a + t * b) / 100 + t * t)

    lo, hi = 0.0, 1.0
    for _ in range(18):
        t = (lo + hi) / 2
        if cubic(t, curve[0], curve[2]) < x:
            lo = t
        else:
            hi = t
    return cubic((lo + hi) / 2, curve[1], curve[3])


@dc.dataclass
class Profile:
    monitor: str = ""
    screen: tuple = ()  # x, y, width, height in monitor-local pixels
    area: tuple = FULL  # native top left and bottom right, before rotation
    aspect: str = "free"
    rotation: str = "none"
    mouse: bool = False
    speed: int = 100
    curve: tuple = CURVES["Линейно"]
    eraser: str = ""
    threshold: int = 3
    samples: int = 1
    suppress: int = 0
    recalibrate: bool = False
    require_tip: bool = False
    lower: str = "2"
    upper: str = "3"
    window: str = ""

    def validate(self):
        if not all(type(v) is bool for v in (self.mouse, self.recalibrate, self.require_tip)):
            raise ValueError("Неверный переключатель профиля")
        for v in (self.monitor, self.rotation, self.aspect, self.lower, self.upper, self.window):
            if type(v) is not str or len(v) > 128 or not v.isprintable():
                raise ValueError("Неверное имя параметра")
        if type(self.eraser) is not str or (self.eraser and self.eraser not in CURVES):
            raise ValueError("Неизвестная кривая ластика")
        if self.rotation not in ROTATIONS or self.aspect not in ASPECTS:
            raise ValueError("Неизвестный поворот или пропорции")
        if not (
            number(self.samples, 1, 20)
            and number(self.suppress, 0, 100)
            and number(self.threshold, 0, 2047)
            and number(self.speed, 25, 100)
        ):
            raise ValueError("Параметр пера вне диапазона")
        if not quad(self.curve) or not all(0 <= n <= 100 for n in self.curve):
            raise ValueError("Точки кривой должны быть в пределах 0–100")
        if (
            not quad(self.area)
            or not all(0 <= n <= 32767 for n in self.area)
            or min(self.area[2] - self.area[0], self.area[3] - self.area[1]) < 328
        ):
            raise ValueError("Область планшета должна занимать не меньше 1 % по каждой оси")
        if not isinstance(self.screen, (tuple, list)) or (
            len(self.screen)
            and (
                not quad(self.screen)
                or min(self.screen) < 0
                or min(self.screen[2:]) < 16
                or max(self.screen) > 131072
            )
        ):
            raise ValueError("Минимальный размер области экрана 16 × 16 пикселей")
        action(self.lower)
        action(self.upper)
        return self

    def target(self, screens):
        found = next((m for m in screens if self.monitor == m.name), None)
        if not found:
            raise ValueError("Монитор " + self.monitor + " отключён")
        x, y, w, h = self.screen or (0, 0, found.w, found.h)
        if x + w > found.w or y + h > found.h:
            raise ValueError("Область выходит за границы монитора. Выберите «Весь экран».")
        return Screen(found.name, found.x + x, found.y + y, w, h)

    def effective(self, target):
        if self.mouse:
            return FULL
        if self.aspect == "free":
            return tuple(self.area)
        if self.aspect == "screen":
            ratio = target.w / target.h
        else:
            a, b = map(int, self.aspect.split(":"))
            ratio = a / b
        if self.rotation in ROT:
            ratio = 1 / ratio
        ratio *= SIZE[1] / SIZE[0]
        x, y, r, b = self.area
        width, height = min(r - x, round((b - y) * ratio)), min(b - y, round((r - x) / ratio))
        if min(width, height) < 8:
            raise ValueError("Слишком узкая область")
        x += (r - x - width) // 2
        y += (b - y - height) // 2
        return x, y, x + width, y + height

    def matrix(self, screens):
        desk = screens[0]
        t = desk if self.mouse else self.target(screens)
        return (t.w / desk.w, 0, t.x / desk.w, 0, t.h / desk.h, t.y / desk.h, 0, 0, 1)

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict) or set(d) - {f.name for f in dc.fields(cls)}:
            raise ValueError("Неизвестные параметры профиля")
        p = cls(**d).validate()
        p.curve, p.area, p.screen = map(tuple, (p.curve, p.area, p.screen))
        return p


def valid_name(s):
    return isinstance(s, str) and 0 < len(s.strip()) <= 48 and s.isprintable()


@dc.dataclass
class Settings:
    profiles: dict = dc.field(default_factory=lambda: {"Основной": Profile()})
    current: str = "Основной"
    auto: bool = False
    switch: bool = False

    def select(self, name):
        """Editing a per-app mapping must not reset the desktop fallback."""
        if not self.switch or not self.profiles[name].window:
            self.current = name
        elif self.profiles[self.current].window:
            self.current = next((k for k, p in self.profiles.items() if not p.window), name)

    def choose(self, wmclass=""):
        if self.switch and wmclass:
            for n, p in self.profiles.items():
                if p.window and wmclass.casefold() == p.window.casefold():
                    return n
        return self.current

    def validate(self):
        if (
            not self.profiles
            or len(self.profiles) > 50
            or not valid_name(self.current)
            or self.current not in self.profiles
        ):
            raise ValueError("Нужен основной профиль")
        if type(self.switch) is not bool or type(self.auto) is not bool:
            raise ValueError("Неверные флаги профилей")
        apps = set()
        for name, p in self.profiles.items():
            if not valid_name(name):
                raise ValueError("Название профиля должно содержать от 1 до 48 знаков")
            p.validate()
            if p.window:
                if p.window.casefold() in apps:
                    raise ValueError("Два профиля привязаны к " + p.window)
                apps.add(p.window.casefold())
        if self.switch and self.profiles[self.current].window:
            raise ValueError("Для автопереключения оставьте основной профиль без приложения.")
        return self

    @classmethod
    def load(cls, path=CONFIG):
        if not path.exists():
            return cls()
        if path.stat().st_size > CONFIG_MAX:
            raise ValueError("Слишком большой файл профилей")
        obj = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(obj, dict)
            or obj.get("version") != 2
            or not isinstance(obj.get("profiles"), dict)
        ):
            raise ValueError("Неподдерживаемый файл профилей")
        return cls(
            {n: Profile.from_dict(v) for n, v in obj["profiles"].items()},
            obj.get("current"),
            obj.get("auto", False),
            obj.get("switch", False),
        ).validate()

    def save(self, path=CONFIG):
        self.validate()
        data = json.dumps(dict(version=2, **dc.asdict(self)), ensure_ascii=False, indent=2) + "\n"
        if path.exists() and path == CONFIG:
            atomic(path.with_suffix(".previous.json"), path.read_text(encoding="utf-8"))
        atomic(path, data)


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        name = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)

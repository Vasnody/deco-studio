# SPDX-License-Identifier: MIT
"""Read, apply and verify a profile on a matched X11 tablet."""

import dataclasses as dc
import os
import re
import subprocess
from contextlib import suppress

import deco_bt as bt
from profiles import ACTIONS, CURVES, Profile, Screen, action, bounded


def run(*cmd):
    result = subprocess.run(
        [str(s) for s in cmd],
        capture_output=True,
        text=True,
        timeout=3,
        env={**os.environ, "LC_ALL": "C"},
    )
    if result.returncode or re.search(
        r"Bad(Value|Match|Device)|unknown (key|parameter)|invalid (key|argument)|unable to|not supported|does not exist|cannot find|could not|failed",
        result.stderr,
        re.I,
    ):
        raise RuntimeError((result.stderr or result.stdout or "Ошибка X11").strip()[:250])
    return result.stdout.strip()


def parse_screens(text):
    desktop = re.search(r"current\s+(\d+) x (\d+)", text)
    if not desktop:
        raise RuntimeError("Не удалось прочитать размер рабочего стола X11")
    screens = [Screen("", 0, 0, *map(int, desktop.groups()))]
    for m in re.finditer(r"^(\S+) connected (primary )?(\d+)x(\d+)([+-]\d+)([+-]\d+)", text, re.M):
        name, p, w, h, x, y = m.groups()
        screens.append(Screen(name, int(x), int(y), int(w), int(h), bool(p)))
    return screens


def displays():
    return parse_screens(run("/usr/bin/xrandr", "--query"))


XW = "/usr/bin/xsetwacom"
XI = "/usr/bin/xinput"
MATRIX = "Coordinate Transformation Matrix"
DECEL = "Device Accel Constant Deceleration"


def wacom(device, cmd, key, *args):
    return run(XW, cmd, device, *key.split(), *args)


def read_properties(device):
    data = run(XI, "list-props", device)
    result = {}
    for prop in (MATRIX, DECEL):
        m = re.search(r"^\s*" + re.escape(prop) + r" \(\d+\):\s*([^\n]+)", data, re.M)
        if m:
            result[prop] = tuple(float(x.strip()) for x in m[1].split(","))
    for k, prop in BUTTONS.items():
        m = re.search(r"^\s*" + re.escape(prop) + r" \(\d+\):\s*([0-9][0-9, ]*)", data, re.M)
        if m:
            result[k] = tuple(map(int, m[1].split(",")))
    if len(result.get(MATRIX, ())) != 9:
        raise RuntimeError("X11 не сообщил область монитора")
    return result


BUTTONS = {"Button 2": "Wacom button action 1", "Button 3": "Wacom button action 2"}


def codes(display, value):
    """Xwacom.h action codes, resolved across XKB groups, including US/RU."""
    from Xlib import XK

    down, button, key = 0x100000, 0x80000, 0x10000
    if value.isdigit():
        return (down | button | int(value),)
    if value == "button 1 1":
        return (down | button | 1, button | 1) * 2
    if value == "pan":
        return (0x50000,)
    if not value.startswith("key "):
        raise ValueError("Неизвестное назначение")
    result = []
    mods = {"ctrl": "Control_L", "alt": "Alt_L", "shift": "Shift_L", "super": "Super_L"}
    for part in value.split()[1:]:
        sym = part.lstrip("+")
        ks = XK.string_to_keysym(mods.get(sym, sym))
        kc = display.keysym_to_keycode(ks) if ks else 0
        if not kc:
            raise ValueError("Нет клавиши в раскладке — " + sym)
        result.append(down | key | kc)
        if not part.startswith("+") and sym not in mods:
            result.append(key | kc)
    return tuple(result)


def write(device, key, value):
    if key in BUTTONS:
        run(XI, "set-prop", "--type=int", "--format=32", device, BUTTONS[key], *value)
    elif key in (MATRIX, DECEL):
        run(XI, "set-prop", device, key, *[f"{v:.10g}" for v in value])
    else:
        wacom(device, "set", key, *value.split())


def equal(key, before, after):
    if key in (MATRIX, DECEL):
        return len(before) == len(after) and all(
            abs(x - y) < 0.000002 for x, y in zip(before, after, strict=True)
        )
    if key in BUTTONS:
        return before == after
    return before.lower() == after.lower()


def targets(p, screens, tool):
    p.validate()
    rect = screens[0] if p.mouse else p.target(screens)

    def fmt(seq):
        return " ".join(map(str, seq))

    values = {
        "Mode": "Relative" if p.mouse else "Absolute",
        "Area": fmt(p.effective(rect)),
        MATRIX: p.matrix(screens),
        DECEL: (100 / p.speed if p.mouse else 1.0,),
        "PressureCurve": fmt(p.curve),
        "PressureRecalibration": "on" if p.recalibrate else "off",
    }
    if tool == "eraser" and p.eraser:
        values["PressureCurve"] = fmt(CURVES[p.eraser])
    if tool == "stylus":
        values = {
            "Rotate": p.rotation,
            **values,
            "RawSample": str(p.samples),
            "Suppress": str(p.suppress),
            "Threshold": str(p.threshold),
            "TabletPCButton": "on" if p.require_tip else "off",
            "Button 2": action(p.lower),
            "Button 3": action(p.upper),
        }
    return values


def read_tool(device, values):
    result = read_properties(device)
    for k in values:
        if k in (MATRIX, DECEL) or k in BUTTONS:
            continue
        v = wacom(device, "get", k)
        if not v:
            raise RuntimeError("Не удалось прочитать " + k)
        result[k] = v
    return result


def device_ids(display, tablet):
    if not tablet.hid.exists():
        raise RuntimeError("Планшет отключён")
    ids = bt.tools_for(display, tablet.node, bt.MODEL + " Pen")
    if "stylus" not in ids:
        raise RuntimeError("X11 ещё не открыл перо XP-Pen")
    return ids


def apply(display, tablet, p, screens, *, fallback=False, commit=None):
    """Read both devices first, roll back on command/verification or file errors."""
    ids = device_ids(display, tablet)
    warning = ""
    p.validate()
    if not p.mouse:
        try:
            p.target(screens)
        except ValueError as ex:
            if not fallback:
                raise
            p = dc.replace(p, monitor="", screen=())
            warning = str(ex) + " Временно используется весь рабочий стол."
    plan = []
    for tool, device in ids.items():
        dest = targets(p, screens, tool)
        old = read_tool(device, dest)
        for key, val in dest.items():
            if key == DECEL and key not in old and val == (1.0,):
                continue
            if key not in old:
                raise RuntimeError("Свойство недоступно — " + key)
            if key in BUTTONS:
                val = codes(display, val)
            if key == "Threshold" and val == "0" and old[key] != "0":
                val = "1"
                warning += " Для нулевого порога нужно переподключение. Установлен минимум 1."
            if not equal(key, old[key], val):
                plan.append((device, key, old[key], val))
    plan.sort(key=lambda t: t[1] == "Threshold")
    changed = []
    try:
        if device_ids(display, tablet) != ids:
            raise RuntimeError("Планшет переподключён. Повторите попытку.")
        for device, key, old, val in plan:
            if not tablet.hid.exists():
                raise RuntimeError("Планшет отключён")
            changed.append((device, key, old))
            write(device, key, val)
        for device, key, _old, val in plan:
            if key in (MATRIX, DECEL) or key in BUTTONS:
                current = read_properties(device)[key]
            else:
                current = wacom(device, "get", key)
            if not equal(key, current, val):
                raise RuntimeError(f"Драйвер вернул {key} = {current} вместо {val}")
        if commit:
            commit()
    except Exception as exc:
        incomplete = []
        for device, key, old in reversed(changed):
            try:
                if device not in device_ids(display, tablet).values():
                    raise RuntimeError("Устройство изменилось")
                write(device, key, old)
            except Exception:
                incomplete.append(key)
        if incomplete:
            raise RuntimeError(f"{exc}. Проверьте восстановление: {', '.join(incomplete)}") from exc
        raise
    return warning


def live_profile(display, tablet, screens):
    ids = device_ids(display, tablet)
    old = read_tool(ids["stylus"], targets(Profile(), screens, "stylus"))
    p = Profile()
    p.curve = tuple(map(int, old["PressureCurve"].split()))
    if "eraser" in ids:
        eraser = tuple(map(int, wacom(ids["eraser"], "get", "PressureCurve").split()))
        if eraser != p.curve:
            p.eraser = next((k for k, v in CURVES.items() if v == eraser), "")
    p.rotation = old["Rotate"]
    p.area = tuple(map(int, old["Area"].split()))
    p.threshold = int(old["Threshold"])
    p.samples = int(old["RawSample"])
    p.suppress = int(old["Suppress"])
    p.recalibrate = old["PressureRecalibration"].lower() == "on"
    p.require_tip = old["TabletPCButton"].lower() == "on"
    p.mouse = old["Mode"].lower() == "relative"
    p.speed = bounded(round(100 / old.get(DECEL, (1.0,))[0]), 25, 100)
    for attr, key in [("lower", "Button 2"), ("upper", "Button 3")]:
        v = old[key]
        for name in ACTIONS:
            if name == "custom":
                continue
            with suppress(ValueError):
                if codes(display, action(name)) == v:
                    setattr(p, attr, name)
                    break
    m = old[MATRIX]
    desk = screens[0]
    region = tuple(round(q) for q in (m[2] * desk.w, m[5] * desk.h, m[0] * desk.w, m[4] * desk.h))
    for screen in screens:
        if region == (screen.x, screen.y, screen.w, screen.h):
            p.monitor = screen.name
            break
    else:
        p.screen = region
    return p.validate()


def active_class(display):
    from Xlib import X

    with suppress(Exception):
        prop = display.screen().root.get_full_property(
            display.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType
        )
        if prop and len(prop.value) and prop.value[0]:
            wc = display.create_resource_object("window", prop.value[0]).get_wm_class()
            if wc:
                return wc[-1]
    return ""


def window_classes(display):
    from Xlib import X

    result = {"krita"}
    if not display:
        return sorted(result)
    prop = display.screen().root.get_full_property(
        display.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType
    )
    if prop:
        for wid in prop.value:
            with suppress(Exception):
                wc = display.create_resource_object("window", wid).get_wm_class()
                if wc and wc[-1] and wc[-1].casefold() != "deco-studio":
                    result.add(wc[-1])
    return sorted(result, key=str.casefold)

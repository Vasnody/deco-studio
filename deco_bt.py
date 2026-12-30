#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""XP-Pen Deco Pro MW (Gen 2) / MT0962B, Bluetooth LE, Linux Mint X11."""

import argparse
import math
import os
import signal
import struct
import subprocess
import sys
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio, GLib

try:
    from gi.repository import GLibUnix

    signal_add = GLibUnix.signal_add
except (ImportError, AttributeError):
    # Some systems expose GLibUnix but still put the signal helper in GLib.
    signal_add = GLib.unix_signal_add

VERSION = "2.1.0"
MODEL = "Deco Pro MW (Gen 2)"
ID_PREFIX = "0005:28BD:0942."
MAX_XY, MAX_P = 32767, 16383
HID_PEN = bytes.fromhex("""
05 0d 09 02 a1 01 85 07 09 20 a1 01 09 42 09 44
09 45 09 3c 15 00 25 01 75 01 95 04 81 02 95 01
81 03 09 32 95 01 81 02 95 02 81 03 75 10 95 01
35 00 a4 05 01 09 30 65 13 55 0d 46 e9 b2 26 ff
7f 81 02 09 31 46 b8 6f 26 ff 7f 81 02 b4 09 30
45 00 26 ff 3f 81 42 09 3d 15 81 25 7f 75 08 95
01 81 02 09 3e 15 81 25 7f 81 02 c0 c0
""")
DEV, SERVICE = "org.bluez.Device1", "org.bluez.GattService1"
CHAR, DESC = "org.bluez.GattCharacteristic1", "org.bluez.GattDescriptor1"
PROP, OM = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"


def uuid(short):
    return "0000" + short + "-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True)
class Pen:
    inside: bool = False
    touch: bool = False
    eraser: bool = False
    first: bool = False
    second: bool = False
    x: int = 0
    y: int = 0
    pressure: int = 0
    tx: int = 0
    ty: int = 0


def decode(data):
    # GATT sends the nine bytes *after* Report ID 7. Bit 7 is seen on
    # actual hardware even though the report map labels it as padding.
    if len(data) != 9:
        raise ValueError("Неверная длина отчёта пера")
    f, x, y, p, tx, ty = struct.unpack("<BHHHbb", bytes(data))
    if not (f & 0x20):  # includes the tablet's 0xc0 proximity-out report
        return Pen()
    if x > MAX_XY or y > MAX_XY or p > MAX_P:
        raise ValueError("Отчёт вне диапазона")
    # 'Invert' selects the physical eraser. Some firmwares use 0x45
    # without 'Invert' for the second barrel switch.
    rubber = bool(f & 8)
    touch = bool(f & 1 or (rubber and f & 4))

    def tilt(n):
        return max(-90, min(90, n))

    return Pen(
        True,
        touch,
        rubber,
        bool(f & 2),
        bool(f & 4 and not rubber),
        x,
        y,
        p if touch else 0,
        tilt(tx),
        tilt(ty),
    )


class Stats:
    def __init__(self):
        self.count = self.peak = self.invalid = 0
        self.prev = None
        self.intervals = deque(maxlen=2000)

    def add(self, sample, now):
        self.count += 1
        self.peak = max(self.peak, sample.pressure)
        if sample.inside and self.prev is not None and 0 <= now - self.prev < 0.25:
            self.intervals.append((now - self.prev) * 1000)
        self.prev = now if sample.inside else None

    def summary(self):
        a = sorted(self.intervals)
        if not a or sum(a) <= 0:
            return "Проведите пером несколько кругов"
        return (
            f"{len(a) * 1000 / sum(a):.0f} отсч./с   ·   "
            f"95 % интервалов ≤ {a[math.ceil(0.95 * len(a)) - 1]:.1f} мс   ·   "
            f"макс. {a[-1]:.1f} мс"
        )


@dataclass(frozen=True)
class Tablet:
    path: str
    address: str
    hid: Path
    node: str


def select_tablet(objects, sysroot=Path("/sys/bus/hid/devices")):
    found = []
    for path, obj in objects.items():
        d = obj.get(DEV, {})
        if not (
            d.get("Paired")
            and d.get("Connected")
            and d.get("ServicesResolved")
            and d.get("Modalias", "").lower().startswith("usb:v28bdp0942")
        ):
            continue
        address = d["Address"].lower()
        for hid in sysroot.glob(ID_PREFIX + "*"):
            try:
                fields = dict(
                    line.split("=", 1)
                    for line in (hid / "uevent").read_text().splitlines()
                    if "=" in line
                )
                if fields.get("HID_UNIQ", "").lower() != address:
                    continue
                if HID_PEN not in (hid / "report_descriptor").read_bytes():
                    raise RuntimeError(
                        "У этой прошивки другой формат пера. Оставлен системный ввод."
                    )
                for node in hid.glob("input/input*/event*"):
                    if (node.parent / "name").read_text().strip().endswith(" Pen"):
                        found.append(Tablet(path, address, hid, "/dev/input/" + node.name))
            except OSError:
                continue  # unplug while enumerating
    if len(found) > 1:
        raise RuntimeError("Подключите один Deco Pro MW (Gen 2).")
    return found[0] if found else None


class BlueZ:
    def __init__(self):
        self.bus = None

    def connect(self):
        if self.bus is None:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    def call(self, path, iface, method, args=None, timeout=3000):
        self.connect()
        return self.bus.call_sync(
            "org.bluez", path, iface, method, args, None, Gio.DBusCallFlags.NONE, timeout, None
        ).unpack()

    def objects(self):
        return self.call("/", OM, "GetManagedObjects")[0]

    def pen_path(self, objects, tablet):
        # Resolve the reference dynamically. ATT handles change across firmware.
        for path, obj in objects.items():
            ref = obj.get(DESC, {})
            if not path.startswith(tablet.path + "/") or ref.get("UUID") != uuid("2908"):
                continue
            ch = ref.get("Characteristic")
            props = objects.get(ch, {}).get(CHAR, {})
            service = objects.get(props.get("Service"), {}).get(SERVICE, {})
            if (
                props.get("UUID") != uuid("2a4d")
                or "notify" not in props.get("Flags", [])
                or service.get("UUID") != uuid("1812")
                or service.get("Device") != tablet.path
            ):
                continue
            value = self.call(path, DESC, "ReadValue", GLib.Variant("(a{sv})", ({},)))[0]
            if bytes(value) == b"\x07\x01":
                return ch
        raise RuntimeError("BlueZ не открыл Bluetooth-отчёт пера №7.")

    def attach(self, path, callback):
        self.connect()
        sid = self.bus.signal_subscribe(
            "org.bluez", PROP, "PropertiesChanged", path, CHAR, Gio.DBusSignalFlags.NONE, callback
        )
        try:
            self.call(path, CHAR, "StartNotify")
        except Exception:
            self.bus.signal_unsubscribe(sid)
            raise
        return sid

    def detach(self, path, sid):
        self.bus.signal_unsubscribe(sid)
        with suppress(GLib.Error):
            self.call(path, CHAR, "StopNotify", timeout=700)


def x11():
    return bool(os.getenv("DISPLAY")) and os.getenv("XDG_SESSION_TYPE", "x11") == "x11"


def tools_for(screen, node, prefix):
    from Xlib import X
    from Xlib.ext import xinput as xi

    atom = screen.intern_atom("Device Node")
    results = {}
    for d in screen.xinput_query_device(xi.AllDevices).devices:
        if (
            d.use != xi.SlavePointer
            or not d.enabled
            or d.name not in (prefix + " stylus", prefix + " eraser")
        ):
            continue
        p = screen.xinput_get_device_property(d.deviceid, atom, X.AnyPropertyType, 0, 100)
        if p.value and p.value[1].rstrip(b"\x00") == os.fsencode(node):
            results[d.name.split()[-1]] = d.deviceid
    return results


def profile(ids, fast=True):
    # Limit changes to xsetwacom devices already checked by sysfs path.
    for device in ids.values():
        settings = (
            (("RawSample", 1), ("Suppress", 0), ("PressureRecalibration", "off"), ("Threshold", 3))
            if fast
            else (
                ("RawSample", 4),
                ("Suppress", 2),
                ("PressureRecalibration", "on"),
                ("Threshold", 26),
            )
        )
        for key, value in settings:
            proc = subprocess.run(
                ["/usr/bin/xsetwacom", "set", str(device), key, str(value)],
                capture_output=True,
                timeout=1.5,
            )
            if proc.returncode:
                raise RuntimeError("Не удалось применить " + key + " в X11.")


def open_display():
    if not x11():
        raise RuntimeError("Для обработки ввода нужна сессия X11.")
    from Xlib import display

    screen = display.Display()
    screen.xinput_query_version()
    return screen


def native(tablet, fast=True):
    screen = open_display()
    try:
        ids = tools_for(screen, tablet.node, MODEL + " Pen")
        if "stylus" not in ids:
            raise RuntimeError("X11 ещё не открыл перо XP-Pen.")
        profile(ids, fast)
    finally:
        screen.close()


class Driver:
    """Apply the X11 profile on hotplug. GATT is for pen diagnostics only."""

    def __init__(self, mode="native"):
        self.mode = mode
        self.blue = BlueZ()
        self.tablet = self.sid = self.path = None
        self.stats = Stats()
        self.sample = Pen()
        self.message = ""
        self.last_packet = self.next_check = 0.0
        self.check_id = 0

    def start(self):
        self.check_id = GLib.timeout_add(250, self.check)
        self.check()

    def detach(self):
        if self.sid:
            self.blue.detach(self.path, self.sid)
        self.tablet = self.sid = self.path = None
        self.sample = Pen()

    def stop(self):
        if self.check_id:
            GLib.source_remove(self.check_id)
            self.check_id = 0
        self.detach()
        self.next_check = 0

    def configure(self, mode):
        self.mode = mode
        self.message = ""
        self.next_check = 0
        if self.tablet and mode != "monitor" and x11():
            try:
                native(self.tablet, mode == "native")
            except Exception as exc:
                self.detach()
                self.message = str(exc)

    def check(self):
        try:
            now = time.monotonic()
            if self.tablet and not self.tablet.hid.exists():
                self.detach()
                self.next_check = 0
            if self.tablet:
                return True
            if now < self.next_check:
                return True
            self.next_check = now + 2
            objects = self.blue.objects()
            tablet = select_tablet(objects)
            if not tablet:
                self.message = "Ожидаю подключение по Bluetooth"
                return True
            if self.mode != "monitor" and x11():
                native(tablet, self.mode == "native")
            self.tablet = tablet
            self.message = ""
            self.stats = Stats()
            try:
                self.path = self.blue.pen_path(objects, tablet)
                self.sid = self.blue.attach(self.path, self.receive)
            except (GLib.Error, RuntimeError) as exc:
                # The input driver remains usable when BlueZ hides raw reports.
                self.message = "Нет телеметрии пера. " + str(exc)
        except Exception as exc:
            self.detach()
            self.message = str(exc)
            self.next_check = time.monotonic() + 3
        return True

    def receive(self, bus, sender, path, iface, name, args):
        if path != self.path or not self.sid:
            return
        now = time.monotonic()
        changes = args.unpack()[1]
        if changes.get("Notifying") is False:
            self.detach()
            self.message = "BlueZ остановил передачу, повторяю подключение."
            return
        data = changes.get("Value")
        if data is None:
            return
        try:
            sample = decode(data)
        except ValueError:
            self.stats.invalid += 1
            return
        self.sample = sample
        self.stats.add(sample, now)
        self.last_packet = now

    def state(self):
        if self.message:
            return self.message
        if not self.tablet:
            return "Проверяю подключение…"
        if self.mode == "monitor" or not x11():
            return "Проверка сигнала Bluetooth"
        return "Профиль рисования включён" if self.mode == "native" else "Исходные настройки X11"


def report(driver):
    s = driver.stats
    print(driver.state(), "·", s.summary(), flush=True)
    print(f"Отчёты {s.count}, ошибки {s.invalid}, пик нажима {s.peak} / {MAX_P}", flush=True)


def console(mode, seconds):
    driver = Driver(mode)
    loop = GLib.MainLoop()
    try:
        driver.start()
        report(driver)
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal_add(GLib.PRIORITY_DEFAULT, sig, loop.quit)
        if seconds:
            GLib.timeout_add_seconds(seconds, loop.quit)
        if seconds > 10:
            GLib.timeout_add_seconds(10, lambda: report(driver) or True)
        loop.run()
        report(driver)
    finally:
        driver.stop()


def reconnect(blue):
    """Reconnect only a previously paired tablet. Never change trust or remove a bond."""
    objects = blue.objects()
    candidates = [
        p
        for p, obj in objects.items()
        if (d := obj.get(DEV, {})).get("Paired")
        and d.get("Modalias", "").lower().startswith("usb:v28bdp0942")
    ]
    if len(candidates) != 1:
        raise RuntimeError("В настройках Bluetooth выберите один сопряжённый Deco Pro MW (Gen 2).")
    path = candidates[0]
    if objects[path][DEV].get("Connected"):
        blue.call(path, DEV, "Disconnect", timeout=10000)
        time.sleep(0.8)
    d = blue.objects().get(path, {}).get(DEV, {})
    if not d.get("Paired") or not d.get("Modalias", "").lower().startswith("usb:v28bdp0942"):
        raise RuntimeError("Сопряжённое устройство недоступно.")
    if not d.get("Connected"):
        try:
            blue.call(path, DEV, "Connect", timeout=18000)
        except GLib.Error:
            if not blue.objects().get(path, {}).get(DEV, {}).get("Connected"):
                raise


def main():
    parser = argparse.ArgumentParser(description="XP-Pen Deco Pro MW (Gen 2) по Bluetooth")
    parser.add_argument(
        "--mode",
        choices=("native", "standard", "monitor"),
        default=None,
        help="режим обработки пера",
    )
    parser.add_argument("--version", action="version", version=f"Deco Studio {VERSION}")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--watch", action="store_true", help="применять сохранённые профили в фоне")
    group.add_argument("--screens", action="store_true", help="список мониторов X11")
    group.add_argument("--profile", metavar="ИМЯ", help="разово применить сохранённый профиль")
    group.add_argument("--profiles", action="store_true", help="список профилей")
    group.add_argument("--saved", action="store_true", help="применить настройки из профиля")
    group.add_argument("--console", action="store_true", help="запуск без окна")
    group.add_argument(
        "--test", type=int, metavar="СЕК", help="замер Bluetooth без изменения ввода"
    )
    group.add_argument(
        "--status", action="store_true", help="проверить идентификаторы и формат пера"
    )
    group.add_argument("--apply", action="store_true", help="применить профиль рисования и выйти")
    group.add_argument("--restore", action="store_true", help="вернуть исходные параметры X11")
    group.add_argument(
        "--reconnect", action="store_true", help="переподключить сопряжённый Deco Pro"
    )
    args = parser.parse_args()
    if args.test is not None and not 1 <= args.test <= 3600:
        parser.error("Допустимое время проверки 1–3600 секунд")
    if args.screens or args.profiles or args.profile or args.saved:
        import mapping
        import profiles

        if args.screens:
            for m in mapping.displays():
                print(m.title, m.x, m.y)
            return
        if not profiles.CONFIG.is_file():
            raise ValueError(
                "Нет сохранённых профилей. Сначала нажмите «Применить» в окне Deco Studio."
            )
        cfg = profiles.Settings.load()
        if args.profiles:
            for n, p in cfg.profiles.items():
                print("*" if n == cfg.current else " ", n, p.window)
        else:
            name = args.profile or cfg.current
            if name not in cfg.profiles:
                raise ValueError("Нет профиля с таким именем")
            t = select_tablet(BlueZ().objects())
            if not t:
                raise RuntimeError("Планшет отключён")
            s = open_display()
            try:
                print(
                    mapping.apply(s, t, cfg.profiles[name], mapping.displays())
                    or "Применён профиль " + name
                )
            finally:
                s.close()
    elif args.reconnect:
        reconnect(BlueZ())
    elif args.restore or args.status or args.apply:
        blue = BlueZ()
        objects = blue.objects()
        t = select_tablet(objects)
        if not t:
            sys.exit("Подключите Deco Pro MW (Gen 2) по Bluetooth в настройках Mint.")
        if args.apply:
            native(t)
            print("Применён профиль рисования для Bluetooth-пера XP-Pen.")
        elif args.restore:
            native(t, False)
            print("Возвращены RawSample 4, Suppress 2, PressureRecalibration on и Threshold 26.")
        else:
            print(MODEL, "·", t.hid.name, "·", t.node)
            print("Отчёт 7 ·", blue.pen_path(objects, t).split("/")[-1], "· нажим 0–16383")
            print("Сеанс X11 —", "да" if x11() else "нет")
    elif args.test:
        console("monitor", args.test)
    elif args.console:
        console(args.mode or ("native" if x11() else "monitor"), 0)
    else:
        from studio_ui import gui

        return gui(args.mode, args.watch)


def entry():
    try:
        return main()
    except (
        OSError,
        RuntimeError,
        GLib.Error,
        ImportError,
        ValueError,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"XP-Pen Bluetooth — {error}")


if __name__ == "__main__":
    sys.modules["deco_bt"] = sys.modules[__name__]
    sys.exit(entry())

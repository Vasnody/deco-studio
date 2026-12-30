#!/usr/bin/python3
# SPDX-License-Identifier: MIT
import dataclasses as dc
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import mapping as m
import profiles

SCREENS = m.parse_screens("""Screen 0: minimum 320 x 200, current 3000 x 1920, maximum 16384 x 16384
HDMI-1 connected primary 1920x1080+0+420 (normal left inverted right x axis y axis)
DP-1 connected 1080x1920+1920+0 left
eDP-1 connected (normal)
HDMI-2 disconnected
""")


class Areas(unittest.TestCase):
    def test_screens(self):
        desk, left, right = SCREENS
        self.assertTrue(left.primary)
        self.assertEqual(right, profiles.Screen("DP-1", 1920, 0, 1080, 1920))
        self.assertEqual(profiles.Profile().matrix(SCREENS), (1, 0, 0, 0, 1, 0, 0, 0, 1))
        self.assertEqual(
            profiles.Profile(monitor="DP-1").matrix(SCREENS), (0.36, 0, 0.64, 0, 1.0, 0, 0, 0, 1)
        )

    def test_selected(self):
        p = profiles.Profile(monitor="HDMI-1", screen=(300, 120, 1200, 650))
        self.assertEqual(p.target(SCREENS), profiles.Screen("HDMI-1", 300, 540, 1200, 650))
        self.assertEqual(p.matrix(SCREENS), (0.4, 0, 0.1, 0, 650 / 1920, 540 / 1920, 0, 0, 1))
        for tool in ["stylus", "eraser"]:
            self.assertEqual(m.targets(p, SCREENS, tool)[m.MATRIX], p.matrix(SCREENS))

    def test_rotation(self):
        for rotation in profiles.ROTATIONS:
            for monitor in ["HDMI-1", "DP-1", ""]:
                for area in [profiles.FULL, (411, 1200, 21550, 17600)]:
                    with self.subTest(rotation=rotation, monitor=monitor, area=area):
                        p = profiles.Profile(
                            monitor=monitor, rotation=rotation, area=area, aspect="screen"
                        )
                        t = p.target(SCREENS)
                        x, y, r, b = p.effective(t)
                        w, h = profiles.SIZE
                        ratio = (r - x) * w / ((b - y) * h)
                        if rotation in profiles.ROT:
                            ratio = 1 / ratio
                        self.assertAlmostEqual(ratio, t.w / t.h, delta=0.001)
                        self.assertLessEqual(abs((x + r) - (area[0] + area[2])), 1)
                        self.assertLessEqual(abs((y + b) - (area[1] + area[3])), 1)
                        self.assertTrue(area[0] <= x < r <= area[2] and area[1] <= y < b <= area[3])

    def test_explicit(self):
        p = profiles.Profile(aspect="1:1")
        x, y, r, b = p.effective(SCREENS[0])
        self.assertAlmostEqual((r - x) * 230 / (b - y) / 143, 1, places=4)

    def test_relative(self):
        p = profiles.Profile(
            monitor="disconnected", mouse=True, area=(30, 30, 5000, 9000), speed=50
        )
        for tool in ["stylus", "eraser"]:
            t = m.targets(p, SCREENS, tool)
            self.assertEqual(t["Mode"], "Relative")
            self.assertEqual(t["Area"], "0 0 32767 32767")
            self.assertEqual(t[m.DECEL], (2.0,))

    def test_outside_monitor(self):
        for p in (
            profiles.Profile(monitor="DP-2"),
            profiles.Profile(monitor="DP-1", screen=(140, 0, 1050, 1920)),
        ):
            with self.assertRaises(ValueError):
                p.target(SCREENS)

    def test_invalid(self):
        for d in [
            {"area": [0, 0, 0, 0]},
            {"area": [10, 20, 500, 32999]},
            {"pressure": 0},
            {"speed": 0},
            {"threshold": -1},
            {"suppress": 123},
            {"curve": [1, 2, 3]},
            {"screen": [10, 10, True, 100]},
            {"rotation": "bad"},
            {"mouse": 1},
            {"window": "app\n"},
            {"upper": "@Ctrl+NoSuchKey"},
            {"upper": "key e ; x"},
        ]:
            with self.assertRaises(ValueError):
                profiles.Profile.from_dict(d)

    def test_curve_presets(self):
        for _name, c in profiles.CURVES.items():
            vals = [profiles.pressure(c, i / 100) for i in range(101)]
            self.assertEqual((vals[0], vals[-1]), (0, 1))
            self.assertEqual(vals, sorted(vals))
        self.assertAlmostEqual(profiles.pressure(profiles.CURVES["Линейно"], 0.43), 0.43, places=5)
        self.assertGreater(profiles.pressure(profiles.CURVES["Мягко"], 0.5), 0.5)
        self.assertLess(profiles.pressure(profiles.CURVES["Жёстко"], 0.5), 0.5)

    def test_actions(self):
        self.assertEqual(profiles.shortcut("Ctrl + Shift + B"), "key ctrl shift b")
        self.assertEqual(profiles.action("@Ctrl+F1"), "key ctrl F1")
        display = Mock()
        from Xlib import XK

        display.keysym_to_keycode.side_effect = lambda ks: {XK.XK_Control_L: 37, XK.XK_z: 52}.get(
            ks, 0
        )
        self.assertEqual(m.codes(display, "key ctrl z"), (1114149, 1114164, 65588))
        self.assertEqual(m.codes(display, "2"), (1572866,))
        self.assertEqual(m.codes(display, "button 1 1"), (1572865, 524289) * 2)
        with self.assertRaises(ValueError):
            m.codes(display, "key ctrl b")

    def test_profiles(self):
        with tempfile.TemporaryDirectory() as d:
            fn = Path(d) / "profiles.json"
            cfg = profiles.Settings()
            cfg.profiles["Рисование"] = profiles.Profile(
                window="krita",
                aspect="screen",
                curve=profiles.CURVES["Мягко"],
                lower="@Ctrl+Shift+S",
                mouse=False,
            )
            cfg.switch = True
            cfg.save(fn)
            self.assertEqual(cfg, profiles.Settings.load(fn))
            self.assertEqual(fn.stat().st_mode & 0o777, 0o600)
            self.assertEqual(cfg.choose("KRITA"), "Рисование")
            self.assertEqual(cfg.choose("browser"), cfg.current)
            cfg.profiles["Test"] = profiles.Profile(window="Krita")
            with self.assertRaises(ValueError):
                cfg.save(fn)
            self.assertNotIn("Test", profiles.Settings.load(fn).profiles)


class Transaction(unittest.TestCase):
    def setUp(self):
        self.ids = {"stylus": 70, "eraser": 71}
        self.base = profiles.Profile()
        self.tab = Mock()
        self.x = Mock()
        self.old = {}
        for name, i in self.ids.items():
            p = m.targets(self.base, SCREENS, name)
            self.old[i] = {k: (m.codes(self.x, v) if k in m.BUTTONS else v) for k, v in p.items()}
        self.values = {i: v.copy() for i, v in self.old.items()}

        def write(i, k, v):
            self.values[i][k] = v

        def get(i, cmd, k):
            return self.values[i][k]

        mocks = patch.multiple(
            m,
            device_ids=Mock(return_value=self.ids),
            read_properties=lambda i: self.values[i].copy(),
            wacom=get,
            write=write,
        )
        mocks.start()
        self.addCleanup(mocks.stop)

    def test_restore_command_error(self):
        p = dc.replace(
            self.base, monitor="HDMI-1", aspect="screen", samples=8, curve=profiles.CURVES["Мягко"]
        )

        def fail(i, k, v):
            if k == "PressureCurve" and i == 71 and v != "0 0 100 100":
                raise RuntimeError("test")
            self.values[i][k] = v

        commit = Mock()
        with patch.object(m, "write", fail), self.assertRaises(RuntimeError):
            m.apply(self.x, self.tab, p, SCREENS, commit=commit)
        self.assertEqual(self.values, self.old)
        commit.assert_not_called()

    def test_restore_file_error(self):
        with self.assertRaises(OSError):
            m.apply(
                self.x,
                self.tab,
                profiles.Profile(monitor="DP-1", rotation="cw"),
                SCREENS,
                commit=Mock(side_effect=OSError()),
            )
        self.assertEqual(self.values, self.old)

    def test_zero_on_new_connection(self):
        self.values[70]["Threshold"] = "0"
        with patch.object(m, "write") as write:
            m.apply(self.x, self.tab, profiles.Profile(threshold=0), SCREENS)
            write.assert_not_called()

    def test_zero_needs_reconnect(self):
        result = m.apply(self.x, self.tab, profiles.Profile(threshold=0), SCREENS)
        self.assertIn("переподключение", result)
        self.assertEqual(self.values[70]["Threshold"], "1")

    def test_missing_screen(self):
        p = profiles.Profile(monitor="DP-1", screen=(10, 200, 600, 850))
        m.apply(self.x, self.tab, p, SCREENS)
        self.assertNotEqual(self.values, self.old)
        result = m.apply(self.x, self.tab, p, SCREENS[:2], fallback=True)
        self.assertIn("отключён", result)
        self.assertEqual(self.values, self.old)
        self.assertEqual(p.monitor, "DP-1")

    def test_usb_never_targeted(self):
        with (
            patch.object(m, "device_ids", side_effect=RuntimeError()),
            patch.object(m, "write") as write,
        ):
            with self.assertRaises(RuntimeError):
                m.apply(self.x, self.tab, self.base, SCREENS)
            write.assert_not_called()

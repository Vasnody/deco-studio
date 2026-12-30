# SPDX-License-Identifier: MIT
"""Use a private X server and simulated devices. Never access a real BlueZ device."""

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import deco_bt
import profiles


@unittest.skipUnless(os.environ.get("DECO_UI_TEST") == "1", "Run via make test-ui")
class Interface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import studio_ui as ui

        cls.ui = ui
        cls.app = ui.Gtk.Application()
        cls.app.register()
        cls.app.finished = lambda: None
        css = ui.Gtk.CssProvider()
        css.load_from_data(ui.CSS)
        ui.Gtk.StyleContext.add_provider_for_screen(
            ui.Gdk.Screen.get_default(), css, ui.Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def setUp(self):
        self.errors = []
        exc = patch.object(sys, "excepthook", lambda _, e, tb: self.errors.append(e))
        exc.start()
        self.addCleanup(exc.stop)
        screen = profiles.Screen("", 0, 0, 1920, 1080)
        screens = [screen, profiles.Screen("HDMI-1", 0, 0, 1920, 1080, True)]
        self.app.rt = SimpleNamespace(
            x=None,
            config=profiles.Settings(),
            initialized=True,
            screens=screens,
            displays=lambda: screens,
            readonly=False,
            tablet=True,
            applied=None,
            note="",
        )
        self.driver = SimpleNamespace(
            start=Mock(),
            stop=Mock(),
            sample=deco_bt.Pen(),
            sid=None,
            stats=deco_bt.Stats(),
            check_id=0,
            state=lambda: "Проверка сигнала Bluetooth",
        )
        driver = patch.object(deco_bt, "Driver", return_value=self.driver)
        driver.start()
        self.addCleanup(driver.stop)

    def open(self, mode=None):
        self.panel = self.ui.Studio(self.app, mode)
        self.addCleanup(self.panel.destroy)
        self.pump()
        return self.panel

    def pump(self):
        gtk = self.ui.Gtk
        end = time.monotonic() + 0.12
        while time.monotonic() < end:
            while gtk.events_pending():
                gtk.main_iteration_do(False)
            time.sleep(0.005)
        if self.errors:
            raise self.errors[0]

    def snapshot(self, name):
        dest = os.environ.get("DECO_SCREENSHOTS")
        if not dest:
            return
        w, h = self.panel.get_size()
        image = self.ui.Gdk.pixbuf_get_from_window(self.panel.get_window(), 0, 0, w, h)
        image.savev(str(Path(dest) / (name + ".png")), "png", [], [])

    def test_tabs_and_mappings(self):
        w = self.open()
        for i in range(5):
            w.go(i)
            self.pump()
            self.assertEqual(w.page, i)
        w.go(0)
        w.monitor.set_active_id("HDMI-1")
        w.aspect.set_active_id("screen")
        self.pump()
        tablet = w.regions[1][0]
        self.assertEqual(tablet.region, (0, 0, 32767, 32767))
        self.assertGreater(tablet.fitted[1], 0)
        self.assertLess(tablet.fitted[3], 32767)
        self.assertIn("После подгонки", w.area_detail.get_text())
        self.snapshot("area")
        w.dragged(False, (20, 50, 1000, 900))
        w.dragged(True, (3277, 0, 29490, 32767))
        w.go(1)
        w.set_curve(profiles.CURVES["Мягко"])
        self.pump()
        self.snapshot("pressure")
        w.bindings[0][0].set_active_id("custom")
        w.bindings[0][1].set_text("Ctrl+Shift+S")
        w.capture()
        self.assertEqual(w.p.validate().screen, (20, 50, 980, 850))
        self.assertEqual(w.p.lower, "@Ctrl+Shift+S")
        self.assertEqual(w.p.monitor, "HDMI-1")
        self.assertEqual(w.p.curve, profiles.CURVES["Мягко"])
        w.cancel()
        w.capture()
        self.assertEqual(w.p, profiles.Profile())

    def test_picker(self):
        w = self.open()
        w.pick_screen()
        self.pump()
        pick = w.picker
        pick.begin(None, SimpleNamespace(button=1, x_root=22, y_root=56))
        pick.finish(None, SimpleNamespace(button=1, x_root=1022, y_root=756))
        self.assertEqual(w.rectangle(False), (22, 56, 1000, 700))

    def test_preview_mode(self):
        self.app.rt.readonly = True
        w = self.open("monitor")
        self.assertFalse(w.apply_btn.get_sensitive())
        self.assertEqual(w.stack.get_current_page(), 4)

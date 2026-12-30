# SPDX-License-Identifier: MIT
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import profiles
import runtime
from profiles import Profile, Settings


class ProfileSelection(unittest.TestCase):
    def test_editing_app_keeps_chosen_desktop_profile(self):
        cfg = Settings(
            {"Wide": Profile(), "Left": Profile(), "Art": Profile(window="krita")},
            "Left",
            switch=True,
        )
        cfg.select("Art")
        self.assertEqual(cfg.choose("Krita"), "Art")
        self.assertEqual(cfg.choose("Firefox"), "Left")

    def test_switching_needs_an_unbound_profile(self):
        cfg = Settings({"Art": Profile(window="krita")}, "Art", switch=True)
        with self.assertRaises(ValueError):
            cfg.validate()
        cfg.profiles["Wide"] = Profile()
        cfg.select("Art")
        self.assertEqual(cfg.validate().current, "Wide")

    def test_existing_user_configuration_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "profiles.json"
            with patch.object(profiles, "CONFIG", config):
                cfg = Settings()
                cfg.save(config)
                cfg.profiles[cfg.current].threshold = 17
                cfg.save(config)
                self.assertEqual(Settings.load(config), cfg)
                self.assertEqual(Settings.load(config.with_suffix(".previous.json")), Settings())

    def test_atomic_save_error(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "profiles.json"
            path.write_text("before")
            with (
                patch("profiles.os.replace", side_effect=OSError("test")),
                self.assertRaises(OSError),
            ):
                profiles.atomic(path, "after")
            self.assertEqual(path.read_text(), "before")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_autostart_respects_foreign_entry(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.desktop"
            path.write_text("custom")
            with patch.object(runtime, "AUTO", path), self.assertRaises(ValueError):
                runtime.autostart(False)
            self.assertEqual(path.read_text(), "custom")

    def test_application_changes_after_success_only(self):
        rt = runtime.Runtime.__new__(runtime.Runtime)
        rt.readonly = False
        rt.config = Settings()
        rt.tablet = None
        rt.last_class = "Before"
        rt.displays = lambda: [profiles.Screen("", 0, 0, 100, 100)]
        cfg = Settings({"Desk": Profile(), "Art": Profile(window="krita")}, "Desk", switch=True)
        with patch.object(cfg, "save", side_effect=OSError()), self.assertRaises(OSError):
            rt.apply(cfg, "Art")
        self.assertEqual(rt.last_class, "Before")
        with patch.object(cfg, "save"):
            rt.apply(cfg, "Art")
        self.assertEqual(rt.last_class, "krita")

    def test_diag_mode_never_applies(self):
        rt = runtime.Runtime.__new__(runtime.Runtime)
        rt.readonly = True
        rt.tablet = Mock()
        with patch("mapping.apply") as apply, self.assertRaises(ValueError):
            rt.apply(Settings(), "Основной")
        apply.assert_not_called()

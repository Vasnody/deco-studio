# SPDX-License-Identifier: MIT
import runpy
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import deco_bt as app

BASE = Path(__file__).parent
MAP = bytes.fromhex((BASE / "bluetooth.hex").read_text())
USB = bytes.fromhex((BASE / "usb-pen.hex").read_text())
LINK = runpy.run_path(str(BASE.parent / "deco-link"))


def pkt(flags=0xA1, x=123, y=456, pressure=777, tx=-15, ty=38):
    return struct.pack("<BHHHbb", flags, x, y, pressure, tx, ty)


class StartupTest(unittest.TestCase):
    def test_glib_unix_without_signal_add(self):
        glib = SimpleNamespace(unix_signal_add=Mock())
        repository = SimpleNamespace(Gio=app.Gio, GLib=glib, GLibUnix=SimpleNamespace())
        with patch.dict(sys.modules, {"gi.repository": repository}):
            module = runpy.run_path(str(BASE.parent / "deco_bt.py"))
        self.assertIs(module["signal_add"], glib.unix_signal_add)


class DeviceTest(unittest.TestCase):
    def test_map(self):
        self.assertIn(app.HID_PEN, MAP)
        self.assertNotIn(app.HID_PEN, USB)

    def test_match(self):
        with tempfile.TemporaryDirectory() as dirname:
            root = Path(dirname)
            h = root / (app.ID_PREFIX + "0011")
            i = h / "input" / "input38"
            (i / "event44").mkdir(parents=True)
            (i / "name").write_text(app.MODEL + " Pen\n")
            (h / "uevent").write_text("HID_UNIQ=01:02:03:04:05:ab\n")
            (h / "report_descriptor").write_bytes(MAP)
            dev = {
                "Address": "01:02:03:04:05:AB",
                "Paired": True,
                "Connected": True,
                "ServicesResolved": True,
                "Modalias": "usb:v28BDp0942d0001",
            }

            def select(**changes):
                return app.select_tablet({"/dev": {app.DEV: dev | changes}}, root)

            self.assertEqual(select().node, "/dev/input/event44")
            self.assertIsNone(select(Paired=False))
            self.assertIsNone(select(Connected=False))
            self.assertIsNone(select(Modalias="usb:v28BDp0943d0001"))
            self.assertIsNone(select(Address="01:02:03:04:05:FF"))
            (h / "report_descriptor").write_bytes(USB)
            with self.assertRaises(RuntimeError):
                select()

    def test_gatt(self):
        dev = app.Tablet("/bt/dev", "aa", Path("/test"), "event10")
        data = {"/bt/dev/s": {app.SERVICE: {"UUID": app.uuid("1812"), "Device": dev.path}}}
        refs = {}
        for n in (6, 9, 7):
            ch = f"/bt/dev/s/c{n}"
            data[ch] = {
                app.CHAR: {"Service": "/bt/dev/s", "Flags": ["notify"], "UUID": app.uuid("2a4d")}
            }
            data[ch + "/ref"] = {app.DESC: {"Characteristic": ch, "UUID": app.uuid("2908")}}
            refs[ch + "/ref"] = [n, 1]
        blue = app.BlueZ.__new__(app.BlueZ)
        blue.call = lambda path, *args: (refs[path],)
        self.assertEqual(blue.pen_path(data, dev), "/bt/dev/s/c7")
        refs["/bt/dev/s/c7/ref"] = [7, 2]
        with self.assertRaises(RuntimeError):
            blue.pen_path(data, dev)

    def test_profile(self):
        with patch("deco_bt.subprocess.run", return_value=Mock(returncode=0)) as run:
            app.profile({"stylus": 82})
            self.assertEqual(
                [x.args[0][-2:] for x in run.call_args_list],
                [
                    ["RawSample", "1"],
                    ["Suppress", "0"],
                    ["PressureRecalibration", "off"],
                    ["Threshold", "3"],
                ],
            )

    def test_original_profile(self):
        with patch("deco_bt.subprocess.run", return_value=Mock(returncode=0)) as run:
            app.profile({"stylus": 82}, False)
            self.assertEqual(
                [x.args[0][-2:] for x in run.call_args_list],
                [
                    ["RawSample", "4"],
                    ["Suppress", "2"],
                    ["PressureRecalibration", "on"],
                    ["Threshold", "26"],
                ],
            )

    def test_only_one_profile_application_per_connection(self):
        t = app.Tablet("/dev1", "aa", Mock(), "/dev/input/event33")
        with (
            patch("deco_bt.BlueZ") as blue,
            patch("deco_bt.select_tablet", return_value=t),
            patch("deco_bt.x11", return_value=True),
            patch("deco_bt.native") as native,
        ):
            d = app.Driver()
            d.check()
            d.check()
            native.assert_called_once_with(t, True)
            d.configure("monitor")
            native.assert_called_once()
            d.configure("standard")
            native.assert_called_with(t, False)
            d.detach()
            blue.return_value.detach.assert_called_once()

    def test_monitor_does_not_change_profile(self):
        t = app.Tablet("/dev1", "aa", Mock(), "/dev/input/event33")
        with (
            patch("deco_bt.BlueZ"),
            patch("deco_bt.select_tablet", return_value=t),
            patch("deco_bt.x11", return_value=True),
            patch("deco_bt.native") as native,
        ):
            d = app.Driver("monitor")
            d.check()
            native.assert_not_called()
            d.detach()


class Signals(unittest.TestCase):
    def test_maximum(self):
        s = app.decode(pkt(x=32767, y=32767, pressure=16383, tx=60, ty=-60))
        self.assertEqual(
            (s.inside, s.touch, s.x, s.y, s.pressure, s.tx, s.ty),
            (True, True, 32767, 32767, 16383, 60, -60),
        )

    def test_empty(self):
        for f in (0, 0xC0, 0x01):
            self.assertEqual(app.decode(pkt(f)), app.Pen())

    def test_buttons(self):
        self.assertTrue(app.decode(pkt(0xA2)).first)
        self.assertTrue(app.decode(pkt(0xA4)).second)
        self.assertTrue(app.decode(pkt(0xAC)).eraser)
        self.assertFalse(app.decode(pkt(0xAC)).second)
        self.assertFalse(app.decode(pkt(0xA4)).touch)

    def test_bad(self):
        for p in (b"", pkt()[:-1], pkt() + b"0", pkt(x=65535), pkt(y=32768), pkt(pressure=16384)):
            with self.assertRaises(ValueError):
                app.decode(p)

    def test_contact(self):
        hover = app.decode(pkt(0xA0))
        self.assertEqual(hover.pressure, 0)
        self.assertFalse(hover.touch)
        self.assertEqual(app.decode(pkt(pressure=95)).pressure, 95)

    def test_stats(self):
        s = app.Stats()
        for i in range(20):
            s.add(app.decode(pkt()), i * 0.005)
        s.add(app.Pen(), 1)
        s.add(app.decode(pkt()), 3)
        self.assertIn("200 отсч.", s.summary())
        self.assertEqual(s.peak, 777)


class Radio(unittest.TestCase):
    def test_apply_and_forget(self):
        main = LINK["main"]
        with tempfile.TemporaryDirectory() as dirname:
            setting = Path(dirname) / "record"
            mac = "11:22:33:44:55:66"
            target = Mock(return_value=("hci2", 345, mac))
            hci = Mock()
            with (
                patch.dict(
                    main.__globals__,
                    {
                        "SETTING": setting,
                        "target": target,
                        "hci": hci,
                        "confirmed": Mock(return_value=12),
                        "monitor": Mock(),
                    },
                ),
                patch("os.geteuid", return_value=0),
                patch("builtins.print"),
            ):
                with patch.object(sys, "argv", ["deco-link", "--remember", "15"]):
                    main()
                self.assertEqual(setting.read_text(), mac + " 15\n")
                self.assertEqual(setting.stat().st_mode & 0o777, 0o600)
                hci.assert_called_once_with(
                    "-i",
                    "hci2",
                    "lecup",
                    "--handle=345",
                    "--min=12",
                    "--max=12",
                    "--latency=0",
                    "--timeout=1000",
                )
                hci.reset_mock()
                with patch.object(sys, "argv", ["deco-link", "--saved"]):
                    target.return_value = ("hci0", 78, "aa:aa:aa:aa:aa:aa")
                    main()
                    hci.assert_not_called()
                    target.return_value = ("hci0", 79, mac)
                    main()
                    hci.assert_called_once_with(
                        "-i",
                        "hci0",
                        "lecup",
                        "--handle=79",
                        "--min=12",
                        "--max=12",
                        "--latency=0",
                        "--timeout=1000",
                    )
                with patch.object(sys, "argv", ["deco-link", "--forget"]):
                    main()
                self.assertFalse(setting.exists())

    def test_reconnected_during_permission(self):
        main = LINK["main"]
        hci = Mock()
        target = Mock(side_effect=[("hci0", 42, "A"), ("hci0", 55, "A")])
        with (
            patch.dict(main.__globals__, {"target": target, "hci": hci, "monitor": Mock()}),
            patch("os.geteuid", return_value=0),
            patch.object(sys, "argv", ["deco-link", "15"]),
        ):
            with self.assertRaises(SystemExit):
                main()
            hci.assert_not_called()

    def test_rejected_interval_not_saved(self):
        main = LINK["main"]
        remember = Mock()
        with (
            patch.dict(
                main.__globals__,
                {
                    "target": Mock(return_value=("hci1", 22, "A")),
                    "hci": Mock(),
                    "monitor": Mock(),
                    "confirmed": Mock(return_value=None),
                    "remember": remember,
                },
            ),
            patch("os.geteuid", return_value=0),
            patch.object(sys, "argv", ["deco-link", "--remember", "10"]),
        ):
            with self.assertRaises(SystemExit):
                main()
            remember.assert_not_called()

    def test_confirm(self):
        sock = Mock()

        def event(h):
            return struct.pack("<BBBBBHHHH", 4, 62, 10, 3, 0, h, 12, 0, 1000)

        sock.recv.side_effect = [b"123", event(11), event(24)]
        self.assertEqual(LINK["confirmed"](sock, 24), 12)

    def test_refused(self):
        sock = Mock()
        sock.recv.return_value = struct.pack("<BBBBBHHHH", 4, 62, 10, 3, 12, 23, 12, 0, 1000)
        with self.assertRaises(RuntimeError):
            LINK["confirmed"](sock, 23)

    def test_silence(self):
        sock = Mock()
        sock.recv.side_effect = TimeoutError()
        self.assertIsNone(LINK["confirmed"](sock, 77))

    def test_tool_error(self):
        with patch(
            "subprocess.run",
            return_value=Mock(returncode=0, stderr="Operation not permitted", stdout=""),
        ):
            with self.assertRaises(RuntimeError):
                LINK["hci"]("con")


if __name__ == "__main__":
    unittest.main()

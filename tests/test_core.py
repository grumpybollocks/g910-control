"""Run from the repo root:  python3 -m unittest discover -s tests
No keyboard is touched: the device lookup is switched off and all files
go to a temporary folder."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="g910-test-")
os.environ["XDG_DATA_HOME"] = _TMP
os.environ["XDG_RUNTIME_DIR"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import g910_backlight as bl  # noqa: E402

bl._find_device = lambda: None
bl.DEVICE = None

import g910_macro_daemon as daemon  # noqa: E402


def report(feature, byte4=0, byte5=0, function=0):
    return bytes([0x11, 0xff, feature, function, byte4, byte5]).ljust(20, b"\0")


class KeyReports(unittest.TestCase):
    def test_every_g_m_and_mr_key(self):
        for i in range(8):
            self.assertEqual(daemon.decode_report(report(0x08, 1 << i)), ("gkey", f"G{i + 1}", True))
        self.assertEqual(daemon.decode_report(report(0x08, 0, 1)), ("gkey", "G9", True))
        for i, name in enumerate(("M1", "M2", "M3")):
            self.assertEqual(daemon.decode_report(report(0x09, 1 << i)), ("mkey", name, True))
        self.assertEqual(daemon.decode_report(report(0x0a, 1)), ("mrkey", "MR", True))

    def test_release_and_noise(self):
        self.assertEqual(daemon.decode_report(report(0x08)), ("gkey", None, False))
        self.assertIsNone(daemon.decode_report(report(0x0a, 1, function=0x1d)))  # reply to "MR LED on"
        self.assertIsNone(daemon.decode_report(b"\x11\xff"))
        self.assertIsNone(daemon.decode_report(report(0x0f, 1)))


class Recording(unittest.TestCase):
    def test_clean_sequence(self):
        events = [(30, 0),            # key-up of a key held before recording: dropped
                  (29, 1), (29, 2),   # auto-repeat: dropped
                  (46, 1), (46, 0)]   # Ctrl still held at the end: released
        self.assertEqual(daemon.clean_sequence(events), "29:1 46:1 46:0 29:0")
        self.assertEqual(daemon.clean_sequence([]), "")


class KeyFix(unittest.TestCase):
    def test_chosen_colour_survives_fix_and_read_back(self):
        for gain in (1, 37, 40, 50, 99, 100):
            for v in (0, 1, 128, 254, 255):
                sent = bl._fix_channel(v, gain)
                self.assertEqual(bl._fix_channel(bl._unfix_channel(sent, gain), gain), sent, (gain, v))
        self.assertEqual(bl._unfix_channel(bl._fix_channel(255, 40), 40), 255)


class Files(unittest.TestCase):
    def test_unreadable_macros_file_is_kept_not_overwritten(self):
        daemon.MACROS_FILE.write_text('{"M1": {"G1": "30:1 30:0"},,}')
        daemon.save_macro("M2", "G5", "31:1 31:0")
        self.assertEqual(daemon.MACROS_FILE.with_suffix(".json.bad").read_text(), '{"M1": {"G1": "30:1 30:0"},,}')
        self.assertEqual(daemon.load_macros()["M2"]["G5"], {"type": "keys", "value": "31:1 31:0"})

    def test_macros_are_added_not_replaced(self):
        daemon.MACROS_FILE.write_text(json.dumps({"M1": {"G1": "30:1 30:0"}}))
        daemon.save_macro("M1", "G2", "31:1 31:0")
        daemon.clear_macro("M1", "G9")
        self.assertEqual(set(daemon.load_macros()["M1"]), {"G1", "G2"})

    def test_profiles_written_whole(self):
        bl.write_json(bl.PROFILES_FILE, {"a": {"snapshot": {}, "effect": None}, "b": {}})
        self.assertEqual(bl.delete_profile("a"), (True, None))
        self.assertEqual(bl.list_profiles(), ["b"])
        self.assertEqual([p.name for p in bl.DATA_DIR.glob("*.tmp")], [])


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        import g910_app
        cls.g910_app = g910_app
        cls.app = QApplication.instance() or QApplication([])

    def open(self):
        win = self.g910_app.MainWindow()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.show()
        self.app.processEvents()
        return win

    def test_pop_ups_are_not_see_through(self):
        win = self.open()
        tab = win.findChild(self.g910_app.GKeysTab)
        dlg = self.g910_app.MacroRecordDialog("M1", "G1", tab)
        dlg.show()
        self.app.processEvents()
        pixel = dlg.grab().toImage().pixelColor(2, 2)
        dlg.close()
        self.assertEqual((pixel.alpha(), pixel.name()), (255, "#0e0f13"))

    def test_app_opens_on_the_profile_the_keyboard_is_on(self):
        Path(_TMP, "g910_macro_profile").write_text("M2")
        win = self.open()
        self.assertEqual(win.findChild(self.g910_app.GKeysTab).current_profile, "M2")
        self.assertEqual(Path(_TMP, "g910_macro_profile").read_text(), "M2")

    def test_app_opens_with_a_broken_effect_file(self):
        self.g910_app.fx.CONFIG_FILE.write_text(json.dumps({"kind": "wave", "keys": [["A"]]}))
        self.addCleanup(self.g910_app.fx.CONFIG_FILE.unlink)
        win = self.open()
        self.assertIsNone(win.findChild(self.g910_app.ColorModeSidebar).effect_cfg)

    def test_info_button_tells_the_version_the_package_has(self):
        from PyQt5.QtWidgets import QMessageBox
        shown, real = [], QMessageBox.about
        QMessageBox.about = staticmethod(lambda parent, title, text: shown.append((title, text)))
        self.addCleanup(setattr, QMessageBox, "about", real)
        self.open().centralWidget().info_button.click()
        self.assertEqual(shown[0][0], "About G910 Control")
        self.assertIn("G910 Control " + self.g910_app.VERSION, shown[0][1])
        recipe = (Path(__file__).resolve().parent.parent / "packaging" / "g910-control" / "PKGBUILD").read_text()
        self.assertIn(f"pkgver={self.g910_app.VERSION}\n", recipe)

    def test_a_refused_key_colour_is_shown(self):
        from PyQt5.QtCore import QEvent, QPointF, Qt
        from PyQt5.QtGui import QColor, QMouseEvent
        import g910_canvas
        picker = g910_canvas.PresetHexDialog.get_color
        g910_canvas.PresetHexDialog.get_color = staticmethod(lambda parent=None: QColor("#ff0000"))
        self.addCleanup(setattr, g910_canvas.PresetHexDialog, "get_color", picker)
        win = self.open()
        canvas = win.findChild(g910_canvas.KeyboardCanvas)
        canvas._selection, canvas._press_pos = {"A"}, QPointF(5, 5)
        canvas.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(5, 5), Qt.LeftButton,
                                             Qt.NoButton, Qt.NoModifier))
        self.assertTrue(win.centralWidget().status_label.text().startswith("FAILED: No G910"))


if __name__ == "__main__":
    unittest.main()

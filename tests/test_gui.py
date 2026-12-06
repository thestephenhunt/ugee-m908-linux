"""Settings-app tests. Skipped when GTK4/libadwaita or a display is missing."""

import os
import unittest

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from ugee_m908 import gui
    HAVE_GTK = True
except (ImportError, ValueError):
    HAVE_GTK = False

HAVE_DISPLAY = bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))

from .helpers import IsolatedTestCase  # noqa: E402

_APP = None


def _app():
    """One registered application for all window tests (D-Bus allows only one)."""
    global _APP
    if _APP is None:
        _APP = gui.Adw.Application(application_id="io.github.ugee_m908.Tests",
                                   flags=gui.Gio.ApplicationFlags.NON_UNIQUE)
        _APP.register(None)
    return _APP


@unittest.skipUnless(HAVE_GTK, "GTK4 / libadwaita not available")
class KeyLocationTests(unittest.TestCase):
    def test_normal_orientation_matches_vendor_picture(self):
        expected = ["Above the dial, top-left", "Above the dial, top-right",
                    "Above the dial, bottom-left", "Above the dial, bottom-right",
                    "Below the dial, top-left", "Below the dial, top-right",
                    "Below the dial, bottom-left", "Below the dial, bottom-right"]
        self.assertEqual([gui.key_location(i, 0) for i in range(8)], expected)
        self.assertEqual(gui.keys_edge(0), "left")

    def test_left_handed(self):
        self.assertEqual(gui.key_location(0, 180), "Below the dial, bottom-right")
        self.assertEqual(gui.key_location(7, 180), "Above the dial, top-left")
        self.assertEqual(gui.keys_edge(180), "right")

    def test_quarter_turns(self):
        self.assertEqual(gui.key_location(0, 90), "Right of the dial, top-right")
        self.assertEqual(gui.key_location(0, 270), "Left of the dial, bottom-left")
        self.assertEqual(gui.keys_edge(90), "top")
        self.assertEqual(gui.keys_edge(270), "bottom")

    def test_locations_unique_for_every_rotation(self):
        for rot in (0, 90, 180, 270):
            with self.subTest(rotation=rot):
                locs = [gui.key_location(i, rot) for i in range(8)]
                self.assertEqual(len(set(locs)), 8)


@unittest.skipUnless(HAVE_GTK and HAVE_DISPLAY, "needs GTK4 and a display")
class WindowTests(IsolatedTestCase):
    """Builds the real window (without showing it) and drives its handlers."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        p = mock.patch.object(gui, "hypr_monitors", return_value=[
            {"name": "DP-2", "desc": "", "x": 0, "y": 0, "w": 2560, "h": 1440},
            {"name": "HDMI-A-1", "desc": "", "x": 2560, "y": 0, "w": 1080, "h": 1920}])
        p.start()
        self.addCleanup(p.stop)
        self.win = gui.Window(_app())
        self.addCleanup(self.win.destroy)

    def saved(self):
        self.win._save()
        return gui.cfgmod.load()

    def test_builds_all_pages(self):
        for name in ("pen", "keys", "dial", "mapping"):
            self.assertIsNotNone(self.win.stack.get_child_by_name(name))
        self.assertEqual(len(self.win.key_rows), 8)
        self.assertEqual(self.win.key_rows[0].get_subtitle(), "Above the dial, top-left")

    def test_rotation_updates_key_labels_and_config(self):
        self.win.rot_row.set_selected(2)   # left-handed
        self.assertEqual(self.win.key_rows[0].get_subtitle(),
                         "Below the dial, bottom-right")
        self.assertEqual(self.saved()["mapping"]["rotation"], 180)

    def test_monitor_selection(self):
        self.win.mon_row.set_selected(1)
        self.assertEqual(self.saved()["mapping"]["monitor"], "DP-2")

    def test_pressure_controls(self):
        self.win.thr_row.set_value(5)
        self.win.sat_row.set_value(80)
        self.win._preset(None, 0.25, 0.75)
        pen = self.saved()["pen"]
        self.assertAlmostEqual(pen["threshold"], 0.05)
        self.assertAlmostEqual(pen["saturation"], 0.8)
        self.assertEqual(pen["curve"], [0.25, 0.75])

    def test_match_monitor_shape(self):
        self.win.mon_row.set_selected(1)          # 16:9 monitor
        self.win._match_aspect()
        ax, ay, aw, ah = self.win.cfg["mapping"]["area"]
        tw, th = self.win.tablet_dims()
        self.assertAlmostEqual((aw * tw) / (ah * th), 2560 / 1440, places=2)
        self.assertTrue(0 <= ax and ax + aw <= 1.0001 and 0 <= ay and ay + ah <= 1.0001)

    def test_area_spin_rows(self):
        self.win._full_area()
        self.win.area_spins[2].set_value(127)     # half width in mm
        aw = self.win.cfg["mapping"]["area"][2]
        self.assertAlmostEqual(aw, 0.5, places=2)

    def test_dial_modes_add_remove(self):
        n = len(self.win.cfg["dial"]["modes"])
        self.win._add_mode()
        self.assertEqual(len(self.saved()["dial"]["modes"]), n + 1)
        self.win._remove_mode(None, 0)
        self.assertEqual(len(self.saved()["dial"]["modes"]), n)


@unittest.skipUnless(HAVE_GTK and HAVE_DISPLAY, "needs GTK4 and a display")
class ActionDialogTests(unittest.TestCase):
    def make(self, action, allowed=None):
        self.result = None
        d = gui.ActionDialog("Test", action, allowed or gui.KEY_TYPES,
                             lambda a: setattr(self, "result", a))
        d.close = lambda: None   # never presented, so nothing to close
        return d

    def test_shortcut_typed(self):
        d = self.make({"type": "key", "keys": ["KEY_LEFTCTRL", "KEY_Z"]})
        self.assertEqual(d.key_row.get_text(), "Ctrl+Z")
        d.key_row.set_text("ctrl+shift+s")
        d._done()
        self.assertEqual(self.result, {"type": "key",
                                       "keys": ["KEY_LEFTCTRL", "KEY_LEFTSHIFT", "KEY_S"]})

    def test_invalid_shortcut_disables_done(self):
        d = self.make({"type": "key", "keys": ["KEY_A"]})
        d.key_row.set_text("ctrl+bogus")
        self.assertFalse(d.done_btn.get_sensitive())

    def test_recording(self):
        d = self.make({"type": "key", "keys": ["KEY_A"]})
        d.rec_btn.set_active(True)
        ctrl = gui.Gdk.ModifierType.CONTROL_MASK
        d._key_pressed(None, 0, 44 + 8, ctrl)                 # Ctrl+Z
        self.assertEqual(d.key_row.get_text(), "Ctrl+Z")
        self.assertFalse(d.rec_btn.get_active())

    def test_recording_lone_modifier(self):
        d = self.make({"type": "key", "keys": ["KEY_A"]})
        d.rec_btn.set_active(True)
        d._key_pressed(None, 0, 56 + 8, 0)                    # Left Alt down
        d._key_released(None, 0, 56 + 8, 0)                   # ...and up
        self.assertEqual(d.key_row.get_text(), "Alt")

    def test_mouse_and_command(self):
        d = self.make({"type": "none"})
        d.type_row.set_selected(gui.KEY_TYPES.index("mouse"))
        d.mouse_row.set_selected(2)
        d._done()
        self.assertEqual(self.result, {"type": "mouse", "button": "middle"})
        d = self.make({"type": "none"})
        d.type_row.set_selected(gui.KEY_TYPES.index("command"))
        d.cmd_row.set_text("  krita ")
        d._done()
        self.assertEqual(self.result, {"type": "command", "command": "krita"})

    def test_stylus_only_offered_for_pen_buttons(self):
        self.assertIn("stylus", gui.PEN_TYPES)
        self.assertNotIn("stylus", gui.KEY_TYPES)
        self.assertNotIn("dial_mode_next", gui.DIAL_TYPES)


if __name__ == "__main__":
    unittest.main()

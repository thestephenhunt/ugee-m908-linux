import json
import unittest
from unittest import mock

from ugee_m908 import config as cfgmod
from ugee_m908 import driver as drvmod
from ugee_m908 import uinput as ui
from ugee_m908.driver import bezier

from .helpers import DriverTestCase

KEY, REL, ABS = ui.EV_KEY, ui.EV_REL, ui.EV_ABS
CTRL, Z, S_KEY, B_KEY = 29, 44, 31, 48


class BezierTests(unittest.TestCase):
    CURVES = [(0.5, 0.5), (0.25, 0.75), (0.75, 0.25), (0, 1), (1, 0), (0, 0), (1, 1)]

    def test_endpoints(self):
        for cx, cy in self.CURVES:
            with self.subTest(curve=(cx, cy)):
                self.assertAlmostEqual(bezier(0, cx, cy), 0)
                self.assertAlmostEqual(bezier(1, cx, cy), 1)

    def test_monotonic(self):
        for cx, cy in self.CURVES:
            ys = [bezier(i / 50, cx, cy) for i in range(51)]
            with self.subTest(curve=(cx, cy)):
                self.assertTrue(all(b >= a - 1e-9 for a, b in zip(ys, ys[1:])))

    def test_linear(self):
        for x in (0.1, 0.3, 0.77):
            self.assertAlmostEqual(bezier(x, 0.5, 0.5), x)

    def test_soft_and_firm(self):
        self.assertGreater(bezier(0.25, 0.25, 0.75), 0.25)
        self.assertLess(bezier(0.25, 0.75, 0.25), 0.25)

    def test_out_of_range_control_point_is_clamped(self):
        self.assertAlmostEqual(bezier(1, -3, 0.5), 1)
        self.assertAlmostEqual(bezier(1, 7, 0.5), 1)


class MappingTests(DriverTestCase):
    def mx(self):
        return self.info.max_x

    def my(self):
        return self.info.max_y

    def test_identity(self):
        self.assertEqual(self.drv.map_xy(0, 0), (0, 0))
        self.assertEqual(self.drv.map_xy(self.mx(), self.my()), (self.mx(), self.my()))

    def test_out_of_range_input_is_clamped(self):
        self.assertEqual(self.drv.map_xy(-50, self.my() * 3), (0, self.my()))

    def test_rotations(self):
        mx, my = self.mx(), self.my()
        expected = {0: (0, 0), 90: (mx, 0), 180: (mx, my), 270: (0, my)}
        for rot, want in expected.items():
            with self.subTest(rotation=rot):
                self.drv.cfg["mapping"]["rotation"] = rot
                self.assertEqual(self.drv.map_xy(0, 0), want)

    def test_area_crop(self):
        self.drv.cfg["mapping"]["area"] = [0.5, 0.5, 0.5, 0.5]
        mx, my = self.mx(), self.my()
        self.assertEqual(self.drv.map_xy(mx * 0.75, my * 0.75), (mx // 2, my // 2))
        self.assertEqual(self.drv.map_xy(0, 0), (0, 0))          # outside -> edge
        self.assertEqual(self.drv.map_xy(mx, my), (mx, my))

    def test_tiny_area_does_not_divide_by_zero(self):
        self.drv.cfg["mapping"]["area"] = [0.2, 0.2, 0, 0]
        self.drv.map_xy(100, 100)

    def test_tilt_rotation(self):
        cases = {0: (10, -5), 90: (5, 10), 180: (-10, 5), 270: (-5, -10)}
        for rot, want in cases.items():
            with self.subTest(rotation=rot):
                self.drv.cfg["mapping"]["rotation"] = rot
                self.assertEqual(self.drv.map_tilt(10, -5), want)


class PressureTests(DriverTestCase):
    def test_no_tip_means_no_touch(self):
        self.assertEqual(self.drv.map_pressure(5000, tip=0), (0, False))

    def test_threshold(self):
        self.drv.cfg["pen"]["threshold"] = 0.1
        maxp = self.info.max_pressure
        self.assertEqual(self.drv.map_pressure(int(0.05 * maxp), 1), (0, False))
        p, touching = self.drv.map_pressure(int(0.2 * maxp), 1)
        self.assertTrue(touching)
        self.assertGreater(p, 0)

    def test_touching_is_never_zero_pressure(self):
        self.drv.cfg["pen"]["threshold"] = 0.0
        self.assertEqual(self.drv.map_pressure(1, 1), (1, True))

    def test_saturation(self):
        self.drv.cfg["pen"]["saturation"] = 0.5
        maxp = self.info.max_pressure
        self.assertEqual(self.drv.map_pressure(int(0.6 * maxp), 1)[0], maxp)

    def test_curve_applied(self):
        self.drv.cfg["pen"].update(threshold=0.0, saturation=1.0, curve=[0.25, 0.75])
        maxp = self.info.max_pressure
        soft, _ = self.drv.map_pressure(maxp // 4, 1)
        self.drv.cfg["pen"]["curve"] = [0.75, 0.25]
        firm, _ = self.drv.map_pressure(maxp // 4, 1)
        self.assertGreater(soft, maxp // 4)
        self.assertLess(firm, maxp // 4)


class PenPacketTests(DriverTestCase):
    def test_virtual_pen_capabilities(self):
        self.assertIn(ui.BTN_TOOL_PEN, self.pen.keys)
        self.assertIn(ui.BTN_TOOL_RUBBER, self.pen.keys)
        self.assertEqual(self.pen.abs_axes[ui.ABS_X][1], self.info.max_x)
        self.assertEqual(self.pen.abs_axes[ui.ABS_PRESSURE][1], self.info.max_pressure)
        self.assertEqual(self.pen.abs_axes[ui.ABS_X][2], 200)   # 5080 lpi -> units/mm

    def test_hover_touch_lift_leave(self):
        self.drv.handle_packet(self.pen_report(0xA0, 25400, 15875, 0))
        f = self.pen.last()
        self.assertEqual(f[(KEY, ui.BTN_TOOL_PEN)], 1)
        self.assertEqual(f[(ABS, ui.ABS_X)], 25400)
        self.assertNotIn((KEY, ui.BTN_TOUCH), f)

        self.drv.handle_packet(self.pen_report(0xA1, 25400, 15875, 4096))
        f = self.pen.last()
        self.assertEqual(f[(KEY, ui.BTN_TOUCH)], 1)
        self.assertGreater(f[(ABS, ui.ABS_PRESSURE)], 0)

        self.drv.handle_packet(self.pen_report(0xA0, 25400, 15875, 0))
        self.assertEqual(self.pen.last()[(KEY, ui.BTN_TOUCH)], 0)

        self.drv.handle_packet(self.pen_report(0xC0, 0, 0, 0))
        self.assertEqual(self.pen.last()[(KEY, ui.BTN_TOOL_PEN)], 0)
        self.assertFalse(self.drv.pen_state.in_range)

    def test_24bit_coordinates(self):
        self.info.max_x = 0x20000
        self.drv.handle_packet(self.pen_report(0xA0, 0x1ABCD, 10, 0))
        self.assertEqual(self.pen.last()[(ABS, ui.ABS_X)], 0x1ABCD)

    def test_short_10_byte_report(self):
        pkt = self.pen_report(0xA0, 1000, 2000, 0)[:10]
        self.drv.handle_packet(pkt)
        self.assertEqual(self.pen.last()[(ABS, ui.ABS_X)], 1000)

    def test_signed_tilt(self):
        self.drv.handle_packet(self.pen_report(0xA0, 100, 100, 0, tilt_x=-20, tilt_y=30))
        f = self.pen.last()
        self.assertEqual((f[(ABS, ui.ABS_TILT_X)], f[(ABS, ui.ABS_TILT_Y)]), (-20, 30))

    def test_kernel_nodes_grabbed_once_after_first_raw_report(self):
        self.assertEqual(self.grabs, [])
        self.drv.handle_packet(self.pen_report(0xA0, 1, 1, 0))
        self.drv.handle_packet(self.pen_report(0xA0, 2, 2, 0))
        self.assertEqual(self.grabs, [True])

    def test_ignores_other_reports(self):
        for pkt in (b"", b"\x02\xa0", bytes([0x01, 0xA0] + [0] * 10),
                    bytes([0x02, 0x80] + [0] * 10)):
            self.drv.handle_packet(pkt)
        self.assertEqual(self.pen.frames, [])
        self.assertEqual(self.grabs, [])


class PenButtonTests(DriverTestCase):
    def click(self, status):
        self.drv.handle_packet(self.pen_report(0xA0 | status, 100, 100, 0))
        self.drv.handle_packet(self.pen_report(0xA0, 100, 100, 0))

    def test_default_button1_is_right_click(self):
        self.click(0x02)
        self.assertEqual(self.act.frames, [[(KEY, ui.BTN_RIGHT, 1)],
                                           [(KEY, ui.BTN_RIGHT, 0)]])

    def test_default_button2_toggles_eraser(self):
        self.click(0x04)
        self.assertIn((KEY, ui.BTN_TOOL_PEN, 0), self.pen.events())
        self.assertIn((KEY, ui.BTN_TOOL_RUBBER, 1), self.pen.events())
        self.click(0x04)
        self.assertEqual(self.drv.pen_state.tool, ui.BTN_TOOL_PEN)

    def test_eraser_survives_proximity(self):
        self.click(0x04)
        self.drv.handle_packet(self.pen_report(0xC0, 0, 0, 0))
        self.pen.clear()
        self.drv.handle_packet(self.pen_report(0xA0, 5, 5, 0))
        self.assertEqual(self.pen.last()[(KEY, ui.BTN_TOOL_RUBBER)], 1)

    def test_eraser_hold(self):
        self.drv.cfg["pen"]["button1"] = {"type": "eraser_hold"}
        self.drv.handle_packet(self.pen_report(0xA2, 100, 100, 0))
        self.assertEqual(self.drv.pen_state.tool, ui.BTN_TOOL_RUBBER)
        self.drv.handle_packet(self.pen_report(0xA0, 100, 100, 0))
        self.assertEqual(self.drv.pen_state.tool, ui.BTN_TOOL_PEN)

    def test_native_stylus_buttons(self):
        self.drv.cfg["pen"]["button1"] = {"type": "stylus", "button": 1}
        self.drv.cfg["pen"]["button2"] = {"type": "stylus", "button": 2}
        self.click(0x02)
        self.click(0x04)
        ev = self.pen.events()
        for code in (ui.BTN_STYLUS, ui.BTN_STYLUS2):
            self.assertIn((KEY, code, 1), ev)
            self.assertIn((KEY, code, 0), ev)
        self.assertEqual(self.act.frames, [])

    def test_held_button_released_when_pen_leaves(self):
        self.drv.handle_packet(self.pen_report(0xA2, 100, 100, 0))
        self.drv.handle_packet(self.pen_report(0xC0, 0, 0, 0))
        self.assertEqual(self.act.frames[-1], [(KEY, ui.BTN_RIGHT, 0)])


class ExpressKeyTests(DriverTestCase):
    def test_default_ctrl_z_press_and_release_order(self):
        self.drv.handle_packet(self.key_report(1 << 5))
        self.assertEqual(self.act.frames, [[(KEY, CTRL, 1)], [(KEY, Z, 1)]])
        self.drv.handle_packet(self.key_report(0))
        self.assertEqual(self.act.frames[2:], [[(KEY, Z, 0)], [(KEY, CTRL, 0)]])

    def test_key_held_until_released(self):
        self.drv.handle_packet(self.key_report(1 << 0))
        self.drv.handle_packet(self.key_report(1 << 0))   # repeat report
        self.assertEqual(self.act.frames, [[(KEY, B_KEY, 1)]])

    def test_two_keys_at_once(self):
        self.drv.handle_packet(self.key_report(0b00010001))  # K1 + K5
        self.assertIn([(KEY, B_KEY, 1)], self.act.frames)
        self.assertIn([(KEY, CTRL, 1)], self.act.frames)

    def test_all_eight_keys_map_to_their_config_entry(self):
        for i in range(cfgmod.NUM_KEYS):
            self.drv.cfg["keys"][i] = {"type": "key", "keys": [f"KEY_{i + 1}"]}
        for i in range(cfgmod.NUM_KEYS):
            self.act.clear()
            self.press_key(i)
            code = cfgmod.KEY_CODES[f"KEY_{i + 1}"]
            with self.subTest(key=i + 1):
                self.assertEqual(self.act.frames, [[(KEY, code, 1)], [(KEY, code, 0)]])

    def test_mouse_actions(self):
        self.drv.cfg["keys"][0] = {"type": "mouse", "button": "middle"}
        self.drv.cfg["keys"][1] = {"type": "mouse", "button": "scroll_left"}
        self.press_key(0)
        self.press_key(1)
        self.assertEqual(self.act.frames, [[(KEY, ui.BTN_MIDDLE, 1)],
                                           [(KEY, ui.BTN_MIDDLE, 0)],
                                           [(REL, ui.REL_HWHEEL, -1)]])

    def test_command_runs_once_on_press(self):
        self.drv.cfg["keys"][2] = {"type": "command", "command": "krita --nosplash"}
        self.press_key(2)
        self.assertEqual(self.popen.call_count, 1)
        self.assertEqual(self.popen.call_args.args[0], "krita --nosplash")
        self.assertTrue(self.popen.call_args.kwargs["shell"])

    def test_empty_command_and_none_do_nothing(self):
        self.drv.cfg["keys"][2] = {"type": "command", "command": "  "}
        self.drv.cfg["keys"][3] = {"type": "none"}
        self.press_key(2)
        self.press_key(3)
        self.popen.assert_not_called()
        self.assertEqual(self.act.frames, [])

    def test_unknown_key_names_skipped(self):
        self.drv.cfg["keys"][0] = {"type": "key", "keys": ["KEY_NOPE", "KEY_A"]}
        self.press_key(0)
        self.assertEqual(self.act.frames, [[(KEY, 30, 1)], [(KEY, 30, 0)]])

    def test_key_press_reported_to_settings_app(self):
        self.press_key(4)
        with open(cfgmod.STATUS_PATH) as f:
            self.assertEqual(json.load(f)["last_key"], 4)


class DialTests(DriverTestCase):
    def turn(self, value):
        self.drv.handle_packet(self.key_report(0, dial=value))

    def test_scroll_mode(self):
        self.turn(0x01)
        self.turn(0x02)
        self.turn(0xFF)
        self.assertEqual(self.act.frames, [[(REL, ui.REL_WHEEL, -1)],
                                           [(REL, ui.REL_WHEEL, 1)],
                                           [(REL, ui.REL_WHEEL, 1)]])

    def test_reverse(self):
        self.drv.cfg["dial"]["reverse"] = True
        self.turn(0x01)
        self.assertEqual(self.act.frames, [[(REL, ui.REL_WHEEL, 1)]])

    def test_key7_cycles_modes_and_wraps(self):
        names = [m["name"] for m in self.drv.cfg["dial"]["modes"]]
        seen = []
        for _ in names:
            self.press_key(6)
            seen.append(self.drv.dial_mode_name())
        self.assertEqual(seen, names[1:] + names[:1])

    def test_zoom_mode_taps_shortcut(self):
        self.press_key(6)
        self.act.clear()
        self.turn(0x01)
        self.assertEqual(self.act.frames, [[(KEY, CTRL, 1)], [(KEY, 13, 1)],
                                           [(KEY, 13, 0)], [(KEY, CTRL, 0)]])

    def test_notification(self):
        self.drv.cfg["dial"]["notify"] = True
        with mock.patch.object(drvmod.shutil, "which", return_value="/usr/bin/notify-send"):
            self.press_key(6)
        cmd = self.popen.call_args.args[0]
        self.assertEqual(cmd[0], "notify-send")
        self.assertIn("Dial: Zoom", cmd)

    def test_no_notification_when_disabled(self):
        self.press_key(6)
        self.popen.assert_not_called()

    def test_no_dial_movement(self):
        self.turn(0x00)
        self.assertEqual(self.act.frames, [])


class ReloadTests(DriverTestCase):
    def test_config_change_picked_up(self):
        cfg = cfgmod.load()
        cfg["keys"][0] = {"type": "key", "keys": ["KEY_X"]}
        cfg["mapping"]["monitor"] = "DP-2"
        cfgmod.save(cfg)
        self.drv.maybe_reload()
        self.press_key(0)
        self.assertEqual(self.act.frames[0], [(KEY, 45, 1)])
        self.assertEqual(self.drv.hypr.applied[-1], "DP-2")

    def test_dial_index_clamped_when_modes_removed(self):
        self.drv.dial_mode = 3
        cfg = cfgmod.load()
        cfg["dial"]["modes"] = cfg["dial"]["modes"][:2]
        cfgmod.save(cfg)
        self.drv.maybe_reload()
        self.assertLess(self.drv.dial_mode, 2)

    def test_release_resets_state(self):
        self.drv.handle_packet(self.pen_report(0xA1, 10, 10, 3000))
        self.drv.release()
        self.assertTrue(self.pen.closed)
        self.assertIsNone(self.drv.pen)
        self.assertFalse(self.drv.raw_seen)


if __name__ == "__main__":
    unittest.main()

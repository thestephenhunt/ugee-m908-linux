import json
import os
import unittest

from ugee_m908 import config as cfgmod
from ugee_m908.keycodes import CODE_NAMES, KEY_CODES

from .helpers import IsolatedTestCase


class ParseShortcutTests(unittest.TestCase):
    def test_modifiers_and_letter(self):
        self.assertEqual(cfgmod.parse_shortcut("ctrl+shift+z"),
                         ["KEY_LEFTCTRL", "KEY_LEFTSHIFT", "KEY_Z"])

    def test_case_and_spaces_ignored(self):
        self.assertEqual(cfgmod.parse_shortcut(" Ctrl + Alt + Delete "),
                         ["KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_DELETE"])

    def test_literal_plus_as_last_key(self):
        self.assertEqual(cfgmod.parse_shortcut("ctrl++"), ["KEY_LEFTCTRL", "KEY_EQUAL"])

    def test_symbols(self):
        self.assertEqual(cfgmod.parse_shortcut("["), ["KEY_LEFTBRACE"])
        self.assertEqual(cfgmod.parse_shortcut("]"), ["KEY_RIGHTBRACE"])
        self.assertEqual(cfgmod.parse_shortcut("ctrl+-"), ["KEY_LEFTCTRL", "KEY_MINUS"])

    def test_raw_evdev_names_and_function_keys(self):
        self.assertEqual(cfgmod.parse_shortcut("KEY_F5"), ["KEY_F5"])
        self.assertEqual(cfgmod.parse_shortcut("super+f12"), ["KEY_LEFTMETA", "KEY_F12"])

    def test_invalid(self):
        for bad in ("", "   ", "ctrl+nosuchkey", "+"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cfgmod.parse_shortcut(bad)

    def test_labels_round_trip(self):
        """Whatever label the UI shows must parse back to the same keys."""
        combos = [["KEY_LEFTCTRL", "KEY_Z"], ["KEY_LEFTCTRL", "KEY_EQUAL"],
                  ["KEY_LEFTCTRL", "KEY_MINUS"], ["KEY_RIGHTBRACE"],
                  ["KEY_LEFTSHIFT", "KEY_LEFTALT", "KEY_F4"], ["KEY_SPACE"],
                  ["KEY_LEFTMETA", "KEY_1"], ["KEY_ESC"], ["KEY_PAGEUP"]]
        combos += [a["keys"] for a in cfgmod.DEFAULTS["keys"] if a["type"] == "key"]
        for keys in combos:
            with self.subTest(keys=keys):
                self.assertEqual(cfgmod.parse_shortcut(cfgmod.shortcut_label(keys)), keys)


class LabelTests(unittest.TestCase):
    def test_action_labels(self):
        self.assertEqual(cfgmod.action_label({"type": "key",
                                              "keys": ["KEY_LEFTCTRL", "KEY_S"]}),
                         "Ctrl+S")
        self.assertEqual(cfgmod.action_label({"type": "mouse", "button": "right"}),
                         "Right click")
        self.assertEqual(cfgmod.action_label({"type": "command", "command": "krita"}),
                         "Run: krita")
        self.assertEqual(cfgmod.action_label({"type": "stylus", "button": 2}),
                         "Stylus button 2")
        self.assertEqual(cfgmod.action_label({"type": "none"}), "Disabled")
        self.assertEqual(cfgmod.action_label(None), "Disabled")

    def test_every_action_type_has_label(self):
        for t, _ in cfgmod.ACTION_TYPES:
            self.assertTrue(cfgmod.action_label({"type": t}))


class KeycodeTableTests(unittest.TestCase):
    def test_well_known_codes(self):
        self.assertEqual(KEY_CODES["KEY_ESC"], 1)
        self.assertEqual(KEY_CODES["KEY_Z"], 44)
        self.assertEqual(KEY_CODES["KEY_LEFTCTRL"], 29)
        self.assertEqual(KEY_CODES["KEY_VOLUMEUP"], 115)

    def test_reverse_lookup(self):
        self.assertEqual(cfgmod.key_name_for_code(44), "KEY_Z")
        self.assertIsNone(cfgmod.key_name_for_code(100000))
        for code, name in CODE_NAMES.items():
            self.assertEqual(KEY_CODES[name], code)


class DefaultsTests(unittest.TestCase):
    def test_vendor_defaults(self):
        d = cfgmod.DEFAULTS
        self.assertEqual(len(d["keys"]), cfgmod.NUM_KEYS)
        self.assertEqual(d["keys"][0], {"type": "key", "keys": ["KEY_B"]})
        self.assertEqual(d["keys"][6], {"type": "dial_mode_next"})
        self.assertEqual(d["pen"]["button1"], {"type": "mouse", "button": "right"})
        self.assertEqual(d["pen"]["button2"], {"type": "eraser_toggle"})
        self.assertGreaterEqual(len(d["dial"]["modes"]), 1)

    def test_default_key_names_exist(self):
        def actions():
            yield from cfgmod.DEFAULTS["keys"]
            for m in cfgmod.DEFAULTS["dial"]["modes"]:
                yield m["cw"]
                yield m["ccw"]
        for a in actions():
            for k in a.get("keys", []):
                self.assertIn(k, KEY_CODES)


class LoadSaveTests(IsolatedTestCase):
    def write(self, data):
        os.makedirs(cfgmod.CONFIG_DIR, exist_ok=True)
        with open(cfgmod.CONFIG_PATH, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_missing_file_gives_defaults(self):
        self.assertEqual(cfgmod.load(), cfgmod.DEFAULTS)

    def test_defaults_are_copies(self):
        cfg = cfgmod.load()
        cfg["pen"]["curve"][0] = 0.9
        self.assertEqual(cfgmod.DEFAULTS["pen"]["curve"], [0.5, 0.5])

    def test_round_trip(self):
        cfg = cfgmod.load()
        cfg["pen"]["curve"] = [0.2, 0.8]
        cfg["mapping"]["monitor"] = "DP-2"
        cfg["keys"][3] = {"type": "command", "command": "krita"}
        cfgmod.save(cfg)
        self.assertEqual(cfgmod.load(), cfg)

    def test_save_is_atomic_and_leaves_no_temp_files(self):
        cfgmod.save(cfgmod.load())
        self.assertEqual(os.listdir(cfgmod.CONFIG_DIR), ["config.json"])

    def test_partial_file_is_filled_in(self):
        self.write({"pen": {"curve": [0.3, 0.7]}, "keys": [{"type": "none"}]})
        cfg = cfgmod.load()
        self.assertEqual(cfg["pen"]["curve"], [0.3, 0.7])
        self.assertEqual(cfg["pen"]["threshold"], cfgmod.DEFAULTS["pen"]["threshold"])
        self.assertEqual(len(cfg["keys"]), cfgmod.NUM_KEYS)
        self.assertEqual(cfg["keys"][0], {"type": "none"})
        self.assertEqual(cfg["keys"][1], cfgmod.DEFAULTS["keys"][1])

    def test_too_many_keys_truncated(self):
        self.write({"keys": [{"type": "none"}] * 12})
        self.assertEqual(len(cfgmod.load()["keys"]), cfgmod.NUM_KEYS)

    def test_wrong_types_fall_back(self):
        self.write({"pen": {"curve": [1, 2, 3]}, "mapping": "nonsense"})
        cfg = cfgmod.load()
        self.assertEqual(cfg["pen"]["curve"], cfgmod.DEFAULTS["pen"]["curve"])
        self.assertEqual(cfg["mapping"], cfgmod.DEFAULTS["mapping"])

    def test_empty_dial_modes_restored(self):
        self.write({"dial": {"modes": []}})
        self.assertEqual(cfgmod.load()["dial"]["modes"], cfgmod.DEFAULTS["dial"]["modes"])

    def test_corrupt_file_gives_defaults(self):
        self.write("{ not json")
        self.assertEqual(cfgmod.load(), cfgmod.DEFAULTS)

    def test_mtime_changes_on_save(self):
        self.assertEqual(cfgmod.config_mtime(), 0)
        cfgmod.save(cfgmod.load())
        self.assertNotEqual(cfgmod.config_mtime(), 0)


if __name__ == "__main__":
    unittest.main()

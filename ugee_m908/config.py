"""Settings model shared by the driver and the settings app.

Settings live in ~/.config/ugee-m908/config.json. The driver watches the
file's modification time and reloads it automatically, so the settings app
only has to save.
"""

import copy
import json
import os
import tempfile

from .keycodes import CODE_NAMES, KEY_CODES

NUM_KEYS = 8

CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "ugee-m908"
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
RUNTIME_DIR = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "ugee-m908"
)
STATUS_PATH = os.path.join(RUNTIME_DIR, "status.json")


def key_action(*names):
    return {"type": "key", "keys": list(names)}


# Defaults mirror the vendor app's M908 profile (Ugee_Tablet.xml):
# K1=B, K2=E, K3=Alt, K4=Space, K5=Ctrl+S, K6=Ctrl+Z, K7=switch ring
# function, K8=show driver UI. Pen button 1 = right click, button 2 = pen/eraser.
DEFAULTS = {
    "version": 1,
    "pen": {
        # Quadratic Bezier from (0,0) to (1,1) through this control point.
        "curve": [0.5, 0.5],
        # Fraction of raw pressure ignored before the tip "touches".
        "threshold": 0.01,
        # Fraction of raw pressure that already counts as 100%.
        "saturation": 1.0,
        "button1": {"type": "mouse", "button": "right"},
        "button2": {"type": "eraser_toggle"},
    },
    "mapping": {
        # Active area as fractions of the (rotated) tablet surface.
        "area": [0.0, 0.0, 1.0, 1.0],
        "rotation": 0,          # 0, 90, 180, 270 (180 = left-handed)
        "monitor": "",          # Hyprland output name, "" = all monitors
    },
    "keys": [
        key_action("KEY_B"),
        key_action("KEY_E"),
        key_action("KEY_LEFTALT"),
        key_action("KEY_SPACE"),
        key_action("KEY_LEFTCTRL", "KEY_S"),
        key_action("KEY_LEFTCTRL", "KEY_Z"),
        {"type": "dial_mode_next"},
        {"type": "command", "command": "ugee-m908-settings"},
    ],
    "dial": {
        "notify": True,
        "modes": [
            {"name": "Scroll",
             "cw": {"type": "mouse", "button": "scroll_down"},
             "ccw": {"type": "mouse", "button": "scroll_up"}},
            {"name": "Zoom",
             "cw": key_action("KEY_LEFTCTRL", "KEY_EQUAL"),
             "ccw": key_action("KEY_LEFTCTRL", "KEY_MINUS")},
            {"name": "Brush size",
             "cw": key_action("KEY_RIGHTBRACE"),
             "ccw": key_action("KEY_LEFTBRACE")},
            {"name": "Volume",
             "cw": key_action("KEY_VOLUMEUP"),
             "ccw": key_action("KEY_VOLUMEDOWN")},
        ],
    },
}

ACTION_TYPES = [
    ("none", "Disabled"),
    ("key", "Keyboard shortcut"),
    ("mouse", "Mouse button / scroll"),
    ("command", "Run command"),
    ("stylus", "Native stylus button"),
    ("eraser_toggle", "Toggle pen / eraser"),
    ("eraser_hold", "Eraser while held"),
    ("dial_mode_next", "Next dial function"),
]
ACTION_TYPE_LABELS = dict(ACTION_TYPES)

MOUSE_BUTTONS = [
    ("left", "Left click"),
    ("right", "Right click"),
    ("middle", "Middle click"),
    ("back", "Back"),
    ("forward", "Forward"),
    ("scroll_up", "Scroll up"),
    ("scroll_down", "Scroll down"),
    ("scroll_left", "Scroll left"),
    ("scroll_right", "Scroll right"),
]
MOUSE_LABELS = dict(MOUSE_BUTTONS)


def _merge(defaults, data):
    """Fill missing keys in ``data`` from ``defaults`` (recursively for dicts)."""
    if not isinstance(data, type(defaults)):
        return copy.deepcopy(defaults)
    if isinstance(defaults, dict):
        out = {}
        for k, v in defaults.items():
            out[k] = _merge(v, data[k]) if k in data else copy.deepcopy(v)
        for k, v in data.items():
            out.setdefault(k, v)
        return out
    if isinstance(defaults, list) and defaults and isinstance(defaults[0], (int, float)):
        if len(data) != len(defaults):
            return copy.deepcopy(defaults)
    return data


def load():
    try:
        with open(CONFIG_PATH) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)
    cfg = _merge(DEFAULTS, data)
    keys = list(cfg["keys"])[:NUM_KEYS]
    keys += copy.deepcopy(DEFAULTS["keys"][len(keys):])
    cfg["keys"] = keys
    if not cfg["dial"]["modes"]:
        cfg["dial"]["modes"] = copy.deepcopy(DEFAULTS["dial"]["modes"])
    return cfg


def save(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".config-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


def config_mtime():
    try:
        return os.stat(CONFIG_PATH).st_mtime_ns
    except OSError:
        return 0


# ---------------------------------------------------------------- shortcuts

_ALIASES = {
    "ctrl": "LEFTCTRL", "control": "LEFTCTRL", "lctrl": "LEFTCTRL", "rctrl": "RIGHTCTRL",
    "shift": "LEFTSHIFT", "lshift": "LEFTSHIFT", "rshift": "RIGHTSHIFT",
    "alt": "LEFTALT", "lalt": "LEFTALT", "ralt": "RIGHTALT", "altgr": "RIGHTALT",
    "super": "LEFTMETA", "meta": "LEFTMETA", "win": "LEFTMETA", "cmd": "LEFTMETA",
    "mod": "LEFTMETA",
    "enter": "ENTER", "return": "ENTER", "esc": "ESC", "escape": "ESC",
    "del": "DELETE", "ins": "INSERT", "pgup": "PAGEUP", "pgdn": "PAGEDOWN",
    "+": "EQUAL", "=": "EQUAL", "plus": "EQUAL", "-": "MINUS",
    "[": "LEFTBRACE", "]": "RIGHTBRACE", ";": "SEMICOLON", "'": "APOSTROPHE",
    ",": "COMMA", ".": "DOT", "/": "SLASH", "\\": "BACKSLASH", "`": "GRAVE",
    "volup": "VOLUMEUP", "voldown": "VOLUMEDOWN",
    "play": "PLAYPAUSE", "next": "NEXTSONG", "prev": "PREVIOUSSONG",
}

_PRETTY = {
    "LEFTCTRL": "Ctrl", "RIGHTCTRL": "RCtrl", "LEFTSHIFT": "Shift", "RIGHTSHIFT": "RShift",
    "LEFTALT": "Alt", "RIGHTALT": "AltGr", "LEFTMETA": "Super", "RIGHTMETA": "RSuper",
    "EQUAL": "=", "MINUS": "-", "LEFTBRACE": "[", "RIGHTBRACE": "]",
    "SEMICOLON": ";", "APOSTROPHE": "'", "COMMA": ",", "DOT": ".", "SLASH": "/",
    "BACKSLASH": "\\", "GRAVE": "`", "ESC": "Esc", "PAGEUP": "PgUp", "PAGEDOWN": "PgDn",
    "VOLUMEUP": "Volume +", "VOLUMEDOWN": "Volume −", "MUTE": "Mute",
    "PLAYPAUSE": "Play/Pause", "NEXTSONG": "Next track", "PREVIOUSSONG": "Previous track",
}

MODIFIER_KEYS = {
    "KEY_LEFTCTRL", "KEY_RIGHTCTRL", "KEY_LEFTSHIFT", "KEY_RIGHTSHIFT",
    "KEY_LEFTALT", "KEY_RIGHTALT", "KEY_LEFTMETA", "KEY_RIGHTMETA",
}


def parse_shortcut(text):
    """Parse 'ctrl+shift+z' into ['KEY_LEFTCTRL', 'KEY_LEFTSHIFT', 'KEY_Z'].

    Raises ValueError for unknown key names.
    """
    text = text.strip()
    if not text:
        raise ValueError("empty shortcut")
    # Allow a literal '+' as the last key, e.g. "ctrl++".
    parts = text.split("+")
    if text.endswith("++"):
        parts = parts[:-2] + ["+"]
    keys = []
    for raw in parts:
        p = raw.strip()
        if not p:
            continue
        name = _ALIASES.get(p.lower(), p.upper())
        if name.startswith("KEY_"):
            name = name[4:]
        full = "KEY_" + name
        if full not in KEY_CODES:
            raise ValueError(f"unknown key: {raw.strip()!r}")
        keys.append(full)
    if not keys:
        raise ValueError("empty shortcut")
    return keys


def pretty_key(name):
    short = name[4:] if name.startswith("KEY_") else name
    if short in _PRETTY:
        return _PRETTY[short]
    return short.capitalize() if len(short) > 1 else short


def shortcut_label(keys):
    return "+".join(pretty_key(k) for k in keys) if keys else "(none)"


def key_name_for_code(code):
    return CODE_NAMES.get(code)


def action_label(action):
    t = (action or {}).get("type", "none")
    if t == "key":
        return shortcut_label(action.get("keys", []))
    if t == "mouse":
        return MOUSE_LABELS.get(action.get("button"), "Mouse")
    if t == "command":
        cmd = action.get("command", "")
        return f"Run: {cmd}" if cmd else "Run command"
    if t == "stylus":
        return f"Stylus button {action.get('button', 1)}"
    return ACTION_TYPE_LABELS.get(t, t)

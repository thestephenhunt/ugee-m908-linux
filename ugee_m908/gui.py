"""ugee-m908-settings: GTK4 / libadwaita settings app for the UGEE M908."""

import copy
import json
import os
import shutil
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__  # noqa: E402
from . import config as cfgmod  # noqa: E402
from .driver import bezier  # noqa: E402

APP_ID = "io.github.ugee_m908.Settings"
SERVICE = "ugee-m908-driver.service"

DEFAULT_W_MM = 254.0
DEFAULT_H_MM = 158.75

PRESETS = {"Soft": (0.25, 0.75), "Linear": (0.5, 0.5), "Firm": (0.75, 0.25)}

ROTATIONS = [(0, "Normal"), (90, "Rotated 90° clockwise"),
             (180, "Left-handed (180°)"), (270, "Rotated 90° counter-clockwise")]

PEN_TYPES = ["none", "mouse", "key", "stylus", "eraser_toggle", "eraser_hold",
             "dial_mode_next", "command"]
KEY_TYPES = ["none", "key", "mouse", "dial_mode_next", "eraser_toggle",
             "eraser_hold", "command"]
DIAL_TYPES = ["none", "key", "mouse", "command"]


# Express key layout from the vendor's M908 picture (keys on the left edge in
# normal orientation): two 2x2 groups, K1-K4 above the dial, K5-K8 below.
# (x, y) relative to the dial; x grows right, y grows down.
KEY_LAYOUT = [(-0.5, -2), (0.5, -2), (-0.5, -1), (0.5, -1),
              (-0.5, 1), (0.5, 1), (-0.5, 2), (0.5, 2)]


def _rotate(x, y, rotation):
    # Same convention as the driver: the tablet is turned `rotation` degrees
    # clockwise, as the user sees it.
    if rotation == 90:
        return -y, x
    if rotation == 180:
        return -x, -y
    if rotation == 270:
        return y, -x
    return x, y


def key_location(index, rotation):
    """Human description of where express key `index` sits, e.g.
    'Above the dial, top-left'."""
    x, y = _rotate(*KEY_LAYOUT[index], rotation)
    if abs(y) > abs(x):
        side = "Above the dial" if y < 0 else "Below the dial"
        gx, gy = 0.0, 1.5 if y > 0 else -1.5
    else:
        side = "Left of the dial" if x < 0 else "Right of the dial"
        gx, gy = 1.5 if x > 0 else -1.5, 0.0
    corner = ("top" if y < gy else "bottom") + "-" + ("left" if x < gx else "right")
    return f"{side}, {corner}"


def keys_edge(rotation):
    return {0: "left", 90: "top", 180: "right", 270: "bottom"}.get(rotation, "left")


def accent_rgba(widget):
    try:
        c = Adw.StyleManager.get_default().get_accent_color_rgba()
        return c.red, c.green, c.blue
    except AttributeError:
        return 0.21, 0.52, 0.89


def fg_rgba(widget):
    try:
        c = widget.get_color()
        return c.red, c.green, c.blue
    except AttributeError:
        return 0.5, 0.5, 0.5


def read_status():
    try:
        with open(cfgmod.STATUS_PATH) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return {}
    pid = st.get("pid")
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except ProcessLookupError:
            alive = False
        except PermissionError:
            alive = True
    st["alive"] = alive and st.get("running", True)
    return st


def hypr_monitors():
    if not shutil.which("hyprctl"):
        return []
    try:
        out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True,
                             text=True, timeout=3).stdout
        mons = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    res = []
    for m in mons:
        w, h = m["width"] / m.get("scale", 1), m["height"] / m.get("scale", 1)
        if m.get("transform", 0) % 2 == 1:
            w, h = h, w
        res.append({"name": m["name"], "desc": m.get("description", ""),
                    "x": m.get("x", 0), "y": m.get("y", 0), "w": w, "h": h})
    return res


# ------------------------------------------------------------ curve editor


class CurveEditor(Gtk.DrawingArea):
    def __init__(self, on_changed):
        super().__init__()
        self.on_changed = on_changed
        self.cx, self.cy = 0.5, 0.5
        self.threshold, self.saturation = 0.0, 1.0
        self.set_content_width(280)
        self.set_content_height(280)
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        self.add_controller(drag)
        self._start = None

    def set_values(self, cx, cy, threshold, saturation):
        self.cx, self.cy = cx, cy
        self.threshold, self.saturation = threshold, saturation
        self.queue_draw()

    def _box(self):
        w, h = self.get_width(), self.get_height()
        s = min(w, h) - 24
        return (w - s) / 2, (h - s) / 2, s

    def _to_px(self, x, y):
        ox, oy, s = self._box()
        return ox + x * s, oy + (1 - y) * s

    def _from_px(self, px, py):
        ox, oy, s = self._box()
        return (min(max((px - ox) / s, 0.0), 1.0),
                min(max(1 - (py - oy) / s, 0.0), 1.0))

    def _begin(self, g, x, y):
        self._start = (x, y)
        self._set(x, y)

    def _update(self, g, dx, dy):
        if self._start:
            self._set(self._start[0] + dx, self._start[1] + dy)

    def _set(self, px, py):
        self.cx, self.cy = self._from_px(px, py)
        self.queue_draw()
        self.on_changed(round(self.cx, 3), round(self.cy, 3))

    def _draw(self, area, cr, w, h):
        fr, fg, fb = fg_rgba(self)
        ar, ag, ab = accent_rgba(self)
        ox, oy, s = self._box()
        cr.set_source_rgba(fr, fg, fb, 0.06)
        cr.rectangle(ox, oy, s, s)
        cr.fill()
        cr.set_line_width(1)
        cr.set_source_rgba(fr, fg, fb, 0.15)
        for i in range(1, 4):
            cr.move_to(ox + s * i / 4, oy)
            cr.line_to(ox + s * i / 4, oy + s)
            cr.move_to(ox, oy + s * i / 4)
            cr.line_to(ox + s, oy + s * i / 4)
        cr.stroke()
        cr.set_source_rgba(fr, fg, fb, 0.3)
        cr.rectangle(ox, oy, s, s)
        cr.stroke()
        # threshold / saturation zones
        cr.set_source_rgba(fr, fg, fb, 0.10)
        cr.rectangle(ox, oy, s * self.threshold, s)
        cr.rectangle(ox + s * self.saturation, oy, s * (1 - self.saturation), s)
        cr.fill()
        # control handle lines
        x0, y0 = self._to_px(0, 0)
        x1, y1 = self._to_px(1, 1)
        pcx, pcy = self._to_px(self.cx, self.cy)
        cr.set_source_rgba(fr, fg, fb, 0.35)
        cr.set_dash([4, 4])
        cr.move_to(x0, y0)
        cr.line_to(pcx, pcy)
        cr.line_to(x1, y1)
        cr.stroke()
        cr.set_dash([])
        # curve, drawn in input space including threshold/saturation
        cr.set_source_rgb(ar, ag, ab)
        cr.set_line_width(3)
        lo, hi = self.threshold, max(self.saturation, self.threshold + 0.01)
        steps = 120
        for i in range(steps + 1):
            xin = i / steps
            if xin <= lo:
                yout = 0.0
            else:
                yout = bezier(min((xin - lo) / (hi - lo), 1.0), self.cx, self.cy)
            px, py = self._to_px(xin, yout)
            if i == 0:
                cr.move_to(px, py)
            else:
                cr.line_to(px, py)
        cr.stroke()
        cr.arc(pcx, pcy, 7, 0, 6.2832)
        cr.fill()
        cr.set_source_rgba(fr, fg, fb, 0.6)
        cr.set_font_size(11)
        cr.move_to(ox + 4, oy + s - 6)
        cr.show_text("pen force")
        cr.save()
        cr.translate(ox + 14, oy + s - 6)
        cr.rotate(-1.5708)
        cr.move_to(0, 0)
        cr.show_text("output")
        cr.restore()


# ------------------------------------------------------------ test canvas


class TestCanvas(Gtk.DrawingArea):
    def __init__(self, on_pressure):
        super().__init__()
        self.on_pressure = on_pressure
        self.strokes = []
        self.set_content_height(220)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

        st = Gtk.GestureStylus()
        st.connect("down", self._st_down)
        st.connect("motion", self._st_motion)
        st.connect("up", self._st_up)
        st.connect("proximity", self._st_motion)
        self.add_controller(st)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._m_begin)
        drag.connect("drag-update", self._m_update)
        self.add_controller(drag)
        self._mstart = None

    def clear(self):
        self.strokes = []
        self.queue_draw()

    @staticmethod
    def _pressure(g):
        r = g.get_axis(Gdk.AxisUse.PRESSURE)
        if isinstance(r, tuple):
            return r[1] if r[0] else 0.0
        return r or 0.0

    def _st_down(self, g, x, y):
        p = self._pressure(g)
        self.strokes.append([(x, y, p)])
        self.on_pressure(p)

    def _st_motion(self, g, x, y):
        p = self._pressure(g)
        self.on_pressure(p)
        if p > 0:
            if not self.strokes:
                self.strokes.append([])
            self.strokes[-1].append((x, y, p))
            self.queue_draw()

    def _st_up(self, g, x, y):
        self.on_pressure(0.0)
        self.strokes.append([])

    def _is_stylus_event(self, g):
        ev = g.get_current_event()
        return ev is not None and ev.get_device_tool() is not None

    def _m_begin(self, g, x, y):
        if self._is_stylus_event(g):
            self._mstart = None
            return
        self._mstart = (x, y)
        self.strokes.append([(x, y, 0.5)])

    def _m_update(self, g, dx, dy):
        if self._mstart is None or self._is_stylus_event(g):
            return
        self.strokes[-1].append((self._mstart[0] + dx, self._mstart[1] + dy, 0.5))
        self.queue_draw()

    def _draw(self, area, cr, w, h):
        fr, fg, fb = fg_rgba(self)
        cr.set_source_rgba(fr, fg, fb, 0.05)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        if not any(self.strokes):
            cr.set_source_rgba(fr, fg, fb, 0.4)
            cr.set_font_size(13)
            text = "Draw here with the pen to test pressure"
            ext = cr.text_extents(text)
            cr.move_to((w - ext.width) / 2, h / 2)
            cr.show_text(text)
        ar, ag, ab = accent_rgba(self)
        cr.set_source_rgb(ar, ag, ab)
        cr.set_line_cap(1)
        for stroke in self.strokes:
            for (x0, y0, p0), (x1, y1, p1) in zip(stroke, stroke[1:]):
                cr.set_line_width(0.5 + 12 * (p0 + p1) / 2)
                cr.move_to(x0, y0)
                cr.line_to(x1, y1)
                cr.stroke()


# ------------------------------------------------------------- area editor


class AreaEditor(Gtk.DrawingArea):
    HANDLE = 10

    def __init__(self, on_changed):
        super().__init__()
        self.on_changed = on_changed
        self.area = [0.0, 0.0, 1.0, 1.0]
        self.tablet_w, self.tablet_h = DEFAULT_W_MM, DEFAULT_H_MM
        self.set_content_height(240)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        self.add_controller(drag)
        self._mode = None

    def set_state(self, area, tw, th):
        self.area = list(area)
        self.tablet_w, self.tablet_h = tw, th
        self.queue_draw()

    def _rect(self):
        w, h = self.get_width(), self.get_height()
        m = 16
        s = min((w - 2 * m) / self.tablet_w, (h - 2 * m) / self.tablet_h)
        rw, rh = self.tablet_w * s, self.tablet_h * s
        return (w - rw) / 2, (h - rh) / 2, rw, rh

    def _begin(self, g, x, y):
        ox, oy, rw, rh = self._rect()
        ax, ay, aw, ah = self.area
        corners = {
            "tl": (ox + ax * rw, oy + ay * rh),
            "tr": (ox + (ax + aw) * rw, oy + ay * rh),
            "bl": (ox + ax * rw, oy + (ay + ah) * rh),
            "br": (ox + (ax + aw) * rw, oy + (ay + ah) * rh),
        }
        self._mode = None
        for name, (cx, cy) in corners.items():
            if abs(x - cx) <= self.HANDLE * 1.5 and abs(y - cy) <= self.HANDLE * 1.5:
                self._mode = name
        if self._mode is None:
            fx, fy = (x - ox) / rw, (y - oy) / rh
            if ax <= fx <= ax + aw and ay <= fy <= ay + ah:
                self._mode = "move"
        self._orig = list(self.area)

    def _update(self, g, dx, dy):
        if not self._mode:
            return
        _, _, rw, rh = self._rect()
        fx, fy = dx / rw, dy / rh
        ax, ay, aw, ah = self._orig
        mn = 0.05
        if self._mode == "move":
            ax = min(max(ax + fx, 0.0), 1.0 - aw)
            ay = min(max(ay + fy, 0.0), 1.0 - ah)
        else:
            x0, y0, x1, y1 = ax, ay, ax + aw, ay + ah
            if "l" in self._mode:
                x0 = min(max(x0 + fx, 0.0), x1 - mn)
            if "r" in self._mode:
                x1 = max(min(x1 + fx, 1.0), x0 + mn)
            if "t" in self._mode:
                y0 = min(max(y0 + fy, 0.0), y1 - mn)
            if "b" in self._mode:
                y1 = max(min(y1 + fy, 1.0), y0 + mn)
            ax, ay, aw, ah = x0, y0, x1 - x0, y1 - y0
        self.area = [round(v, 4) for v in (ax, ay, aw, ah)]
        self.queue_draw()
        self.on_changed(self.area)

    def _draw(self, area, cr, w, h):
        fr, fg, fb = fg_rgba(self)
        ar, ag, ab = accent_rgba(self)
        ox, oy, rw, rh = self._rect()
        cr.set_source_rgba(fr, fg, fb, 0.08)
        cr.rectangle(ox, oy, rw, rh)
        cr.fill()
        cr.set_source_rgba(fr, fg, fb, 0.4)
        cr.set_line_width(1.5)
        cr.rectangle(ox, oy, rw, rh)
        cr.stroke()
        ax, ay, aw, ah = self.area
        x, y, ww, hh = ox + ax * rw, oy + ay * rh, aw * rw, ah * rh
        cr.set_source_rgba(ar, ag, ab, 0.25)
        cr.rectangle(x, y, ww, hh)
        cr.fill()
        cr.set_source_rgb(ar, ag, ab)
        cr.set_line_width(2)
        cr.rectangle(x, y, ww, hh)
        cr.stroke()
        hs = self.HANDLE
        for cx, cy in ((x, y), (x + ww, y), (x, y + hh), (x + ww, y + hh)):
            cr.rectangle(cx - hs / 2, cy - hs / 2, hs, hs)
            cr.fill()
        cr.set_source_rgba(fr, fg, fb, 0.6)
        cr.set_font_size(11)
        label = f"{aw * self.tablet_w:.0f} × {ah * self.tablet_h:.0f} mm"
        ext = cr.text_extents(label)
        cr.move_to(x + (ww - ext.width) / 2, y + hh / 2 + 4)
        cr.show_text(label)


# ----------------------------------------------------------- action dialog


class ActionDialog(Adw.Dialog):
    def __init__(self, title, action, allowed, on_done):
        super().__init__(title=title, content_width=460)
        self.on_done = on_done
        self.action = copy.deepcopy(action or {"type": "none"})
        self.allowed = allowed
        self.recording = False
        self.rec_mod_only = None

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        self.done_btn = Gtk.Button(label="Done", css_classes=["suggested-action"])
        self.done_btn.connect("clicked", self._done)
        hb.pack_start(cancel)
        hb.pack_end(self.done_btn)
        tv.add_top_bar(hb)

        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup()
        page.add(grp)
        tv.set_content(page)
        self.set_child(tv)

        self.type_row = Adw.ComboRow(title="Action")
        self.type_row.set_model(Gtk.StringList.new(
            [cfgmod.ACTION_TYPE_LABELS[t] for t in allowed]))
        cur = self.action.get("type", "none")
        self.type_row.set_selected(allowed.index(cur) if cur in allowed else 0)
        self.type_row.connect("notify::selected", self._type_changed)
        grp.add(self.type_row)

        # keyboard shortcut
        self.key_row = Adw.EntryRow(title="Shortcut (e.g. Ctrl+Shift+Z)")
        self.key_row.set_text(cfgmod.shortcut_label(self.action.get("keys", []))
                              if self.action.get("keys") else "")
        self.key_row.connect("changed", self._key_text_changed)
        self.rec_btn = Gtk.ToggleButton(label="Record", valign=Gtk.Align.CENTER)
        self.rec_btn.connect("toggled", self._rec_toggled)
        self.key_row.add_suffix(self.rec_btn)
        grp.add(self.key_row)

        # mouse
        self.mouse_row = Adw.ComboRow(title="Button")
        self.mouse_row.set_model(Gtk.StringList.new([l for _, l in cfgmod.MOUSE_BUTTONS]))
        mb = [k for k, _ in cfgmod.MOUSE_BUTTONS]
        self.mouse_row.set_selected(mb.index(self.action["button"])
                                    if self.action.get("button") in mb else 0)
        grp.add(self.mouse_row)

        # command
        self.cmd_row = Adw.EntryRow(title="Command")
        self.cmd_row.set_text(self.action.get("command", ""))
        grp.add(self.cmd_row)

        # stylus
        self.stylus_row = Adw.ComboRow(title="Sends")
        self.stylus_row.set_model(Gtk.StringList.new(["Stylus button 1 (BTN_STYLUS)",
                                                      "Stylus button 2 (BTN_STYLUS2)"]))
        self.stylus_row.set_selected(1 if self.action.get("button") == 2 else 0)
        grp.add(self.stylus_row)

        self.hint = Gtk.Label(wrap=True, xalign=0, css_classes=["dim-label"],
                              margin_top=12)
        grp.add(self.hint)

        keyc = Gtk.EventControllerKey()
        keyc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keyc.connect("key-pressed", self._key_pressed)
        keyc.connect("key-released", self._key_released)
        self.add_controller(keyc)

        self._type_changed()

    def _type(self):
        return self.allowed[self.type_row.get_selected()]

    def _type_changed(self, *_):
        t = self._type()
        self.key_row.set_visible(t == "key")
        self.mouse_row.set_visible(t == "mouse")
        self.cmd_row.set_visible(t == "command")
        self.stylus_row.set_visible(t == "stylus")
        hints = {
            "key": "Type a shortcut, or press Record and then press the keys. "
                   "Keys are held for as long as the tablet button is held.",
            "stylus": "Sends a real stylus button to the application, so drawing "
                      "apps like Krita can assign it themselves.",
            "eraser_toggle": "Switches the pen between drawing and erasing.",
            "eraser_hold": "The pen acts as an eraser while this button is held.",
            "dial_mode_next": "Cycles through the dial functions on the Dial page.",
            "command": "Runs a shell command, e.g. 'krita' or "
                       "'hyprctl dispatch workspace 2'.",
        }
        self.hint.set_text(hints.get(t, ""))
        self.hint.set_visible(t in hints)
        self._validate()

    def _key_text_changed(self, *_):
        if not self.recording:
            self._validate()

    def _validate(self):
        ok = True
        if self._type() == "key":
            try:
                cfgmod.parse_shortcut(self.key_row.get_text())
                self.key_row.remove_css_class("error")
            except ValueError:
                ok = False
                self.key_row.add_css_class("error")
        self.done_btn.set_sensitive(ok)

    def _rec_toggled(self, btn):
        self.recording = btn.get_active()
        self.rec_mod_only = None
        btn.set_label("Press keys…" if self.recording else "Record")

    def _key_pressed(self, ctrl, keyval, keycode, state):
        if not self.recording:
            return False
        name = cfgmod.key_name_for_code(keycode - 8)
        if not name:
            return True
        if name in cfgmod.MODIFIER_KEYS:
            self.rec_mod_only = name
            return True
        mods = []
        if state & Gdk.ModifierType.CONTROL_MASK:
            mods.append("KEY_LEFTCTRL")
        if state & Gdk.ModifierType.SHIFT_MASK:
            mods.append("KEY_LEFTSHIFT")
        if state & Gdk.ModifierType.ALT_MASK:
            mods.append("KEY_LEFTALT")
        if state & Gdk.ModifierType.SUPER_MASK:
            mods.append("KEY_LEFTMETA")
        self._finish_record(mods + [name])
        return True

    def _key_released(self, ctrl, keyval, keycode, state):
        if self.recording and self.rec_mod_only:
            name = cfgmod.key_name_for_code(keycode - 8)
            if name == self.rec_mod_only:
                self._finish_record([name])

    def _finish_record(self, keys):
        self.key_row.set_text(cfgmod.shortcut_label(keys))
        self.rec_btn.set_active(False)
        self._validate()

    def _done(self, *_):
        t = self._type()
        a = {"type": t}
        if t == "key":
            a["keys"] = cfgmod.parse_shortcut(self.key_row.get_text())
        elif t == "mouse":
            a["button"] = cfgmod.MOUSE_BUTTONS[self.mouse_row.get_selected()][0]
        elif t == "command":
            a["command"] = self.cmd_row.get_text().strip()
        elif t == "stylus":
            a["button"] = self.stylus_row.get_selected() + 1
        self.on_done(a)
        self.close()


# ------------------------------------------------------------------ window


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="UGEE M908 Settings",
                         default_width=760, default_height=820)
        self.cfg = cfgmod.load()
        self.status = {}
        self._save_id = 0
        self._loading = False
        self.monitors = hypr_monitors()

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.stack = Adw.ViewStack()
        hb.set_title_widget(Adw.ViewSwitcher(stack=self.stack,
                                             policy=Adw.ViewSwitcherPolicy.WIDE))
        menu = Gio.Menu()
        menu.append("Restart driver", "win.restart-driver")
        menu.append("Reset all settings", "win.reset")
        menu.append("About", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))
        tv.add_top_bar(hb)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self._banner_clicked)
        tv.add_top_bar(self.banner)

        tv.set_content(self.stack)
        self.set_content(tv)

        for name, cb in (("restart-driver", self._restart_driver),
                         ("reset", self._reset), ("about", self._about)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)

        self.stack.add_titled_with_icon(self._pen_page(), "pen", "Pen",
                                        "document-edit-symbolic")
        self.stack.add_titled_with_icon(self._keys_page(), "keys", "Express Keys",
                                        "input-keyboard-symbolic")
        self.stack.add_titled_with_icon(self._dial_page(), "dial", "Dial",
                                        "view-refresh-symbolic")
        self.stack.add_titled_with_icon(self._mapping_page(), "mapping", "Mapping",
                                        "video-display-symbolic")
        self._last_key_time = 0
        self._poll_status()
        GLib.timeout_add(500, self._poll_status)

    # ---------------------------------------------------------- saving
    def changed(self):
        if self._loading:
            return
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(250, self._save)

    def _save(self):
        self._save_id = 0
        cfgmod.save(self.cfg)
        return False

    # ---------------------------------------------------------- status
    def tablet_dims(self):
        st = self.status
        if st.get("max_x") and st.get("lpi"):
            w = st["max_x"] / st["lpi"] * 25.4
            h = st["max_y"] / st["lpi"] * 25.4
        else:
            w, h = DEFAULT_W_MM, DEFAULT_H_MM
        if self.cfg["mapping"].get("rotation", 0) in (90, 270):
            w, h = h, w
        return w, h

    def _poll_status(self):
        old = self.status
        self.status = read_status()
        st = self.status
        if not st.get("alive"):
            self.banner.set_title("The driver is not running, so the tablet "
                                  "is not using these settings.")
            self.banner.set_button_label("Start driver")
            self.banner.set_revealed(True)
        elif st.get("error"):
            self.banner.set_title(st["error"])
            self.banner.set_button_label("Retry")
            self.banner.set_revealed(True)
        elif not st.get("connected"):
            self.banner.set_title("Driver running. Waiting for the tablet to be "
                                  "plugged in…")
            self.banner.set_button_label(None)
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)
        if (old.get("max_x"), old.get("lpi")) != (st.get("max_x"), st.get("lpi")):
            self._refresh_area()
        self.dial_current.set_subtitle(st.get("dial_mode_name", "") or "–")
        lk, lt = st.get("last_key"), st.get("last_key_time", 0)
        if lk is not None and lt != self._last_key_time:
            self._last_key_time = lt
            if time.time() - lt < 2:
                self._flash_key(lk)
        return True

    def _banner_clicked(self, *_):
        self._restart_driver()

    def _restart_driver(self, *_):
        if shutil.which("systemctl") and subprocess.run(
                ["systemctl", "--user", "cat", SERVICE],
                capture_output=True).returncode == 0:
            subprocess.Popen(["systemctl", "--user", "restart", SERVICE])
        else:
            exe = shutil.which("ugee-m908-driver")
            cmd = [exe] if exe else [sys.executable, "-m", "ugee_m908.driver"]
            subprocess.Popen(cmd, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _reset(self, *_):
        dlg = Adw.AlertDialog(heading="Reset all settings?",
                              body="Pen, keys, dial and mapping go back to the "
                                   "defaults.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("reset", "Reset")
        dlg.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)

        def resp(d, r):
            if r == "reset":
                cfgmod.save(copy.deepcopy(cfgmod.DEFAULTS))
                app = self.get_application()
                self.destroy()
                app.activate()
        dlg.connect("response", resp)
        dlg.present(self)

    def _about(self, *_):
        Adw.AboutDialog(application_name="UGEE M908 Settings", version=__version__,
                        comments="Unofficial Linux driver and settings for the "
                                 "UGEE M908 drawing tablet.",
                        application_icon="input-tablet").present(self)

    # ----------------------------------------------------- action rows
    def action_row(self, title, subtitle, get, set_, allowed):
        row = Adw.ActionRow(title=title, subtitle=subtitle or "", activatable=True)
        lbl = Gtk.Label(label=cfgmod.action_label(get()), css_classes=["dim-label"],
                        ellipsize=Pango.EllipsizeMode.END, max_width_chars=28)
        row.add_suffix(lbl)
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))

        def done(a):
            set_(a)
            lbl.set_label(cfgmod.action_label(a))
            self.changed()

        row.connect("activated", lambda *_: ActionDialog(
            title, get(), allowed, done).present(self))
        return row

    # ------------------------------------------------------------- pen
    def _pen_page(self):
        pen = self.cfg["pen"]
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(
            title="Pressure",
            description="Drag the dot to shape the curve. A curve above the "
                        "diagonal feels softer; below it feels firmer.")
        page.add(g)
        self.curve = CurveEditor(self._curve_changed)
        self.curve.set_values(*pen["curve"], pen["threshold"], pen["saturation"])
        frame = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)
        frame.append(self.curve)
        g.add(frame)

        presets = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, margin_bottom=12)
        for name, (cx, cy) in PRESETS.items():
            b = Gtk.Button(label=name)
            b.connect("clicked", self._preset, cx, cy)
            presets.append(b)
        g.add(presets)

        g = Adw.PreferencesGroup()
        page.add(g)
        self.thr_row = Adw.SpinRow.new_with_range(0, 50, 1)
        self.thr_row.set_title("Activation threshold (%)")
        self.thr_row.set_subtitle("Pen force ignored before a stroke starts")
        self.thr_row.set_value(round(pen["threshold"] * 100))
        self.thr_row.connect("notify::value", self._thr_changed)
        g.add(self.thr_row)

        self.sat_row = Adw.SpinRow.new_with_range(30, 100, 1)
        self.sat_row.set_title("Full pressure at (%)")
        self.sat_row.set_subtitle("Lower it to reach 100% pressure with less force")
        self.sat_row.set_value(round(pen["saturation"] * 100))
        self.sat_row.connect("notify::value", self._sat_changed)
        g.add(self.sat_row)

        t = Adw.PreferencesGroup(title="Try it")
        clear = Gtk.Button(label="Clear", valign=Gtk.Align.CENTER,
                           css_classes=["flat"])
        t.set_header_suffix(clear)
        page.add(t)
        self.level = Gtk.LevelBar(min_value=0, max_value=1, margin_bottom=6)
        self.canvas = TestCanvas(lambda p: self.level.set_value(p))
        clear.connect("clicked", lambda *_: self.canvas.clear())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.level)
        frame = Gtk.Frame(child=self.canvas)
        box.append(frame)
        t.add(box)

        b = Adw.PreferencesGroup(title="Pen buttons")
        page.add(b)
        for i, sub in ((1, "Lower button, nearest the tip"),
                       (2, "Upper button")):
            key = f"button{i}"
            b.add(self.action_row(f"Button {i}", sub,
                                  lambda k=key: self.cfg["pen"][k],
                                  lambda a, k=key: self.cfg["pen"].__setitem__(k, a),
                                  PEN_TYPES))
        return page

    def _curve_changed(self, cx, cy):
        self.cfg["pen"]["curve"] = [cx, cy]
        self.changed()

    def _preset(self, btn, cx, cy):
        self.cfg["pen"]["curve"] = [cx, cy]
        p = self.cfg["pen"]
        self.curve.set_values(cx, cy, p["threshold"], p["saturation"])
        self.changed()

    def _thr_changed(self, row, _):
        p = self.cfg["pen"]
        p["threshold"] = row.get_value() / 100
        self.curve.set_values(*p["curve"], p["threshold"], p["saturation"])
        self.changed()

    def _sat_changed(self, row, _):
        p = self.cfg["pen"]
        p["saturation"] = row.get_value() / 100
        self.curve.set_values(*p["curve"], p["threshold"], p["saturation"])
        self.changed()

    # ------------------------------------------------------------ keys
    def _keys_page(self):
        page = Adw.PreferencesPage()
        self.keys_group = Adw.PreferencesGroup(title="Express keys")
        page.add(self.keys_group)
        self.key_rows = []
        for i in range(cfgmod.NUM_KEYS):
            row = self.action_row(
                f"Key {i + 1}", "", lambda i=i: self.cfg["keys"][i],
                lambda a, i=i: self.cfg["keys"].__setitem__(i, a), KEY_TYPES)
            self.key_rows.append(row)
            self.keys_group.add(row)
        self._update_key_locations()
        return page

    def _update_key_locations(self):
        rot = self.cfg["mapping"].get("rotation", 0)
        self.keys_group.set_description(
            f"The keys are on the {keys_edge(rot)} edge of the tablet, in two "
            "groups of four around the dial. Press a key on the tablet to "
            "highlight its row here.")
        for i, row in enumerate(self.key_rows):
            row.set_subtitle(key_location(i, rot))

    def _flash_key(self, idx):
        if 0 <= idx < len(self.key_rows):
            row = self.key_rows[idx]
            row.add_css_class("accent")
            row.set_subtitle("Pressed")

            def restore():
                row.remove_css_class("accent")
                self._update_key_locations()
                return False
            GLib.timeout_add(900, restore)

    # ------------------------------------------------------------ dial
    def _dial_page(self):
        dial = self.cfg["dial"]
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Dial")
        page.add(g)
        self.dial_current = Adw.ActionRow(title="Current function", subtitle="–")
        g.add(self.dial_current)
        sw = Adw.SwitchRow(title="Notify when switching function",
                           active=dial.get("notify", True))
        sw.connect("notify::active",
                   lambda r, _: (dial.__setitem__("notify", r.get_active()),
                                 self.changed()))
        g.add(sw)
        rev = Adw.SwitchRow(title="Reverse direction",
                            subtitle="Swap clockwise and counter-clockwise",
                            active=dial.get("reverse", False))
        rev.connect("notify::active",
                    lambda r, _: (dial.__setitem__("reverse", r.get_active()),
                                  self.changed()))
        g.add(rev)

        self.modes_group = Adw.PreferencesGroup(
            title="Functions",
            description="Assign “Next dial function” to an express key (Key 7 by "
                        "default) to cycle through these.")
        add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER,
                         css_classes=["flat"], tooltip_text="Add function")
        add.connect("clicked", self._add_mode)
        self.modes_group.set_header_suffix(add)
        page.add(self.modes_group)
        self._mode_rows = []
        self._rebuild_modes()
        return page

    def _rebuild_modes(self):
        for r in self._mode_rows:
            self.modes_group.remove(r)
        self._mode_rows = []
        modes = self.cfg["dial"]["modes"]
        for i, mode in enumerate(modes):
            exp = Adw.ExpanderRow(title=mode.get("name") or f"Function {i + 1}",
                                  subtitle=f"{cfgmod.action_label(mode.get('cw'))}  /  "
                                           f"{cfgmod.action_label(mode.get('ccw'))}")
            name = Adw.EntryRow(title="Name", text=mode.get("name", ""))

            def rename(r, m=mode, e=exp):
                m["name"] = r.get_text()
                e.set_title(m["name"] or "Function")
                self.changed()
            name.connect("changed", rename)
            exp.add_row(name)
            for key, label in (("cw", "Clockwise"), ("ccw", "Counter-clockwise")):
                exp.add_row(self.action_row(
                    label, "", lambda m=mode, k=key: m.get(k),
                    lambda a, m=mode, k=key: (m.__setitem__(k, a),
                                              self._rebuild_modes_later()),
                    DIAL_TYPES))
            if len(modes) > 1:
                rm = Gtk.Button(label="Remove function", css_classes=["destructive-action"],
                                halign=Gtk.Align.END, margin_top=6, margin_bottom=6,
                                margin_end=6)
                rm.connect("clicked", self._remove_mode, i)
                exp.add_row(rm)
            self.modes_group.add(exp)
            self._mode_rows.append(exp)

    def _rebuild_modes_later(self):
        GLib.idle_add(lambda: (self._rebuild_modes(), False)[-1])

    def _add_mode(self, *_):
        self.cfg["dial"]["modes"].append(
            {"name": f"Function {len(self.cfg['dial']['modes']) + 1}",
             "cw": {"type": "none"}, "ccw": {"type": "none"}})
        self._rebuild_modes()
        self._mode_rows[-1].set_expanded(True)
        self.changed()

    def _remove_mode(self, btn, idx):
        del self.cfg["dial"]["modes"][idx]
        self._rebuild_modes()
        self.changed()

    # --------------------------------------------------------- mapping
    def _mapping_page(self):
        m = self.cfg["mapping"]
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Screen")
        page.add(g)

        self.mon_row = Adw.ComboRow(title="Monitor")
        names = ["All monitors"] + [f"{x['name']}  ({x['w']:.0f}×{x['h']:.0f})"
                                    for x in self.monitors]
        self.mon_row.set_model(Gtk.StringList.new(names))
        mon_names = [""] + [x["name"] for x in self.monitors]
        cur = m.get("monitor", "")
        if cur and cur not in mon_names:
            mon_names.append(cur)
            self.mon_row.get_model().append(f"{cur} (not connected)")
        self.mon_row.set_selected(mon_names.index(cur))
        self._mon_names = mon_names
        self.mon_row.connect("notify::selected", self._mon_changed)
        if not self.monitors:
            self.mon_row.set_subtitle("Monitor mapping needs Hyprland")
        g.add(self.mon_row)

        self.rot_row = Adw.ComboRow(title="Orientation")
        self.rot_row.set_model(Gtk.StringList.new([l for _, l in ROTATIONS]))
        rots = [r for r, _ in ROTATIONS]
        self.rot_row.set_selected(rots.index(m.get("rotation", 0))
                                  if m.get("rotation", 0) in rots else 0)
        self.rot_row.connect("notify::selected", self._rot_changed)
        g.add(self.rot_row)

        a = Adw.PreferencesGroup(
            title="Active area",
            description="Drag the area to move it, drag its corners to resize. "
                        "The highlighted part of the tablet covers the whole monitor.")
        page.add(a)
        self.area_editor = AreaEditor(self._area_dragged)
        a.add(Gtk.Frame(child=self.area_editor))

        btns = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, margin_top=12,
                       margin_bottom=6)
        full = Gtk.Button(label="Use full area")
        full.connect("clicked", self._full_area)
        match = Gtk.Button(label="Match monitor shape")
        match.set_tooltip_text("Shrink the area so its shape matches the monitor, "
                               "so circles stay round")
        match.connect("clicked", self._match_aspect)
        btns.append(full)
        btns.append(match)
        a.add(btns)

        a = Adw.PreferencesGroup()
        page.add(a)
        self.area_spins = []
        for label in ("Left (mm)", "Top (mm)", "Width (mm)", "Height (mm)"):
            s = Adw.SpinRow.new_with_range(0, 300, 1)
            s.set_digits(1)
            s.set_title(label)
            s.connect("notify::value", self._spin_changed)
            a.add(s)
            self.area_spins.append(s)
        self._refresh_area()
        return page

    def _mon_changed(self, row, _):
        self.cfg["mapping"]["monitor"] = self._mon_names[row.get_selected()]
        self.changed()

    def _rot_changed(self, row, _):
        self.cfg["mapping"]["rotation"] = ROTATIONS[row.get_selected()][0]
        self._refresh_area()
        self._update_key_locations()
        self.changed()

    def _refresh_area(self):
        if not hasattr(self, "area_editor"):
            return
        tw, th = self.tablet_dims()
        area = self.cfg["mapping"]["area"]
        self.area_editor.set_state(area, tw, th)
        self._loading = True
        try:
            for s, v, dim in zip(self.area_spins, area, (tw, th, tw, th)):
                s.get_adjustment().set_upper(dim)
                s.set_value(round(v * dim, 1))
        finally:
            self._loading = False

    def _area_dragged(self, area):
        self.cfg["mapping"]["area"] = area
        tw, th = self.tablet_dims()
        self._loading = True
        try:
            for s, v, dim in zip(self.area_spins, area, (tw, th, tw, th)):
                s.set_value(round(v * dim, 1))
        finally:
            self._loading = False
        self.changed()

    def _spin_changed(self, *_):
        if self._loading:
            return
        tw, th = self.tablet_dims()
        x, y, w, h = (s.get_value() for s in self.area_spins)
        w = max(min(w, tw), 5)
        h = max(min(h, th), 5)
        x = min(x, tw - w)
        y = min(y, th - h)
        self.cfg["mapping"]["area"] = [round(x / tw, 4), round(y / th, 4),
                                       round(w / tw, 4), round(h / th, 4)]
        self.area_editor.set_state(self.cfg["mapping"]["area"], tw, th)
        self.changed()

    def _full_area(self, *_):
        self.cfg["mapping"]["area"] = [0.0, 0.0, 1.0, 1.0]
        self._refresh_area()
        self.changed()

    def _match_aspect(self, *_):
        name = self.cfg["mapping"].get("monitor", "")
        mons = [x for x in self.monitors if not name or x["name"] == name]
        if not mons:
            self.alert("No monitor information available (is Hyprland running?)")
            return
        x0 = min(x["x"] for x in mons)
        y0 = min(x["y"] for x in mons)
        x1 = max(x["x"] + x["w"] for x in mons)
        y1 = max(x["y"] + x["h"] for x in mons)
        screen_aspect = (x1 - x0) / (y1 - y0)
        tw, th = self.tablet_dims()
        ax, ay, aw, ah = self.cfg["mapping"]["area"]
        cx, cy = ax + aw / 2, ay + ah / 2
        w_mm, h_mm = aw * tw, ah * th
        if w_mm / h_mm > screen_aspect:
            w_mm = h_mm * screen_aspect
        else:
            h_mm = w_mm / screen_aspect
        aw, ah = w_mm / tw, h_mm / th
        ax = min(max(cx - aw / 2, 0.0), 1.0 - aw)
        ay = min(max(cy - ah / 2, 0.0), 1.0 - ah)
        self.cfg["mapping"]["area"] = [round(v, 4) for v in (ax, ay, aw, ah)]
        self._refresh_area()
        self.changed()

    def alert(self, text):
        dlg = Adw.AlertDialog(heading=text)
        dlg.add_response("ok", "OK")
        dlg.present(self)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.get_active_window()
        if not win:
            win = Window(self)
        win.present()


def main():
    app = App()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())

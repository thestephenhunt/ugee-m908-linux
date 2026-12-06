"""ugee-m908-driver: userspace driver for the UGEE M908.

Reads raw reports from the tablet's vendor interface and re-emits them
through two virtual (uinput) devices:

* "UGEE M908 Pen"     - an absolute tablet with pressure (curve, area and
                        rotation applied here)
* "UGEE M908 Buttons" - keyboard + mouse used to perform button actions

Raw report layout (report ID 0x02, recovered from the vendor driver):

  pen:   [02] [status] [x lo] [x hi] [y lo] [y hi] [p lo] [p hi] [tilt x] [tilt y] ([x hh] [y hh])
         status: 0xA0 | tip(0x01) | button1(0x02) | button2(0x04); 0xC0 = pen left
  keys:  [02] [F0] [bitmap K1..K8] [..] [..] [..] [..] [dial]
         dial: 0x01 = one step one way, 0x02/0xFF = one step the other way
"""

import argparse
import errno
import json
import math
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

from . import config as cfgmod
from . import device as devmod
from . import uinput as ui
from .keycodes import KEY_CODES

PEN_NAME = "UGEE M908 Pen"
BUTTONS_NAME = "UGEE M908 Buttons"
FAKE_PEN_PID = 0x9908
FAKE_BUTTONS_PID = 0x9909

MOUSE_BTN = {
    "left": ui.BTN_LEFT, "right": ui.BTN_RIGHT, "middle": ui.BTN_MIDDLE,
    "back": ui.BTN_SIDE, "forward": ui.BTN_EXTRA,
}
SCROLL = {
    "scroll_up": (ui.REL_WHEEL, 1), "scroll_down": (ui.REL_WHEEL, -1),
    "scroll_left": (ui.REL_HWHEEL, -1), "scroll_right": (ui.REL_HWHEEL, 1),
}

DEBUG = False


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def bezier(x, cx, cy):
    """y on the quadratic Bezier (0,0)-(cx,cy)-(1,1) at horizontal position x."""
    cx = min(max(cx, 0.0), 1.0)
    a = 1.0 - 2.0 * cx
    if abs(a) < 1e-6:
        t = x
    else:
        t = (-cx + math.sqrt(max(cx * cx + a * x, 0.0))) / a
    t = min(max(t, 0.0), 1.0)
    return 2.0 * (1.0 - t) * t * cy + t * t


# --------------------------------------------------------------- Hyprland


class Hyprland:
    """Applies the monitor mapping through hyprctl and re-applies on reload."""

    def __init__(self):
        self.monitor = None
        self.available = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
                              and shutil.which("hyprctl"))
        if self.available:
            threading.Thread(target=self._listen, daemon=True).start()

    def _hyprctl(self, *args):
        try:
            r = subprocess.run(["hyprctl", *args], capture_output=True, text=True,
                               timeout=3)
            return (r.stdout + r.stderr).strip()
        except (OSError, subprocess.SubprocessError) as e:
            return f"error: {e}"

    def apply(self, monitor, force=False):
        if not self.available or (monitor == self.monitor and not force):
            return
        self.monitor = monitor
        lua = "hl.config({ input = { tablet = { output = %s } } })" % json.dumps(monitor)
        out = self._hyprctl("eval", lua)
        if "unknown request" in out or "error" in out.lower():
            # Older, hyprlang-configured Hyprland.
            out = self._hyprctl("keyword", "input:tablet:output", monitor or "[[EMPTY]]")
        log(f"hyprland: tablet output -> {monitor or 'all monitors'} ({out})")

    def _listen(self):
        sig = os.environ["HYPRLAND_INSTANCE_SIGNATURE"]
        rt = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        path = os.path.join(rt, "hypr", sig, ".socket2.sock")
        while True:
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(path)
                buf = b""
                while True:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    if any(l.startswith(b"configreloaded>>") for l in lines):
                        time.sleep(0.2)
                        if self.monitor is not None:
                            self.apply(self.monitor, force=True)
            except OSError:
                pass
            time.sleep(5)


# ---------------------------------------------------------------- actions


class Actions:
    def __init__(self, driver):
        self.driver = driver
        keys = sorted(set(KEY_CODES.values()) | set(MOUSE_BTN.values()))
        self.dev = ui.UInputDevice(
            BUTTONS_NAME, 0x28BD, FAKE_BUTTONS_PID, keys=keys,
            rels=(ui.REL_X, ui.REL_Y, ui.REL_WHEEL, ui.REL_HWHEEL))

    def press(self, action, down):
        t = (action or {}).get("type", "none")
        d = self.dev
        if t == "key":
            codes = [KEY_CODES[k] for k in action.get("keys", []) if k in KEY_CODES]
            for c in (codes if down else reversed(codes)):
                d.emit(ui.EV_KEY, c, 1 if down else 0)
                d.syn()
        elif t == "mouse":
            b = action.get("button")
            if b in MOUSE_BTN:
                d.emit(ui.EV_KEY, MOUSE_BTN[b], 1 if down else 0)
                d.syn()
            elif b in SCROLL and down:
                axis, val = SCROLL[b]
                d.emit(ui.EV_REL, axis, val)
                d.syn()
        elif t == "command" and down:
            cmd = action.get("command", "").strip()
            if cmd:
                try:
                    subprocess.Popen(cmd, shell=True, start_new_session=True,
                                     stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                except OSError as e:
                    log(f"command failed: {e}")
        elif t == "dial_mode_next" and down:
            self.driver.next_dial_mode()
        elif t == "eraser_toggle" and down:
            self.driver.pen_state.eraser_toggled ^= True
            self.driver.update_tool()
        elif t == "eraser_hold":
            self.driver.pen_state.eraser_held = down
            self.driver.update_tool()
        elif t == "stylus":
            self.driver.set_stylus(action.get("button", 1), down)

    def tap(self, action):
        self.press(action, True)
        self.press(action, False)

    def close(self):
        self.dev.close()


# -------------------------------------------------------------------- pen


class PenState:
    def __init__(self):
        self.in_range = False
        self.tool = None               # BTN_TOOL_PEN / BTN_TOOL_RUBBER
        self.touching = False
        self.eraser_toggled = False
        self.eraser_held = False
        self.buttons = [False, False]  # raw barrel buttons
        self.stylus = {1: False, 2: False}
        self.last = (0, 0, 0, 0, 0)


class Driver:
    def __init__(self):
        self.cfg = cfgmod.load()
        self.cfg_mtime = cfgmod.config_mtime()
        self.dial_mode = 0
        self.keys_down = [False] * cfgmod.NUM_KEYS
        self.pen = None
        self.info = None
        self.pen_state = PenState()
        self.grabbed = []
        self.raw_seen = False
        self.hypr = Hyprland()
        self.actions = Actions(self)
        self.status = {}
        self.write_status(connected=False)

    # ---------------------------------------------------------- status
    def write_status(self, **kw):
        self.status.update(kw)
        self.status.update(pid=os.getpid(), dial_mode=self.dial_mode,
                           dial_mode_name=self.dial_mode_name())
        try:
            os.makedirs(cfgmod.RUNTIME_DIR, exist_ok=True)
            tmp = cfgmod.STATUS_PATH + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.status, f)
            os.replace(tmp, cfgmod.STATUS_PATH)
        except OSError:
            pass

    # ---------------------------------------------------------- config
    def maybe_reload(self):
        m = cfgmod.config_mtime()
        if m != self.cfg_mtime:
            self.cfg_mtime = m
            self.cfg = cfgmod.load()
            self.dial_mode %= max(1, len(self.cfg["dial"]["modes"]))
            self.hypr.apply(self.cfg["mapping"].get("monitor", ""))
            log("config reloaded")

    # ------------------------------------------------------------ dial
    def dial_mode_name(self):
        modes = getattr(self, "cfg", {}).get("dial", {}).get("modes", [])
        if not modes:
            return ""
        return modes[self.dial_mode % len(modes)].get("name", "")

    def next_dial_mode(self):
        modes = self.cfg["dial"]["modes"]
        if not modes:
            return
        self.dial_mode = (self.dial_mode + 1) % len(modes)
        name = self.dial_mode_name()
        log(f"dial mode: {name}")
        self.write_status()
        if self.cfg["dial"].get("notify", True) and shutil.which("notify-send"):
            subprocess.Popen(["notify-send", "-a", "UGEE M908", "-t", "1200",
                              "-h", "string:x-canonical-private-synchronous:ugee-dial",
                              f"Dial: {name}"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def handle_dial(self, step):
        modes = self.cfg["dial"]["modes"]
        if not modes:
            return
        if self.cfg["dial"].get("reverse"):
            step = -step
        mode = modes[self.dial_mode % len(modes)]
        self.actions.tap(mode.get("cw") if step > 0 else mode.get("ccw"))

    # --------------------------------------------------------- devices
    def create_pen(self, info):
        res = max(1, round(info.lpi / 25.4))
        self.pen = ui.UInputDevice(
            PEN_NAME, 0x28BD, FAKE_PEN_PID,
            keys=(ui.BTN_TOOL_PEN, ui.BTN_TOOL_RUBBER, ui.BTN_TOUCH,
                  ui.BTN_STYLUS, ui.BTN_STYLUS2),
            abs_axes={
                ui.ABS_X: (0, info.max_x, res),
                ui.ABS_Y: (0, info.max_y, res),
                ui.ABS_PRESSURE: (0, info.max_pressure, 0),
                ui.ABS_TILT_X: (-60, 60, 0),
                ui.ABS_TILT_Y: (-60, 60, 0),
            },
            props=(ui.INPUT_PROP_POINTER,))

    def grab_kernel_nodes(self):
        for node in self.info.evdev_nodes:
            try:
                self.grabbed.append(ui.grab(node))
            except OSError as e:
                log(f"could not grab {node}: {e}")

    def release(self):
        for fd in self.grabbed:
            try:
                os.close(fd)
            except OSError:
                pass
        self.grabbed = []
        if self.pen:
            self.pen.close()
            self.pen = None
        self.pen_state = PenState()
        self.keys_down = [False] * cfgmod.NUM_KEYS
        self.raw_seen = False

    # ------------------------------------------------------------- pen
    def current_tool(self):
        s = self.pen_state
        return ui.BTN_TOOL_RUBBER if (s.eraser_toggled ^ s.eraser_held) else ui.BTN_TOOL_PEN

    def update_tool(self):
        s = self.pen_state
        if not self.pen or not s.in_range:
            return
        new = self.current_tool()
        if new == s.tool:
            return
        p = self.pen
        if s.touching:
            p.emit(ui.EV_KEY, ui.BTN_TOUCH, 0)
            p.emit(ui.EV_ABS, ui.ABS_PRESSURE, 0)
            s.touching = False
        p.emit(ui.EV_KEY, s.tool, 0)
        p.syn()
        s.tool = new
        x, y, _, tx, ty = s.last
        p.emit(ui.EV_KEY, new, 1)
        p.emit(ui.EV_ABS, ui.ABS_X, x)
        p.emit(ui.EV_ABS, ui.ABS_Y, y)
        p.syn()

    def set_stylus(self, n, down):
        s = self.pen_state
        if self.pen and s.stylus.get(n) != down:
            s.stylus[n] = down
            self.pen.emit(ui.EV_KEY, ui.BTN_STYLUS if n == 1 else ui.BTN_STYLUS2,
                          1 if down else 0)
            self.pen.syn()

    def map_xy(self, x, y):
        info, m = self.info, self.cfg["mapping"]
        u = min(max(x / info.max_x, 0.0), 1.0)
        v = min(max(y / info.max_y, 0.0), 1.0)
        rot = int(m.get("rotation", 0)) % 360
        if rot == 90:
            u, v = 1.0 - v, u
        elif rot == 180:
            u, v = 1.0 - u, 1.0 - v
        elif rot == 270:
            u, v = v, 1.0 - u
        ax, ay, aw, ah = m.get("area", [0, 0, 1, 1])
        aw, ah = max(aw, 0.01), max(ah, 0.01)
        u = min(max((u - ax) / aw, 0.0), 1.0)
        v = min(max((v - ay) / ah, 0.0), 1.0)
        return round(u * info.max_x), round(v * info.max_y)

    def map_tilt(self, tx, ty):
        rot = int(self.cfg["mapping"].get("rotation", 0)) % 360
        if rot == 90:
            return -ty, tx
        if rot == 180:
            return -tx, -ty
        if rot == 270:
            return ty, -tx
        return tx, ty

    def map_pressure(self, raw, tip):
        pc = self.cfg["pen"]
        maxp = self.info.max_pressure
        pn = raw / maxp
        lo = min(max(float(pc.get("threshold", 0.0)), 0.0), 0.9)
        hi = max(float(pc.get("saturation", 1.0)), lo + 0.01)
        touching = bool(tip) and pn > lo
        if not touching:
            return 0, False
        x = min(max((pn - lo) / (hi - lo), 0.0), 1.0)
        cx, cy = pc.get("curve", [0.5, 0.5])
        out = round(bezier(x, cx, cy) * maxp)
        return max(out, 1), True

    def pen_buttons(self, b1, b2):
        s = self.pen_state
        for i, now in enumerate((b1, b2)):
            if now != s.buttons[i]:
                s.buttons[i] = now
                self.actions.press(self.cfg["pen"][f"button{i + 1}"], now)

    def pen_leave(self):
        s = self.pen_state
        self.pen_buttons(False, False)
        if not (self.pen and s.in_range):
            s.in_range = False
            return
        p = self.pen
        if s.touching:
            p.emit(ui.EV_KEY, ui.BTN_TOUCH, 0)
            p.emit(ui.EV_ABS, ui.ABS_PRESSURE, 0)
        for n in (1, 2):
            if s.stylus[n]:
                p.emit(ui.EV_KEY, ui.BTN_STYLUS if n == 1 else ui.BTN_STYLUS2, 0)
                s.stylus[n] = False
        p.emit(ui.EV_KEY, s.tool, 0)
        p.syn()
        s.in_range = s.touching = False
        s.tool = None

    def handle_pen(self, pkt):
        status = pkt[1]
        if status == 0xC0 or (status & 0xF0) != 0xA0:
            self.pen_leave()
            return
        x = pkt[2] | pkt[3] << 8
        y = pkt[4] | pkt[5] << 8
        if len(pkt) >= 12:
            x |= pkt[10] << 16
            y |= pkt[11] << 16
        raw_p = pkt[6] | pkt[7] << 8
        tx = ty = 0
        if len(pkt) >= 10:
            tx = pkt[8] - 256 if pkt[8] > 127 else pkt[8]
            ty = pkt[9] - 256 if pkt[9] > 127 else pkt[9]

        s, p = self.pen_state, self.pen
        mx, my = self.map_xy(x, y)
        tx, ty = self.map_tilt(tx, ty)
        pressure, touching = self.map_pressure(raw_p, status & 0x01)

        if not s.in_range:
            s.in_range = True
            s.tool = self.current_tool()
            p.emit(ui.EV_KEY, s.tool, 1)
        p.emit(ui.EV_ABS, ui.ABS_X, mx)
        p.emit(ui.EV_ABS, ui.ABS_Y, my)
        p.emit(ui.EV_ABS, ui.ABS_PRESSURE, pressure)
        p.emit(ui.EV_ABS, ui.ABS_TILT_X, tx)
        p.emit(ui.EV_ABS, ui.ABS_TILT_Y, ty)
        if touching != s.touching:
            p.emit(ui.EV_KEY, ui.BTN_TOUCH, 1 if touching else 0)
            s.touching = touching
        p.syn()
        s.last = (mx, my, pressure, tx, ty)
        self.pen_buttons(bool(status & 0x02), bool(status & 0x04))

    # ------------------------------------------------------ keys/dial
    def handle_keys(self, pkt):
        bits = pkt[2] if len(pkt) > 2 else 0
        for i in range(cfgmod.NUM_KEYS):
            now = bool(bits & (1 << i))
            if now != self.keys_down[i]:
                self.keys_down[i] = now
                self.actions.press(self.cfg["keys"][i], now)
                if now:
                    self.write_status(last_key=i, last_key_time=time.time())
        dial = pkt[7] if len(pkt) > 7 else 0
        if dial == 0x01:
            self.handle_dial(+1)
        elif dial in (0x02, 0xFF):
            self.handle_dial(-1)

    def handle_packet(self, pkt):
        if DEBUG:
            log("raw:", pkt.hex(" "))
        if len(pkt) < 8 or pkt[0] != 0x02:
            return
        status = pkt[1]
        if status == 0xF0:
            self.handle_keys(pkt)
        elif (status & 0xF0) == 0xA0 or status == 0xC0:
            self.handle_pen(pkt)
        else:
            return
        if not self.raw_seen:
            # Raw mode confirmed: silence the kernel's own nodes for this
            # tablet so events are not delivered twice.
            self.raw_seen = True
            self.grab_kernel_nodes()
            log("raw mode active")

    # ------------------------------------------------------------ loop
    def run_connected(self, info):
        self.info = devmod.read_parameters(info)
        log(f"tablet found: {info.hidraw} max_x={info.max_x} max_y={info.max_y} "
            f"max_pressure={info.max_pressure} lpi={info.lpi} "
            f"({'from device' if info.params_from_device else 'defaults'})")
        fd = os.open(info.hidraw, os.O_RDWR | os.O_NONBLOCK)
        try:
            self.hypr.apply(self.cfg["mapping"].get("monitor", ""), force=True)
            self.create_pen(info)
            devmod.enable_raw_mode(fd)
            self.write_status(connected=True, error="", max_x=info.max_x,
                              max_y=info.max_y, max_pressure=info.max_pressure,
                              lpi=info.lpi, params_from_device=info.params_from_device)
            last_init = time.monotonic()
            while True:
                r, _, _ = select.select([fd], [], [], 0.5)
                self.maybe_reload()
                if not r:
                    # Re-send the raw-mode command until data shows up (e.g.
                    # after the tablet wakes from sleep and resets itself).
                    if not self.raw_seen and time.monotonic() - last_init > 3:
                        devmod.enable_raw_mode(fd)
                        last_init = time.monotonic()
                    continue
                try:
                    pkt = os.read(fd, 64)
                except BlockingIOError:
                    continue
                if not pkt:
                    break
                self.handle_packet(pkt)
        except OSError as e:
            if e.errno not in (errno.ENODEV, errno.EIO, errno.ENOENT):
                raise
        finally:
            os.close(fd)
            self.release()
            self.write_status(connected=False)
            log("tablet disconnected")

    def run(self):
        waiting_logged = False
        while True:
            self.maybe_reload()
            info = devmod.find_tablet()
            if not info:
                if not waiting_logged:
                    log("waiting for UGEE M908 (28bd:2902)...")
                    waiting_logged = True
                time.sleep(1.5)
                continue
            waiting_logged = False
            try:
                self.run_connected(info)
            except PermissionError as e:
                msg = (f"permission denied ({e.filename}). Install the udev rule "
                       "(see install.sh) and replug the tablet.")
                log(msg)
                self.write_status(connected=False, error=msg)
                time.sleep(5)
            except OSError as e:
                log(f"error: {e}")
                self.write_status(connected=False, error=str(e))
                time.sleep(2)

    def shutdown(self):
        self.release()
        self.actions.close()
        self.write_status(connected=False, running=False)


def main():
    global DEBUG
    ap = argparse.ArgumentParser(description="UGEE M908 userspace driver")
    ap.add_argument("--debug", action="store_true", help="print raw reports")
    args = ap.parse_args()
    DEBUG = args.debug

    try:
        drv = Driver()
    except PermissionError:
        log("cannot open /dev/uinput (permission denied). Install the udev rule "
            "from install.sh.")
        sys.exit(1)

    def stop(*_):
        drv.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    drv.write_status(running=True)
    drv.run()


if __name__ == "__main__":
    main()

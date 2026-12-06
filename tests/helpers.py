"""Shared fixtures: isolated config dirs and fake uinput devices.

Nothing here touches real hardware, /dev/uinput or the running desktop.
"""

import shutil
import tempfile
import unittest
from unittest import mock

from ugee_m908 import config as cfgmod
from ugee_m908 import device as devmod
from ugee_m908 import driver as drvmod
from ugee_m908 import uinput as ui


class FakeUInput:
    """Records frames (lists of events terminated by SYN) instead of emitting."""

    def __init__(self, name, vendor, product, keys=(), rels=(), abs_axes=None,
                 props=()):
        self.name, self.keys, self.rels = name, set(keys), set(rels)
        self.abs_axes = abs_axes or {}
        self.props = props
        self.frames = []
        self._pending = []
        self.closed = False

    def emit(self, etype, code, value):
        self._pending.append((etype, code, int(value)))

    def syn(self):
        self.frames.append(self._pending)
        self._pending = []

    def close(self):
        self.closed = True

    # helpers for assertions
    def events(self):
        return [e for f in self.frames for e in f]

    def last(self):
        return {(t, c): v for t, c, v in self.frames[-1]}

    def clear(self):
        self.frames = []


class FakeHyprland:
    def __init__(self):
        self.applied = []

    def apply(self, monitor, force=False):
        self.applied.append(monitor)


class IsolatedTestCase(unittest.TestCase):
    """Points config + status files at a temp dir for each test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ugee-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, value in {
            "CONFIG_DIR": f"{self.tmp}/config",
            "CONFIG_PATH": f"{self.tmp}/config/config.json",
            "RUNTIME_DIR": f"{self.tmp}/run",
            "STATUS_PATH": f"{self.tmp}/run/status.json",
        }.items():
            p = mock.patch.object(cfgmod, name, value)
            p.start()
            self.addCleanup(p.stop)


class DriverTestCase(IsolatedTestCase):
    """A Driver wired to fake devices with a connected (fake) tablet."""

    def setUp(self):
        super().setUp()
        for target, new in ((ui, "UInputDevice"), (drvmod.ui, "UInputDevice")):
            p = mock.patch.object(target, new, FakeUInput)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(drvmod, "log", lambda *a: None)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(drvmod, "Hyprland", FakeHyprland)
        p.start()
        self.addCleanup(p.stop)
        self.popen = mock.patch.object(drvmod.subprocess, "Popen").start()
        self.addCleanup(mock.patch.stopall)

        self.drv = drvmod.Driver()
        self.drv.cfg["dial"]["notify"] = False
        self.info = devmod.TabletInfo(hidraw="/dev/null", usb_sysfs="/nonexistent")
        self.drv.info = self.info
        self.drv.create_pen(self.info)
        self.grabs = []
        self.drv.grab_kernel_nodes = lambda: self.grabs.append(True)
        self.pen = self.drv.pen
        self.act = self.drv.actions.dev

    # --- raw report builders (layout documented in driver.py) ---
    @staticmethod
    def pen_report(status, x, y, pressure, tilt_x=0, tilt_y=0):
        return bytes([0x02, status, x & 0xFF, (x >> 8) & 0xFF, y & 0xFF,
                      (y >> 8) & 0xFF, pressure & 0xFF, (pressure >> 8) & 0xFF,
                      tilt_x & 0xFF, tilt_y & 0xFF, (x >> 16) & 0xFF,
                      (y >> 16) & 0xFF])

    @staticmethod
    def key_report(bits=0, dial=0):
        return bytes([0x02, 0xF0, bits, 0, 0, 0, 0, dial, 0, 0, 0, 0])

    def press_key(self, index):
        self.drv.handle_packet(self.key_report(1 << index))
        self.drv.handle_packet(self.key_report(0))

"""Minimal /dev/uinput wrapper using only the standard library."""

import fcntl
import os
import struct
import time

# Event types / codes (linux/input-event-codes.h)
EV_SYN, EV_KEY, EV_REL, EV_ABS = 0x00, 0x01, 0x02, 0x03
SYN_REPORT = 0
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0x00, 0x01, 0x06, 0x08
REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES = 0x0B, 0x0C
ABS_X, ABS_Y, ABS_PRESSURE, ABS_TILT_X, ABS_TILT_Y = 0x00, 0x01, 0x18, 0x1A, 0x1B
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE, BTN_SIDE, BTN_EXTRA = 0x110, 0x111, 0x112, 0x113, 0x114
BTN_TOOL_PEN, BTN_TOOL_RUBBER = 0x140, 0x141
BTN_TOUCH, BTN_STYLUS, BTN_STYLUS2 = 0x14A, 0x14B, 0x14C
INPUT_PROP_POINTER = 0x00
BUS_USB = 0x03

# ioctls (linux/uinput.h, linux/input.h)
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_DEV_SETUP = 0x405C5503      # _IOW('U', 3, struct uinput_setup)       (92 bytes)
UI_ABS_SETUP = 0x401C5504      # _IOW('U', 4, struct uinput_abs_setup)   (28 bytes)
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_SET_ABSBIT = 0x40045567
UI_SET_PROPBIT = 0x4004556E
EVIOCGRAB = 0x40044590

_EVENT = struct.Struct("llHHi")


class UInputDevice:
    def __init__(self, name, vendor, product, keys=(), rels=(), abs_axes=None,
                 props=()):
        """abs_axes: {code: (min, max, resolution)}"""
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            if keys:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
                for k in keys:
                    fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
            if rels:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
                for r in rels:
                    fcntl.ioctl(self.fd, UI_SET_RELBIT, r)
            if abs_axes:
                fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_ABS)
                for code, (lo, hi, res) in abs_axes.items():
                    fcntl.ioctl(self.fd, UI_SET_ABSBIT, code)
                    setup = struct.pack("HxxiiiiiI", code, 0, lo, hi, 0, 0, res)
                    fcntl.ioctl(self.fd, UI_ABS_SETUP, setup)
            for p in props:
                fcntl.ioctl(self.fd, UI_SET_PROPBIT, p)
            setup = struct.pack("HHHH80sI", BUS_USB, vendor, product, 1,
                                name.encode()[:79], 0)
            fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except Exception:
            os.close(self.fd)
            raise
        self._pending = []

    def emit(self, etype, code, value):
        self._pending.append(_EVENT.pack(0, 0, etype, code, int(value)))

    def syn(self):
        self._pending.append(_EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0))
        data = b"".join(self._pending)
        self._pending = []
        try:
            os.write(self.fd, data)
        except BlockingIOError:
            time.sleep(0.001)
            os.write(self.fd, data)

    def close(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = None


def grab(path):
    """Exclusively grab an evdev node so its events stop reaching the desktop."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, EVIOCGRAB, 1)
    except OSError:
        os.close(fd)
        raise
    return fd

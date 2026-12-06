"""Finding the tablet, reading its parameters and putting it in raw mode.

Protocol notes (recovered from the vendor's libHUDriver / ugeeTabletDriver):

* Interface 2 is the vendor interface. Writing the output report
  ``02 b0 04 00`` switches the tablet into raw ("vendor") mode, after which all
  pen, key and dial data arrive on that interface as report ID 0x02.
* USB string descriptor 100 holds the tablet parameters::

      max_x    = b[0] | b[1] << 8 | b[10] << 16
      max_y    = b[2] | b[3] << 8 | b[11] << 16
      max_pres = b[6] | b[7] << 8
      lpi      = b[8] | b[9] << 8
"""

import fcntl
import glob
import os
import struct
from dataclasses import dataclass, field

from . import PRODUCT_ID, VENDOR_ID, VENDOR_INTERFACE

RAW_MODE_CMD = bytes([0x02, 0xB0, 0x04, 0x00])

# Fallbacks from the M908 spec sheet (10 x 6.25 in, 5080 LPI, 8192 levels).
DEFAULT_MAX_X = 50800
DEFAULT_MAX_Y = 31750
DEFAULT_MAX_PRESSURE = 8191
DEFAULT_LPI = 5080

USBDEVFS_CONTROL = 0xC0185500  # _IOWR('U', 0, struct usbdevfs_ctrltransfer)


@dataclass
class TabletInfo:
    hidraw: str
    usb_sysfs: str
    max_x: int = DEFAULT_MAX_X
    max_y: int = DEFAULT_MAX_Y
    max_pressure: int = DEFAULT_MAX_PRESSURE
    lpi: int = DEFAULT_LPI
    params_from_device: bool = False
    evdev_nodes: list = field(default_factory=list)


def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def find_tablet(vendor=VENDOR_ID, product=PRODUCT_ID, interface=VENDOR_INTERFACE,
                sysfs="/sys"):
    """Return TabletInfo for the first matching tablet, or None."""
    for node in sorted(glob.glob(os.path.join(sysfs, "class/hidraw/hidraw*"))):
        hid_dir = os.path.realpath(os.path.join(node, "device"))
        # .../<usbdev>/<usbdev>:1.<iface>/0003:28BD:2902.000X
        hid_name = os.path.basename(hid_dir)
        try:
            _bus, vid, pid = hid_name.split(".")[0].split(":")
            vid, pid = int(vid, 16), int(pid, 16)
        except ValueError:
            continue
        if vid != vendor or pid != product:
            continue
        iface_dir = os.path.dirname(hid_dir)
        iface_num = _read(os.path.join(iface_dir, "bInterfaceNumber"))
        if not iface_num or int(iface_num, 16) != interface:
            continue
        usb_dir = os.path.dirname(iface_dir)
        info = TabletInfo(hidraw="/dev/" + os.path.basename(node), usb_sysfs=usb_dir)
        info.evdev_nodes = kernel_evdev_nodes(usb_dir, sysfs)
        return info
    return None


def kernel_evdev_nodes(usb_dir, sysfs="/sys"):
    """evdev nodes that the kernel created for this USB device."""
    nodes = []
    prefix = usb_dir.rstrip("/") + "/"
    for ev in sorted(glob.glob(os.path.join(sysfs, "class/input/event*"))):
        if os.path.realpath(ev).startswith(prefix):
            nodes.append("/dev/input/" + os.path.basename(ev))
    return nodes


def read_string_descriptor(usb_dir, index, langid=0x0409, length=255):
    """Read a raw USB string descriptor through usbfs (no driver detach needed)."""
    busnum = int(_read(os.path.join(usb_dir, "busnum"), "0"))
    devnum = int(_read(os.path.join(usb_dir, "devnum"), "0"))
    path = f"/dev/bus/usb/{busnum:03d}/{devnum:03d}"
    buf = bytearray(length)
    import ctypes
    cbuf = (ctypes.c_ubyte * length).from_buffer(buf)
    # struct usbdevfs_ctrltransfer { u8 bRequestType; u8 bRequest; u16 wValue;
    #   u16 wIndex; u16 wLength; u32 timeout; void *data; }
    req = bytearray(struct.pack("BBHHHIxxxxP", 0x80, 0x06, (0x03 << 8) | index,
                                langid, length, 1000, ctypes.addressof(cbuf)))
    fd = os.open(path, os.O_RDWR)
    try:
        n = fcntl.ioctl(fd, USBDEVFS_CONTROL, req, True)
    finally:
        os.close(fd)
    data = bytes(buf[:n])
    if len(data) < 2 or data[1] != 0x03:
        raise OSError("not a string descriptor")
    return data[2:data[0]]


def parse_parameters(b):
    """Decode string descriptor 100 into (max_x, max_y, max_pressure, lpi).

    Returns None if the data is too short or implausible.
    """
    if len(b) < 10:
        return None
    hi_x = b[10] if len(b) > 11 else 0
    hi_y = b[11] if len(b) > 11 else 0
    max_x = b[0] | b[1] << 8 | hi_x << 16
    max_y = b[2] | b[3] << 8 | hi_y << 16
    max_p = b[6] | b[7] << 8
    lpi = b[8] | b[9] << 8
    if max_x <= 0 or max_y <= 0 or max_p <= 0:
        return None
    return max_x, max_y, max_p, lpi or DEFAULT_LPI


def read_parameters(info):
    try:
        params = parse_parameters(read_string_descriptor(info.usb_sysfs, 100))
    except OSError:
        return info
    if params:
        info.max_x, info.max_y, info.max_pressure, info.lpi = params
        info.params_from_device = True
    return info


def enable_raw_mode(fd):
    """Send the vendor 'switch to raw mode' output report on the hidraw fd."""
    try:
        os.write(fd, RAW_MODE_CMD)
    except OSError:
        # Some firmware wants the full 12-byte report (as hid-uclogic sends).
        os.write(fd, RAW_MODE_CMD + bytes(8))

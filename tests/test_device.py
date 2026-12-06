import os
import struct
import tempfile
import shutil
import unittest

from ugee_m908 import device as devmod


class ParseParametersTests(unittest.TestCase):
    @staticmethod
    def descriptor(max_x, max_y, max_p, lpi):
        b = bytearray(12)
        struct.pack_into("<HH", b, 0, max_x & 0xFFFF, max_y & 0xFFFF)
        struct.pack_into("<HH", b, 6, max_p, lpi)
        b[10], b[11] = max_x >> 16, max_y >> 16
        return bytes(b)

    def test_m908_values(self):
        # What a real M908 reported (driver log): 50800 x 31750, 16383, 5080
        b = self.descriptor(50800, 31750, 16383, 5080)
        self.assertEqual(devmod.parse_parameters(b), (50800, 31750, 16383, 5080))

    def test_24bit_extents(self):
        b = self.descriptor(0x12345, 0x10001, 8191, 5080)
        self.assertEqual(devmod.parse_parameters(b)[:2], (0x12345, 0x10001))

    def test_10_byte_descriptor(self):
        b = self.descriptor(40000, 25000, 8191, 5080)[:10]
        self.assertEqual(devmod.parse_parameters(b), (40000, 25000, 8191, 5080))

    def test_zero_lpi_uses_default(self):
        b = self.descriptor(40000, 25000, 8191, 0)
        self.assertEqual(devmod.parse_parameters(b)[3], devmod.DEFAULT_LPI)

    def test_invalid(self):
        self.assertIsNone(devmod.parse_parameters(b""))
        self.assertIsNone(devmod.parse_parameters(bytes(9)))
        self.assertIsNone(devmod.parse_parameters(bytes(12)))

    def test_read_parameters_falls_back_when_unreadable(self):
        info = devmod.TabletInfo(hidraw="/dev/null", usb_sysfs="/nonexistent")
        devmod.read_parameters(info)
        self.assertFalse(info.params_from_device)
        self.assertEqual((info.max_x, info.max_y), (devmod.DEFAULT_MAX_X,
                                                    devmod.DEFAULT_MAX_Y))


class FakeSysfs:
    """Builds a minimal /sys tree with the same symlink shape as the kernel's."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="ugee-sysfs-")
        os.makedirs(f"{self.root}/class/hidraw")
        os.makedirs(f"{self.root}/class/input")

    def add_usb_device(self, usb, vid, pid, interfaces):
        """interfaces: {iface_num: (hidraw_name, [event names])}"""
        usb_dir = f"{self.root}/devices/pci0000:00/usb3/{usb}"
        for num, (hidraw, events) in interfaces.items():
            iface = f"{usb_dir}/{usb}:1.{num}"
            hid = f"{iface}/0003:{vid:04X}:{pid:04X}.00{num:02X}"
            os.makedirs(f"{hid}/hidraw/{hidraw}")
            with open(f"{iface}/bInterfaceNumber", "w") as f:
                f.write(f"{num:02x}\n")
            os.symlink(f"{hid}/hidraw/{hidraw}", f"{self.root}/class/hidraw/{hidraw}")
            os.symlink(hid, f"{hid}/hidraw/{hidraw}/device")
            for ev in events:
                os.makedirs(f"{hid}/input/input9/{ev}")
                os.symlink(f"{hid}/input/input9/{ev}", f"{self.root}/class/input/{ev}")
        return usb_dir

    def cleanup(self):
        shutil.rmtree(self.root, True)


class FindTabletTests(unittest.TestCase):
    def setUp(self):
        self.sys = FakeSysfs()
        self.addCleanup(self.sys.cleanup)

    def test_finds_vendor_interface(self):
        self.sys.add_usb_device("3-1", 0x046D, 0xC53F, {0: ("hidraw0", ["event3"])})
        usb = self.sys.add_usb_device("3-2", 0x28BD, 0x2902, {
            0: ("hidraw5", ["event10"]), 1: ("hidraw6", ["event11", "event12"]),
            2: ("hidraw7", ["event13"])})
        info = devmod.find_tablet(sysfs=self.sys.root)
        self.assertIsNotNone(info)
        self.assertEqual(info.hidraw, "/dev/hidraw7")
        self.assertEqual(os.path.realpath(info.usb_sysfs), os.path.realpath(usb))
        self.assertEqual(info.evdev_nodes, ["/dev/input/event10", "/dev/input/event11",
                                            "/dev/input/event12", "/dev/input/event13"])

    def test_other_ugee_models_ignored(self):
        self.sys.add_usb_device("3-2", 0x28BD, 0x0907, {2: ("hidraw7", [])})  # M708
        self.assertIsNone(devmod.find_tablet(sysfs=self.sys.root))

    def test_missing_vendor_interface(self):
        self.sys.add_usb_device("3-2", 0x28BD, 0x2902, {0: ("hidraw5", [])})
        self.assertIsNone(devmod.find_tablet(sysfs=self.sys.root))

    def test_empty_system(self):
        self.assertIsNone(devmod.find_tablet(sysfs=self.sys.root))


class RawModeTests(unittest.TestCase):
    def test_sends_vendor_command(self):
        r, w = os.pipe()
        try:
            devmod.enable_raw_mode(w)
            self.assertEqual(os.read(r, 64), bytes([0x02, 0xB0, 0x04, 0x00]))
        finally:
            os.close(r)
            os.close(w)

    def test_usbfs_ioctl_number(self):
        # _IOWR('U', 0, struct usbdevfs_ctrltransfer) with a 24-byte struct
        self.assertEqual(struct.calcsize("BBHHHIxxxxP"), 24)
        self.assertEqual(devmod.USBDEVFS_CONTROL, (3 << 30) | (24 << 16) | (ord("U") << 8))


if __name__ == "__main__":
    unittest.main()

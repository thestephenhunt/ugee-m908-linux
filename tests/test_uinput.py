import struct
import unittest

from ugee_m908 import uinput as ui


def _iow(nr, size, typ="U"):
    return (1 << 30) | (size << 16) | (ord(typ) << 8) | nr


class IoctlNumberTests(unittest.TestCase):
    """The hand-written ioctl numbers must match the kernel's _IOW() values."""

    def test_struct_sizes(self):
        self.assertEqual(struct.calcsize("HHHH80sI"), 92)       # uinput_setup
        self.assertEqual(struct.calcsize("HxxiiiiiI"), 28)      # uinput_abs_setup
        self.assertEqual(struct.calcsize("llHHi"), 24)          # input_event (64-bit)

    def test_numbers(self):
        self.assertEqual(ui.UI_DEV_SETUP, _iow(3, 92))
        self.assertEqual(ui.UI_ABS_SETUP, _iow(4, 28))
        self.assertEqual(ui.UI_SET_EVBIT, _iow(100, 4))
        self.assertEqual(ui.UI_SET_KEYBIT, _iow(101, 4))
        self.assertEqual(ui.UI_SET_RELBIT, _iow(102, 4))
        self.assertEqual(ui.UI_SET_ABSBIT, _iow(103, 4))
        self.assertEqual(ui.UI_SET_PROPBIT, _iow(110, 4))
        self.assertEqual(ui.EVIOCGRAB, _iow(0x90, 4, "E"))


if __name__ == "__main__":
    unittest.main()

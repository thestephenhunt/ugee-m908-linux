"""Userspace driver and settings app for the UGEE M908 drawing tablet."""

__version__ = "0.1.0"

VENDOR_ID = 0x28BD
PRODUCT_ID = 0x2902   # UGEE M908 (from the vendor driver's device table)
VENDOR_INTERFACE = 2  # interface that carries raw "vendor mode" reports

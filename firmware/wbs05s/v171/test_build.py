"""Synthetic WBS05S v100 builder tests; no vendor firmware image needed.

Run: python3 -m unittest discover -s firmware/wbs05s/v171 -p 'test_build.py'
"""
import hashlib
import struct
import unittest
import zlib
from unittest import mock

import build
import constants as C


def _crc(b):
    return zlib.crc32(b) & 0xFFFFFFFF


def make_stock():
    """A minimal valid WBS05S-shaped container: header + one app component."""
    APP_FILE, APP_SIZE = 0x68, 0x200
    FACE_OFF, FACE_SIZE = 0x100, 16
    size = APP_FILE + APP_SIZE
    hello = bytes([0x11]) * FACE_SIZE
    img = bytearray(size)
    for i in range(APP_FILE, APP_FILE + APP_SIZE):
        img[i] = 0x42
    img[FACE_OFF:FACE_OFF + FACE_SIZE] = hello
    struct.pack_into("<I", img, APP_FILE + APP_SIZE - 4, 171)   # app-tail version
    struct.pack_into("<I", img, 0x04, 0x00100001)               # app descriptor type
    struct.pack_into("<I", img, 0x08, APP_FILE)                 # offset
    struct.pack_into("<I", img, 0x0C, APP_SIZE)                 # size
    struct.pack_into("<I", img, 0x14, 171)                      # descriptor version
    struct.pack_into("<I", img, 0x10, _crc(img[APP_FILE:APP_FILE + APP_SIZE]))  # app CRC
    struct.pack_into("<I", img, 0x64, _crc(img[:0x64]))         # descriptor-table CRC
    return bytes(img), hello, (APP_FILE, APP_SIZE, FACE_OFF, FACE_SIZE)


SMILEY = bytes([0x5A]) * 16


def patched_constants(stock, hello, dims):
    APP_FILE, APP_SIZE, FACE_OFF, FACE_SIZE = dims
    return mock.patch.multiple(
        C,
        SOURCE_SIZE=len(stock),
        SOURCE_SHA256=hashlib.sha256(stock).hexdigest(),
        SOURCE_SHA1=hashlib.sha1(stock).hexdigest(),
        STOCK_VERSION=171, YOW_VERSION=100,
        APP_FILE=APP_FILE, APP_SIZE=APP_SIZE,
        FACE_BITMAP_FILE=FACE_OFF, FACE_SIZE=FACE_SIZE,
        HELLO_SHA256=hashlib.sha256(hello).hexdigest(),
        SMILEY_SHA256=hashlib.sha256(SMILEY).hexdigest(),
    )


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.stock, self.hello, self.dims = make_stock()
        self._c = patched_constants(self.stock, self.hello, self.dims)
        self._c.start()
        self._s = mock.patch.object(build, "smiley_bytes", return_value=SMILEY)
        self._s.start()
        self.addCleanup(self._c.stop)
        self.addCleanup(self._s.stop)

    def test_builds_valid_v100(self):
        out = build.build(self.stock)
        self.assertEqual(len(out), len(self.stock))
        self.assertEqual(struct.unpack_from("<I", out, 0x14)[0], 100)                 # descriptor
        self.assertEqual(struct.unpack_from("<I", out, C.APP_FILE + C.APP_SIZE - 4)[0], 100)  # tail
        self.assertEqual(struct.unpack_from("<I", out, 0x10)[0],
                         _crc(out[C.APP_FILE:C.APP_FILE + C.APP_SIZE]))               # app CRC
        self.assertEqual(struct.unpack_from("<I", out, 0x64)[0], _crc(out[:0x64]))    # table CRC
        self.assertEqual(out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE], SMILEY)

    def test_only_declared_regions_change(self):
        out = build.build(self.stock)
        changed = {i for i in range(len(out)) if out[i] != self.stock[i]}
        allowed = set()
        for off, size in build.allowed_regions(True):
            allowed |= set(range(off, off + size))
        self.assertTrue(changed.issubset(allowed))
        self.assertTrue(changed)  # something did change

    def test_no_smiley_leaves_face_and_still_valid(self):
        out = build.build(self.stock, with_smiley=False)
        self.assertEqual(out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE], self.hello)
        self.assertEqual(struct.unpack_from("<I", out, 0x10)[0],
                         _crc(out[C.APP_FILE:C.APP_FILE + C.APP_SIZE]))

    def test_rejects_corrupted_source(self):
        bad = bytearray(self.stock)
        bad[C.APP_FILE + 1] ^= 1  # breaks app CRC vs descriptor
        with self.assertRaises(build.BuildError):
            build.build(bytes(bad))

    def test_rejects_wrong_size(self):
        with self.assertRaises(build.BuildError):
            build.build(self.stock + b"\x00")

    def test_rejects_when_hello_face_not_at_site(self):
        # Defensive check: a valid source whose FACE_BITMAP_FILE isn't the pinned
        # Hello bitmap must fail before the smiley is written.
        with mock.patch.object(C, "HELLO_SHA256", "00" * 32):
            with self.assertRaisesRegex(build.BuildError, "Hello"):
                build.build(self.stock)

    def test_owner_command_not_implemented(self):
        with self.assertRaisesRegex(build.BuildError, "not implemented"):
            build.build(self.stock, owner_command=True)

    def test_output_reproducible(self):
        self.assertEqual(build.build(self.stock), build.build(self.stock))


if __name__ == "__main__":
    unittest.main()

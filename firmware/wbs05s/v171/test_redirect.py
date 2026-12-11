"""Synthetic tests for the WBS05S host-redirect builder + codegen.

Needs clang (codegen) and unicorn (emulation); skipped where unavailable.
Run: python3 -m unittest discover -s firmware/wbs05s/v171 -p 'test_redirect.py'
"""
import hashlib
import struct
import unittest
import zlib
from unittest import mock

import build
import constants as C

try:
    import codegen
    codegen.fill_host_stub("probe.example.net")  # clang smoke test
    HAVE_CLANG = True
except Exception:
    HAVE_CLANG = False

try:
    import unicorn  # noqa: F401
    HAVE_UNICORN = True
except Exception:
    HAVE_UNICORN = False


def _crc(b):
    return zlib.crc32(b) & 0xFFFFFFFF


APP_FILE, APP_SIZE = 0x68, 0x200
FACE_OFF, FACE_SIZE = 0x100, 16
BOOT_OFF, BOOT_SIZE = 0x268, 0x40
SITE_A, SITE_B = APP_FILE + 0x18, APP_FILE + 0x28   # two BL sites inside the app
SMILEY = bytes([0x5A]) * FACE_SIZE


def make_stock():
    size = BOOT_OFF + BOOT_SIZE
    hello = bytes([0x11]) * FACE_SIZE
    img = bytearray(size)
    for i in range(APP_FILE, size):
        img[i] = 0x42
    img[FACE_OFF:FACE_OFF + FACE_SIZE] = hello
    img[SITE_A:SITE_A + 4] = b"\x00\xf0\x00\xf8"   # placeholder bl
    img[SITE_B:SITE_B + 4] = b"\x00\xf0\x00\xf8"
    struct.pack_into("<I", img, APP_FILE + APP_SIZE - 4, 171)   # app-tail version
    # app descriptor @0x04, bootloader descriptor @0x18
    struct.pack_into("<I", img, 0x04, 0x00100001)
    struct.pack_into("<I", img, 0x08, APP_FILE)
    struct.pack_into("<I", img, 0x0C, APP_SIZE)
    struct.pack_into("<I", img, 0x14, 171)
    struct.pack_into("<I", img, 0x18, 0x00100004)   # type
    struct.pack_into("<I", img, 0x1C, BOOT_OFF)      # offset (+4)
    struct.pack_into("<I", img, 0x20, BOOT_SIZE)     # size   (+8)
    struct.pack_into("<I", img, 0x24, _crc(img[BOOT_OFF:BOOT_OFF + BOOT_SIZE]))  # crc (+12)
    struct.pack_into("<I", img, 0x28, 8)             # version (+16)
    struct.pack_into("<I", img, 0x10, _crc(img[APP_FILE:APP_FILE + APP_SIZE]))
    struct.pack_into("<I", img, 0x64, _crc(img[:0x64]))
    return bytes(img), hello


@unittest.skipUnless(HAVE_CLANG, "clang/pyelftools unavailable")
class RedirectTests(unittest.TestCase):
    def setUp(self):
        self.stock, self.hello = make_stock()
        site_vas = (build.va(SITE_A), build.va(SITE_B))
        self._c = mock.patch.multiple(
            C,
            SOURCE_SIZE=len(self.stock),
            SOURCE_SHA256=hashlib.sha256(self.stock).hexdigest(),
            SOURCE_SHA1=hashlib.sha1(self.stock).hexdigest(),
            STOCK_VERSION=171, YOW_VERSION=100,
            APP_FILE=APP_FILE, APP_SIZE=APP_SIZE,
            FACE_BITMAP_FILE=FACE_OFF, FACE_SIZE=FACE_SIZE,
            HELLO_SHA256=hashlib.sha256(self.hello).hexdigest(),
            SMILEY_SHA256=hashlib.sha256(SMILEY).hexdigest(),
            HOST_READ_BL_SITES=site_vas,
        )
        self._c.start()
        self._s = mock.patch.object(build, "smiley_bytes", return_value=SMILEY)
        self._s.start()
        self.addCleanup(self._c.stop)
        self.addCleanup(self._s.stop)

    def test_redirect_builds_valid_grown_image(self):
        host = "scale.myhome.net"
        out, fill_va, extra = build.build_redirect(self.stock, host)
        # length grew; app grown; bootloader shifted; versions set; CRCs valid.
        self.assertEqual(len(out), len(self.stock) + extra)
        self.assertEqual(struct.unpack_from("<I", out, 0x0C)[0], APP_SIZE + extra)
        self.assertEqual(struct.unpack_from("<I", out, 0x1C)[0], BOOT_OFF + extra)  # shifted
        self.assertEqual(struct.unpack_from("<I", out, 0x14)[0], 100)
        self.assertEqual(struct.unpack_from("<I", out, APP_FILE + APP_SIZE - 4)[0], 100)
        self.assertEqual(struct.unpack_from("<I", out, 0x10)[0],
                         _crc(out[APP_FILE:APP_FILE + APP_SIZE + extra]))
        self.assertEqual(struct.unpack_from("<I", out, 0x64)[0], _crc(out[:0x64]))
        # bootloader data preserved after the shift.
        self.assertEqual(out[BOOT_OFF + extra:BOOT_OFF + extra + BOOT_SIZE],
                         self.stock[BOOT_OFF:BOOT_OFF + BOOT_SIZE])
        # both BL sites (file offsets) now encode a branch to fill_host.
        for site in (SITE_A, SITE_B):
            self.assertEqual(out[site:site + 4], codegen.thumb_bl(build.va(site), fill_va))
        self.assertEqual(fill_va, build.va(APP_FILE + APP_SIZE))

    @unittest.skipUnless(HAVE_UNICORN, "unicorn unavailable")
    def test_fill_host_emulates_from_built_image(self):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UcError
        from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                       UC_ARM_REG_SP, UC_ARM_REG_LR)
        host = "scale.myhome.net"
        out, fill_va, extra = build.build_redirect(self.stock, host)
        code = out[build.fo(fill_va):build.fo(fill_va) + extra]
        buf = 0x20001000
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(0x08000000, 0x100000)
        mu.mem_map(0x20000000, 0x20000)
        mu.mem_write(fill_va, bytes(code))
        mu.mem_write(buf, b"\xaa" * 0x40)
        mu.reg_write(UC_ARM_REG_R0, 2)
        mu.reg_write(UC_ARM_REG_R1, buf)
        mu.reg_write(UC_ARM_REG_R2, 0x40)
        mu.reg_write(UC_ARM_REG_SP, 0x20010000)
        mu.reg_write(UC_ARM_REG_LR, 0xFFFFFFF0)
        try:
            mu.emu_start(fill_va | 1, 0xFFFFFFF0)
        except UcError:
            pass
        got = bytes(mu.mem_read(buf, 0x40)).split(b"\x00")[0].decode()
        self.assertEqual(got, host)
        self.assertEqual(mu.reg_read(UC_ARM_REG_R0), 0)
        self.assertEqual(mu.reg_read(UC_ARM_REG_R1), buf)  # r1 preserved

    def test_host_length_bounds(self):
        with self.assertRaises(ValueError):
            codegen.fill_host_stub("x" * 63)
        with self.assertRaises(ValueError):
            codegen.fill_host_stub("")


if __name__ == "__main__":
    unittest.main()

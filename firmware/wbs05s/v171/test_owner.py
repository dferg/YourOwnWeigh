"""Tests for the WBS05S 0x170 owner-command builder + handler.

Needs clang (codegen) and unicorn (emulation); skipped where unavailable.
Run: python3 -m unittest discover -s firmware/wbs05s/v171 -p 'test_owner.py'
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
    codegen.compile_c(__import__("pathlib").Path(__file__).resolve().parent / "owner_target.c", ".text.owner")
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


APP_FILE, APP_SIZE = 0x68, 0x300
FACE_OFF, FACE_SIZE = 0x280, 16
BOOT_OFF, BOOT_SIZE = APP_FILE + APP_SIZE, 0x40
TABLE_OFF = 0x120           # 7 x 12-byte entries inside the app
POOL_START, POOL_END = 0x110, 0x114
DBLIB_GET_OFF, DBLIB_GET_BYID_OFF = 0x80, 0x90   # synthetic getter entry points
HOST_READ_OFFS = (0x1A0, 0x1B0)                  # host-read BL sites inside the app
SMILEY = bytes([0x5A]) * FACE_SIZE


def make_stock():
    size = BOOT_OFF + BOOT_SIZE
    hello = bytes([0x11]) * FACE_SIZE
    img = bytearray(size)
    for i in range(APP_FILE, size):
        img[i] = 0x42
    img[FACE_OFF:FACE_OFF + FACE_SIZE] = hello
    img[0x200] = 0x30   # synthetic transport-select byte (HTTP_FORCE_SITE)
    # 7 stock WPP entries {id, handler, name}
    for i in range(7):
        struct.pack_into("<3I", img, TABLE_OFF + i * 12, 0x100 + i, 0x08013ae5, 0x08066000)
    # dispatcher bound literals point at the table
    struct.pack_into("<I", img, POOL_START, build.va(TABLE_OFF))
    struct.pack_into("<I", img, POOL_END, build.va(TABLE_OFF + 7 * 12))
    # Host-read sites: each a `bl DBLIB_GET` the owner build retargets to by-id.
    for off in HOST_READ_OFFS:
        img[off:off + 4] = codegen.thumb_bl(build.va(off), build.va(DBLIB_GET_OFF))
    struct.pack_into("<I", img, APP_FILE + APP_SIZE - 4, 171)   # tail version
    struct.pack_into("<I", img, 0x04, 0x00100001)
    struct.pack_into("<I", img, 0x08, APP_FILE)
    struct.pack_into("<I", img, 0x0C, APP_SIZE)
    struct.pack_into("<I", img, 0x14, 171)
    struct.pack_into("<I", img, 0x18, 0x00100004)
    struct.pack_into("<I", img, 0x1C, BOOT_OFF)
    struct.pack_into("<I", img, 0x20, BOOT_SIZE)
    struct.pack_into("<I", img, 0x24, _crc(img[BOOT_OFF:BOOT_OFF + BOOT_SIZE]))
    struct.pack_into("<I", img, 0x28, 8)
    struct.pack_into("<I", img, 0x10, _crc(img[APP_FILE:APP_FILE + APP_SIZE]))
    struct.pack_into("<I", img, 0x64, _crc(img[:0x64]))
    return bytes(img), hello


@unittest.skipUnless(HAVE_CLANG, "clang/pyelftools unavailable")
class OwnerBuildTests(unittest.TestCase):
    def setUp(self):
        self.stock, self.hello = make_stock()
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
            WPP_TABLE_VA=build.va(TABLE_OFF),
            WPP_TABLE_END=build.va(TABLE_OFF + 7 * 12),
            WPP_DISPATCH_START_POOL=build.va(POOL_START),
            WPP_DISPATCH_END_POOL=build.va(POOL_END),
            HTTP_FORCE_SITE=build.va(0x200),
            DBLIB_GET=build.va(DBLIB_GET_OFF),
            DBLIB_GET_BYID=build.va(DBLIB_GET_BYID_OFF),
            HOST_READ_BL_SITES=tuple(build.va(o) for o in HOST_READ_OFFS),
        )
        self._c.start()
        self._s = mock.patch.object(build, "smiley_bytes", return_value=SMILEY)
        self._s.start()
        self.addCleanup(self._c.stop)
        self.addCleanup(self._s.stop)

    def test_owner_build_relocates_table_and_repoints_bounds(self):
        out, handler_va, extra = build.build_owner(self.stock)
        self.assertEqual(len(out), len(self.stock) + extra)
        self.assertEqual(struct.unpack_from("<I", out, 0x14)[0], 100)
        # bounds repointed to an 8-entry relocated table, 0x170 last.
        start = struct.unpack_from("<I", out, build.fo(build.va(POOL_START)))[0]
        end = struct.unpack_from("<I", out, build.fo(build.va(POOL_END)))[0]
        self.assertEqual((end - start) // 12, 8)
        ids = [struct.unpack_from("<I", out, build.fo(start) + i * 12)[0] for i in range(8)]
        self.assertEqual(ids[-1], build.OWNER_COMMAND_ID)
        self.assertEqual(ids[:7], [0x100 + i for i in range(7)])  # stock entries preserved
        # new entry's handler points into the extension (the compiled handler).
        new_handler = struct.unpack_from("<I", out, build.fo(start) + 7 * 12 + 4)[0]
        self.assertEqual(new_handler & 1, 1)                   # thumb
        self.assertEqual(new_handler & ~1, handler_va)
        # host reads retargeted from the factory getter to the by-id getter.
        for off in HOST_READ_OFFS:
            self.assertEqual(
                out[build.fo(build.va(off)):build.fo(build.va(off)) + 4],
                codegen.thumb_bl(build.va(off), build.va(DBLIB_GET_BYID_OFF)))
        # container stays valid.
        build._verify_component_crcs(out)
        self.assertEqual(struct.unpack_from("<I", out, 0x64)[0], _crc(out[:0x64]))


@unittest.skipUnless(HAVE_CLANG and HAVE_UNICORN, "clang/unicorn unavailable")
class OwnerHandlerEmulationTests(unittest.TestCase):
    def test_staged_write_sets_host_item2_and_reads_back(self):
        from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UcError,
                             UC_HOOK_CODE)
        from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                       UC_ARM_REG_SP, UC_ARM_REG_LR)
        code, syms = codegen.compile_c(
            __import__("pathlib").Path(__file__).resolve().parent / "owner_target.c", ".text.owner")
        base = 0x0807a000
        fn = base + syms["owner_wpp_170"]
        stubs = {0x08056b7e: "get", 0x08020dbc: "set", 0x08059b5c: "rinit",
                 0x08033df0: "ctx", 0x080330e8: "reply", 0x08010cac: "setup"}
        setup_state = [0]   # 0 == in setup (writes allowed); mutable per call
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(0x08000000, 0x100000)
        mu.mem_map(0x20000000, 0x20000)
        mu.mem_write(base, bytes(code))
        for a in stubs:
            mu.mem_write(a, b"\x70\x47")
        store, cap = {}, {}

        def hook(mu, addr, size, user):
            if addr not in stubs:
                return
            r0, r1, r2 = (mu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            kind = stubs[addr]
            if kind == "get":
                data = store.get(r0)
                if data is None:
                    mu.reg_write(UC_ARM_REG_R0, 1)
                else:
                    mu.mem_write(r1, data[:r2].ljust(r2, b"\x00"))
                    mu.reg_write(UC_ARM_REG_R0, 0)
            elif kind == "set":
                store[r0] = bytes(mu.mem_read(r1, r2))
                mu.reg_write(UC_ARM_REG_R0, 0)
            elif kind == "rinit":
                mu.mem_write(r0, b"\x00" * 0xC0)
                mu.mem_write(r0 + 0xC0, struct.pack("<H", 5))
            elif kind == "ctx":
                mu.reg_write(UC_ARM_REG_R0, 0x20000F00)
            elif kind == "reply":
                ln = struct.unpack("<H", mu.mem_read(r2 + 0xC0, 2))[0]
                cap["frame"] = bytes(mu.mem_read(r2, ln))[5:]
            elif kind == "setup":
                mu.reg_write(UC_ARM_REG_R0, setup_state[0])

        mu.hook_add(UC_HOOK_CODE, hook)

        def call(payload):
            mu.mem_write(0x20002000, payload)
            mu.reg_write(UC_ARM_REG_R0, 0x20002000)
            mu.reg_write(UC_ARM_REG_R1, len(payload))
            mu.reg_write(UC_ARM_REG_SP, 0x20010000)
            mu.reg_write(UC_ARM_REG_LR, 0xFFFFFFF0)
            cap.clear()
            try:
                mu.emu_start(fn | 1, 0xFFFFFFF0)
            except UcError:
                pass
            frame = cap["frame"]
            tag, ln = struct.unpack_from(">HH", frame, 0)
            self.assertEqual(tag, 0x170)
            return frame[4:4 + ln]

        def tlv(value):
            return bytes([1, 0x70, 0, len(value)]) + value

        host, ident = b"scale.myhome.net", 0x42
        self.assertEqual(call(tlv(bytes([1, 2, ident, 0, len(host)]))), bytes([1, 2, 0, 0, 0]))
        for off in range(0, len(host), 6):
            chunk = host[off:off + 6]
            self.assertEqual(call(tlv(bytes([1, 3, ident, off, len(chunk)]) + chunk)),
                             bytes([1, 3, 0, 0, 0]))
        self.assertEqual(call(tlv(bytes([1, 4, ident]))), bytes([1, 4, 0, 0, 0]))
        self.assertEqual(store.get(2), host + b"\x00")        # DBLIB item 2 = YOW host
        # op-5 read-back
        got, off = bytearray(), 0
        while True:
            value = call(tlv(bytes([1, 5, off])))
            self.assertEqual(value[:3], bytes([1, 5, 0]))
            got += value[5:]
            off = len(got)
            if len(got) >= value[4]:
                break
        self.assertEqual(bytes(got), host)
        # https (mode 1) rejected on v100
        self.assertNotEqual(call(tlv(bytes([1, 2, ident, 1, len(host)])))[2], 0)
        # setup-window gate: operations 1-4 require SETUP_STATE()==0; reads are free.
        setup_state[0] = 1                                                 # out of setup
        self.assertEqual(call(tlv(bytes([1, 2, ident, 0, 4])))[2], 4)      # staged begin rejected
        self.assertEqual(call(tlv(bytes([1, 1, 0, 4]) + b"host"))[2], 4)   # direct write rejected
        self.assertEqual(call(tlv(bytes([1, 0])))[:3], bytes([1, 0, 0]))   # read still allowed
        setup_state[0] = 0                                                 # back in setup
        self.assertEqual(call(tlv(bytes([1, 2, ident, 0, 4])))[2], 0)      # writes allowed again


if __name__ == "__main__":
    unittest.main()

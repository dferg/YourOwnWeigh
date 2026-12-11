"""Synthetic WBS05S backup tests; no serial connection or vendor image needed.

Run: python3 -m unittest discover -s tools -p test_dump_wbs05s_firmware.py
"""

import argparse
from contextlib import redirect_stdout
import io
from pathlib import Path
import struct
import tempfile
import types
import unittest
from unittest.mock import patch
import zlib

import dump_wbs05s_firmware as dump


APP = 0x00100001
BOOTLOADER = 0x00100004
WIFI = 0x00100002
BLUETOOTH = 0x00100003
FOOTER = 0x000C000A


def make_image(entries):
    """Build a container from descriptor entries given in table order.

    entries: list of (type_id, size, version). A FOOTER type carries no version
    (16-byte descriptor); firmware types are 20-byte descriptors with a CRC.
    Component data is laid out contiguously after the descriptor table in the
    same order, so the first component's data begins exactly where the table
    ends (matching the real "table ends at first data blob" rule).
    """
    table_len = 4 + sum(16 if t == FOOTER else 20 for t, _, _ in entries)
    offsets, off = [], table_len
    for _, size, _ in entries:
        offsets.append(off)
        off += size
    datas = []
    for idx, (t, size, _) in enumerate(entries):
        fill = 0xA5 if t == FOOTER else ((t ^ (idx + 1)) & 0xFF)
        datas.append(bytes((fill,)) * size)
    header = bytearray(struct.pack("<HH", 1, 0x60))
    for (t, size, version), offset, data in zip(entries, offsets, datas):
        if t == FOOTER:
            header += struct.pack("<4I", t, offset, size, 1)  # flag, not a CRC
        else:
            header += struct.pack("<5I", t, offset, size, zlib.crc32(data), version)
    assert len(header) == table_len
    image = bytes(header) + b"".join(datas)
    assert len(image) == off
    return image


FW1 = [(APP, 0x200, 141), (WIFI, 0x180, 0), (BLUETOOTH, 0x80, 0),
       (BOOTLOADER, 0x40, 7), (FOOTER, 64, None)]
# Bank-2 style: footer sits between bootloader and the radios, different ids.
FW2 = [(APP, 0x200, 171), (BOOTLOADER, 0x40, 8), (FOOTER, 64, None),
       (0x0010000D, 0x180, 0), (0x0010000E, 0x80, 0)]


def dump_reply(image, base, offset, size):
    body = image[offset - base: offset - base + size]
    rows = b""
    for i in range(0, size, 16):
        row = body[i:i + 16]
        rows += (f"[{offset + i:08X}] ".encode()
                 + b"".join(b"%02X " % b for b in row) + b"\r\n")
    return (f"Dumping {size} bytes at offset 0x{offset:08X}\r\n".encode()
            + rows + b"rc=0\r\nshell>")


class ParseTests(unittest.TestCase):
    def test_descriptor_table_both_orderings_and_footer(self):
        for name, spec in (("fw1", FW1), ("fw2", FW2)):
            with self.subTest(bank=name):
                comps = dump.parse_descriptors(make_image(spec))
                self.assertEqual(len(comps), len(spec))  # all entries, no over-read
                self.assertEqual([c.type_id for c in comps], [t for t, _, _ in spec])
                footers = [c for c in comps if not dump.is_firmware_type(c.type_id)]
                self.assertEqual(len(footers), 1)
                self.assertTrue(dump.is_footer_type(footers[0].type_id))
                self.assertIsNone(footers[0].version)

    def test_table_stops_at_first_data_blob(self):
        # Random component data must not be parsed as further descriptor entries.
        comps = dump.parse_descriptors(make_image(FW2))
        self.assertEqual(len(comps), 5)

    def test_component_names(self):
        # Big wifi / small bluetooth so the size-based radio naming is exercised.
        spec = [(APP, 0x200, 141), (0x0010000D, 0x30000, 0), (0x0010000E, 0x80, 0),
                (BOOTLOADER, 0x40, 7), (FOOTER, 64, None)]
        comps = {c.type_id: c.name for c in dump.parse_descriptors(make_image(spec))}
        self.assertEqual(comps[APP], "app")
        self.assertEqual(comps[BOOTLOADER], "bootloader")
        self.assertEqual(comps[0x0010000D], "wifi")       # >0x20000 -> wifi
        self.assertEqual(comps[0x0010000E], "bluetooth")  # small radio
        self.assertEqual(comps[FOOTER], "footer")


class DumpParseTests(unittest.TestCase):
    def test_heading_0x_prefix_round_trips(self):
        image = make_image(FW1)
        reply = dump_reply(image, 0x18000, 0x18000, 0x40)
        self.assertEqual(dump.parse_dump(reply, 0x18000, 0x40), image[:0x40])

    def test_rejects_corrupt_wrong_address_and_rc(self):
        image = make_image(FW1)
        reply = dump_reply(image, 0x18000, 0x18000, 0x40)
        for bad in (reply.replace(b"rc=0", b"rc=-1"),
                    reply.replace(b"[00018000]", b"[00018001]"),  # non-contiguous
                    reply.replace(b"Dumping 64", b"Dumping 48"),  # wrong size heading
                    reply.replace(b"shell>", b"")):               # no prompt
            with self.assertRaises(dump.DumpError):
                dump.parse_dump(bad, 0x18000, 0x40)


class ComponentCrcTests(unittest.TestCase):
    def test_exact_padded_and_next_offset(self):
        blob = bytes(range(10))
        image = b"\x00" * 0x10 + blob + b"\x00" * 0x10
        off = 0x10
        exact = dump.Component(APP, off, 10, zlib.crc32(image[off:off + 10]))
        self.assertEqual(dump.component_crc_ok(image, exact, off + 10), (True, "exact"))
        padded = dump.Component(WIFI, off, 6, zlib.crc32(image[off:off + 8]))  # size 6 -> pad to 8
        self.assertEqual(dump.component_crc_ok(image, padded, off + 0x10)[1], "4-byte-padded")
        tonext = dump.Component(WIFI, off, 6, zlib.crc32(image[off:off + 0x10]))
        self.assertEqual(dump.component_crc_ok(image, tonext, off + 0x10)[1], "to-next-offset")
        bad = dump.Component(APP, off, 10, 0xDEADBEEF)
        self.assertEqual(dump.component_crc_ok(image, bad, off + 10), (False, "no-span-matched"))


def make_args(output, base=0x300000, chunk=0x40):
    return argparse.Namespace(port="x", baud=1_000_000, output=str(output), base=base,
                              size=0, gap_ms=0, chunk=chunk, timeout=1, wait_boot=1, retries=3)


class DummySerial:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake_serial():
    return types.SimpleNamespace(Serial=DummySerial)


class DumpSlotTests(unittest.TestCase):
    def _reader(self, image, base, fail_at=None):
        padded = image + b"\xff" * dump.HEADER_PROBE
        state = {"failed": False}

        def read(port, address, length, args):
            if fail_at is not None and address - base == fail_at and not state["failed"]:
                state["failed"] = True
                raise dump.DumpError("timed out waiting for shell prompt")
            start = address - base
            return padded[start:start + length]
        return read

    def test_verifies_and_publishes(self):
        image = make_image(FW2)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(dump, "wait_for_shell"), \
             patch.object(dump, "read_region", side_effect=self._reader(image, 0x300000)), \
             redirect_stdout(io.StringIO()):
            out = Path(tmp) / "bank.bin"
            sha = dump.dump_slot(make_args(out), fake_serial())
            self.assertEqual(out.read_bytes(), image)
            self.assertFalse(out.with_name(out.name + ".part").exists())
            self.assertEqual(len(sha), 64)

    def test_crc_mismatch_keeps_part(self):
        image = bytearray(make_image(FW1))
        image[-70] ^= 1  # corrupt a byte inside the bootloader data
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(dump, "wait_for_shell"), \
             patch.object(dump, "read_region", side_effect=self._reader(bytes(image), 0x300000)), \
             redirect_stdout(io.StringIO()):
            out = Path(tmp) / "bank.bin"
            with self.assertRaisesRegex(dump.DumpError, "CRC mismatch"):
                dump.dump_slot(make_args(out), fake_serial())
            self.assertFalse(out.exists())
            self.assertTrue(out.with_name(out.name + ".part").exists())

    def test_resume_from_part(self):
        image = make_image(FW2)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(dump, "wait_for_shell"), \
             redirect_stdout(io.StringIO()):
            out = Path(tmp) / "bank.bin"
            part = out.with_name(out.name + ".part")
            with patch.object(dump, "read_region",
                              side_effect=self._reader(image, 0x300000, fail_at=0x400)):
                with self.assertRaises(dump.DumpError):
                    dump.dump_slot(make_args(out), fake_serial())
            self.assertTrue(part.exists())
            self.assertFalse(out.exists())
            with patch.object(dump, "read_region", side_effect=self._reader(image, 0x300000)):
                dump.dump_slot(make_args(out), fake_serial())
            self.assertEqual(out.read_bytes(), image)
            self.assertFalse(part.exists())


if __name__ == "__main__":
    unittest.main()

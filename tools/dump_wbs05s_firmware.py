"""Read a WBS05S external-flash firmware slot through its read-only UART shell.

Example (start this, then cold-boot the scale with the adapter already attached):
    python3 tools/dump_wbs05s_firmware.py /dev/cu.usbserial-XXXX local/firmware/wbs05s_bank1.bin --base 0x18000

WBS05S (bootloader 8) is a distinct model from WBS05 (bootloader 6). Its two
firmware banks observed with ``update state`` are:

    Firmware 1  addr=0x18000   app.version=141
    Firmware 2  addr=0x1da000  app.version=171 (running)

Unlike WBS06, the slot is a component-descriptor container: a short header
followed by 20-byte entries ``(type, offset, size, crc32, version)``. This tool
dumps the header first, derives the image length from the descriptor table, then
reads the whole slot and verifies every component CRC-32 against the stored
descriptor values (the same CRCs ``update state`` reports). Only ``spiflash
dump`` (and a blank prompt probe) is sent; nothing is written to the scale.

The WBS05S shell prints the dump heading with a ``0x`` offset prefix, which the
WBS06 ``uart_fw_dump.py`` parser rejects; that is the main reason for this fork.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import struct
import sys
import time
import zlib
from pathlib import Path

# wait_for_shell / read_until_prompt look only for "shell>" and are model-agnostic.
from uart_fw_dump import DumpError, read_until_prompt, wait_for_shell


# WBS05S prints "Dumping 64 bytes at offset 0x00018000" (note the 0x prefix).
DUMP_LINE = re.compile(r"^\[([0-9A-Fa-f]{8})\]\s+((?:[0-9A-Fa-f]{2}\s*)+)$")
DUMP_HEADING = re.compile(r"^Dumping (\d+) bytes at offset (?:0x)?([0-9A-Fa-f]{8})$")
RETURN_CODE = re.compile(r"^rc=(-?\d+)$")

HEADER_PROBE = 0x400  # bytes read first to parse the descriptor table
ALIGN = 4

# Descriptor entries are classified by the high half of their type id, not an
# exact value: the component ids are not stable between banks (app=..01,
# bootloader=..04, but the radios are 02/03 in one bank and 0d/0e in another).
#  - Firmware components (0x0010xxxx): 20-byte entry WITH a version field, and a
#    CRC-32 over their data.
#  - Footer/signature (0x000cxxxx): 16-byte entry (no version field); its third
#    word is a flag, not a CRC, so it is captured but not CRC-checked.
FW_GROUP = 0x00100000
FOOTER_GROUP = 0x000C0000
FW_ENTRY_SIZE = 0x14      # type, offset, size, crc32, version
FOOTER_ENTRY_SIZE = 0x10  # type, offset, size, flag


def is_firmware_type(type_id: int) -> bool:
    return (type_id & 0xFFFF0000) == FW_GROUP


def is_footer_type(type_id: int) -> bool:
    return (type_id & 0xFFFF0000) == FOOTER_GROUP

# Known banks from `update state`, used purely as a sanity cross-check when the
# parsed app version/CRC matches one of them. Never required to proceed.
KNOWN_BANKS = {
    0x18000: {"app_version": 141, "app_crc": 0xBCBA412B},
    0x1DA000: {"app_version": 171, "app_crc": 0x7A5357BF},
}


class Component:
    __slots__ = ("type_id", "offset", "size", "crc", "version")

    def __init__(self, type_id: int, offset: int, size: int, crc: int, version: int | None = None) -> None:
        self.type_id = type_id
        self.offset = offset
        self.size = size
        self.crc = crc
        self.version = version

    @property
    def name(self) -> str:
        if is_footer_type(self.type_id):
            return "footer"
        if not is_firmware_type(self.type_id):
            return f"type_0x{self.type_id:08x}"
        low = self.type_id & 0xFF
        if low == 0x01:
            return "app"
        if low == 0x04:
            return "bootloader"
        # Remaining firmware blobs are the radios; distinguish by size for display.
        return "wifi" if self.size > 0x20000 else "bluetooth"

    @property
    def end(self) -> int:
        return self.offset + self.size


def number(value: str) -> int:
    return int(value, 0)


def parse_dump(reply: bytes, offset: int, size: int) -> bytes:
    """Reject missing, duplicate, reordered, or corrupted hexdump lines."""
    lines = reply.decode("latin1").replace("\r", "").split("\n")
    headings = [DUMP_HEADING.fullmatch(line.strip()) for line in lines]
    headings = [match for match in headings if match]
    if len(headings) != 1:
        raise DumpError(f"expected one dump heading, got {len(headings)}")
    if (int(headings[0][1]), int(headings[0][2], 16)) != (size, offset):
        raise DumpError("dump heading has the wrong size or flash address")

    return_codes = [RETURN_CODE.fullmatch(line.strip()) for line in lines]
    return_codes = [match for match in return_codes if match]
    if len(return_codes) != 1 or int(return_codes[0][1]) != 0:
        raise DumpError("dump command did not finish with rc=0")
    if b"shell>" not in reply[reply.rfind(b"rc=0") :]:
        raise DumpError("shell prompt missing after rc=0")

    data = bytearray()
    for line in lines:
        # Boot/status messages also use brackets (for example [info]); only
        # eight-digit flash-address prefixes belong to the hexdump.
        if not re.match(r"^\[[0-9A-Fa-f]{8}\]", line):
            continue
        match = DUMP_LINE.fullmatch(line.strip())
        if not match:
            raise DumpError(f"malformed dump line: {line[:80]!r}")
        address = int(match[1], 16)
        row = bytes.fromhex(match[2])
        if not 1 <= len(row) <= 16:
            raise DumpError(f"invalid row length at 0x{address:08x}")
        if address != offset + len(data):
            raise DumpError(
                f"non-contiguous row at 0x{address:08x}; "
                f"expected 0x{offset + len(data):08x}"
            )
        data.extend(row)
    if len(data) != size:
        raise DumpError(f"received {len(data)} of {size} expected bytes")
    return bytes(data)


def send_dump(port, offset: int, size: int, gap: float, timeout: float) -> bytes:
    command = f"spiflash dump 0x{offset:x} 0x{size:x}\r\n".encode("ascii")
    port.reset_input_buffer()
    early = bytearray()
    for char in command:
        port.write(bytes((char,)))
        port.flush()
        time.sleep(gap)
        if port.in_waiting:
            early.extend(port.read(port.in_waiting))
    reply = read_until_prompt(port, timeout, bytes(early))
    return parse_dump(reply, offset, size)


def read_region(port, base: int, length: int, args) -> bytes:
    """Read `length` bytes from flash `base` in validated chunks (in memory)."""
    data = bytearray()
    while len(data) < length:
        amount = min(args.chunk, length - len(data))
        address = base + len(data)
        for attempt in range(1, args.retries + 1):
            try:
                data.extend(send_dump(port, address, amount, args.gap_ms / 1000, args.timeout))
                break
            except DumpError as error:
                if "timed out waiting for shell prompt" in str(error):
                    raise
                print(
                    f"Bad reply at 0x{address:08x} (attempt {attempt}/{args.retries}): {error}",
                    file=sys.stderr,
                )
                if attempt == args.retries:
                    raise
                time.sleep(0.2)
    return bytes(data)


def u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def parse_descriptors(header: bytes) -> list[Component]:
    """Parse the WBS05S component table: 4-byte header, then 20-byte entries."""
    components: list[Component] = []
    pos = 4  # a 4-byte container header precedes the first entry
    min_offset = None  # the descriptor table ends where the first data blob begins
    while pos + FOOTER_ENTRY_SIZE <= len(header):
        # The table ends once we reach the first component's data.
        if min_offset is not None and pos >= min_offset:
            break
        type_id = struct.unpack_from("<I", header, pos)[0]
        if is_firmware_type(type_id):
            if pos + FW_ENTRY_SIZE > len(header):
                break
            _, offset, size, crc, version = struct.unpack_from("<5I", header, pos)
            entry_size = FW_ENTRY_SIZE
        elif is_footer_type(type_id):
            _, offset, size, crc = struct.unpack_from("<4I", header, pos)
            version, entry_size = None, FOOTER_ENTRY_SIZE
        else:
            break  # not a descriptor; end of table (padding / table CRC / data)
        if not (0 < offset < 0x200000 and 0 < size < 0x200000 and offset + size <= 0x200000):
            break
        components.append(Component(type_id, offset, size, crc, version))
        min_offset = offset if min_offset is None else min(min_offset, offset)
        pos += entry_size
    if not components:
        raise DumpError("no firmware components found in the slot header")
    return components


def component_crc_ok(image: bytes, comp: Component, next_offset: int) -> tuple[bool, str]:
    """Match the stored CRC over the exact size, 4-byte padding, or to next offset.

    Radio components store a CRC over size plus alignment padding, so try a few
    reasonable spans rather than only the declared size.
    """
    candidates = [("exact", comp.offset + comp.size)]
    padded = comp.offset + (comp.size + ALIGN - 1) // ALIGN * ALIGN
    if padded != candidates[0][1]:
        candidates.append(("4-byte-padded", padded))
    if next_offset > comp.end:
        candidates.append(("to-next-offset", next_offset))
    for label, stop in candidates:
        if stop <= len(image) and zlib.crc32(image[comp.offset : stop]) == comp.crc:
            return True, label
    return False, "no-span-matched"


def dump_slot(args, serial_module) -> str:
    output = Path(args.output)
    partial = output.with_name(output.name + ".part")
    if output.exists():
        raise DumpError(f"output already exists: {output}; refusing to overwrite it")
    if not output.parent.is_dir():
        raise DumpError(f"output directory does not exist: {output.parent}")

    with serial_module.Serial(args.port, args.baud, timeout=0.05, write_timeout=5) as port:
        wait_for_shell(port, args.wait_boot)

        # 1. Read the descriptor header and derive the image length from the device.
        header = read_region(port, args.base, HEADER_PROBE, args)
        components = parse_descriptors(header)
        body_end = max(comp.end for comp in components)
        body_end = (body_end + ALIGN - 1) // ALIGN * ALIGN
        length = args.size if args.size else body_end

        print(f"Slot base 0x{args.base:x}: {len(components)} components, "
              f"body ends at 0x{body_end:x}")
        for comp in components:
            version = "-" if comp.version is None else comp.version
            print(f"  {comp.name:<16} offset=0x{comp.offset:<7x} size={comp.size:<8} "
                  f"version={version} crc=0x{comp.crc:08x}")
        known = KNOWN_BANKS.get(args.base)
        app = next((c for c in components if c.type_id == 0x00100001), None)
        if known and app and (app.version, app.crc) != (known["app_version"], known["app_crc"]):
            print(f"  note: app version/CRC differ from the documented bank at "
                  f"0x{args.base:x} (v{known['app_version']})", file=sys.stderr)

        # 2. Resume support: continue appending to .part if present.
        if partial.exists():
            completed = partial.stat().st_size
            if completed > length or (completed != length and completed % args.chunk):
                raise DumpError(f"partial file has an invalid length: {completed} bytes")
        else:
            completed = 0
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)

        print(f"Reading 0x{args.base:x}..0x{args.base + length:x} ({length:,} bytes) into {partial}")
        print(f"Resuming at {completed:,}/{length:,} bytes")
        next_report = (completed // 0x10000 + 1) * 0x10000
        with partial.open("ab", buffering=0) as file:
            if completed == 0:
                file.write(header[:min(HEADER_PROBE, length)])
                os.fsync(file.fileno())
                completed = min(HEADER_PROBE, length)
            while completed < length:
                amount = min(args.chunk, length - completed)
                try:
                    block = read_region(port, args.base + completed, amount, args)
                except DumpError as error:
                    if "timed out waiting for shell prompt" in str(error):
                        raise DumpError(
                            f"lost shell at 0x{args.base + completed:08x}; restart after cold "
                            f"boot to resume from {completed:,} bytes"
                        ) from error
                    raise
                file.write(block)
                os.fsync(file.fileno())
                completed += amount
                if completed >= next_report or completed == length:
                    print(f"{completed:,}/{length:,} bytes ({completed / length:.1%})", flush=True)
                    next_report = (completed // 0x10000 + 1) * 0x10000

    data = partial.read_bytes()
    if len(data) != length:
        raise DumpError(f"firmware file is {len(data)} bytes; expected {length}")

    failures = []
    verified = 0
    for index, comp in enumerate(components):
        if not is_firmware_type(comp.type_id):
            print(f"  {comp.name:<16} present (no CRC in descriptor; not checked)")
            continue
        next_offset = components[index + 1].offset if index + 1 < len(components) else length
        ok, how = component_crc_ok(data, comp, next_offset)
        print(f"  {comp.name:<16} CRC {'OK' if ok else 'MISMATCH'} ({how})")
        if ok:
            verified += 1
        else:
            failures.append(comp.name)
    if failures:
        raise DumpError(f"component CRC mismatch ({', '.join(failures)}); keeping .part for inspection")

    sha256 = hashlib.sha256(data).hexdigest()
    partial.replace(output)
    print(f"Verified {verified} firmware component CRC-32 values. SHA-256: {sha256}")
    print(f"Saved: {output}")
    return sha256


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("port", help="serial port, e.g. /dev/cu.usbserial-XXXX")
    parser.add_argument("output", help="binary output file; .part is used until verified")
    parser.add_argument("--base", type=number, required=True,
                        help="slot flash base (0x18000 or 0x1da000)")
    parser.add_argument("--size", type=number, default=0,
                        help="override image length; 0 derives it from the descriptor table")
    parser.add_argument("--baud", type=int, default=1_000_000)
    parser.add_argument("--gap-ms", type=float, default=15.0)
    parser.add_argument("--chunk", type=number, default=0x800, help="bytes per read (default 0x800)")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per dump reply")
    parser.add_argument("--wait-boot", type=float, default=120.0, help="seconds to await cold boot")
    parser.add_argument("--retries", type=int, default=3, help="attempts per invalid reply")
    args = parser.parse_args()
    if not (0 < args.chunk <= 0x10000 and args.retries > 0):
        parser.error("chunk must be 1..65536 and retries >= 1")
    if args.base < 0 or args.base + max(args.size, HEADER_PROBE) > 0x100000000:
        parser.error("flash address range exceeds 32 bits")
    if args.chunk < HEADER_PROBE and HEADER_PROBE % args.chunk:
        parser.error("chunk must divide the header probe size")
    try:
        import serial
        dump_slot(args, serial)
    except (DumpError, OSError) as error:
        print(f"Dump stopped: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted; rerun the same command to resume the .part file.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

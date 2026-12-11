#!/usr/bin/env python3
"""Build a WBS05S / Body+ YOW v100 image from the exact stock v171 image.

    python3 firmware/wbs05s/v171/build.py --source local/firmware/wbs05s_171_cdn.bin

This builder currently applies the SAFE, fully-verified patches and regenerates
the container CRCs the WBS05S bootloader (v8, CRC-based) checks:

  * startup "Hello" bitmap -> YOW smiley (reused WBS06 artwork),
  * version 171 -> 100 in both the container descriptor and the application-tail
    word read by the runtime version getter,
  * descriptor app-component CRC-32 and descriptor-table CRC-32 regenerated.

It validates the exact stock input, verifies each patch site before writing, and
asserts the output changed ONLY in the declared regions and is self-consistent.
The sync-redirect **owner command** (write DBLIB item 2 via an added WPP command;
see constants.py WPP_* anchors) requires relocatable ARM code generation and a
free-flash extension and is NOT implemented here yet -- `--owner-command` raises.

No vendor firmware is distributed; supply your own stock image. The 64-byte
footer is an unverified signature and is intentionally left stale.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import zlib
from pathlib import Path

import constants as C

try:
    import codegen  # maintainer-only; needs clang + pyelftools
except Exception:  # pragma: no cover - only build_redirect needs it
    codegen = None


class BuildError(Exception):
    pass


VA_DELTA = 0x08003F98  # VA(file) = file + VA_DELTA  (APP_VA 0x08004000 at file 0x68)


def va(file_off):
    return file_off + VA_DELTA


def fo(virtual):
    return virtual - VA_DELTA


# Verified container field offsets (see firmware/wbs05s/v171/README.md).
APP_DESC_CRC_OFF = 0x10      # app descriptor: CRC-32 of the application
APP_DESC_VER_OFF = 0x14      # app descriptor: version word
TABLE_CRC_OFF = 0x64         # descriptor-table CRC-32 = crc32(header[0:0x64])


def sha256(data) -> str:
    return hashlib.sha256(data).hexdigest()


def u32(data, off) -> int:
    return struct.unpack_from("<I", data, off)[0]


def put32(data, off, value) -> None:
    struct.pack_into("<I", data, off, value)


def require(condition, message) -> None:
    if not condition:
        raise BuildError(message)


def app_slice():
    return slice(C.APP_FILE, C.APP_FILE + C.APP_SIZE)


def app_tail_ver_off():
    return C.APP_FILE + C.APP_SIZE - 4


def smiley_path() -> Path:
    # Reuse the WBS06 148-byte smiley; it matches C.SMILEY_SHA256.
    return Path(__file__).resolve().parents[3] / "firmware/wbs06/v1181/startup_face_37x26.bin"


def smiley_bytes() -> bytes:
    face = smiley_path().read_bytes()
    require(len(face) == C.FACE_SIZE and sha256(face) == C.SMILEY_SHA256, "smiley artwork size/hash")
    return face


def app_crc(data) -> int:
    return zlib.crc32(data[app_slice()]) & 0xFFFFFFFF


def table_crc(data) -> int:
    return zlib.crc32(data[:TABLE_CRC_OFF]) & 0xFFFFFFFF


def validate_source(data) -> None:
    require(len(data) == C.SOURCE_SIZE, f"source is {len(data)} bytes; expected {C.SOURCE_SIZE}")
    require(sha256(data) == C.SOURCE_SHA256, "source SHA-256 does not match the pinned stock image")
    require(hashlib.sha1(data).hexdigest() == C.SOURCE_SHA1, "source SHA-1 mismatch")
    require(u32(data, APP_DESC_VER_OFF) == C.STOCK_VERSION, "stock app descriptor version mismatch")
    require(u32(data, app_tail_ver_off()) == C.STOCK_VERSION, "stock app-tail version mismatch")
    require(u32(data, TABLE_CRC_OFF) == table_crc(data), "stock descriptor-table CRC mismatch")
    require(u32(data, APP_DESC_CRC_OFF) == app_crc(data), "stock app-component CRC mismatch")


def recalculate_crcs(out) -> None:
    put32(out, APP_DESC_CRC_OFF, app_crc(out))
    put32(out, TABLE_CRC_OFF, table_crc(out))


# Byte regions this builder is permitted to change relative to the stock image.
def allowed_regions(with_smiley):
    regions = [(APP_DESC_CRC_OFF, 8),            # app CRC + version words
               (TABLE_CRC_OFF, 4),               # descriptor-table CRC
               (app_tail_ver_off(), 4)]          # app-tail version
    if with_smiley:
        regions.append((C.FACE_BITMAP_FILE, C.FACE_SIZE))
    return regions


def validate_output(source, out, with_smiley) -> None:
    require(len(out) == len(source), "output length changed")
    require(u32(out, APP_DESC_VER_OFF) == C.YOW_VERSION, "output descriptor version != v100")
    require(u32(out, app_tail_ver_off()) == C.YOW_VERSION, "output app-tail version != v100")
    require(u32(out, TABLE_CRC_OFF) == table_crc(out), "output descriptor-table CRC invalid")
    require(u32(out, APP_DESC_CRC_OFF) == app_crc(out), "output app-component CRC invalid")
    # Every differing byte must fall inside a declared region.
    permitted = bytearray(len(source))
    for off, size in allowed_regions(with_smiley):
        permitted[off:off + size] = b"\x01" * size
    for i in range(len(source)):
        if source[i] != out[i]:
            require(permitted[i], f"unexpected change outside declared patches at 0x{i:x}")


def build(source: bytes, with_smiley: bool = True, owner_command: bool = False) -> bytes:
    validate_source(source)
    if owner_command:
        raise BuildError(
            "owner-command (sync redirect) patch not implemented: needs relocatable "
            "ARM codegen for the WPP host-set handler + a free-flash extension "
            "(see constants.py WPP_* / DBLIB_SET anchors)")
    out = bytearray(source)

    # Version: descriptor word + application-tail word (read by the runtime getter).
    put32(out, APP_DESC_VER_OFF, C.YOW_VERSION)
    put32(out, app_tail_ver_off(), C.YOW_VERSION)

    # Startup face: verify the stock Hello bitmap is present, then swap the smiley.
    if with_smiley:
        stock_face = bytes(out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE])
        require(sha256(stock_face) == C.HELLO_SHA256, "stock Hello bitmap not at FACE_BITMAP_FILE")
        out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE] = smiley_bytes()

    recalculate_crcs(out)
    validate_output(source, out, with_smiley)
    return bytes(out)


def _descriptor_offset_fields(data):
    """(offset_field_file, offset_value) for every container descriptor entry."""
    fields = []
    pos, min_off = 4, None
    while pos + 16 <= len(data):
        if min_off is not None and pos >= min_off:
            break
        type_id = u32(data, pos)
        if (type_id & 0xFFFF0000) == 0x00100000:
            entry_len = 20
        elif (type_id & 0xFFFF0000) == 0x000C0000:
            entry_len = 16
        else:
            break
        offset = u32(data, pos + 4)   # entry = {type@+0, offset@+4, size@+8, crc@+12, ver@+16}
        fields.append((pos + 4, offset))
        min_off = offset if min_off is None else min(min_off, offset)
        pos += entry_len
    return fields


def build_redirect(source: bytes, host: str, with_smiley: bool = True):
    """YOW v100 with sync redirected to `host` (baked in) plus version + smiley.

    Inserts a fill_host extension right after the application (and its tail
    version word, which the runtime getter reads at a fixed VA), grows the app,
    shifts the following components, redirects the two DBLIB_GET(item 2) sites to
    fill_host, and regenerates the CRCs. Returns (image, fill_host_va, extra).
    """
    if codegen is None:
        raise BuildError("build_redirect needs the codegen module (clang + pyelftools)")
    validate_source(source)
    stub = codegen.fill_host_stub(host)
    extra = (len(stub) + 3) // 4 * 4           # 4-byte aligned extension
    app_end = C.APP_FILE + C.APP_SIZE
    new_app_size = C.APP_SIZE + extra

    extension = bytearray(extra)
    extension[:len(stub)] = stub
    out = bytearray(source[:app_end]) + extension + bytearray(source[app_end:])

    # Grow the app and shift every component that sits at/after the old app end.
    put32(out, 0x0C, u32(out, 0x0C) + extra)   # app descriptor size
    for field_off, value in _descriptor_offset_fields(source):
        if value >= app_end:
            put32(out, field_off, value + extra)

    # Version (descriptor + tail word, unchanged position) and smiley.
    put32(out, APP_DESC_VER_OFF, C.YOW_VERSION)
    put32(out, app_tail_ver_off(), C.YOW_VERSION)
    if with_smiley:
        require(sha256(bytes(out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE])) == C.HELLO_SHA256,
                "stock Hello bitmap not at FACE_BITMAP_FILE")
        out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE] = smiley_bytes()

    # Redirect the two DBLIB_GET(item 2) call sites to the baked fill_host.
    fill_host_va = va(app_end)
    for site in C.HOST_READ_BL_SITES:
        out[fo(site):fo(site) + 4] = codegen.thumb_bl(site, fill_host_va)

    # Regenerate the CRCs the bootloader checks.
    put32(out, APP_DESC_CRC_OFF, zlib.crc32(out[C.APP_FILE:C.APP_FILE + new_app_size]) & 0xFFFFFFFF)
    put32(out, TABLE_CRC_OFF, zlib.crc32(out[:TABLE_CRC_OFF]) & 0xFFFFFFFF)

    _validate_redirect_output(source, bytes(out), extra, new_app_size, with_smiley)
    return bytes(out), fill_host_va, extra


def _verify_component_crcs(data):
    """Every firmware component's data at its descriptor offset must match its
    stored CRC-32 (exact, or padded to 4-byte alignment for radio blobs) -- the
    same check the bootloader makes. Raises on any mismatch."""
    pos, min_off = 4, None
    while pos + 16 <= len(data):
        if min_off is not None and pos >= min_off:
            break
        type_id = u32(data, pos)
        if (type_id & 0xFFFF0000) == 0x00100000:
            offset, size, crc = u32(data, pos + 4), u32(data, pos + 8), u32(data, pos + 12)
            exact = zlib.crc32(data[offset:offset + size]) & 0xFFFFFFFF
            padded = zlib.crc32(data[offset:offset + (size + 3) // 4 * 4]) & 0xFFFFFFFF
            require(crc in (exact, padded), f"component CRC mismatch at descriptor 0x{pos:x}")
            entry_len = 20
        elif (type_id & 0xFFFF0000) == 0x000C0000:
            entry_len = 16  # footer: not CRC-checked
        else:
            break
        min_off = u32(data, pos + 4) if min_off is None else min(min_off, u32(data, pos + 4))
        pos += entry_len


OWNER_COMMAND_ID = 0x170
OWNER_NAME = b"[WPP] YOW_OWNER\n\x00"


def build_owner(source: bytes, with_smiley: bool = True):
    """YOW v100 with the runtime 0x170 owner command (host set over BLE), so
    WBS05S plugs into the bridge like WBS05/06. Relocates the 7-entry WPP table
    into the app extension with an added {0x170, owner_wpp_170, name} entry,
    repoints the dispatcher bounds, and (like build_redirect) grows the app,
    shifts components, sets version + smiley, and regenerates CRCs.
    Returns (image, handler_va, extra).
    """
    if codegen is None:
        raise BuildError("build_owner needs the codegen module (clang + pyelftools)")
    validate_source(source)
    src_path = Path(__file__).resolve().parent / "owner_target.c"
    handler, syms = codegen.compile_c(str(src_path), ".text.owner")
    handler_off = syms["owner_wpp_170"]

    app_end = C.APP_FILE + C.APP_SIZE
    # Extension layout: handler code | (align 4) relocated table (8*12) | name,
    # in one 4 KiB flash page (the recipe engine's allowed expansion size).
    table_off = (len(handler) + 3) // 4 * 4
    name_off = table_off + 8 * 12
    extra = 0x1000
    require(name_off + len(OWNER_NAME) <= extra, "owner extension exceeds 4 KiB")
    ext_va = va(app_end)
    handler_va = ext_va + handler_off
    table_va = ext_va + table_off
    name_va = ext_va + name_off

    ext = bytearray(extra)
    ext[:len(handler)] = handler
    # 7 stock entries (12 bytes each) copied from the in-app table, then our entry.
    old_table = source[fo(C.WPP_TABLE_VA):fo(C.WPP_TABLE_END)]
    require(len(old_table) == 7 * 12, "unexpected WPP table size")
    ext[table_off:table_off + 7 * 12] = old_table
    struct.pack_into("<3I", ext, table_off + 7 * 12, OWNER_COMMAND_ID, handler_va | 1, name_va)
    ext[name_off:name_off + len(OWNER_NAME)] = OWNER_NAME

    out = bytearray(source[:app_end]) + ext + bytearray(source[app_end:])
    put32(out, 0x0C, u32(out, 0x0C) + extra)                 # grow app
    for field_off, value in _descriptor_offset_fields(source):
        if value >= app_end:
            put32(out, field_off, value + extra)             # shift components
    put32(out, APP_DESC_VER_OFF, C.YOW_VERSION)
    put32(out, app_tail_ver_off(), C.YOW_VERSION)
    if with_smiley:
        require(sha256(bytes(out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE])) == C.HELLO_SHA256,
                "stock Hello bitmap not at FACE_BITMAP_FILE")
        out[C.FACE_BITMAP_FILE:C.FACE_BITMAP_FILE + C.FACE_SIZE] = smiley_bytes()

    # Repoint the dispatcher's table bounds to the relocated 8-entry table.
    put32(out, fo(C.WPP_DISPATCH_START_POOL), table_va)
    put32(out, fo(C.WPP_DISPATCH_END_POOL), table_va + 8 * 12)

    # Force the URL transport to HTTP (v100 is HTTP-only).
    http_site = fo(C.HTTP_FORCE_SITE)
    require(out[http_site] == C.HTTP_FORCE_FROM, "unexpected byte at the transport select")
    out[http_site] = C.HTTP_FORCE_TO

    # Point the host reads at the owner-written store. WBS05S reads host item 2
    # from the factory-provisioned store via DBLIB_GET (0x080211F8); the owner
    # command writes the *writable* config store (the one DBLIB_GET_BYID reads and
    # commit_owner reads back). Without this, the owner-set host is stored but the
    # URL builder/resolver keep using the factory host (wbs05s-ws.withings.net) and
    # sync never reaches the YOW server. Retarget both host-read BL sites to the
    # by-id getter so the owner-configured host is what actually gets used.
    for site in C.HOST_READ_BL_SITES:
        require(out[fo(site):fo(site) + 4] == codegen.thumb_bl(site, C.DBLIB_GET),
                f"host-read site 0x{site:08x} is not the expected DBLIB_GET call")
        out[fo(site):fo(site) + 4] = codegen.thumb_bl(site, C.DBLIB_GET_BYID)

    new_app_size = C.APP_SIZE + extra
    put32(out, APP_DESC_CRC_OFF, zlib.crc32(out[C.APP_FILE:C.APP_FILE + new_app_size]) & 0xFFFFFFFF)
    put32(out, TABLE_CRC_OFF, zlib.crc32(out[:TABLE_CRC_OFF]) & 0xFFFFFFFF)

    _validate_redirect_output(source, bytes(out), extra, new_app_size, with_smiley)
    # Dispatcher now spans the relocated 8-entry table with our command last.
    require(u32(out, fo(C.WPP_DISPATCH_START_POOL)) == table_va, "start bound not repointed")
    require(u32(out, fo(C.WPP_DISPATCH_END_POOL)) == table_va + 8 * 12, "end bound not repointed")
    require(u32(out, fo(table_va) + 7 * 12) == OWNER_COMMAND_ID, "owner entry id wrong")
    return bytes(out), handler_va, extra


def make_recipe(source: bytes) -> dict:
    """Portable YOW-recipe-v1 for the owner build: a compiler-free reproduction
    (stock-table copy + checked byte writes) the bridge recipe engine applies."""
    if codegen is None:
        raise BuildError("make_recipe needs the codegen module (clang + pyelftools)")
    out, _handler_va, extra = build_owner(source)
    app_end = C.APP_FILE + C.APP_SIZE
    handler, _ = codegen.compile_c(str(Path(__file__).resolve().parent / "owner_target.c"), ".text.owner")
    table_off = (len(handler) + 3) // 4 * 4
    table_src = fo(C.WPP_TABLE_VA)

    # Recipe "base" = source + zero expansion + the stock WPP table copied in.
    base = bytearray(source[:app_end] + bytes(extra) + source[app_end:])
    base[app_end + table_off:app_end + table_off + 84] = source[table_src:table_src + 84]
    writes = []
    i = 0
    while i < len(out):
        if base[i] == out[i]:
            i += 1
            continue
        start = i
        while i < len(out) and base[i] != out[i]:
            i += 1
        writes.append({"offset": start, "length": i - start,
                       "beforeSha256": sha256(bytes(base[start:i])), "hex": out[start:i].hex()})

    # Non-application firmware components (bootloader/wifi/bt) baseline from stock.
    resources = []
    for field_off, _ in _descriptor_offset_fields(source):
        pos = field_off - 4
        kind = u32(source, pos)
        if (kind & 0xFFFF0000) == 0x00100000 and (kind & 0xFF) != 0x01:
            off, size, ver = u32(source, pos + 4), u32(source, pos + 8), u32(source, pos + 16)
            resources.append({"size": size, "version": ver, "sha256": sha256(source[off:off + size])})

    return {
        "format": "YOW-recipe-v1", "model": "WBS05S", "version": C.YOW_VERSION,
        "stockVersion": C.STOCK_VERSION, "releaseStatus": "candidate", "bootloader": C.BOOTLOADER,
        "sourceSize": len(source), "outputSize": len(out),
        "sourceSha256": sha256(source), "outputSha256": sha256(out), "url": C.CDN_URL,
        "expansionAt": app_end, "expansionSize": extra,
        "applicationMaxSize": C.FLASH_RESERVED_WORD - C.APP_VA,
        "maxSize": 0x1C2000, "ownerProtocol": 1, "hostLimit": 48,
        "stackPointer": u32(source, C.APP_FILE),
        "sourceCopies": [{"sourceOffset": table_src, "offset": app_end + table_off, "length": 84}],
        "resources": resources, "writes": writes,
        "transport": "http", "releaseSource": "firmware/wbs05s/v171/build.py",
    }


def _validate_redirect_output(source, out, extra, new_app_size, with_smiley):
    require(len(out) == len(source) + extra, "redirect output length wrong")
    require(u32(out, APP_DESC_VER_OFF) == C.YOW_VERSION, "descriptor version != v100")
    require(u32(out, app_tail_ver_off()) == C.YOW_VERSION, "app-tail version != v100")
    require(u32(out, APP_DESC_CRC_OFF) == zlib.crc32(out[C.APP_FILE:C.APP_FILE + new_app_size]) & 0xFFFFFFFF,
            "app-component CRC invalid")
    require(u32(out, TABLE_CRC_OFF) == zlib.crc32(out[:TABLE_CRC_OFF]) & 0xFFFFFFFF, "table CRC invalid")
    # Shifted components keep their bytes: the tail of the image is the stock
    # tail (from the old app end onward), just moved by `extra`.
    app_end = C.APP_FILE + C.APP_SIZE
    require(out[app_end + extra:] == source[app_end:], "component data changed during shift")
    _verify_component_crcs(out)  # every component resolves at its (shifted) offset


def metadata(source: bytes, out: bytes, with_smiley: bool) -> dict:
    return {
        "model": "WBS05S",
        "stock_version": C.STOCK_VERSION,
        "version": C.YOW_VERSION,
        "source_sha256": sha256(source),
        "output_sha256": sha256(out),
        "length": len(out),
        "patches": (["version"] + (["smiley"] if with_smiley else [])),
        "owner_command": False,  # redirect patch pending
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="exact stock wbs05s v171 image")
    parser.add_argument("--output", help="output path (default alongside source)")
    parser.add_argument("--no-smiley", action="store_true", help="skip the startup-face swap")
    parser.add_argument("--owner", action="store_true",
                        help="add the runtime 0x170 owner command (bridge sets the host); the way the project works")
    parser.add_argument("--redirect", metavar="HOST", help="(alternative) bake a fixed YOW host in at build time")
    parser.add_argument("--check-only", action="store_true", help="build and validate without writing")
    args = parser.parse_args()
    try:
        source = Path(args.source).read_bytes()
        if args.owner and args.redirect:
            raise BuildError("--owner and --redirect are mutually exclusive")
        if args.owner:
            out, handler_va, extra = build_owner(source, with_smiley=not args.no_smiley)
            print(f"0x170 owner command added; handler @ 0x{handler_va:08x} (+{extra} bytes)")
        elif args.redirect:
            out, fill_va, extra = build_redirect(source, args.redirect, with_smiley=not args.no_smiley)
            print(f"redirect host baked in; fill_host @ 0x{fill_va:08x} (+{extra} bytes)")
        else:
            out = build(source, with_smiley=not args.no_smiley)
        meta = metadata(source, out, with_smiley=not args.no_smiley)
    except (BuildError, OSError) as error:
        print(f"Build failed: {error}")
        return 1
    patches = list(meta["patches"])
    if args.owner:
        patches.append("owner-command(0x170)")
    elif args.redirect:
        patches.append(f"redirect({args.redirect})")
    print(f"WBS05S v{C.YOW_VERSION}: {len(out)} bytes, SHA-256 {meta['output_sha256']}")
    print(f"patches: {', '.join(patches)}"
          + ("" if (args.owner or args.redirect) else "; sync: use --owner (runtime) or --redirect HOST"))
    if args.check_only:
        print("check-only: no file written")
        return 0
    out_path = Path(args.output) if args.output else Path(args.source).with_name(
        f"wbs05s_yow_{C.YOW_VERSION}.bin")
    require_exists = out_path.exists()
    if require_exists:
        print(f"Refusing to overwrite existing {out_path}")
        return 1
    out_path.write_bytes(out)
    print(f"Saved: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

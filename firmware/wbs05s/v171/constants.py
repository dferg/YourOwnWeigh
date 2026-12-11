"""Pinned WBS05S / Body+ v171 facts for the YOW v100 builder.

All values are VERIFIED against the dumped stock image, the Withings offer, and
disassembly of the v171 application (follow firmware/wbs05/v1651/ as the
precedent for the shared Body+ layout). The v100 builder — HTTP, the runtime
0x170 owner command, the setup-window write gate, and the host-read retarget —
is complete and hardware-validated (see README "Current state").

Application mapping: file offset APP_FILE corresponds to runtime VA APP_VA
(file_off = APP_FILE + VA - APP_VA), confirmed by the reset vector 0x0801010d.
"""

# --- Stock image (verified: byte-identical UART dump == Withings CDN image) ---
CDN_URL = "http://cdnfw.withings.net/wbs05s/wbs05s_171_jm1oTs.bin"
SOURCE_SHA1 = "b7cb66f51fe6d450bd7f95b585d2e827eafe648f"
SOURCE_SHA256 = "70cba1120995f65ff2d2efb7a7b2aae397b759632fd16ec666403a1de917df2a"
SOURCE_SIZE = 983600
STOCK_VERSION = 171
YOW_VERSION = 100
BOOTLOADER = 8  # CRC-based; no app signature verification (patching is feasible)

# --- Flash / container layout (verified via `update state` + dump) ---
SLOT_BASES = (0x18000, 0x1DA000)          # fw1 (v141), fw2 (v171, running)
DBLIB_BANKS = (0x8000, 0x10000)           # size 0x8000 each; rom/default is bank 0
APP_FILE = 0x68                           # app data offset inside the slot
APP_VA = 0x08004000                       # runtime base: VA(file) = file + 0x08003f98
APP_SIZE = 481728                         # 0x75a28 == bootloader component offset


def app_file(va):
    """File offset of a runtime application virtual address (inverse of va())."""
    return va - 0x08003F98

# Running-bank (fw2 @0x1da000) component CRC-32 values, for container repair:
COMPONENT_CRC = {
    "app": 0x7A5357BF,        # version 171
    "bootloader": 0x44830A96, # version 8
    "wifi": 0x2ABEEC19,
    "bluetooth": 0x90FF630A,
}

# --- Startup artwork (verified) ---
# Stock 148-byte "Hello" bitmap; identical to the WBS05/WBS06 source artwork.
FACE_BITMAP_FILE = 0x7386B
FACE_BITMAP_VA = 0x7386B + 0x08003F98  # 0x08077803
FACE_SIZE = 148
HELLO_SHA256 = "58e2390d0f826fd2dbe96887e2583b5083c425bb280ba958f0d25bf82716c059"
SMILEY_SHA256 = "dbdadf39ed8c6ad8f0b5abe8dfcb8ff79626dda8925091f20cee603e4e2b23a8"


def app_offset(va):
    """File offset of a runtime application virtual address."""
    return APP_FILE + va - APP_VA


# --- Discovered runtime addresses (v171 app, via Capstone disassembly) ---
DBLIB_GET = 0x080211F8        # get(id, buf, size) -> 0 on success (3-arg form)
DBLIB_GET_BYID = 0x08056B7E   # get-by-id wrapper (id, buf, size)
DBLIB_SET = 0x08056B30        # set(obj, {id,size}*, buf) -> 0 on success
URL_BUILDER = 0x08036C28      # builds http(s)://<host>/<path>; applies beta host
WS_HOST_READ = 0x08034844     # reads host from DBLIB(id=2), logs "WS TARGET=<host>"
SHELL_CMD_TABLE = 0x08004148  # 64 x {handler, help_fn, name} (follows vector table)
HOST_DBLIB_ITEM = 2           # server webservice host (rom default wbs05s-ws...)
HOST_BUF_SIZE = 0x40          # 64-byte read buffer for the host (hostname headroom)
BETA_DBLIB_ITEM = 0xD1        # 209: beta-host selector (inserts "beta"; not transport)

# Redirect strategy (confirmed on hardware): the stock firmware reads the server
# host from DBLIB item 2 at runtime (WS_HOST_READ + URL_BUILDER) -- but via the
# factory getter DBLIB_GET (0x080211F8), which resolves item 2 from a provisioned
# store that the owner command's DBLIB_SET does NOT reach. (Observed: a weigh/sync
# after a successful owner write + readback still used the rom host and failed at
# /session with "Client certificate is required".) So two changes are needed: the
# 0x170 owner command writes item 2 to the writable store (read back via
# DBLIB_GET_BYID), AND build_owner retargets the two HOST_READ_BL_SITES from
# DBLIB_GET to DBLIB_GET_BYID so the URL path reads the owner-written value. For
# HTTP that is the whole redirect; the host buffer is 64 bytes.

# --- WPP (BLE) extension command dispatcher + table (patch hook) ---
# Dispatcher iterates [WPP_TABLE_VA, WPP_TABLE_END) in 12-byte strides, matching
# a u16 cmd id at entry+0 and calling the handler at entry+4 (name at entry+8).
# Structure and command-id set are IDENTICAL to WBS05, so port its owner command:
# relocate the 7 entries to a flash extension, append the host-set command, and
# repoint the two bounds words in the dispatcher's literal pool.
WPP_DISPATCH = 0x08035A78
WPP_TABLE_VA = 0x080043F0          # 7 entries x 12 bytes {u16 id, u32 handler, u32 name}
WPP_TABLE_END = 0x08004444
WPP_DISPATCH_END_POOL = 0x08035AAC   # literal word holding WPP_TABLE_END
WPP_DISPATCH_START_POOL = 0x08035AB0 # literal word holding WPP_TABLE_VA
WPP_TABLE_CMD_IDS = (0x134, 0x98D, 0x152, 0x156, 0x155, 0x994, 0x993)  # == WBS05

# With the above, the HTTP-redirect patch is constructible: add a guarded owner
# command whose handler writes DBLIB item 2 (host) via DBLIB_SET, mirroring the
# WBS05 0x170 owner command. The bridge then sets the host during setup.

# --- WPP handler ABI (for the host-set owner command) ---
# A handler is called handler(r0 = request object, r1 = reply context). Model it
# on the stock WUP_DEVICE_SET handler (0x08035bd4):
#   * parse the request payload with WPP_PARSE(out, request, type, cfg)
#   * write the value (here: DBLIB item 2 = host) via DBLIB_SET
#   * build + send a reply with WPP_REPLY_SEND(ctx, cmd_id, data)
WPP_HANDLER_EXAMPLE = 0x08035BD4   # WUP_DEVICE_SET: reference handler to copy
WPP_PARSE = 0x08025418             # parse(out, request, type_id, cfg) -> 0 ok
WPP_REPLY_SEND = 0x080330E8        # reply_send(ctx, cmd_id, data)

# Setup-window getter used to gate stock config writes: `ldr r3,[pc]; ldr r0,[r3];
# bx lr` reading RAM flag 0x200005BC; returns 0 while in the physical setup window
# (writes allowed), non-zero otherwise. Pinned by its structural match to WBS05's
# 0x1a1b4 -- same trivial *global read, called by the same WPP command handlers
# with the identical `cmp r0,#0 / beq <reject>` gate (3 call sites, 2 in the WPP
# region). owner_wpp_170 gates operations 1-4 on this; operation 0 (read) is free.
SETUP_STATE = 0x08010CAD           # Thumb-callable (0x08010CAC | 1)
SETUP_STATE_FLAG = 0x200005BC      # RAM flag SETUP_STATE reads (0 == in setup)

# --- Build-time host redirect (implemented; see build.py build_redirect) ---
# Both functions that use the server host call DBLIB_GET(id=2, buf, size) via
# 0x080211F8. Redirecting those two BL sites to a baked fill_host(id, buf, size)
# stub makes the scale always use the YOW host (build-time parameter), needing no
# WPP command, DBLIB write, or parse/reply ABI. fill_host preserves r1 (buffer).
DBLIB_GET_3ARG = 0x080211F8
HOST_READ_BL_SITES = (0x0803485A, 0x08036C3A)  # WS_HOST_READ, URL_BUILDER item-2 reads
FLASH_RESERVED_WORD = 0x080FFFF8   # 1 MB internal flash; ~550 KB free above the app

# URL transport select: `cmp r3,#1; ite eq; ldreq r2,=https; ldrne r2,=http`.
# v100 is HTTP-only: patch the ldreq literal offset (imm8 0x30 -> 0x31) so the
# eq branch also loads "http://%s/%s" -> the scale always POSTs over HTTP.
HTTP_FORCE_SITE = 0x08036DF2        # imm8 byte of the ldreq at the transport select
HTTP_FORCE_FROM = 0x30
HTTP_FORCE_TO = 0x31

# --- v100 implementation status (all DONE + hardware-validated) ---
# The free-flash extension region, the 0x170 owner-command handler
# (owner_target.c: host parse, DBLIB_SET item 2, setup-window gate, reply), the
# build.py owner build (WPP-table relocation, HTTP force, host-read retarget, CRC
# regen), unicorn emulation of the handler, and the compiler-free bridge recipe
# are all implemented and validated on hardware (see README "Current state").
# vendor OTA-handoff suppression is unneeded on bootloader 8 (no app signature
# check). An HTTPS build (HTTP+TLS) is deferred to a future dedicated effort.

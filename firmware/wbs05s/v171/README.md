# WBS05S / Body+ v171 analysis

**Status: YOW v100 validated end-to-end on hardware (2026-12-10): identify → OTA
flash → owner command → Wi-Fi join → set-time → weigh → sync → readings recorded
on the YOW server. The sync-redirect bug (host-read getter mismatch) is fixed by
the host-read retarget. The owner command gates writes on the physical setup
window (`SETUP_STATE` pinned + verified; gated build re-flashed, configured in
setup, and re-synced on hardware). `releaseStatus` stays `candidate` (maintainer's
call to promote). This build is HTTP-only; HTTPS is possible future work (not
built here). See
[Current state and how to resume](#current-state-and-how-to-resume).**

WBS05S is a **distinct model from WBS05** (both carry the Bluetooth name
`Body+`). It uses **bootloader 8** (WBS05 uses 6), a different container layout,
and app versions **141 / 171** rather than 1651. Do not reuse WBS05 (or WBS06)
addresses, dump tooling, or secret handling for it.

The analysis below (stock image, flash layout, DBLIB items, firmware offer) comes
from read-only UART access (1 Mbaud shell) to a factory ("First boot") unit, plus
an authenticated Withings firmware-offer lookup — no device writes were needed to
gather it. The YOW v100 build is flashed and validated later (see
[Current state](#current-state-and-how-to-resume)). Device credentials (MAC,
session secret, TLS client key) are kept out of this document and out of Git.

## Exact stock image

- Model **WBS05S**, Bluetooth name **Body+**, bootloader **8**, manufacturer ID
  **`0x002A1030`** (2756656).
- Running application **171**, build `2024-06-13 17:36:15+02:00`.
- Download: <http://cdnfw.withings.net/wbs05s/wbs05s_171_jm1oTs.bin>
- Length: **983,600 bytes**.
- SHA-1: `b7cb66f51fe6d450bd7f95b585d2e827eafe648f`.
- SHA-256: `70cba1120995f65ff2d2efb7a7b2aae397b759632fd16ec666403a1de917df2a`.

The downloaded CDN image is **byte-for-byte identical** to a full UART dump of
the running slot (bank 2), confirming both the image and the dumper.

## Flash layout

Two external firmware banks (from the `update state` shell command):

| Bank | Base | App version | Bootloader | Notes |
| --- | --- | --- | --- | --- |
| Firmware 1 | `0x18000`  | 141 | 7 | older, valid, not running |
| Firmware 2 | `0x1da000` | 171 | 8 | running (`Match FWBLK2: yes`) |

Note the second bank is at **`0x1da000`**, not WBS06's `0x1a8000`. DBLIB
configuration banks are at `0x8000` and `0x10000` (size `0x8000` each); the
read-only default/`rom` bank is bank 0.

### Container format

Each bank is a component container: a 4-byte header (`01 00 60 00` = version 1)
followed by **variable-length descriptor entries**, ending where the first
component's data begins (the first component offset, `0x68` here).

- **Firmware component** — type group `0x0010xxxx`, **20-byte** entry:
  `type(u32), offset(u32), size(u32), crc32(u32), version(u32)`. Has a CRC-32
  over its data.
- **Footer/signature** — type `0x000c000a`, **16-byte** entry (no version
  field); the third word is a flag, not a CRC. Points at a 64-byte trailing
  block (an Ed25519-style signature over the image).

Component **type low-bytes are not stable** across banks (app=`..01`,
bootloader=`..04`, but the radios are `02/03` in bank 1 and `0d/0e` in bank 2),
and the **component order differs** between banks. Radio-component CRC-32 values
may cover the size rounded up to 4-byte alignment. Tools must classify by type
group and parse the table, not assume a fixed layout.

Bank 2 (v171) components:

| Component | Offset | Size | Version | CRC-32 |
| --- | --- | --- | --- | --- |
| app | `0x68` | 481,728 | 171 | `7a5357bf` |
| bootloader | `0x75a28` | 16,384 | 8 | `44830a96` |
| footer | `0xf01f0` | 64 | – | – |
| wifi | `0x79a28` | 437,396 | 0 | `2abeec19` |
| bluetooth | `0xe46bc` | 47,924 | 0 | `90ff630a` |

Bank 1 (v141) components:

| Component | Offset | Size | Version | CRC-32 |
| --- | --- | --- | --- | --- |
| app | `0x68` | 484,104 | 141 | `bcba412b` |
| wifi | `0x76370` | 437,396 | 0 | `2abeec19` |
| bluetooth | `0xe1004` | 46,019 | 0 | `8de3a4af` |
| bootloader | `0xec3c8` | 16,384 | 7 | `d0493138` |
| footer | `0xf03c8` | 64 | – | – |

## UART

Logic-level UART, 3.3 V, **1,000,000 baud**, 8N1 (see [tools/README](../../../tools/README.md)
for wiring; the WBS06 pad image does **not** apply to this board — locate pads
on the WBS05S board). Relevant read-only shell commands:

- `update state` — per-bank component offsets, sizes, versions and CRCs.
- `spiflash dump 0x<offset> 0x<size>` — hex dump. The heading is
  `Dumping <n> bytes at offset 0x<8 hex>` (**with** a `0x` prefix, unlike WBS06),
  then `[<8 hex>] <bytes>` lines and `rc=0`.
- `dblib dump [<bank> [<id>]]` — read config items. `<bank>`: curbank=`-1`,
  rom=`0`, bank1=`1`, bank2=`2`; `<id>` is the decimal IE id.
- `probe` — prints `mac`, `mfg_id`, `name`, `soft_version`, and an encoded
  48-hex `secret`.

Full-bank backups are made with [`tools/dump_wbs05s_firmware.py`](../../../tools/dump_wbs05s_firmware.py),
which parses the descriptor table, derives the image length from the device, and
verifies every firmware component CRC.

## DBLIB items of interest (rom / bank 0)

| IE id | Contents |
| --- | --- |
| 1 | device MAC (ASCII `xx:xx:...`) |
| 2 | **factory webservice host** — `wbs05s-ws.withings.net` |
| 3 | **raw session secret** — 16-hex ASCII + NUL (used for `SHA-256(MAC:secret:nonce)`) |
| 11 | manufacturer ID (4 bytes) |
| 299 | **TLS client certificate** — `u16 cert_len` + DER Ed25519 cert |
| 300 | **TLS client key** — `[32-byte Ed25519 public key][32-byte private seed]` |

Unlike WBS06 (encoded `probe` value decoded via a firmware key) and WBS13
(diagnostic dump), the WBS05S raw session secret is read directly from DBLIB
rom item 3, so no cipher/key reverse-engineering is required. The firmware's
`probe` secret is a 48-hex composite; it is **not** XTEA (no `0x9E3779B9` delta
in the application) and is not needed given the direct DBLIB read.

## Withings firmware offer (authenticated)

WBS05S sends `appliver=<v>&appname=WBS05S&apppfm=device` to the **factory host
`wbs05s-ws.withings.net`** over **mutual TLS**:

- The device presents its Ed25519 **client certificate** (subject `CN=<device
  MAC>`, issuer `CN=WBS05s`) from DBLIB item 299 + private seed from item 300.
  Without it, both the factory host and `scalews.withings.net` return Withings
  status `100` ("Client certificate is required for this device").
- The server certificate (`CN=wbs05s-ws.withings.net`) is issued by the same
  **private `CN=WBS05s` CA**, which is **not public-trusted and not stored on the
  device or sent by the server**. The firmware does not authenticate the server
  CA. For an offline lookup, **pin the exact server certificate**
  (`probe_withings_firmware.py --pin-cert`), which anchors the chain via
  OpenSSL's partial-chain flag while still verifying the hostname.
- `/once` then `/session` with `SHA-256(MAC:secret:nonce)`. Reporting 170 or 140
  both returned the v171 offer above.

Reproduce the lookup (credentials stay local; the secret/key are never printed):

```sh
python3 tools/probe_withings_firmware.py --model WBS05S --mfgid 0x002A1030 \
  --mac <device-mac> --current-fw 170 \
  --host wbs05s-ws.withings.net \
  --client-cert local/secrets/wbs05s_client.pem \
  --client-key  local/secrets/wbs05s_client.key \
  --pin-cert    local/secrets/wbs05s_server.pem
```

The Ed25519 client cert/key come from DBLIB items 299/300; the pinned server
cert is obtained from the factory host's TLS handshake. These are per-device and
belong under ignored `local/secrets/`.

## Builder (v100)

`build.py` turns the exact stock v171 image into a bootloader-valid YOW v100
image (`--source IMAGE [--redirect HOST]`):

- Version 171 -> 100 (descriptor word + app-tail word the runtime getter reads at
  the fixed VA `0x080799bc`) and the startup Hello bitmap -> WBS06 smiley.
- `--redirect HOST` bakes the YOW server host in: both host reads call
  `DBLIB_GET(id=2, buf, size)` (`WS_HOST_READ 0x08034844`, `URL_BUILDER
  0x08036c28`), so the builder appends a relocation-free `fill_host(id, buf,
  size)` stub (clang Thumb; preserves `r1`) as a 4-byte-aligned app extension
  after the tail word, grows the app, shifts the following components (updating
  their descriptor offsets), and redirects the two `bl` sites to `fill_host`.
  Internal flash is 1 MB (reserved word `0x080ffff8`), leaving ~550 KB above the
  app, so the small extension is safe.
- Regenerates the two CRCs the v8 bootloader checks (app component + descriptor
  table) and re-verifies every component CRC at its shifted offset.

The redirect is **emulation-validated** (unicorn): `fill_host` run out of the
built image populates the host and returns success. `test_build.py` /
`test_redirect.py` cover it over synthetic containers (clang + unicorn gated).

## Runtime owner command (bridge-native)

`build.py --owner` adds the runtime `0x170` owner command so the bridge sets the
server host over BLE, exactly like WBS05/WBS06. `owner_target.c` ports WBS05's
handler to the WBS05S addresses (`DB_GET 0x8056b7e`, `DB_SET 0x8020dbc`,
`REPLY_INIT 0x8059b5c`, `WPP_CONTEXT 0x8033df0`, `WPP_REPLY 0x80330e8`, reply-len
offset `0xc0`). The build relocates the 7-entry WPP table into the app extension
with an appended `{0x170, handler, name}` entry, repoints the dispatcher bounds,
forces HTTP (v100 is HTTP-only), **retargets the two host-read sites** (below),
and regenerates CRCs. `make_recipe()` emits the compiler-free `WBS05S.json`; the
bridge recipe engine's `inspect_wbs05s()` validates this container and
`generate()` reproduces the image.

**The host-read retarget (required — discovered on hardware).** The owner handler
writes host item 2 with `DB_SET` and reads it back with `DB_GET_BYID`
(`0x08056b7e`) — the *writable* config store. But the URL path reads item 2
through a **different** getter, `DBLIB_GET` (`0x080211f8`, internal selector −4),
which resolves item 2 from the **factory-provisioned store** that `DB_SET` never
touches. So writing item 2 alone is silently ignored by sync: on hardware the
scale kept using the factory host `wbs05s-ws.withings.net`, reached the real
Withings cloud, and was rejected at `/session` (Withings status 100, "Client
certificate is required"; `[CM] Start session failed with error code 8`).
`build_owner` therefore also retargets both `HOST_READ_BL_SITES` (`0x0803485a` =
`WS_HOST_READ`, `0x08036c3a` inside `URL_BUILDER`) from `bl DBLIB_GET` to
`bl DBLIB_GET_BYID`, so the URL path reads the owner-written value. The ABI is
identical at both sites (`r0=id=2, r1=buf, r2=0x40` → `0` on success). This is the
only read-path change, and it keeps the host **runtime-configurable over BLE** (no
baked host, no DNS redirect) — matching WBS05/WBS06.

Emulation-validated (unicorn): the built image's own dispatcher routes `0x170` to
the handler, which stores the host and reads it back; the bridge `apply`/`generate`
byte-match the build. The simpler build-time `--redirect HOST` (bakes a fixed
host, no command) remains available as an alternative — it redirects the same two
sites, but to a `fill_host` stub rather than the by-id getter, so it was never
affected by the getter mismatch.

## Current state and how to resume

_Updated 2026-12-10._

### Done
- Stock analysis, firmware acquisition, the v100 builder, the `0x170` owner
  command, and full bridge integration (model, capabilities, simulator, recipe
  generation).
- **Validated end-to-end on hardware (2026-12-10):** enrollment, the v100 OTA
  flash, the owner command (`set_server`), Wi-Fi join, `set_time`, and — with the
  host-read retarget below — a **weigh-in that syncs to the YOW server**. The
  server recorded the session (`sync_audit` `session`→`closed`, `scale_id=2`
  `last_session_at` set) and stored readings.

### The sync bug, now fixed and confirmed
Before the fix, weigh-ins never reached the server because of the host-read getter
mismatch described under
[Runtime owner command](#runtime-owner-command-bridge-native). Retargeting
`HOST_READ_BL_SITES` to the by-id getter resolved it:

- The retarget-only image `9a09baf0…` (was `a5014a79…`) is the one that was
  **hardware sync-validated** on 2026-12-10.
- Firmware tests (13, incl. the unicorn emulation) and bridge tests (123) pass.

Note: because `ota = (version in known_firmware)` and `100` is a known firmware,
the bridge offers a re-flash even when the device already reports `100` (same
version word, new content) — this is how the fixed image replaced the first one.

### The setup-window gate (now implemented)
Writes are gated on the physical setup window, as on WBS05. `owner_target.c`'s
`SETUP_STATE` is pinned to the stock getter `0x08010cac` (reads RAM flag
`0x200005bc`; `0` == in setup), found by its structural match to WBS05's
`0x1a1b4` — a trivial `*global` read called from the same WPP command handlers
with the identical `cmp r0,#0 / beq <reject>` gate. `owner_wpp_170` rejects
operations 1–4 (host write + staged write) with status `4` outside the setup
window; operation 0 (read) is always allowed. Emulation (unicorn) confirms a
write is rejected when the flag is non-zero and accepted when it is `0`.

- Current image `outputSha256`:
  `dd2b30def8cb885a0455004cc327fc111a3dfb907a1386c48e270c36a82c0fcd` (retarget +
  gate), in `recipes/WBS05S.json` and `RELEASES`.
- **Behaviour change:** `set_server` (and staged writes) only succeed while the
  scale is in its setup window, so the bridge must configure the scale during
  setup (as WBS05 already requires). Separately, the scale only accepts a BLE
  connection in setup at all — connect attempts in normal operation time out — so
  the `0x170` command is doubly gated (you cannot even reach it outside setup).

**Verification (2026-12-10).** The getter was additionally confirmed by tracing
the flag's writers: `0x200005bc` is set by a provisioning dispatch at
`0x08022262` (`movs r0,#0; bl 0x08010cb8`) and `0x0802228e` (`movs r0,#1; bl
0x08010cb8`) — i.e. it is live two-state runtime data, not an always-zero global
(the failure mode that would make the gate a silent no-op). Evidence chain:

| Claim | Evidence |
| --- | --- |
| `0x200005bc` is real 2-state runtime state | setter written `0` and `1` by a dispatch fn (static) |
| getter `0x08010cac` reads it; stock handlers gate on it | 3 callers match WBS05 (static) |
| in setup → flag `0` → write allowed | Set Server succeeded in setup (hardware) |
| handler rejects when flag ≠ 0 | unicorn emulation |
| the command is unreachable outside setup | BLE connect times out in normal operation (hardware) |

The one thing not directly observed — connecting out of setup and watching the
write be rejected — is unreachable precisely because the scale refuses BLE
connections outside setup. The retarget+gate image synced correctly on hardware
(weigh → `session`→`closed`, reading stored; SYN `scale → server:80`).

- `releaseStatus` stays `candidate`; promotion is left to the maintainer (removing
  that line from the recipe defaults it to `released`). It is consistent with the
  sibling WBS05, which is also `candidate`.

### How two independent avenues confirmed the root cause
- **Shell sync** (`connection_manager wifi_no_update 0x24` over the UART shell):
  Wi-Fi joins, then `[WS] Https_client browsing http://wbs05s-ws.withings.net/once`
  → OK, `/session` → status 100 "Client certificate is required" → error 8. The
  `http://` proves the HTTP-force patch works; the **host is the factory host**,
  not the YOW server.
- **Packet capture at the server:** the scale DHCP-joins, then ARPs for the
  gateway (routing off-subnet to the internet) and **never ARPs for the YOW
  server** on the local subnet.

### Nuances / gotchas (easy to lose between sessions)
- **Two getters for item 2.** `DBLIB_GET` (`0x080211f8`, selector −4) reads the
  factory store; `DBLIB_GET_BYID` (`0x08056b7e`) reads the writable store the
  owner command writes. The URL path used the former — that is the whole bug, and
  `dblib dump`/the handler readback (by-id) both showed the "right" value while
  sync used the wrong one.
- **The host is runtime-set, not baked.** WBS05S must match WBS05/WBS06 (device
  pointed directly at the server IP, no DNS redirect). A DNS redirect was
  explicitly rejected as a fallback.
- **Clock vs. battery.** Pulling the battery resets the RTC (`[TIME] Time is
  invalid`); a weigh with an invalid clock stores **no event** (`No event stored
  (time incorrect)`), so nothing syncs. Set the clock via the bridge and don't
  pull the battery afterward. The clock gates event *storage*, not the session —
  it was **not** the sync bug, but a bad clock will mask a successful fix.
- **Shell only wakes on a cold boot.** The UART jig carries data lines only (no
  power); only re-inserting the battery cold-boots the board, and the shell is
  reliably reachable only right after that cold boot (which also wipes the RTC).
  Tapping or weighing does not wake the shell.
- **The real sync trigger** from the shell is `connection_manager wifi_no_update
  <flags>` (e.g. `0x24`). Plain `wifi` is radio control (scan/join/leave/up), not
  the sync.
- **Scale and server share the subnet,** so scale→server traffic is L2-switched
  and the gateway never sees it — watch at the server (packet capture / web-server
  access logs / the sync-audit table), or read the shell sync log; a gateway-side
  capture will show nothing.
- **`v100` is a capability number, not a revision counter.** It means "HTTP-only
  YOW build" (a future HTTPS build would take a higher number). This build stays
  v100 — different builds are distinguished by `outputSha256`, not a version bump.

### Also remaining (not blockers)
- Maintainer decision: promote `releaseStatus` off `candidate` when satisfied
  (the gated build `dd2b30de…` is re-flashed, configured-in-setup, and re-synced;
  the gate is verified as far as reachable — see above).
- Optional future work: an HTTPS build (encrypt-only, matching the WBS05/WBS06
  policy) for syncing to a user server over TLS. Not built here.

> A private, git-ignored operational companion — exact server IP/paths, the DB
> query, the capture command, device MAC/SSID, and the current hardware/network
> state — lives at `local/wbs05s-handoff.md` (not committed; contains homelab
> specifics).

"""Maintainer-only ARM Thumb assembly/compilation for WBS05S; end-user recipes
need no compiler. Extracts relocation-free sections so the injection address is
never baked into a hidden linker assumption. Only authored code is built here.

Adapted from firmware/wbs05/v1651/codegen.py.
"""
import struct
import subprocess
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

TARGET = ["clang", "-target", "armv7m-none-eabi", "-mcpu=cortex-m4", "-mthumb"]


def _extract(path, section):
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        sec = elf.get_section_by_name(section)
        if sec is None:
            raise ValueError(f"missing {section}")
        index = next(i for i, s in enumerate(elf.iter_sections()) if s.name == section)
        for name in (".rel" + section, ".rela" + section):
            if elf.get_section_by_name(name) is not None:
                raise ValueError(f"unresolved relocation in {name}")
        symbols = {
            s.name: int(s["st_value"]) & ~1
            for s in elf.get_section_by_name(".symtab").iter_symbols()
            if s["st_shndx"] == index and s.name
        }
        return sec.data(), symbols


def compile_c(path, section):
    """Compile authored C into raw `section` bytes + its symbol offsets, with no
    relocations (all stock-function addresses are compile-time constants)."""
    with tempfile.TemporaryDirectory(prefix="yow-wbs05s-c-") as directory:
        obj = Path(directory) / "code.o"
        subprocess.run(
            TARGET + ["-mfloat-abi=soft", "-Oz", "-ffreestanding", "-fno-builtin",
                      "-fno-unwind-tables", "-fno-stack-protector", "-fno-pic",
                      "-fno-jump-tables", "-Wall", "-Wextra", "-Werror",
                      "-c", str(path), "-o", str(obj)],
            check=True, capture_output=True)
        return _extract(obj, section)


def assemble(source):
    """Assemble Thumb source into raw .text.patch bytes (no relocations)."""
    with tempfile.TemporaryDirectory(prefix="yow-wbs05s-asm-") as directory:
        asm = Path(directory) / "code.S"
        obj = Path(directory) / "code.o"
        asm.write_text('.syntax unified\n.thumb\n.section .text.patch,"ax",%progbits\n' + source)
        subprocess.run(TARGET + ["-c", str(asm), "-o", str(obj)], check=True, capture_output=True)
        return _extract(obj, ".text.patch")[0]


def thumb_bl(source_va, target_va):
    """Encode a 32-bit Thumb BL from source_va to target_va."""
    displacement = target_va - (source_va + 4)
    if displacement & 1 or not -(1 << 24) <= displacement < (1 << 24):
        raise ValueError("Thumb BL target out of range/alignment")
    enc = displacement & ((1 << 25) - 1)
    s, i1, i2 = (enc >> 24) & 1, (enc >> 23) & 1, (enc >> 22) & 1
    j1, j2 = 1 ^ i1 ^ s, 1 ^ i2 ^ s
    return struct.pack(
        "<HH",
        0xF000 | s << 10 | ((enc >> 12) & 0x3FF),
        0xD000 | j1 << 13 | j2 << 11 | ((enc >> 1) & 0x7FF),
    )


def fill_host_stub(host: str):
    """Relocation-free routine with the YOW host baked in: a DBLIB_GET(id, buf,
    size) drop-in that copies the host (NUL-terminated) into buf and returns 0."""
    if not host or len(host) > 62:
        raise ValueError("host must be 1..62 characters")
    escaped = host.replace("\\", "\\\\").replace('"', '\\"')
    # Copy via r12 so the caller's buffer pointer (r1) is preserved, matching the
    # stock DBLIB_GET(id, buf, size) contract. r0 returns 0 (success); r3/r12 are
    # caller-saved scratch, as DBLIB_GET would also clobber them.
    return assemble(
        "fill_host:\n"
        "    adr.w r3, 1f\n"
        "    mov r12, r1\n"
        "0:  ldrb.w r0, [r3], #1\n"
        "    strb.w r0, [r12], #1\n"
        "    cmp r0, #0\n"
        "    bne 0b\n"
        "    movs r0, #0\n"
        "    bx lr\n"
        "    .p2align 1\n"
        f'1:  .asciz "{escaped}"\n'
    )

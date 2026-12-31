#!/usr/bin/env python3
"""Audit packaged Windows RT (ARM32) PE binaries.

This is a dependency-free PE32/PE32+ parser used to check an ElegooSlicer
Windows RT package before sideloading it onto a Surface RT:

* every packaged PE is an ARM32 image (machine 0x01c0 / 0x01c2 / 0x01c4);
* every symbol imported from another packaged DLL is actually exported by
  that DLL (including API-set forwarder DLLs bundled app-locally);
* optional: every symbol imported from a Windows system DLL is listed in a
  JSON baseline of Windows RT 8.1 exports;
* optional: required runtime files are present;
* warn about imports of Windows 10-only API sets, which Windows RT 8.1
  (Windows 8.1) cannot resolve.

Example:

    python scripts/audit_windows_rt_pe.py --root package \
        --require mesa/opengl32.dll --require mesa/libgallium_wgl.dll \
        --require msvcp140.dll --require vcruntime140.dll \
        --require ucrtbase.dll --require api-ms-win-crt-runtime-l1-1-0.dll \
        --baseline scripts/winrt81_arm32_exports.json

The baseline JSON has the shape:

    {
      "kernel32.dll": ["CreateFileW", "..."],
      "api-ms-win-core-file-l1-1-0.dll": ["CreateFileW", "..."]
    }

DLL names are matched case-insensitively.  If an import is by ordinal, the
ordinal is reported as ``#123`` and checked against the export ordinal table
of a packaged DLL, so it matches both named and ordinal-only exports (system
DLL ordinal imports cannot be checked against the baseline).
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

ARM_MACHINES = {
    0x01C0: "ARM",
    0x01C2: "ARM Thumb",
    0x01C4: "ARMNT (Thumb-2)",
    0xAA64: "ARM64",
    0x014C: "x86",
    0x8664: "x64",
}

IMAGE_DIRECTORY_ENTRY_EXPORT = 0
IMAGE_DIRECTORY_ENTRY_IMPORT = 1
IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT = 13


class PEError(Exception):
    pass


@dataclass
class Section:
    name: str
    virtual_address: int
    virtual_size: int
    raw_size: int
    raw_pointer: int


@dataclass
class PEInfo:
    path: Path
    machine: int
    magic: int
    image_base: int
    size_of_headers: int
    sections: List[Section]
    imports: Dict[str, Set[str]] = field(default_factory=dict)
    exports: Set[str] = field(default_factory=set)
    export_ordinals: Dict[int, str] = field(default_factory=dict)

    @property
    def is_arm32(self) -> bool:
        return self.machine in (0x01C0, 0x01C2, 0x01C4)

    @property
    def machine_name(self) -> str:
        return ARM_MACHINES.get(self.machine, f"0x{self.machine:04x}")

    @property
    def architecture_bits(self) -> int:
        return 64 if self.magic == 0x20B else 32


class PEFile:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        if len(self.data) < 0x40 or self.data[:2] != b"MZ":
            raise PEError(f"{path}: not an MZ/PE file")
        pe_off = struct.unpack_from("<I", self.data, 0x3C)[0]
        if self.data[pe_off:pe_off + 4] != b"PE\0\0":
            raise PEError(f"{path}: missing PE signature")
        coff = pe_off + 4
        (
            self.machine,
            self.number_of_sections,
            self.time_date_stamp,
            self.pointer_to_symbol_table,
            self.number_of_symbols,
            self.size_of_optional_header,
            self.characteristics,
        ) = struct.unpack_from("<HHIIIHH", self.data, coff)

        opt = coff + 20
        self.optional_header_offset = opt
        self.magic = struct.unpack_from("<H", self.data, opt)[0]
        if self.magic == 0x10B:
            self.is_pe32_plus = False
            image_base_off = opt + 28
            data_dir_off = opt + 96
        elif self.magic == 0x20B:
            self.is_pe32_plus = True
            image_base_off = opt + 24
            data_dir_off = opt + 112
        else:
            raise PEError(f"{path}: unknown optional header magic 0x{self.magic:04x}")

        if self.is_pe32_plus:
            self.image_base = struct.unpack_from("<Q", self.data, image_base_off)[0]
        else:
            self.image_base = struct.unpack_from("<I", self.data, image_base_off)[0]

        self.size_of_headers = struct.unpack_from("<I", self.data, opt + 60)[0]
        self.number_of_rva_and_sizes = struct.unpack_from("<I", self.data, opt + (108 if self.is_pe32_plus else 92))[0]
        self.data_directories: List[Tuple[int, int]] = []
        count = min(self.number_of_rva_and_sizes, 16)
        for i in range(count):
            rva, size = struct.unpack_from("<II", self.data, data_dir_off + i * 8)
            self.data_directories.append((rva, size))

        self.sections: List[Section] = []
        section_off = opt + self.size_of_optional_header
        for i in range(self.number_of_sections):
            off = section_off + i * 40
            raw_name = self.data[off:off + 8].split(b"\0", 1)[0]
            name = raw_name.decode("ascii", "replace")
            virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from(
                "<IIII", self.data, off + 8
            )
            self.sections.append(
                Section(name, virtual_address, virtual_size, raw_size, raw_pointer)
            )

    def rva_to_offset(self, rva: int) -> int:
        if rva < self.size_of_headers:
            if rva < len(self.data):
                return rva
            raise PEError(f"{self.path}: RVA 0x{rva:x} beyond file")
        for section in self.sections:
            size = max(section.virtual_size, section.raw_size)
            if section.virtual_address <= rva < section.virtual_address + size:
                delta = rva - section.virtual_address
                if delta >= section.raw_size:
                    raise PEError(
                        f"{self.path}: RVA 0x{rva:x} in uninitialized section {section.name}"
                    )
                off = section.raw_pointer + delta
                if off >= len(self.data):
                    raise PEError(f"{self.path}: RVA 0x{rva:x} maps past EOF")
                return off
        raise PEError(f"{self.path}: RVA 0x{rva:x} not in any section")

    def read_c_string(self, rva: int, limit: int = 4096) -> str:
        off = self.rva_to_offset(rva)
        end = self.data.find(b"\0", off, min(len(self.data), off + limit))
        if end < 0:
            raise PEError(f"{self.path}: unterminated string at RVA 0x{rva:x}")
        return self.data[off:end].decode("ascii", "replace")

    def read_thunks(self, rva: int, max_entries: int = 1_000_000) -> List[Tuple[bool, int, int, str]]:
        """Return list of (by_ordinal, value, hint, name) for an import thunk table."""
        if rva == 0:
            return []
        off = self.rva_to_offset(rva)
        entry_size = 8 if self.is_pe32_plus else 4
        result: List[Tuple[bool, int, int, str]] = []
        for _ in range(max_entries):
            if off + entry_size > len(self.data):
                raise PEError(f"{self.path}: thunk table runs past EOF")
            if self.is_pe32_plus:
                value = struct.unpack_from("<Q", self.data, off)[0]
                ordinal_flag = 1 << 63
            else:
                value = struct.unpack_from("<I", self.data, off)[0]
                ordinal_flag = 1 << 31
            off += entry_size
            if value == 0:
                break
            if value & ordinal_flag:
                ordinal = value & 0xFFFF
                result.append((True, ordinal, 0, f"#{ordinal}"))
            else:
                name_rva = value & 0x7FFFFFFF
                hint = struct.unpack_from("<H", self.data, self.rva_to_offset(name_rva))[0]
                name = self.read_c_string(name_rva + 2)
                result.append((False, value, hint, name))
        return result

    def parse_imports(self) -> Dict[str, Set[str]]:
        imports: Dict[str, Set[str]] = {}

        def add(dll: str, symbol: str) -> None:
            imports.setdefault(dll.lower(), set()).add(symbol)

        if len(self.data_directories) > IMAGE_DIRECTORY_ENTRY_IMPORT:
            rva, _size = self.data_directories[IMAGE_DIRECTORY_ENTRY_IMPORT]
            if rva:
                off = self.rva_to_offset(rva)
                while True:
                    (original_first_thunk, timestamp, forwarder_chain,
                     name_rva, first_thunk) = struct.unpack_from("<IIIII", self.data, off)
                    off += 20
                    if not (original_first_thunk or timestamp or forwarder_chain or name_rva or first_thunk):
                        break
                    dll = self.read_c_string(name_rva)
                    thunk_rva = original_first_thunk or first_thunk
                    for _by_ord, _val, _hint, name in self.read_thunks(thunk_rva):
                        add(dll, name)

        if len(self.data_directories) > IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT:
            rva, _size = self.data_directories[IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT]
            if rva:
                off = self.rva_to_offset(rva)
                while True:
                    (
                        attributes,
                        dll_name_rva,
                        module_handle_rva,
                        iat_rva,
                        int_rva,
                        bound_iat_rva,
                        unload_iat_rva,
                        timestamp,
                    ) = struct.unpack_from("<IIIIIIII", self.data, off)
                    off += 32
                    if not (attributes or dll_name_rva or module_handle_rva or iat_rva or int_rva):
                        break
                    if not (attributes & 1):
                        # Attributes == 0 means RVAs are virtual addresses.
                        dll_name_rva -= self.image_base
                        int_rva -= self.image_base
                    dll = self.read_c_string(dll_name_rva)
                    for _by_ord, _val, _hint, name in self.read_thunks(int_rva):
                        add(dll, name)

        return imports

    def parse_exports(self) -> Tuple[Set[str], Dict[int, str]]:
        exports: Set[str] = set()
        ordinals: Dict[int, str] = {}
        if len(self.data_directories) <= IMAGE_DIRECTORY_ENTRY_EXPORT:
            return exports, ordinals
        export_rva, export_size = self.data_directories[IMAGE_DIRECTORY_ENTRY_EXPORT]
        if not export_rva:
            return exports, ordinals
        off = self.rva_to_offset(export_rva)
        (
            _characteristics,
            _timestamp,
            _major,
            _minor,
            _name_rva,
            ordinal_base,
            number_of_functions,
            number_of_names,
            address_of_functions,
            address_of_names,
            address_of_name_ordinals,
        ) = struct.unpack_from("<IIHHIIIIIII", self.data, off)

        func_off = self.rva_to_offset(address_of_functions) if address_of_functions and number_of_functions else 0
        names_off = self.rva_to_offset(address_of_names) if address_of_names and number_of_names else 0
        ords_off = self.rva_to_offset(address_of_name_ordinals) if address_of_name_ordinals and number_of_names else 0

        names_by_index: Dict[int, str] = {}
        if names_off and ords_off:
            for i in range(number_of_names):
                name_rva = struct.unpack_from("<I", self.data, names_off + i * 4)[0]
                name = self.read_c_string(name_rva)
                index = struct.unpack_from("<H", self.data, ords_off + i * 2)[0]
                names_by_index[index] = name

        if func_off:
            for index in range(number_of_functions):
                func_rva = struct.unpack_from("<I", self.data, func_off + index * 4)[0]
                if not func_rva:
                    continue
                ordinal = ordinal_base + index
                name = names_by_index.get(index)
                if name:
                    exports.add(name)
                else:
                    exports.add(f"#{ordinal}")
                ordinals[ordinal] = name or f"#{ordinal}"

        return exports, ordinals

    def to_info(self) -> PEInfo:
        imports = self.parse_imports()
        exports, ordinals = self.parse_exports()
        return PEInfo(
            path=self.path,
            machine=self.machine,
            magic=self.magic,
            image_base=self.image_base,
            size_of_headers=self.size_of_headers,
            sections=self.sections,
            imports=imports,
            exports=exports,
            export_ordinals=ordinals,
        )


SYSTEM_DLL_SUFFIXES = (".dll", ".exe", ".sys", ".drv")

# API sets that were introduced in Windows 10 (10.0) and therefore cannot be
# resolved by the Windows 8.1 / Windows RT 8.1 loader. This is a tripwire, not
# an exhaustive list: it covers the Windows 10 successors of the API sets used
# by the v14 CRT (notably api-ms-win-core-heap-l2-1-0.dll, imported by the
# 14.26+ ARM redists).
POST_WIN81_API_SETS = {
    "api-ms-win-core-com-l2-1-1.dll",
    "api-ms-win-core-debug-l1-1-2.dll",
    "api-ms-win-core-errorhandling-l1-1-3.dll",
    "api-ms-win-core-file-l1-2-2.dll",
    "api-ms-win-core-file-l2-1-2.dll",
    "api-ms-win-core-heap-l2-1-0.dll",
    "api-ms-win-core-libraryloader-l1-2-1.dll",
    "api-ms-win-core-localization-l1-2-2.dll",
    "api-ms-win-core-processthreads-l1-1-3.dll",
    "api-ms-win-core-synch-l1-2-1.dll",
    "api-ms-win-core-sysinfo-l1-2-3.dll",
    "api-ms-win-core-util-l1-1-1.dll",
    "api-ms-win-core-winrt-string-l1-1-1.dll",
}


def is_system_dll(name: str) -> bool:
    lower = name.lower()
    if lower.startswith("api-ms-win-") or lower.startswith("ext-ms-win-"):
        return True
    # A package-local DLL is identified by presence in the package; this is
    # only a hint for messages when a non-system DLL is unexpectedly imported.
    return lower in {
        "kernel32.dll", "kernelbase.dll", "ntdll.dll", "user32.dll",
        "gdi32.dll", "advapi32.dll", "shell32.dll", "shlwapi.dll",
        "ole32.dll", "oleaut32.dll", "combase.dll", "comctl32.dll",
        "comdlg32.dll", "winmm.dll", "ws2_32.dll", "crypt32.dll",
        "bcrypt.dll", "secur32.dll", "imm32.dll", "uxtheme.dll",
        "dwmapi.dll", "version.dll", "rpcrt4.dll", "setupapi.dll",
        "wininet.dll", "winhttp.dll", "dbghelp.dll", "psapi.dll",
        "iphlpapi.dll", "dnsapi.dll", "wintrust.dll", "wtsapi32.dll",
        "userenv.dll", "profapi.dll", "cfgmgr32.dll", "powrprof.dll",
        "msimg32.dll", "opengl32.dll", "glu32.dll", "d3d11.dll",
        "dxgi.dll", "dwrite.dll", "d2d1.dll", "windowscodecs.dll",
        "windows.storage.dll", "shcore.dll", "propsys.dll",
        "gdiplus.dll", "oleacc.dll", "winspool.drv", "wsock32.dll",
    }


def load_baseline(path: Path) -> Dict[str, Set[str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("baseline must be a JSON object mapping DLL name to export list")
    result: Dict[str, Set[str]] = {}
    for dll, names in raw.items():
        key = dll.lower()
        if not isinstance(names, list):
            raise ValueError(f"baseline entry for {dll} must be a list")
        # Either an explicit list or the wildcard "*" (all exports accepted).
        if names == ["*"] or names == "*":
            result[key] = {"*"}
        else:
            result[key] = {str(n) for n in names}
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", nargs="?", type=Path, help="Extracted package directory or single PE file")
    parser.add_argument("--root", dest="root_opt", type=Path, help="Extracted package directory (same as positional)")
    parser.add_argument("--baseline", type=Path, help="JSON baseline of Windows RT system DLL exports")
    parser.add_argument("--require", action="append", default=[], help="Required relative path inside package (repeatable)")
    parser.add_argument("--allow-non-arm32", action="store_true", help="Do not fail on non-ARM32 PE files (still reports them)")
    parser.add_argument("--json", dest="json_out", type=Path, help="Write machine-readable audit report")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    root = args.root_opt or args.root
    if root is None:
        parser.error("a package directory or PE file is required")

    baseline = load_baseline(args.baseline) if args.baseline else None

    if root.is_file():
        pe_files = [root]
        package_root = root.parent
    elif root.is_dir():
        package_root = root
        # CPack ZIPs have a single top-level directory. Descend into it when
        # the archive root contains no PE files itself.
        if not any(
            p.is_file() and p.suffix.lower() in (".exe", ".dll", ".ocx", ".cpl", ".sys")
            for p in root.iterdir()
        ):
            subdirs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
            if len(subdirs) == 1:
                package_root = subdirs[0]
        pe_files = sorted(
            p for p in package_root.rglob("*")
            if p.is_file() and p.suffix.lower() in (".exe", ".dll", ".ocx", ".cpl", ".sys")
        )
    else:
        print(f"error: {root} does not exist", file=sys.stderr)
        return 2

    if not pe_files:
        print(f"error: no PE files found under {root}", file=sys.stderr)
        return 2

    errors: List[str] = []
    warnings: List[str] = []
    infos: List[PEInfo] = []

    for path in pe_files:
        try:
            infos.append(PEFile(path).to_info())
        except PEError as exc:
            errors.append(str(exc))

    packaged: Dict[str, PEInfo] = {}
    for info in infos:
        rel = info.path.relative_to(package_root).as_posix() if info.path != package_root else info.path.name
        if not info.is_arm32:
            msg = f"{rel}: unexpected machine {info.machine_name} (0x{info.machine:04x}); expected ARM32"
            if args.allow_non_arm32:
                warnings.append(msg)
            else:
                errors.append(msg)
        key = info.path.name.lower()
        if key in packaged and packaged[key].path != info.path:
            warnings.append(f"duplicate packaged DLL basename {key}: {packaged[key].path} and {info.path}")
        packaged.setdefault(key, info)

    # Check required files.
    for rel in args.require:
        candidate = package_root / rel
        if not candidate.is_file():
            errors.append(f"required package file missing: {rel}")

    # Cross-check imports against packaged DLL exports and optional baseline.
    for info in infos:
        rel = info.path.relative_to(package_root).as_posix() if info.path != package_root else info.path.name
        for dll, symbols in sorted(info.imports.items()):
            if dll in POST_WIN81_API_SETS:
                warnings.append(
                    f"{rel}: imports Windows 10-only API set {dll}: "
                    + ", ".join(sorted(symbols))
                )
            if dll in packaged:
                target = packaged[dll]
                if not target.is_arm32:
                    errors.append(f"{rel}: imports {dll}, which is not an ARM32 image")
                missing = []
                for sym in symbols:
                    if sym.startswith("#"):
                        # Ordinal import: the loader resolves it via the
                        # target's export ordinal table, which includes both
                        # named and ordinal-only exports.
                        try:
                            ordinal = int(sym[1:])
                        except ValueError:
                            missing.append(sym)
                            continue
                        if ordinal not in target.export_ordinals:
                            missing.append(sym)
                    elif sym not in target.exports:
                        missing.append(sym)
                missing = sorted(missing)
                if missing:
                    preview = ", ".join(missing[:12])
                    more = f" (+{len(missing) - 12} more)" if len(missing) > 12 else ""
                    errors.append(
                        f"{rel}: imports {len(missing)} symbol(s) not exported by packaged {dll}: {preview}{more}"
                    )
                if args.verbose:
                    print(f"ok: {rel} -> {dll}: {len(symbols)} import(s)")
            elif baseline is not None:
                if dll not in baseline:
                    if is_system_dll(dll):
                        errors.append(f"{rel}: imports unknown system DLL {dll} (not in baseline, not packaged)")
                    else:
                        errors.append(f"{rel}: imports missing DLL {dll} (not packaged, not in baseline)")
                    continue
                allowed = baseline[dll]
                if "*" in allowed:
                    continue
                missing = sorted(sym for sym in symbols if sym not in allowed)
                if missing:
                    preview = ", ".join(missing[:12])
                    more = f" (+{len(missing) - 12} more)" if len(missing) > 12 else ""
                    errors.append(
                        f"{rel}: imports {len(missing)} symbol(s) not in Windows RT baseline for {dll}: {preview}{more}"
                    )
                if args.verbose:
                    print(f"ok: {rel} -> {dll}: {len(symbols)} baseline import(s)")
            elif dll not in packaged:
                if is_system_dll(dll) or dll.startswith("api-ms-win-"):
                    if args.verbose:
                        print(f"info: {rel} -> system {dll}: {len(symbols)} import(s) (no baseline)")
                else:
                    warnings.append(f"{rel}: imports DLL not packaged: {dll}")

    if args.json_out:
        report = {
            "package_root": str(package_root),
            "pe_count": len(infos),
            "errors": errors,
            "warnings": warnings,
            "binaries": [
                {
                    "path": info.path.relative_to(package_root).as_posix() if info.path != package_root else info.path.name,
                    "machine": info.machine,
                    "machine_name": info.machine_name,
                    "bits": info.architecture_bits,
                    "imports": {dll: sorted(syms) for dll, syms in sorted(info.imports.items())},
                    "exports_count": len(info.exports),
                }
                for info in infos
            ],
        }
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for warning in warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)

    print(
        f"Audited {len(infos)} PE file(s) under {package_root}: "
        f"{len(errors)} error(s), {len(warnings)} warning(s)."
    )
    if args.baseline is None:
        print("Note: no --baseline supplied; only package-internal imports were cross-checked.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

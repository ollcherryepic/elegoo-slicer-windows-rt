# Mesa 26.3.3 softpipe — Windows RT 8.1 ARM32 OpenGL provider

Windows RT 8.1 does not ship a desktop `opengl32.dll` with OpenGL 2.0 support.
ElegooSlicer's launcher (`src/ElegooSlicer_app_msvc.cpp`) therefore loads this
Mesa softpipe build from `<app>\mesa\opengl32.dll` via
`LoadLibraryExW(..., LOAD_WITH_ALTERED_SEARCH_PATH)` with `SetDllDirectoryW`
pointing at the `mesa` folder, so its dependency `libgallium_wgl.dll` resolves
from the same folder.

## Result

- `opengl32.dll` (80 KB) — WGL front end, exports 379 functions.
- `libgallium_wgl.dll` (13.1 MB) — Gallium softpipe WGL driver.
- Both PE files are ARM Thumb-2 (`IMAGE_FILE_MACHINE_ARMNT`, `0x01c4`).
- Imports audited against the Windows 8.1 ARM/x86 SDK: no missing exports and
  no unknown DLLs. `_WIN32_WINNT`/`WINVER` are pinned to `0x0603` so no
  Windows 10-only APIs are linked.
- `opengl32.lib` and `libgallium_wgl.lib` (in `lib/`) are the matching MSVC ARM
  import libraries. The app build links against `opengl32.lib`.

## Build recipe

Source: Mesa 26.3.3 (`mesa-26.3.3.tar.xz`), built on the host with the VS2022
ARM cross tools (`vcvarsall.bat x64_arm 10.0.14393.0`), Meson + Ninja, and
`-Dgallium-drivers=softpipe -Dllvm=disabled -Dplatforms=windows -Dopengl=true`.
No EGL/GLES/Vulkan/video codecs/tools/tests.

`scripts/` holds the exact cross file and scripts used. They assume the source
and build tree live under `C:\Users\ollie\AppData\Local\Temp\opencode\mesa-src`;
adjust paths if rebuilding elsewhere.

Two source patches are required for ARM32 / Windows 8.1 (already applied in
the build tree; apply to `mesa-26.3.3/meson.build` around line 1333 before
configuring):

```meson
elif host_machine.system() == 'windows'
  # Surface RT / Windows RT 8.1 (ARM32): target Windows 8.1 APIs so the
  # resulting opengl32.dll does not import Windows 10-only entry points.
  pre_args += [
    '-D_WIN32_WINNT=0x0603',
    '-DWINVER=0x0603',
  ]
  if cc.get_argument_syntax() == 'msvc'
    if host_machine.cpu_family() == 'arm'
      # Windows SDK 10.0.14393 UCRT headers gate ARM desktop builds on this.
      pre_args += '-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1'
    endif
```

Also `setup-arm32.cmd` passes `-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1`
in `c_args`/`cpp_args`, and `build-arm32.cmd` sets
`_CL_=/D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1` so Meson's `rc.py`
resource preprocessor step sees the define as well.

Do **not** define `DETECT_ARCH_ARM`: MSVC ARM defines `_M_ARM`, not `__arm__`,
so Mesa intentionally uses its portable C fallback paths instead of GCC-style
inline assembly / FPSCR code.

`opengl32.dll` exports 379 names; the old hand-written shim def had 8 extra
names that Mesa does not provide (`Glmf*`, `glDebugEntry`,
`wglGetDefaultProcAddress`). They are unused by the app and are not imported
by any packaged binary.

`bin/` and `lib/` contain the installed artifacts copied from Mesa's install
prefix; the original build tree remains on C: under
`C:\Users\ollie\AppData\Local\Temp\opencode\mesa-src`.

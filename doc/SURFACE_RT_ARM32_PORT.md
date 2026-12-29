# Surface RT ARM32 port

This is a porting note for the official ELEGOO Slicer source tree. The target is
the original Surface RT: Windows RT 8.1 on 32-bit ARM (ARMv7). It is a different
target from Windows-on-ARM64.

## Current source support

The original build scripts support x64 and ARM64 only. The checked-in GMP and
MPFR recipes copied prebuilt Windows binaries that had no ARM32 directory and
now build GMP/MPFR for ARM32 from source. The application uses C++17; the Visual
Studio 2022 v143 ARM32 compiler is available, and the build is pinned to the
Windows SDK `10.0.14393.0` (the newest installed SDK with ARM32 import
libraries).

The project remains an opt-in port controlled by `-DELEGOO_WINDOWS_RT=ON`
(CMake `-A "ARM,version=10.0.14393.0"`). With that option:

- Sentry/Crashpad are skipped and `CrashReporter` is a no-op.
- ELEGOO cloud features in `elegoolink` are disabled
  (`ENABLE_CLOUD_FEATURES=OFF`).
- wxWidgets is built without Edge/IE/Chromium webview backends, but the common
  `wxWebView` interface library (`wxmsw33u_webview.lib`) is still built so the
  Slic3r GUI compiles unchanged. `WebView::CreateWebView` falls back to a
  Slic3r `FakeWebView` when `wxWebView::New()` returns `nullptr`, keeping the
  native slicer UI available while embedded browser panels are inert.
- The package is a plain ZIP instead of an NSIS installer.
- The Windows launcher (`src\ElegooSlicer_app_msvc.cpp`) resolves the
  `ElegooSlicer.dll` entry point by its undecorated ARM name
  `elegooslicer_main`; ARM does not apply x86 `__stdcall` name decoration.

## Toolchain layout

- Visual Studio 2022 Build Tools (`C:\BuildTools2022`), MSBuild + CMake 3.31.
- Windows SDK `10.0.14393.0` for ARM32.
- Portable Git at `tools\portable-git` (used by dependency recipes and patch
  steps).
- ARM32 dependency install prefix:
  `work\ElegooOfficial\deps\build-arm32-v4\ElegooSlicer_dep\usr\local`.
- Dependency build scripts: `C:\Users\ollie\AppData\Local\Temp\opencode\run-dep.ps1`
  and `run-dep-vcvars.ps1` (set `CXXFLAGS=/DWIN32 /D_WINDOWS /W3 /GR /EHsc`
  because CMake 3.31 omits `/GR /EHsc` for the ARM architecture family).
- The dependency prefix also has a custom CMake export patch for wxWidgets so
  `find_package(wxWidgets ... COMPONENTS ... webview ...)` finds the hand-built
  `wx::wxwebview` target.

## ARM32 dependency status

Installed in the dependency prefix (headers, libs, CMake configs):

- zlib, libpng, libjpeg-turbo, FreeType, expat, libcurl, libnoise, nlopt, GLEW,
  GLFW, OpenCSG, TBB
- Boost 1.84, Eigen 5.0.1, OpenEXR 2.5.5, Blosc, Draco, OpenVDB
- GMP/MPFR built from source for ARM32, CGAL
- OpenSSL (built from source; `libcrypto.lib`, `libssl.lib`,
  `ossl-modules\legacy.dll`, headers and CMake config installed manually
  because the OpenSSL `install_sw` target tried to build test programs).
  Patch: `apps\lib\apps.c` uses `MoveFileExW(..., 0)` instead of `MoveFile`
  under `/APPCONTAINER`.
- wxWidgets 3.3.2 (static libs in
  `lib\vc_arm,version=10.0.14393.0_lib`, headers in `include\wx`, private
  headers, CMake config). Local wx source patches required for the headless
  webview build:
  - `build\cmake\init.cmake`: do not force `wxUSE_WEBVIEW OFF` when no
    backend is enabled.
  - `include\wx\chkconf.h`: do not reject `wxUSE_WEBVIEW=1` without a backend.
  - `include\wx\msw\webviewhistoryitem_ie.h`: always declare
    `wxWebViewHistoryItem` on MSW when `wxUSE_WEBVIEW` is on.
  - `wxmsw33u_webview.lib` was built from the `webview` project directly, and
    the installed `wxWidgetsConfig.cmake` /
    `wxWidgetsTargets*.cmake` were updated by hand to expose `wx::wxwebview`.

- OCCT 7.6.0: installed into the ARM32 prefix (38 `TK*.dll` in `bin\occt`,
  import libs in `lib\occt`, headers in `include\occt`, CMake config in
  `lib\cmake\occt`).
  - The SDK `10.0.14393.0` has no ARM `opengl32.lib` and Windows RT has no
    usable desktop OpenGL DLL. OCCT was initially linked with a generated
    ARM import library; the final build instead links against the real Mesa
    26.3.3 `opengl32.lib` (see below) so the imported entry points match the
    bundled runtime provider. `TKV3d` and all OCCT toolkits link successfully.
- OpenCV 4.6.0: installed static `opencv_world` (`core`, `imgcodecs`, `imgproc`)
  for ARM32 under `ARM\vc17\staticlib`. CMake 3.31 reports the host processor
  (AMD64) to ExternalProject sub-configures and OpenCV 4.6's MSVC optimization
  setup assumes x86, so the OpenCV recipe passes
  `OPENCV_SKIP_SYSTEM_PROCESSOR_DETECTION=ON`, `ARM=1`, `OpenCV_ARCH=ARM`,
  `OpenCV_RUNTIME=vc17`, `CPU_BASELINE=`, `CPU_DISPATCH=` and
  `CV_DISABLE_OPTIMIZATION=ON`. This builds portable scalar code without x86
  flags (NEON could be added later with a tested OpenCV ARM patch). The app
  configure must pass `OpenCV_ARCH=ARM`, `OpenCV_RUNTIME=vc17`,
  `OpenCV_STATIC=ON` (the installed config's architecture detection does not
  recognize CMake's `ARM,version=...` generator platform string).
- ixwebsocket 11.4.6 (TLS/OpenSSL) and PahoMqttCpp 1.5.3 + paho.mqtt.c static
  libraries: built and installed into the prefix.
- elegoolink: built and installed (`elegoolink.lib`, headers, CMake config),
  including ixwebsocket and Paho static links. Its vendored
  `thirdparty/httplib.h` (cpp-httplib 0.23.1) rejects 32-bit Windows (`_WIN64`
  platform paths, an `#error`, and a 64-bit `ssize_t`). Recipe patch
  `deps\elegoolink\0001-httplib-win32-arm32.patch` restores `_WIN32` platform
  selection (as in cpp-httplib 0.22), uses 32-bit `long` for `ssize_t` on
  Win32 (matching ixwebsocket's `SSIZE_T`), and keeps the integer write-size
  clamp on Win32.

- **Mesa 26.3.3 softpipe (runtime OpenGL provider)** built for ARM32 and saved
  in `deps\mesa-arm32` (`bin\opengl32.dll`, `bin\libgallium_wgl.dll`,
  `lib\opengl32.lib`, `lib\libgallium_wgl.lib`, `scripts\` and `README.md`).
  Both DLLs are PE machine `0x01c4` (ARMNT/Thumb-2); `opengl32.dll` exports
  379 functions and `libgallium_wgl.dll` is 13.1 MB.
  - Configured with Meson (`cpu_family='arm'`, `cpu='armv7'`,
    `skip_sanity_check=true`), `-Dplatforms=windows -Dopengl=true
    -Dgallium-drivers=softpipe -Dllvm=disabled -Degl=disabled -Dgles1=disabled
    -Dgles2=disabled -Dvulkan-drivers= -Dvideo-codecs= -Dxmlconfig=disabled
    -Dtools= -Dbuild-tests=false -Dmin-windows-version=8
    --default-library=static -Db_ndebug=true -Db_vscrt=mt`.
  - `mesa-26.3.3\meson.build` was patched to add `-D_WIN32_WINNT=0x0603`,
    `-DWINVER=0x0603` and (for ARM MSVC) the SDK define
    `-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1`. The same define is
    passed in `c_args`/`cpp_args` and via `_CL_` so Meson's `rc.py` resource
    preprocessor sees it. `DETECT_ARCH_ARM` is deliberately *not* defined:
    MSVC ARM defines `_M_ARM` rather than `__arm__`, so Mesa uses its portable
    C fallback paths instead of GCC-style inline assembly.
  - The dependency prefix's `lib\opengl32.lib` is the Mesa import library
    (the earlier hand-written shim def is kept as `opengl32.lib.shim.bak`;
    its 8 extra names are not provided by Mesa and not imported by the app).
  - Import audit of both Mesa DLLs against the Windows 8.1 ARM/x86 SDK export
    lists found no missing exports. `libgallium_wgl.dll` imports one API-set
    forwarder that is not bundled (`api-ms-win-core-synch-l1-2-0.dll`), which
    is part of Windows 8.1.

All dependency builds are complete. Intermediate trees (OpenSSL source/build,
wxWidgets build tree) are removed after successful installation to keep free
space for the app build.

The dependency build is disk-bound: the D: volume is small and slow.

## ElegooSlicer application build status

- Configured in `work\ElegooOfficial\build-arm32-v4` with
  `-DELEGOO_WINDOWS_RT=ON`, `-A "ARM,version=10.0.14393.0"`,
  `CMAKE_PREFIX_PATH` pointing at the v4 dependency prefix, and
  `OpenCV_DIR`/`OpenCV_ARCH=ARM`/`OpenCV_RUNTIME=vc17`/`OpenCV_STATIC=ON`.
- Source/build patches needed along the way:
  - Dependency CGAL `GMP\Gmpzf_type.h` and `FPU.h` (ARM/MSVC-safe FPU code and
    mixed `double`/arithmetic comparisons for `Gmpzf` with
    `CGAL_DO_NOT_USE_MPZF`, fixing Boost 1.84/MSVC `C2666` overload ambiguity
    in `Bbox_3_Segment_3_do_intersect.h`); applied to the installed prefix and
    the `dep_CGAL-prefix` source copy.
  - Installed Boost headers repaired after a truncated copy (optional `url`,
    `vmd`, `wave` headers were not copied; not needed by the app).
  - `version.inc` optional switch defaults filled in.
  - `SLIC3R_ENC_CHECK` forced `OFF` under `ELEGOO_WINDOWS_RT`.
  - `src\libslic3r\GCode.hpp` `LayerResult::make_nop_layer_result()` casts
    `coord_t` max to `size_t` so 32-bit ARM `size_t` narrowing compiles.
- Built so far: `glad`, `clipper`, `clipper2`, `glu-libtess`, `admesh`,
  `hidapi`, `imgui`, `imguizmo`, `mcut`, `miniz_static`, `qoi`, `qhullstatic`,
  `semver`, `md4c`, `md4c-html`, `minilzo_static`, `mdns`, `libvgcode`,
  `libslic3r_cgal.lib`.
- Build host has 3.91 GB RAM, so parallel `/MP` compilation caused
  `C1060: compiler is out of heap space` and `C1090` PDB failures; the build is
  run with `MultiProcessorCompilation=false` in the `.vcxproj` files and `/m:1`
  for stability.
- Still pending: remaining `libslic3r` sources, `libslic3r_gui`,
  `ElegooSlicer.dll`, `elegoo-slicer.exe`, install/ZIP packaging.

## Remaining work

1. Finish compiling/linking `libslic3r`, `libslic3r_gui`, `ElegooSlicer.dll`
   and `elegoo-slicer.exe`, fixing any Windows RT compile/link or API issues.
2. Package the ZIP with ARM UCRT/VC143 runtime DLLs and the OCCT `bin\occt`
   DLLs (and `freetype.dll` as configured by the project) and verify the
   executable imports only APIs available on Windows RT 8.1 ARM32.
3. Update this document with final build results and known limitations.
4. On a real jailbroken Surface RT: sideload, verify model import, slicing,
   G-code export and printer profiles. Embedded-browser panels (cloud login,
   online models, WebView-based dialogs), Sentry crash reporting and ELEGOO
   cloud/Agora features are disabled or inert on RT.

## Risks and device notes

- The native 3D viewport requires OpenGL 2.0 or later. Surface RT uses Tegra 3
  graphics; the Windows RT driver must expose a compatible OpenGL context, and
  slicing performance/memory use on the 2 GB device must be measured.
  Windows RT itself does not ship `opengl32.dll` (desktop OpenGL is not part
  of the OS; ARM desktop OpenGL historically required a third-party shim such
  as GLDirect, which only exposes OpenGL 1.1). The build now links against an
  ARM import library for `opengl32.dll`, so the packaged binaries and
  `TKV3d`/wx GL code will import that DLL. A real OpenGL 2.0+ provider (or
  further adaptation of the GUI to Direct3D/a software renderer) must be
  present on the Surface RT for the GUI to start; this is not bundled by this
  repository.
- SDK 10.0.14393 headers expose some Windows 10-only APIs that do not exist on
  Windows RT 8.1; the import table must be checked (and any such runtime use
  guarded) before claiming compatibility.
- No final ElegooSlicer ARM32 executable exists yet, and on-device testing is
  not possible in this build environment.

The app in this repository is ELEGOO's open-source FDM slicer. ELEGOO's resin
printer software is a separate product line; confirm the target printer before
porting profiles or output formats.

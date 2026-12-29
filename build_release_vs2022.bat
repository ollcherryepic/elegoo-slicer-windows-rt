@REM OrcaSlicer build script for Windows
@echo off
set WP=%CD%

@REM Pack deps
if "%1"=="pack" (
    setlocal ENABLEDELAYEDEXPANSION 
    cd %WP%/deps/build
    for /f "tokens=2-4 delims=/ " %%a in ('date /t') do set build_date=%%c%%b%%a
    echo packing deps: ElegooSlicer_dep_win64_!build_date!_vs2022.zip

    %WP%/tools/7z.exe a ElegooSlicer_dep_win64_!build_date!_vs2022.zip ElegooSlicer_dep
    exit /b 0
)

set debug=OFF
set debuginfo=OFF
@REM Default target architecture to the host CPU arch; override with x64/arm64/arm32 arg.
set arch=x64
set windows_rt=OFF
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set arch=ARM64
if /I "%PROCESSOR_ARCHITEW6432%"=="ARM64" set arch=ARM64
if "%1"=="debug" set debug=ON
if "%2"=="debug" set debug=ON
if "%1"=="debuginfo" set debuginfo=ON
if "%2"=="debuginfo" set debuginfo=ON
if /I "%1"=="arm64" set arch=ARM64
if /I "%2"=="arm64" set arch=ARM64
if /I "%1"=="arm32" set arch=ARM
if /I "%2"=="arm32" set arch=ARM
if /I "%1"=="x64" set arch=x64
if /I "%2"=="x64" set arch=x64
if "%debug%"=="ON" (
    set build_type=Debug
    set build_dir=build-dbg
) else (
    if "%debuginfo%"=="ON" (
        set build_type=RelWithDebInfo
        set build_dir=build-dbginfo
    ) else (
        set build_type=Release
        set build_dir=build
    )
)
if "%arch%"=="ARM64" set build_dir=%build_dir%-arm64
if "%arch%"=="ARM" (
    REM Match the dependency tree name so the app's auto-detected DEP_BUILD_DIR
    REM resolves to deps\build-arm32-v4 (the tree used for this ARM32 port).
    set build_dir=%build_dir%-arm32-v4
    set windows_rt=ON
    REM The newest Windows SDK removed ARM32 support; select an SDK that still has ARM libs.
    set cmake_arch_args=-A ARM,version=10.0.14393.0 -DCMAKE_SYSTEM_VERSION=10.0.14393.0 -DCMAKE_POLICY_DEFAULT_CMP0149=NEW
    set WindowsSDKVersion=10.0.14393.0\
) else (
    set cmake_arch_args=-A %arch%
)
echo build type set to %build_type%, arch=%arch%

setlocal DISABLEDELAYEDEXPANSION 
cd deps
mkdir %build_dir%
cd %build_dir%
set "SIG_FLAG="
if defined ORCA_UPDATER_SIG_KEY set "SIG_FLAG=-DORCA_UPDATER_SIG_KEY=%ORCA_UPDATER_SIG_KEY%"

if "%1"=="slicer" (
    GOTO :slicer
)
echo "building deps.."

echo on
REM Set minimum CMake policy to avoid <3.5 errors
set CMAKE_POLICY_VERSION_MINIMUM=3.5
cmake ../ -G "Visual Studio 17 2022" %cmake_arch_args% -DELEGOO_WINDOWS_RT=%windows_rt% -DCMAKE_BUILD_TYPE=%build_type%
cmake --build . --config %build_type% --target deps -- -m
@echo off

if "%1"=="deps" exit /b 0

:slicer
echo "building Orca Slicer..."
cd %WP%
mkdir %build_dir%
cd %build_dir%

echo on
set CMAKE_POLICY_VERSION_MINIMUM=3.5
cmake .. -G "Visual Studio 17 2022" %cmake_arch_args% -DELEGOO_WINDOWS_RT=%windows_rt% -DORCA_TOOLS=ON %SIG_FLAG% -DCMAKE_BUILD_TYPE=%build_type%
cmake --build . --config %build_type% --target ALL_BUILD -- -m
@echo off
cd ..
call scripts/run_gettext.bat
cd %build_dir%
cmake --build . --target install --config %build_type%

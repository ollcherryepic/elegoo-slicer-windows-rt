@echo off
setlocal
call "C:\BuildTools2022\VC\Auxiliary\Build\vcvarsall.bat" x64_arm 10.0.14393.0 >nul 2>&1
if errorlevel 1 (
  echo VCVARS_FAIL
  exit /b 1
)
rem _CL_ also reaches Meson's resource-dependency preprocessor step (rc.py),
rem which invokes cl.exe without the project c_args.
set _CL_=/D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1
set PATH=C:\Python314;C:\Python314\Scripts;C:\Users\ollie\AppData\Roaming\Python\Python314\Scripts;C:\Users\ollie\AppData\Local\Temp\opencode\winflexbison;C:\Strawberry\c\bin;%PATH%
cd /d C:\Users\ollie\AppData\Local\Temp\opencode\mesa-src\build-arm32
ninja -j 2 install
exit /b %ERRORLEVEL%

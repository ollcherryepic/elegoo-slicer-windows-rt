@echo off
setlocal
call "C:\BuildTools2022\VC\Auxiliary\Build\vcvarsall.bat" x64_arm 10.0.14393.0 >nul 2>&1
if errorlevel 1 (
  echo VCVARS_FAIL
  exit /b 1
)
set PATH=C:\Python314;C:\Python314\Scripts;C:\Users\ollie\AppData\Roaming\Python\Python314\Scripts;C:\Users\ollie\AppData\Local\Temp\opencode\winflexbison;C:\Strawberry\c\bin;%PATH%
cd /d C:\Users\ollie\AppData\Local\Temp\opencode\mesa-src
if exist build-arm32 rmdir /s /q build-arm32
python -m mesonbuild.mesonmain setup build-arm32 mesa-26.3.3 ^
  --cross-file meson-arm32.txt ^
  --prefix=C:\Users\ollie\AppData\Local\Temp\opencode\mesa-src\install-arm32 ^
  --default-library=static ^
  -Dbuildtype=release ^
  -Db_ndebug=true ^
  -Db_vscrt=mt ^
  -Dc_args="-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1 -wd4189 -wd4319" ^
  -Dcpp_args="-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1 -wd4189 -wd4319" ^
  -Dllvm=disabled ^
  -Dplatforms=windows ^
  -Dopengl=true ^
  -Degl=disabled ^
  -Dgles1=disabled ^
  -Dgles2=disabled ^
  -Dgallium-drivers=softpipe ^
  -Dvulkan-drivers= ^
  -Dvideo-codecs= ^
  -Dxmlconfig=disabled ^
  -Dtools= ^
  -Dbuild-tests=false ^
  -Dmin-windows-version=8
exit /b %ERRORLEVEL%

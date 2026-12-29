# The tamasmeszaros/c-blosc source archive does not include the contents of
# its git submodules (internal-complibs/*). Blosc still needs the LZ4 codec:
# OpenVDB writes Blosc-compressed grids with BLOSC_LZ4_COMPNAME. Snappy and
# Zstd are disabled in Blosc.cmake, so only LZ4 has to be supplied here.
if (NOT DEFINED LZ4_ZIP)
    message(FATAL_ERROR "LZ4_ZIP was not defined")
endif ()
if (NOT EXISTS "${LZ4_ZIP}")
    get_filename_component(_lz4_dir "${LZ4_ZIP}" DIRECTORY)
    file(MAKE_DIRECTORY "${_lz4_dir}")
    file(DOWNLOAD
        "https://github.com/lz4/lz4/archive/refs/tags/v1.9.1.zip"
        "${LZ4_ZIP}"
        EXPECTED_HASH SHA256=5d36605398d1379bde0444513b6db13d4d8a7819fb72436fa270c19ade5a388c
        STATUS _dl_status)
    list(GET _dl_status 0 _dl_code)
    if (NOT _dl_code EQUAL 0)
        list(GET _dl_status 1 _dl_msg)
        message(FATAL_ERROR "Failed to download LZ4 archive: ${_dl_msg}")
    endif ()
endif ()
if (NOT DEFINED SOURCE_DIR OR NOT EXISTS "${SOURCE_DIR}/internal-complibs")
    message(FATAL_ERROR "Blosc source directory not found: ${SOURCE_DIR}")
endif ()

# file(ARCHIVE_EXTRACT) fails to restore timestamps on this volume, so use
# Windows' bundled bsdtar to unpack the archive.
set(_tar "$ENV{SystemRoot}/System32/tar.exe")
if (NOT EXISTS "${_tar}")
    find_program(_tar NAMES tar)
endif ()
if (NOT _tar)
    message(FATAL_ERROR "tar executable not found")
endif ()

set(_extract_dir "${SOURCE_DIR}/_lz4_extract")
file(REMOVE_RECURSE "${_extract_dir}")
file(MAKE_DIRECTORY "${_extract_dir}")
execute_process(
    COMMAND "${_tar}" -xmf "${LZ4_ZIP}" -C "${_extract_dir}"
    RESULT_VARIABLE _tar_rc)
if (NOT _tar_rc EQUAL 0)
    message(FATAL_ERROR "Failed to extract ${LZ4_ZIP} (tar exit ${_tar_rc})")
endif ()

set(_dest "${SOURCE_DIR}/internal-complibs/lz4-1.9.1")

# tamasmeszaros' internal-complibs/CMakeLists.txt sets include directories on
# Zstd unconditionally, which errors out when DEACTIVATE_ZSTD=ON. Guard them.
set(_complibs_cmake "${SOURCE_DIR}/internal-complibs/CMakeLists.txt")
file(READ "${_complibs_cmake}" _complibs_contents)
if (NOT _complibs_contents MATCHES "if\\(TARGET Zstd\\)")
    string(REPLACE
        "target_include_directories(Zstd INTERFACE $<BUILD_INTERFACE:\${ZSTD_DIR}/common>)\ntarget_include_directories(Zstd_objs PRIVATE $<BUILD_INTERFACE:\${ZSTD_DIR}/common>)"
        "if(TARGET Zstd)\ntarget_include_directories(Zstd INTERFACE $<BUILD_INTERFACE:\${ZSTD_DIR}/common>)\ntarget_include_directories(Zstd_objs PRIVATE $<BUILD_INTERFACE:\${ZSTD_DIR}/common>)\nendif()"
        _complibs_contents "${_complibs_contents}")
    if (NOT _complibs_contents MATCHES "if\\(TARGET Zstd\\)")
        message(FATAL_ERROR "Failed to guard Zstd include directories in ${_complibs_cmake}")
    endif ()
    file(WRITE "${_complibs_cmake}" "${_complibs_contents}")
endif ()

file(MAKE_DIRECTORY "${_dest}")
file(GLOB _lz4_sources
    "${_extract_dir}/lz4-1.9.1/lib/*.c"
    "${_extract_dir}/lz4-1.9.1/lib/*.h")
if (NOT _lz4_sources)
    message(FATAL_ERROR "No LZ4 sources found in ${LZ4_ZIP}")
endif ()
foreach (_f IN LISTS _lz4_sources)
    file(COPY "${_f}" DESTINATION "${_dest}")
endforeach ()

file(REMOVE_RECURSE "${_extract_dir}")
message(STATUS "Prepared internal LZ4 sources in ${_dest}")

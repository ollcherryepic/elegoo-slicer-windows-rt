
set(_context_abi_line "")
set(_context_arch_line "")
if (APPLE AND CMAKE_OSX_ARCHITECTURES)
    if (CMAKE_OSX_ARCHITECTURES MATCHES "x86")
        set(_context_abi_line "-DBOOST_CONTEXT_ABI:STRING=sysv")
    elseif (CMAKE_OSX_ARCHITECTURES MATCHES "arm")
        set (_context_abi_line "-DBOOST_CONTEXT_ABI:STRING=aapcs")
    endif ()
    set(_context_arch_line "-DBOOST_CONTEXT_ARCHITECTURE:STRING=${CMAKE_OSX_ARCHITECTURES}")
endif ()

# Windows ARM: Boost.Context's default fcontext implementation uses architecture
# assembly. The winfib implementation (Windows Fiber API) avoids assembly while
# keeping the Boost::context target that Boost.Asio's stackful coroutines need.
set(_context_impl_line "")
if (MSVC AND ("${DEPS_ARCH}" STREQUAL "arm64" OR "${DEPS_ARCH}" STREQUAL "arm"))
    set(_context_impl_line "-DBOOST_CONTEXT_IMPLEMENTATION:STRING=winfib")
endif ()

set(_options "")
if (MSVC AND DEP_DEBUG)
    set(_options "FORWARD_CONFIG")
endif ()

# Boost 1.84's exception, nowide and URL libraries use C++ exception handlers.
# The ARM32 toolchain may inherit /EHsc- from an outer dependency project, so
# explicitly enable standard C++ unwinding for this dependency.
set(_exception_flags_line "")
if (MSVC AND "${DEPS_ARCH}" STREQUAL "arm")
    set(_exception_flags_line "-DCMAKE_CXX_FLAGS:STRING=/EHsc")
endif ()

orcaslicer_add_cmake_project(Boost
    URL "https://github.com/boostorg/boost/releases/download/boost-1.84.0/boost-1.84.0.tar.gz"
    URL_HASH SHA256=4d27e9efed0f6f152dc28db6430b9d3dfb40c0345da7342eaa5a987dde57bd95
    LIST_SEPARATOR |
    CMAKE_ARGS
        # Restrict the modular Boost build to the libraries (and their
        # auto-scanned dependencies) actually used by ElegooSlicer. Building all
        # 150+ Boost libraries wastes gigabytes of disk and hours of ARM32 build
        # time on the Surface RT port.
        -DBOOST_INCLUDE_LIBRARIES:STRING=system|filesystem|thread|log|log_setup|locale|regex|chrono|atomic|date_time|iostreams|program_options|nowide|asio|beast|dll|process|property_tree|random|timer|uuid|container|context|geometry|polygon|multiprecision|math|spirit|phoenix|fusion|bimap|algorithm|any|assign|bind|cast|config|current_function|enable_shared_from_this|endian|foreach|format|functional|generator_iterator|iterator|lexical_cast|multi_array|next_prior|optional|pool|predef|preprocessor|range|rational|shared_ptr|static_assert|typeof|variant|version
        -DBOOST_EXCLUDE_LIBRARIES:STRING=contract|fiber|numpy|stacktrace|wave|test
        -DBOOST_LOCALE_ENABLE_ICU:BOOL=OFF # do not link to libicu, breaks compatibility between distros
        -DBUILD_TESTING:BOOL=OFF
        -DBOOST_IOSTREAMS_ENABLE_BZIP2:BOOL=OFF # avoid libbz2 soname differences in AppImage builds
        -DBOOST_IOSTREAMS_ENABLE_ZSTD:BOOL=OFF
        "${_context_abi_line}"
        "${_context_arch_line}"
        "${_context_impl_line}"
        "${_exception_flags_line}"
)

set(DEP_Boost_DEPENDS ZLIB)

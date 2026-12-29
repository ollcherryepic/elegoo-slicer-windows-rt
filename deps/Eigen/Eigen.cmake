set(_eigen_extra_flags "")
if (MSVC)
    set(_eigen_extra_flags "-DCMAKE_CXX_FLAGS:STRING=/bigobj")
endif ()

orcaslicer_add_cmake_project(Eigen
    URL https://gitlab.com/libeigen/eigen/-/archive/5.0.1/eigen-5.0.1.zip
    URL_HASH SHA256=0dbb1f9e3aaad66f352c03227d8c983f6f0b49e0b07e71a7300f4abcc01aee12
    CMAKE_ARGS
        "${_eigen_extra_flags}"
        # Eigen 5 builds its test suite, demos, docs and reference BLAS/LAPACK
        # implementations by default (thousands of targets). ElegooSlicer only
        # consumes the header-only Eigen library and its CMake package.
        -DBUILD_TESTING:BOOL=OFF
        -DEIGEN_BUILD_TESTING:BOOL=OFF
        -DEIGEN_BUILD_BLAS:BOOL=OFF
        -DEIGEN_BUILD_LAPACK:BOOL=OFF
        -DEIGEN_BUILD_DOC:BOOL=OFF
        -DEIGEN_BUILD_DEMOS:BOOL=OFF
        -DEIGEN_BUILD_BTL:BOOL=OFF
        -DEIGEN_BUILD_SPBENCH:BOOL=OFF
        -DEIGEN_BUILD_PKGCONFIG:BOOL=OFF
    DEPENDS dep_Boost dep_GMP dep_MPFR
)

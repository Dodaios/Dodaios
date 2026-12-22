cmake_minimum_required(VERSION 3.20)
project(CanopyChecks LANGUAGES CXX)
enable_testing()

set(STUDIO "${CMAKE_CURRENT_LIST_DIR}/../..")
foreach(check IN ITEMS desk_motion typist shop_motion print_path estuary kestrel flight)
    add_executable(${check} "${STUDIO}/Tests/${check}.cpp")
    target_compile_features(${check} PRIVATE cxx_std_20)
    # These standalone tests use assert for the mechanical invariants.
    if(MSVC)
        target_compile_options(${check} PRIVATE /UNDEBUG /utf-8)
    else()
        target_compile_options(${check} PRIVATE -UNDEBUG)
    endif()
    add_test(NAME ${check} COMMAND ${check})
endforeach()

target_sources(print_path PRIVATE
    "${STUDIO}/Source/Canopy/PrintPath.cpp"
    "${STUDIO}/Source/Canopy/PrintContours.cpp"
)

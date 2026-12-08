# omniprobe-sim-import: GPU-free importer of simulator results (docs/sim-import.md).
find_package(nlohmann_json 3 CONFIG QUIET)
if(NOT nlohmann_json_FOUND)
    message(STATUS "nlohmann_json not found: omniprobe-sim-import not built (Ubuntu: nlohmann-json3-dev)")
    return()
endif()

add_executable(omniprobe-sim-import main.cc reader.cc attribute.cc report.cc)
target_include_directories(omniprobe-sim-import PRIVATE
    ${CMAKE_SOURCE_DIR}/external/kerneldb
    ${CMAKE_SOURCE_DIR}/external/kerneldb/include
    ${ROCM_ROOT_DIR}/include
    ${HSA_RUNTIME_INC_PATH}
    ${LIBDWARF_INCLUDE_DIR})
target_link_libraries(omniprobe-sim-import PRIVATE kernelDB64 nlohmann_json::nlohmann_json)
set_property(TARGET omniprobe-sim-import APPEND PROPERTY INSTALL_RPATH "$ORIGIN/../lib")
install(TARGETS omniprobe-sim-import RUNTIME DESTINATION omniprobe/bin)

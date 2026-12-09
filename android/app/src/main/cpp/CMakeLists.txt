cmake_minimum_required(VERSION 3.22.1)
project(camdot_tools_native)

add_library(camdot_tools_native SHARED camdot_native.cpp)

find_library(log-lib log)
target_link_libraries(camdot_tools_native ${log-lib})
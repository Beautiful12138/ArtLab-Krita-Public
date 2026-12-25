# SPDX-License-Identifier: GPL-2.0-or-later
# Loaded by the ArtLab build via CMAKE_PROJECT_krita_INCLUDE. Defer until all
# Krita targets exist. Compiling the original tree directly remains independent.
include_guard(GLOBAL)

function(artlab_sources target)
    foreach(relative IN LISTS ARGN)
        set(file "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/${relative}")
        target_sources(${target} PRIVATE "${file}")
        set_property(SOURCE "${file}" TARGET_DIRECTORY ${target} APPEND PROPERTY
            INCLUDE_DIRECTORIES "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
    endforeach()
endfunction()

function(artlab_hook target relative)
    if(NOT TARGET "${target}")
        message(FATAL_ERROR "Missing Krita target ${target} for ${relative}")
    endif()
    set(original "${CMAKE_SOURCE_DIR}/${relative}")
    set(generated "${CMAKE_BINARY_DIR}/artlab/${relative}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${original}")

    get_target_property(folder ${target} SOURCE_DIR)
    get_target_property(sources ${target} SOURCES)
    file(RELATIVE_PATH local "${folder}" "${original}")
    if(local IN_LIST sources)
        set(input "${local}")
    elseif(original IN_LIST sources)
        set(input "${original}")
    else()
        message(FATAL_ERROR "Krita no longer builds ${relative} in target ${target}")
    endif()
    list(FIND sources "${input}" index)
    list(REMOVE_AT sources ${index})
    list(INSERT sources ${index} "${generated}")
    set_property(TARGET ${target} PROPERTY SOURCES "${sources}")

    # Preserve source-specific settings (notably private Qt headers for
    # KisScreenColorSampler) without adding paths to the whole UI library.
    get_filename_component(directory "${original}" DIRECTORY)
    foreach(prop IN ITEMS INCLUDE_DIRECTORIES COMPILE_DEFINITIONS COMPILE_OPTIONS COMPILE_FLAGS
                          SKIP_AUTOMOC SKIP_PRECOMPILE_HEADERS)
        get_source_file_property(value "${original}" TARGET_DIRECTORY ${target} ${prop})
        if(NOT value STREQUAL "NOTFOUND")
            set_property(SOURCE "${generated}" TARGET_DIRECTORY ${target} PROPERTY ${prop} "${value}")
        endif()
    endforeach()
    set_property(SOURCE "${generated}" TARGET_DIRECTORY ${target} APPEND PROPERTY
        INCLUDE_DIRECTORIES "${directory}" "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")

    # AUTOMOC usually infers sibling headers from the .cpp location.
    get_filename_component(stem "${original}" NAME_WE)
    foreach(header IN ITEMS "${directory}/${stem}.h" "${directory}/${stem}_p.h")
        if(EXISTS "${header}")
            target_sources(${target} PRIVATE "${header}")
        endif()
    endforeach()
endfunction()

function(artlab_integrate)
    if(NOT WIN32 OR NOT QT_MAJOR_VERSION STREQUAL "6")
        message(FATAL_ERROR "ArtLab requires the Windows Qt 6 build")
    endif()
    set(native "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
    set(driver "${native}/../../../tools/native/scripts/native_overlay.py")
    file(GLOB patches CONFIGURE_DEPENDS "${native}/hooks/*.patch")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${driver}" ${patches})
    execute_process(
        COMMAND "${Python_EXECUTABLE}" -B "${driver}" --output "${CMAKE_BINARY_DIR}/artlab"
        OUTPUT_VARIABLE mapping OUTPUT_STRIP_TRAILING_WHITESPACE
        COMMAND_ERROR_IS_FATAL ANY)
    string(REPLACE "\n" ";" mapping "${mapping}")
    foreach(entry IN LISTS mapping)
        if(NOT entry MATCHES "^([A-Za-z0-9_]+)[|](.+)$")
            message(FATAL_ERROR "Invalid ArtLab build input: ${entry}")
        endif()
        artlab_hook("${CMAKE_MATCH_1}" "${CMAKE_MATCH_2}")
    endforeach()

    artlab_sources(krita app/KisAgentStartup.cpp app/KisAgentApplication.cpp)
    target_link_libraries(krita PRIVATE shell32)
    if(TARGET Qt6::Quick)
        target_link_libraries(krita PRIVATE Qt6::Quick)
        target_compile_definitions(krita PRIVATE KRITA_AGENT_QT_QUICK)
    endif()
    artlab_sources(kritaimage engine/KisAgentStrokeSeeds.cpp engine/KisAgentTileChanges.cpp)
    artlab_sources(kritaui
        service/KisAgentMode.cpp
        service/KisAgentUi.cpp
        service/KisAgentPreviewWindow.cpp
        service/KisAgentTransport.cpp
        service/KisAgentService.cpp
        service/KisAgentForeground.cpp
        service/KisAgentForegroundProjects.cpp
        service/KisAgentForegroundHistory.cpp
        service/KisAgentViewing.cpp
        service/KisAgentWatch.cpp
        service/KisAgentWatchCanvas.cpp
        service/KisAgentWatchDock.cpp
        service/KisAgentWatchStats.cpp
        service/KisAgentWatchReference.cpp
        service/KisAgentWatchFrames.cpp
        service/KisAgentWatchLayers.cpp
        service/KisAgentRecording.cpp
        service/KisAgentTileHistory.cpp
        service/KisAgentTileReader.cpp
        service/KisAgentHistoryRestore.cpp
        service/KisAgentTileStore.cpp
        service/KisAgentObservation.cpp
        service/KisAgentStudy.cpp
        service/KisAgentStudyViews.cpp
        service/KisAgentObserver.cpp
        service/KisAgentInput.cpp
        service/KisAgentProject.cpp
        service/KisAgentBrushResources.cpp
        service/KisAgentBrush.cpp
        service/KisAgentLayers.cpp
        service/KisAgentClipping.cpp
        service/KisAgentTransform.cpp
        service/KisAgentFilters.cpp
        service/KisAgentSelection.cpp
        service/KisAgentMask.cpp
        service/KisAgentTruePixel.cpp
        service/KisAgentPixelStorage.cpp
        service/KisAgentDocuments.cpp
        service/KisAgentValidation.cpp)
    target_link_libraries(kritaui PRIVATE gdi32 user32 Qt6::Sql ZLIB::ZLIB)
    list(LENGTH mapping count)
    message(STATUS "ArtLab native integration: ${count} patched build inputs")
endfunction()

cmake_language(DEFER CALL artlab_integrate)

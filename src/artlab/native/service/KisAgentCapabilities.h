// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QJsonObject>

namespace KisAgent {
// Report capabilities of the running binary independently of client tooling.
// Individual documents can impose further constraints (notably history).
inline QJsonObject nativeCapabilities(bool foreground)
{
    return {{"tile_history_version", 7}, {"history_continuation", true}, {"brush_resources", true},
            {"study", true}, {"filter_mask", true},
            {"mask_paint", true}, {"canvas_proof", true}, {"stroke_dynamics", true}, {"local_warp", true},
            {"selection_alpha", true}, {"lasso", true}, {"study_layers", true}, {"study_overrides", true},
            {"guarded_operations", !foreground},
            {"canvas_focus", true}, {"layer_contribution", true}, {"stroke_feedback", true},
            {"foreground_binding", foreground}, {"foreground_projects", foreground},
            {"foreground_recovery", foreground}, {"guarded_strokes", !foreground},
            {"history_marks", true}, {"canvas_notes", foreground},
            {"history_open", !foreground}, {"true_pixel", !foreground},
            {"recording", !foreground}};
}
}

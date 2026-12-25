// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "kritaimage_export.h"
#include <QtGlobal>

// Only the serialized offscreen input service sets these scopes. Workers
// finish before a scope changes. Ordinary paint engines use their native RNG.
namespace KisAgentStrokeSeeds {
KRITAIMAGE_EXPORT void capture();
KRITAIMAGE_EXPORT void use(quint32 dab, quint32 stroke);
KRITAIMAGE_EXPORT void clear();
KRITAIMAGE_EXPORT quint32 dab();
KRITAIMAGE_EXPORT quint32 stroke();
KRITAIMAGE_EXPORT bool ordered();
quint32 nextDabSeed();
quint32 nextPerStrokeSeed();
KRITAIMAGE_EXPORT quint32 seedForDab(quint32 sequence);
}

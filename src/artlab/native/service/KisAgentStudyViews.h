// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QImage>
#include <QJsonArray>
#include <QJsonObject>
#include <QRect>
#include "kis_types.h"

namespace KisAgent {
// Input images cover the same canvas area and use straight RGBA8.
void studyDifference(QImage &image, const QImage &before, const QPoint &offset);
void validateStudyOverrides(KisImageSP image, const QJsonArray &views, bool pixelMode);
QImage renderStudyOverrides(KisImageSP image, const QJsonArray &overrides, const QRect &area,
                            const QImage &current, const QPoint &offset);
QJsonObject renderStudyViews(KisImageSP image, const QImage &current, const QImage &before, const QRect &area,
                             const QRect &changed, const QJsonObject &p);
}

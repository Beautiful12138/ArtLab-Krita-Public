// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <kritaui_export.h>
#include <QPointF>
#include <QString>
#include "input/KisExtendedModifiersMapperPluginInterface.h"

namespace KisAgentMode {
struct InputState {
    QPointF globalCursor {48, 48};
    Qt::KeyboardModifiers modifiers {};
    QVector<Qt::Key> keys;
};
KRITAUI_EXPORT void enable(const QString &instance);
KRITAUI_EXPORT const QString &instance();
bool enabled();
InputState *&input();
void resetInput();
QPoint cursorPos();
}

class KisAgentModifiersPlugin final : public KisExtendedModifiersMapperPluginInterface
{
public:
    ExtendedModifiers queryExtendedModifiers() override;
};

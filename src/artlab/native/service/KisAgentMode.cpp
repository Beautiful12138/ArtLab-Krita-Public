// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentMode.h"
#include <QCursor>

namespace {
QString instanceName;
KisAgentMode::InputState initialInput;
KisAgentMode::InputState *current = &initialInput;
}
void KisAgentMode::enable(const QString &instance) { instanceName = instance; }
const QString &KisAgentMode::instance() { return instanceName; }
bool KisAgentMode::enabled() { return !instanceName.isEmpty(); }
KisAgentMode::InputState *&KisAgentMode::input() { return current; }

void KisAgentMode::resetInput() { current = &initialInput; }

QPoint KisAgentMode::cursorPos()
{
    return enabled() ? current->globalCursor.toPoint() : QCursor::pos();
}

KisExtendedModifiersMapperPluginInterface::ExtendedModifiers KisAgentModifiersPlugin::queryExtendedModifiers()
{
    return KisAgentMode::input()->keys;
}

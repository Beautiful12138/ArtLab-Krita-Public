// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentForegroundHistory.h"
#include "KisAgentWorkspace.h"
#include "KisDocument.h"
#include "kis_image.h"
#include <QScopeGuard>

namespace KisAgent {
void ForegroundHistory::bind(KisDocument *document)
{
    reset();
    m_document = document;
    m_image = document->image().data();
    m_changes = std::make_shared<std::atomic<quint64>>(0);
    auto *history = document->undoStack();
    // A stroke may push on a worker. Delayed callbacks after disconnect can
    // only increment the old binding's counter, never touch the view or us.
    m_connection = QObject::connect(history, &KUndo2QStack::indexChanged, history,
        [changes = m_changes](int) { ++*changes; }, Qt::DirectConnection);
}

void ForegroundHistory::reset()
{
    QObject::disconnect(m_connection);
    m_changes.reset();
    m_document.clear();
    m_image.clear();
    m_owned.clear();
    m_seen = 0;
    m_index = m_count = 0;
    m_previous = m_next = nullptr;
    m_pending = false;
}

KUndo2Stack *ForegroundHistory::stack() const
{
    return m_document && m_image && m_document->image().data() == m_image.data()
        ? m_document->undoStack() : nullptr;
}

bool ForegroundHistory::unchanged(const KUndo2Stack *history) const
{
    // An external undo followed by redo can restore both index and identity.
    // Conversely purgeRedoState() changes count without emitting indexChanged.
    return m_changes->load() == m_seen && history->index() == m_index && history->count() == m_count
        && history->command(m_index - 1) == m_previous && history->command(m_index) == m_next;
}

void ForegroundHistory::remember(const KUndo2Stack *history)
{
    m_seen = m_changes->load();
    m_index = history->index();
    m_count = history->count();
    m_previous = history->command(m_index - 1);
    m_next = history->command(m_index);
}

void ForegroundHistory::begin()
{
    auto *history = stack();
    require(history && (!history->count() || history->canUndo() || history->canRedo()),
            -32004, "Foreground document changed or history is busy");
    if (!unchanged(history)) m_owned.clear();
    remember(history);
    m_pending = true;
}

void ForegroundHistory::commit()
{
    if (!m_pending) return;
    m_pending = false;
    auto *history = stack();
    if (!history) {
        m_owned.clear();
        return;
    }
    if (unchanged(history)) return; // e.g. selecting the current layer

    // A push drops the redo branch first. At the undo limit it also evicts
    // the oldest entry, so the final index can be unchanged.
    const bool full = history->undoLimit() > 0 && m_index == history->undoLimit();
    const int expected = full ? m_index : m_index + 1;
    const auto *top = history->command(expected - 1);
    if (m_changes->load() != m_seen + 1 || history->index() != expected || history->count() != expected
        || !history->canUndo() || !top || top == m_previous || top == m_next
        || top->id() != -1 || top->timedId() != -1 || top->isMerged()
        || (expected > 1 && history->command(expected - 2) != m_previous)) {
        // The write succeeded. Never encourage a retry of an ambiguous edit.
        m_owned.clear();
        return;
    }

    if (!m_owned.isEmpty()) {
        m_owned.resize(m_owned.size() - (m_count - m_index));
        if (m_owned.size() == expected) m_owned.removeFirst();
    }
    m_owned.append(top);
    remember(history);
}

QJsonObject ForegroundHistory::step(bool backwards)
{
    auto *history = stack();
    require(history && !m_owned.isEmpty(), -32004, "No history owned by this foreground binding");
    const int first = m_count - int(m_owned.size());
    const int pos = backwards ? m_index - 1 : m_index;
    require(pos >= first && pos < m_count, -32004, "The requested history step is outside this foreground binding");

    KisImageSP image = m_document->image();
    require(!image->locked() && image->tryBarrierLock(), -32004, "Canvas is busy");
    const auto unlock = qScopeGuard([&] { image->unlock(); });
    const auto *command = history->command(pos);
    if (!unchanged(history) || !command || command != m_owned.at(pos - first) || command->isMerged()) {
        m_owned.clear();
        throw Error{-32004, "Foreground history changed outside this binding"};
    }
    require(backwards ? history->canUndo() : history->canRedo(), -32004, "Foreground history is busy");

    // Same barrier and stack operation as KisDocument::UndoStack, without
    // asking the artist's tool to undo an unfinished stroke or queue a job.
    m_pending = false;
    const auto changes = m_changes;
    if (backwards) history->KUndo2QStack::undo();
    else history->KUndo2QStack::redo();

    if (m_changes != changes || history != stack() || changes->load() != m_seen + 1
        || history->index() != m_index + (backwards ? -1 : 1) || history->count() != m_count
        || history->command(pos) != command) {
        m_owned.clear();
        throw Error{-32004, "Foreground history did not move by one verified step"};
    }
    remember(history);
    return {{"ok", true}, {backwards ? "undone" : "redone", 1},
            {"can_undo", m_index > first}, {"can_redo", m_index < m_count}};
}
}

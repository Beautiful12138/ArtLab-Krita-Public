// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QJsonObject>
#include <QList>
#include <QObject>
#include <QPointer>
#include <atomic>
#include <memory>

class KisDocument;
class KisImage;
class KUndo2Command;
class KUndo2Stack;

namespace KisAgent {
// GUI-thread state for one foreground binding. Only the change counter is
// shared with stroke workers. Command pointers are non-owning identity tokens.
class ForegroundHistory
{
    Q_DISABLE_COPY_MOVE(ForegroundHistory)
public:
    ForegroundHistory() = default;
    ~ForegroundHistory() { reset(); }
    void bind(KisDocument *document);
    void reset();
    quint64 changeSerial() const { return m_changes ? m_changes->load() : 0; }
    void begin();
    void commit();
    QJsonObject step(bool backwards);

private:
    KUndo2Stack *stack() const;
    bool unchanged(const KUndo2Stack *stack) const;
    void remember(const KUndo2Stack *stack);

    QPointer<KisDocument> m_document;
    QPointer<KisImage> m_image;
    QMetaObject::Connection m_connection;
    std::shared_ptr<std::atomic<quint64>> m_changes;
    quint64 m_seen = 0;
    int m_index = 0;
    int m_count = 0;
    const KUndo2Command *m_previous = nullptr;
    const KUndo2Command *m_next = nullptr;
    bool m_pending = false;
    // A contiguous suffix of the native stack, including any owned redo tail.
    QList<const KUndo2Command *> m_owned;
};
}

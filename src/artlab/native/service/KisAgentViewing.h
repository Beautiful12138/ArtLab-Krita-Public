// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QPoint>
#include <QPointer>
#include <QJsonArray>
#include <QRect>
#include <QSet>

class KisDocument;
class KisView;
class QEvent;
class QLineEdit;

namespace KisAgent {
class NoteOverlay;
class WatchWindow;
// Input policy for the document being painted. No global shortcut remapping.
class ViewingInput
{
public:
    enum Decision { Pass, Block, Stop, NotesChanged };
    Decision filter(QObject *receiver, QEvent *event, KisDocument *document, qint64 revision);
    bool consumeKeyTail(QObject *receiver, QEvent *event);
    void reset();
    void clearNotes();
    void toggleNotes(KisView *view);
    bool annotating() const;
    QJsonArray notes() const { return m_notes; }
    bool acknowledge(const QString &id);
    void setWatch(WatchWindow *watch);

private:
    void cancelDraft();
    void finishBox(qint64 revision);
    QPointer<NoteOverlay> m_overlay;
    QPointer<WatchWindow> m_watch;
    QPointer<QWidget> m_keyWindow;
    QSet<int> m_held;
    QPointer<QLineEdit> m_editor;
    QJsonArray m_notes;
    qint64 m_revision = 0;
    QPointer<KisView> m_drag;
    QPoint m_position;
    bool m_space = false;
};
}

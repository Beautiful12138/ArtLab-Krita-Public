// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentWatchCanvas.h"
#include <QPointer>
#include <QHash>
#include <QJsonObject>
#include <QWidget>
#include <functional>

class KisView;
class QLabel;
class QToolButton;
class QKeyEvent;
class QTimer;

namespace KisAgent {
class WatchFrames;
class WatchLayers;
class WatchStats;
class WatchDock;
class WatchReference;

enum class WatchState { Waiting, Local, Connected, Painting, Stopping, Finished };

// The desktop survives the drawing grant, never its original view.
class WatchWindow final : public QWidget
{
public:
    explicit WatchWindow(QWidget *parent, KisView *view);
    void refresh(qint64 revision);
    void record(const QJsonObject &params, const QJsonObject &result, qint64 revision);
    void setStatus(WatchState state, bool annotating = false, int noteCount = 0);
    void dismiss(bool restoreFocus);
    void key(QKeyEvent *event);
    void outsidePress(QWidget *target);
    WatchCanvas *canvas() const { return m_canvas; }
    KisView *view() const;
    std::function<void()> pause, notes, edit;
    std::function<bool()> busy;
protected:
    bool eventFilter(QObject *watched, QEvent *event) override;
    void resizeEvent(QResizeEvent *) override;
    void paintEvent(QPaintEvent *) override;
    void dragEnterEvent(QDragEnterEvent *event) override;
    void dropEvent(QDropEvent *event) override;
private:
    enum Source { None, Reference, Previous, Snapshot, Away };
    void placeControls();
    void requestFrame();
    void hint(const QString &text);
    void showChoices(bool compare);
    void closePopup();
    void showStats();
    void updateFooter();
    void compare(Source source);
    void effects();
    void setPure(bool pure);
    void captureSnapshot();
    bool connected() const;
    QPointer<KisView> m_view;
    QPointer<QWidget> m_focus, m_popup;
    WatchCanvas *m_canvas;
    WatchLayers *m_layers;
    WatchFrames *m_frames;
    WatchStats *m_stats;
    WatchDock *m_dock;
    WatchReference *m_reader, *m_oldReader;
    QToolButton *m_expand, *m_stop, *m_note, *m_compare, *m_options, *m_summary, *m_snapshotButton;
    QWidget *m_grip;
    QLabel *m_hint, *m_size;
    QTimer *m_hintTimer;
    qint64 m_revision = -1;
    qint64 m_tipRevision = -1;
    WatchState m_state = WatchState::Waiting;
    bool m_stopping = false, m_folded = false, m_pure = false, m_deep = false, m_annotating = false;
    bool m_sideBySide = false, m_tip = false, m_last = false, m_heat = false;
    int m_width = 0, m_dragWidth = 0, m_dragStart = 0;
    int m_peekKey = 0;
    Source m_source = None;
    QString m_title, m_path;
    QImage m_reference, m_previous, m_old, m_snapshot, m_away;
    QHash<QString, QString> m_names;
};
}

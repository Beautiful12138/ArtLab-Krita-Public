// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QImage>
#include <QWidget>
#include <functional>
#include <memory>

namespace KisAgent {
class WatchLayers;
class WatchStats;

class WatchDock final : public QWidget
{
public:
    explicit WatchDock(QWidget *parent, WatchLayers *layers, WatchStats *stats);
    ~WatchDock() override;

    void setFrame(const QImage &image, QSize sourceSize);
    void setTip(QPointF tip);
    void hoverAt(QPointF point);
    void focusAt(QPointF point);
    void locateLayer(const QString &uuid);
    void setShowTip(bool value);
    void setDeep(bool deep);
    void setSuspended(bool value);

    std::function<QPointF(const QString &uuid)> layerFocus;
    std::function<void()> revealRequested;

protected:
    void resizeEvent(QResizeEvent *) override;
    void moveEvent(QMoveEvent *) override;
    void showEvent(QShowEvent *) override;
    void hideEvent(QHideEvent *) override;
    bool eventFilter(QObject *, QEvent *) override;

private:
    struct Private;
    std::unique_ptr<Private> d;
};
}

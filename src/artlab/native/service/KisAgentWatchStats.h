// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QColor>
#include <QImage>
#include <QJsonObject>
#include <QWidget>
#include <functional>
#include <memory>

namespace KisAgent {
class WatchStats final : public QWidget
{
public:
    explicit WatchStats(QWidget *parent);
    ~WatchStats() override;
    void record(const QJsonObject &params, const QJsonObject &result, const QString &layerName);
    void setRunning(bool running);
    qint64 strokeCount() const;
    QString elapsed() const;
    QPointF tip() const;
    qreal brushSize() const;
    QColor brushColor() const;
    QRectF lastArea() const;
    QImage heatMap(QSize imageSize) const;
    QPointF layerFocus(const QString &uuid) const;

    void setCollapsed(bool collapsed);
    QWidget *createPopup(QWidget *parent);
    std::function<void()> toggleCollapse, showStats, toggleHeat;
    std::function<void(const QString &)> locateLayer;
    std::function<bool()> heatEnabled;

protected:
    void paintEvent(QPaintEvent *) override;
    void resizeEvent(QResizeEvent *) override;

private:
    class Details;
    struct Private;
    std::unique_ptr<Private> d;
    void arrange();
};
}

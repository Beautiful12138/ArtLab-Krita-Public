// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QHash>
#include <QImage>
#include <QJsonArray>
#include <QWidget>
#include <functional>
#include <memory>

namespace KisAgent {

class WatchLayers final : public QWidget
{
public:
    explicit WatchLayers(QWidget *parent);
    ~WatchLayers() override;

    // Programmatic updates are silent. Only the viewer's actions invoke callbacks.
    void setLayers(const QJsonArray &layers);
    void setPaintingLayer(const QString &uuid);
    void setThumbnail(const QString &uuid, const QImage &image);
    void setCollapsed(bool collapsed);
    bool locate(const QString &uuid = {});
    void clearOverrides();
    QHash<QString, bool> overrides() const;

    std::function<void()> visibilityChanged;
    std::function<void()> collapseRequested;
    std::function<void()> followRequested;
    std::function<bool(const QString &)> focusRequested;

protected:
    void paintEvent(QPaintEvent *) override;
    void resizeEvent(QResizeEvent *) override;

private:
    struct Private;
    std::unique_ptr<Private> d;
};

}

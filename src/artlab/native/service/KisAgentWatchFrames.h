// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QHash>
#include <QImage>
#include <QObject>
#include <QString>
#include <functional>
#include <memory>

class KisView;

namespace KisAgent {
// One GUI-thread producer per watched view. No dependency on the history writer.
class WatchFrames final : public QObject
{
public:
    explicit WatchFrames(QObject *parent);
    ~WatchFrames() override;
    void request(KisView *view, qint64 revision, const QHash<QString, bool> &overrides);
    void stop();

    std::function<bool()> busy;
    std::function<void(const QImage &, qint64, const QString &)> ready;
    std::function<void(const QString &uuid, const QImage &)> thumbnail;

private:
    struct State;
    std::unique_ptr<State> d;
    void schedule(int delay);
    void tick();
    void send(const QImage &frame, qint64 revision, const QString &warning = {});
    void readThumbnail();
};
}

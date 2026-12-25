// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchFrames.h"
#include "KisAgentWorkspace.h"
#include "KisView.h"
#include "kis_image.h"
#include "kis_node.h"
#include "kis_paint_layer.h"
#include "kis_paint_device.h"
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QPointer>
#include <QScopeGuard>
#include <QSet>
#include <QTimer>
#include <QUuid>
#include <utility>

namespace KisAgent {
// Shares the native study-view limits (static nodes, no styles, graph budget).
void checkWatchGraph(KisImageSP image);

namespace {
constexpr int pollMs = 16;
constexpr int ordinaryMs = 50;
constexpr int overrideMs = 140;

QImage projection(KisImageSP image)
{
    const auto device = image->projection();
    if (!device) return {};
    // convertToQImage allocates a contiguous w*h*pixelSize buffer. Do not
    // pass an unbounded foreground document to the full-resolution path.
    const auto bounds = image->bounds();
    const auto pixels = qint64(bounds.width()) * bounds.height();
    if (pixels > (64LL << 20) || pixels * device->pixelSize() > (512LL << 20)) {
        const auto size = bounds.size().scaled(2560, 2560, Qt::KeepAspectRatio).expandedTo(QSize(1, 1));
        auto thumb = device->createThumbnailDevice(size.width(), size.height(), bounds);
        return thumb ? thumb->convertToQImage(nullptr, QRect(QPoint(), size)).convertToFormat(QImage::Format_ARGB32)
                     : QImage();
    }
    return device->convertToQImage(nullptr, image->bounds()).convertToFormat(QImage::Format_ARGB32);
}

// KisImage's destructor waits for scheduled jobs. On takeover leave only
// the detached graph alive, with no reference to the controller or view.
void releaseWhenIdle(KisImageSP copy)
{
    if (!copy || copy->isIdle()) return;
    auto *keeper = new QTimer(QCoreApplication::instance());
    QObject::connect(keeper, &QTimer::timeout, keeper, [keeper, copy]() mutable {
        if (copy->isIdle()) {
            keeper->stop();
            keeper->deleteLater();
        }
    });
    keeper->start(30);
}
}

struct WatchFrames::State {
    QPointer<KisView> view;
    QPointer<KisImage> image;
    QTimer timer;
    QElapsedTimer lastRead;
    QHash<QString, bool> visibility;
    qint64 revision = -1;
    quint64 generation = 0;
    bool pending = false;
    bool thumbsPending = false;
    bool prune = false;
    qsizetype cursor = 0;
    struct Stamp {
        QPointer<KisNode> node;
        int sequence;
    };
    QHash<QString, Stamp> thumbnails;

    // At most one detached graph can be refreshing. A newer request replaces
    // just the desired state above, never the in-flight image.
    KisImageSP copy;
    QImage baseline;
    qint64 copyRevision = -1;
    quint64 copyGeneration = 0;
    bool validating = false;
};

WatchFrames::WatchFrames(QObject *parent)
    : QObject(parent), d(std::make_unique<State>())
{
    d->timer.setSingleShot(true);
    connect(&d->timer, &QTimer::timeout, this, &WatchFrames::tick);
}

WatchFrames::~WatchFrames()
{
    stop();
}

void WatchFrames::stop()
{
    d->timer.stop();
    ++d->generation;
    d->view.clear();
    d->image.clear();
    d->revision = -1;
    d->pending = d->thumbsPending = false;
    d->thumbnails.clear();
    d->visibility.clear();
    d->baseline = {};
    d->lastRead.invalidate();
    releaseWhenIdle(d->copy);
    d->copy.clear();
}

void WatchFrames::schedule(int delay)
{
    if (!d->timer.isActive()) d->timer.start(delay);
}

void WatchFrames::request(KisView *view, qint64 revision, const QHash<QString, bool> &overrides)
{
    if (!view || !view->image()) {
        stop();
        return;
    }
    if (d->view.data() != view || d->image.data() != view->image().data()) {
        stop();
        d->view = view;
        d->image = view->image().data();
    }
    if (revision < d->revision) return;
    if (d->visibility != overrides) {
        ++d->generation;
        d->visibility = overrides;
        d->lastRead.invalidate();
    } else if (d->revision == revision) {
        return;
    }
    d->revision = revision;
    d->pending = d->thumbsPending = d->prune = true;
    schedule(0);
}

void WatchFrames::send(const QImage &frame, qint64 revision, const QString &warning)
{
    if (d->pending || d->thumbsPending) schedule(pollMs);
    const auto deliver = ready;
    if (deliver) deliver(frame, revision, warning);
}

void WatchFrames::tick()
{
    if (!d->view || !d->image) {
        stop();
        return;
    }
    // Nested GUI event loops may run during a stroke. In particular, even an
    // idle image there would not necessarily correspond to the requested step.
    if (busy && busy()) {
        schedule(pollMs);
        return;
    }
    if (d->view->image().data() != d->image.data()) {
        stop();
        return;
    }
    bool failed = false;
    try {
        if (d->copy && d->copy->isIdle()) {
            if (d->copyGeneration != d->generation) {
                d->copy.clear();
                d->baseline = {};
            } else {
                const auto rendered = projection(d->copy);
                require(!rendered.isNull(), -32003, "Watch projection unavailable");
                if (!d->validating) {
                    d->copy.clear();
                    d->baseline = {};
                    // Accept completed frames of the same visibility generation
                    // while more strokes arrive. Always follow with the latest.
                    return send(rendered, d->copyRevision);
                }
                require(rendered == d->baseline, -32003, "Watch projection differs");
                for (auto it = d->visibility.cbegin(); it != d->visibility.cend(); ++it) {
                    auto layer = foregroundLayer(d->copy, it.key());
                    layer->setVisible(it.value(), true);
                }
                d->validating = false;
                d->copy->refreshGraphAsync(d->copy->root(), d->copy->bounds());
                schedule(pollMs);
                return;
            }
        }
        const auto interval = d->visibility.isEmpty() ? ordinaryMs : overrideMs;
        if (d->pending && !d->copy && (!d->lastRead.isValid() || d->lastRead.elapsed() >= interval)) {
            KisImageSP image = d->view->image();
            if (!image || !image->isIdle() || !image->tryBarrierLock(true)) {
                schedule(pollMs);
                return;
            }
            d->pending = false;
            d->copyRevision = d->revision;
            d->copyGeneration = d->generation;
            d->lastRead.start();
            {
                const auto unlock = qScopeGuard([&] { image->unlock(); });
                d->baseline = projection(image);
                require(!d->baseline.isNull(), -32003, "Watch frame unavailable");
                if (!d->visibility.isEmpty()) {
                    require(d->baseline.size() == image->bounds().size(), -32003, "Reduced watch frame");
                    checkWatchGraph(image);
                    d->copy = image->clone(true);
                    require(bool(d->copy), -32003, "Watch copy unavailable");
                }
            }
            if (!d->copy) return send(std::exchange(d->baseline, QImage()), d->copyRevision);
            // All scheduled work belongs to the clone. First verify the
            // unmodified projection, then render the requested visibility.
            d->validating = true;
            d->copy->refreshGraphAsync(d->copy->root(), d->copy->bounds());
            schedule(pollMs);
            return;
        }
    } catch (const Error &) {
        failed = true; // Unsupported document or a deleted node.
    } catch (const std::bad_alloc &) {
        failed = true; // Losing a viewer frame must never fail an edit.
    }
    if (failed) {
        releaseWhenIdle(d->copy);
        d->copy.clear();
        d->visibility.clear();
        ++d->generation;
        return send(std::exchange(d->baseline, QImage()), d->copyRevision,
                    QStringLiteral("暂时无法预览图层，正在显示原画面"));
    }
    if (d->pending || d->copy) schedule(pollMs);
    if (d->thumbsPending) readThumbnail();
}

void WatchFrames::readThumbnail()
{
    if (!thumbnail) {
        d->thumbsPending = false;
        return;
    }
    KisImageSP image = d->view->image();
    if (!image || !image->isIdle() || !image->tryBarrierLock(true)) {
        schedule(pollMs);
        return;
    }
    QString id;
    QImage icon;
    {
        const auto unlock = qScopeGuard([&] { image->unlock(); });
        d->thumbsPending = false;
        try {
            const auto layers = layersOf(image->root());
            if (d->prune) {
                QSet<QString> ids;
                for (const auto &layer : layers) ids.insert(layer->uuid().toString());
                d->thumbnails.removeIf([&](auto it) { return !ids.contains(it.key()); });
                d->prune = false;
            }
            for (qsizetype i = 0; i < layers.size(); ++i) {
                d->cursor %= layers.size();
                auto node = layers.at(d->cursor++);
                if (!qobject_cast<KisPaintLayer *>(node.data())) continue;
                id = node->uuid().toString();
                const int seq = node->thumbnailSeqNo();
                auto it = d->thumbnails.constFind(id);
                if (it != d->thumbnails.cend() && it->node.data() == node.data() && it->sequence == seq) continue;
                icon = node->createThumbnail(64, 64, Qt::KeepAspectRatio, KisThumbnailBoundsMode::Coarse);
                d->thumbnails.insert(id, State::Stamp{node.data(), seq});
                d->thumbsPending = true;
                break;
            }
        } catch (const std::bad_alloc &) {
            return;
        }
    }
    if (d->thumbsPending) schedule(pollMs);
    const auto deliver = thumbnail;
    if (deliver && !icon.isNull()) deliver(id, icon);
}
}

// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTileChanges.h"
#include "kis_datamanager.h"
#include "kis_paint_device.h"
#include "tiles3/kis_memento_manager.h"

#include <QElapsedTimer>
#include <QMutexLocker>
#include <QScopeGuard>
#include <atomic>

namespace {
QMutex collectorMutex;
KisAgentTileChanges *collector = nullptr;
// A late worker must never append to a later request, even if the service
// reuses the same stack address for its collector.
quint64 lastRequest = 0;
std::atomic<quint64> activeRequest{0};
thread_local const KisAgentTileTransaction *transaction = nullptr;
}

KisAgentTileChanges::KisAgentTileChanges() noexcept
{
    QMutexLocker lock(&collectorMutex);
    if (collector) return;

    collector = this;
    m_valid = true;
    activeRequest.store(++lastRequest);
}

KisAgentTileChanges::~KisAgentTileChanges()
{
    QMutexLocker lock(&collectorMutex);
    if (collector != this) return;

    activeRequest.store(0);
    collector = nullptr;
}

bool KisAgentTileChanges::isActive() const noexcept
{
    QMutexLocker lock(&collectorMutex);
    return m_valid;
}

QSet<QPoint> KisAgentTileChanges::take(const KisPaintDevice *device) noexcept
{
    QMutexLocker lock(&collectorMutex);
    if (!m_valid) return {};
    return m_tiles.take(device);
}

QByteArray KisAgentTileChanges::read(const KisPaintDevice *device, QPoint index)
{
    bool existing = false;
    const auto tile = device->dataManager()->getReadOnlyTileLazy(index.x(), index.y(), existing);
    if (!existing) return {};

    const qsizetype bytes = KisTileData::WIDTH * KisTileData::HEIGHT * device->pixelSize();
    tile->lockForRead();
    const auto unlock = qScopeGuard([&] { tile->unlockForRead(); });
    return QByteArray(reinterpret_cast<const char *>(tile->data()), bytes);
}

qint64 KisAgentTileChanges::collectionNs() const noexcept
{
    QMutexLocker lock(&collectorMutex);
    return m_collectionNs;
}

KisAgentTileTransaction::KisAgentTileTransaction(const KisPaintDevice *device,
                                               const KisMemento *memento) noexcept
    : m_device(device)
    , m_memento(memento)
    , m_request(activeRequest.load())
    , m_previous(transaction)
{
    transaction = m_request ? this : nullptr;
}

KisAgentTileTransaction::~KisAgentTileTransaction()
{
    transaction = m_previous;
}

void KisAgentTileTransaction::record(const KisHistoryItem &revision) noexcept
{
    if (!transaction || !revision.memento || revision.memento != transaction->m_memento) return;

    QElapsedTimer timer;
    timer.start();
    QMutexLocker lock(&collectorMutex);
    if (!collector || !collector->m_valid || transaction->m_request != activeRequest.load()) return;

    const auto accountTime = qScopeGuard([&] { collector->m_collectionNs += timer.nsecsElapsed(); });
    if (revision.itemList.isEmpty()) return;

    // The caller holds the data-manager lock. Only copy integer coordinates,
    // never access the paint device or retain any revision data.
    try {
        auto &tiles = collector->m_tiles[transaction->m_device];
        for (const auto &item : revision.itemList) {
            tiles.insert(QPoint(item->col(), item->row()));
        }
    } catch (...) {
        // A failed observation must neither interrupt undo nor report partial data.
        collector->m_valid = false;
    }
}

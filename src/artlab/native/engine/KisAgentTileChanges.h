// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include "kritaimage_export.h"
#include <QByteArray>
#include <QHash>
#include <QPoint>
#include <QSet>

class KisPaintDevice;

// One serialized offscreen request. Start before dispatch, wait for image
// workers, then check isActive() and drain each device while it is still alive.
class KRITAIMAGE_EXPORT KisAgentTileChanges
{
    Q_DISABLE_COPY_MOVE(KisAgentTileChanges)
public:
    KisAgentTileChanges() noexcept;
    ~KisAgentTileChanges();

    // False if another request owns the collector or collection failed.
    bool isActive() const noexcept;
    // Device-local tile (column, row) pairs, including deleted tiles.
    QSet<QPoint> take(const KisPaintDevice *device) noexcept;
    // Read after workers finish. A null array marks a missing tile.
    static QByteArray read(const KisPaintDevice *device, QPoint index);
    // Summed worker time, including contention for the collector.
    qint64 collectionNs() const noexcept;

private:
    friend class KisAgentTileTransaction;
    QHash<const KisPaintDevice *, QSet<QPoint>> m_tiles;
    qint64 m_collectionNs = 0;
    bool m_valid = false;
};

#ifdef kritaimage_EXPORTS
class KisMemento;
struct KisHistoryItem;

// Only for the synchronous data-manager call on the transaction's worker.
class KisAgentTileTransaction
{
    Q_DISABLE_COPY_MOVE(KisAgentTileTransaction)
public:
    KisAgentTileTransaction(const KisPaintDevice *device, const KisMemento *memento) noexcept;
    ~KisAgentTileTransaction();
    static void record(const KisHistoryItem &revision) noexcept;

private:
    const KisPaintDevice *m_device;
    const KisMemento *m_memento;
    quint64 m_request;
    const KisAgentTileTransaction *m_previous;
};
#endif

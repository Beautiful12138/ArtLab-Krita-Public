// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTileStore.h"
#include <QCache>
#include <QCryptographicHash>
#include <QDeadlineTimer>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QMutex>
#include <QSqlDatabase>
#include <QSqlError>
#include <QSqlQuery>
#include <QThread>
#include <QUuid>
#include <QVariant>
#include <QWaitCondition>
#include <QtEndian>
#include <algorithm>
#include <deque>
#include <utility>

namespace KisAgent {
namespace {
constexpr qint64 byteLimit = 32 * 1024 * 1024;
constexpr qint64 checkpointInterval = 128;
constexpr int detailLimit = 64 * 1024 * 1024;
constexpr int mapLimit = 64 * 1024 * 1024;

struct PendingFrame {
    QString method;
    QByteArray detail;
    QSet<QString> paintLayers;
    QVector<HistoryTile> tiles;
    QHash<QByteArray, QByteArray> resources;
    qint64 captureNs = 0;
    qint64 bytes = 0;
    bool fullSnapshot = false;
    QString markId;
    QString part;
    QString saveDigest; // A save is a separate queue item and consumes no event number.
};

QByteArray digest(const QByteArray &raw)
{
    return QCryptographicHash::hash(raw, QCryptographicHash::Sha256);
}

bool validDigest(const QString &hex)
{
    return hex.size() == 64 && QString::fromLatin1(QByteArray::fromHex(hex.toLatin1()).toHex()) == hex;
}

QByteArray compressBytes(const QByteArray &bytes)
{
    if (bytes.isEmpty()) return QByteArray(4, 0); // qCompress framing for an empty layer map.
    const auto data = qCompress(bytes, 1);
    if (data.isEmpty()) throw QString("History compression failed");
    return data;
}

void sql(QSqlDatabase &db, const QString &statement)
{
    QSqlQuery query(db);
    if (!query.exec(statement)) throw query.lastError().text();
}

QSqlQuery prepare(const QSqlDatabase &db, const QString &statement)
{
    QSqlQuery query(db);
    if (!query.prepare(statement)) throw query.lastError().text();
    return query;
}

void execute(QSqlQuery &query, std::initializer_list<QVariant> values)
{
    int i = 0;
    for (const auto &value : values) query.bindValue(i++, value);
    if (!query.exec()) throw query.lastError().text();
}

qint64 lookup(QSqlQuery &query, const QVariant &key)
{
    execute(query, {key});
    if (!query.next()) {
        if (query.lastError().isValid()) throw query.lastError().text();
        return 0;
    }
    const qint64 id = query.value(0).toLongLong();
    query.finish();
    if (id <= 0) throw QString("Invalid history object ID");
    return id;
}

void initialize(QSqlDatabase &db)
{
    QSqlQuery journal(db);
    if (!journal.exec("PRAGMA journal_mode=WAL") || !journal.next() || journal.value(0).toString() != "wal")
        throw QString("Cannot enable history WAL");
    journal.finish();
    if (!db.transaction()) throw db.lastError().text();
    for (const auto *statement : {
        "PRAGMA user_version=7",
        "CREATE TABLE status(complete INTEGER NOT NULL)",
        "INSERT INTO status VALUES(0)",
        "CREATE TABLE event(seq INTEGER PRIMARY KEY,method TEXT,detail BLOB,capture_ns INTEGER,checkpoint INTEGER)",
        "CREATE INDEX checkpoints ON event(seq) WHERE checkpoint=1",
        "CREATE TABLE mark(seq INTEGER PRIMARY KEY,id TEXT UNIQUE NOT NULL,part TEXT)",
        "CREATE INDEX by_part ON mark(part,seq) WHERE part IS NOT NULL",
        "CREATE TABLE block(id INTEGER PRIMARY KEY,hash BLOB UNIQUE NOT NULL,payload BLOB NOT NULL,"
        "base INTEGER,depth INTEGER NOT NULL)",
        "CREATE TABLE layer(id INTEGER PRIMARY KEY,uuid TEXT UNIQUE NOT NULL)",
        "CREATE TABLE tile(seq INTEGER,layer INTEGER,x INTEGER,y INTEGER,block INTEGER,"
        "PRIMARY KEY(seq,layer,x,y)) WITHOUT ROWID",
        "CREATE TABLE map(id INTEGER PRIMARY KEY,hash BLOB UNIQUE NOT NULL,payload BLOB NOT NULL)",
        "CREATE TABLE checkpoint(seq INTEGER,layer INTEGER,map INTEGER NOT NULL,"
        "PRIMARY KEY(seq,layer)) WITHOUT ROWID",
        "CREATE TABLE resource(hash BLOB PRIMARY KEY,payload BLOB NOT NULL) WITHOUT ROWID",
        "CREATE TABLE kra_save(seq INTEGER,sha256 TEXT,PRIMARY KEY(seq,sha256)) WITHOUT ROWID"
    }) sql(db, statement);
    if (!db.commit()) throw db.lastError().text();
}

// Hold the writer lock through the first session.begin. On rejection, close,
// or crash before that commit, the original sealed archive remains intact.
qint64 claimArchive(QSqlDatabase &db, const QString &sha256)
{
    sql(db, "BEGIN IMMEDIATE");
    QSqlQuery query(db);
    if (!query.exec("PRAGMA user_version") || !query.next() || query.value(0).toInt() != 7 ||
        !query.exec("PRAGMA journal_mode") || !query.next() || query.value(0).toString() != "wal")
        throw QString("Expected a v7 WAL archive");
    auto head = prepare(db,
        "SELECT seq FROM event WHERE seq=(SELECT max(seq) FROM event) AND seq>=0 AND seq<2147483647 "
        "AND (SELECT count(*) FROM status)=1 AND (SELECT complete FROM status)=1 "
        "AND NOT EXISTS(SELECT 1 FROM sqlite_master WHERE type='trigger') "
        "AND EXISTS(SELECT 1 FROM kra_save WHERE seq=event.seq AND sha256=?)");
    execute(head, {sha256});
    if (!head.next()) throw QString("History is unsealed or its last saved KRA does not match");
    return head.value(0).toLongLong() + 1;
}

struct LiveLayer {
    qint64 id = 0;
    qint64 mapId = 0;
    QHash<QPoint, qint64> refs;
};

struct RawBlock {
    QByteArray pixels;
    int depth;
};

class HistoryWriter
{
public:
    explicit HistoryWriter(const QSqlDatabase &db)
        : event(prepare(db, "INSERT INTO event VALUES(?,?,?,?,?)")),
          mark(prepare(db, "INSERT INTO mark VALUES(?,?,?)")),
          findResource(prepare(db, "SELECT 1 FROM resource WHERE hash=?")),
          addResource(prepare(db, "INSERT INTO resource VALUES(?,?)")),
          tile(prepare(db, "INSERT INTO tile VALUES(?,?,?,?,?)")),
          checkpoint(prepare(db, "INSERT INTO checkpoint VALUES(?,?,?)")),
          findLayer(prepare(db, "SELECT id FROM layer WHERE uuid=?")),
          addLayer(prepare(db, "INSERT INTO layer(uuid) VALUES(?)")),
          findMap(prepare(db, "SELECT id FROM map WHERE hash=?")),
          addMap(prepare(db, "INSERT INTO map(hash,payload) VALUES(?,?)")),
          findBlock(prepare(db, "SELECT id FROM block WHERE hash=?")),
          addBlock(prepare(db, "INSERT INTO block(hash,payload,base,depth) VALUES(?,?,?,?)"))
    {}

    void write(const PendingFrame &frame, qint64 seq)
    {
        const bool full = frame.fullSnapshot;
        const bool indexed = full || seq % checkpointInterval == 0;
        execute(event, {seq, frame.method, compressBytes(frame.detail), frame.captureNs, int(indexed)});
        if (!frame.markId.isEmpty())
            execute(mark, {seq, frame.markId, frame.part.isEmpty() ? QVariant() : QVariant(frame.part)});
        for (auto it = frame.resources.cbegin(); it != frame.resources.cend(); ++it) {
            if (it->size() > 16 * 1024 * 1024 || it->isEmpty() || digest(it.value()) != it.key())
                throw QString("Invalid history resource");
            if (!lookup(findResource, it.key())) execute(addResource, {it.key(), compressBytes(it.value())});
        }

        // Handoffs enumerate *all* tiles. Absent coordinates must disappear,
        // even when a device was replaced outside a Krita transaction.
        QHash<QString, LiveLayer> previous;
        if (full) previous.swap(live);
        for (auto it = live.begin(); it != live.end();) {
            if (!frame.paintLayers.contains(it.key())) it = live.erase(it);
            else ++it;
        }
        for (const auto &uuid : frame.paintLayers) {
            if (live.contains(uuid)) continue;
            qint64 id = lookup(findLayer, uuid);
            if (!id) {
                execute(addLayer, {uuid});
                id = addLayer.lastInsertId().toLongLong();
            }
            live.insert(uuid, LiveLayer{id, 0, {}});
        }
        for (const auto &t : frame.tiles) {
            auto layer = live.find(t.layer);
            if (layer == live.end() || t.index.x() <= -0x7fff || t.index.x() >= 0x7fff ||
                t.index.y() <= -0x7fff || t.index.y() >= 0x7fff)
                throw QString("Invalid history tile location");
            QVariant id;
            if (!t.pixels.isNull()) {
                const auto old = full ? previous.constFind(t.layer) : previous.cend();
                const auto prior = old != previous.cend() ? old->refs.value(t.index) : layer->refs.value(t.index);
                const auto next = storeBlock(t.pixels, prior);
                if (!full && prior == next) continue;
                layer->refs.insert(t.index, next);
                id = next;
            } else if (!layer->refs.remove(t.index)) continue;
            layer->mapId = 0;
            if (!indexed) execute(tile, {seq, layer->id, t.index.x(), t.index.y(), id});
        }
        if (!indexed) return;
        for (auto it = live.begin(); it != live.end(); ++it) {
            const auto old = previous.constFind(it.key());
            if (old != previous.cend() && old->mapId && old->refs == it->refs) it->mapId = old->mapId;
            if (!it->mapId) it->mapId = storeMap(it->refs);
            execute(checkpoint, {seq, it->id, it->mapId});
        }
    }

private:
    qint64 storeMap(const QHash<QPoint, qint64> &refs)
    {
        if (refs.size() > mapLimit / 16) throw QString("History layer map too large");
        auto points = refs.keys();
        std::sort(points.begin(), points.end(), [](QPoint a, QPoint b) {
            return a.x() == b.x() ? a.y() < b.y() : a.x() < b.x();
        });
        QByteArray raw(points.size() * 16, Qt::Uninitialized);
        auto *p = raw.data();
        for (const auto point : points) {
            qToLittleEndian<qint32>(point.x(), p);
            qToLittleEndian<qint32>(point.y(), p + 4);
            qToLittleEndian<quint64>(refs.value(point), p + 8);
            p += 16;
        }
        const auto hash = digest(raw);
        if (const auto id = lookup(findMap, hash)) return id;
        execute(addMap, {hash, compressBytes(raw)});
        return addMap.lastInsertId().toLongLong();
    }

    qint64 storeBlock(const QByteArray &pixels, qint64 prior)
    {
        if (pixels.size() != 64*64*4 && pixels.size() != 64*64)
            throw QString("Invalid history tile size");
        const auto hash = digest(pixels);
        if (const auto id = lookup(findBlock, hash)) return id;
        auto packed = compressBytes(pixels);
        QVariant base;
        int depth = 0;
        // Eviction changes only the compression ratio, never the recovered pixels.
        const auto *old = recent.object(prior);
        if (old && old->depth < 4 && old->pixels.size() == pixels.size()) {
            QByteArray delta(pixels.size(), Qt::Uninitialized);
            auto *out = delta.data();
            for (qsizetype i = 0; i < pixels.size(); ++i)
                out[i] = pixels[i] ^ old->pixels[i];
            const auto alternative = compressBytes(delta);
            if (alternative.size() * 100 <= packed.size() * 85) {
                packed = alternative;
                base = prior;
                depth = old->depth + 1;
            }
        }
        execute(addBlock, {hash, packed, base, depth});
        const auto id = addBlock.lastInsertId().toLongLong();
        recent.insert(id, new RawBlock{pixels, depth}, pixels.size());
        return id;
    }

    QSqlQuery event, mark, findResource, addResource, tile, checkpoint;
    QSqlQuery findLayer, addLayer, findMap, addMap, findBlock, addBlock;
    QHash<QString, LiveLayer> live;
    QCache<qint64, RawBlock> recent{16 * 1024 * 1024};
};
}

struct TileStore::State {
    std::unique_ptr<QThread> thread;
    mutable QMutex mutex;
    QWaitCondition changed;
    std::deque<PendingFrame> queue;
    qint64 outstanding = 0, oversized = 0;
    qint64 first = 0, accepted = -1, committed = -1;
    bool ready = false, closing = false;
    QString failure;
    QString path;

    void write(QSqlDatabase &db, const QString &resumeDigest);
};

void TileStore::State::write(QSqlDatabase &db, const QString &resumeDigest)
{
    sql(db, "PRAGMA trusted_schema=OFF");
    sql(db, "PRAGMA synchronous=FULL");
    bool claiming = !resumeDigest.isEmpty();
    if (!claiming) initialize(db);
    qint64 seq = claiming ? claimArchive(db, resumeDigest) : 0;
    HistoryWriter writer(db);
    auto save = prepare(db, "INSERT OR IGNORE INTO kra_save VALUES(?,?)");

    QMutexLocker lock(&mutex);
    first = seq;
    accepted = committed = seq - 1;
    ready = true;
    changed.wakeAll();
    for (;;) {
        if (queue.empty()) {
            if (closing || !failure.isEmpty()) {
                const bool seal = failure.isEmpty() && !claiming && seq > first;
                lock.unlock();
                if (seal) sql(db, "UPDATE status SET complete=1");
                // An unused claim rolls back when the connection closes.
                return;
            }
            changed.wait(&mutex);
            continue;
        }
        auto frame = std::move(queue.front());
        queue.pop_front();
        lock.unlock();
        if (claiming) sql(db, "UPDATE status SET complete=0");
        else if (!db.transaction()) throw db.lastError().text();
        if (frame.saveDigest.isEmpty()) {
            if (claiming) {
                const auto meta = QJsonDocument::fromJson(frame.detail).object();
                if (meta.value("kra_sha256").toString() != resumeDigest)
                    throw QString("Session baseline does not match its KRA");
                execute(save, {seq, resumeDigest});
            }
            writer.write(frame, seq);
            ++seq;
        } else {
            execute(save, {seq - 1, frame.saveDigest});
        }
        if (!db.commit()) throw db.lastError().text();
        claiming = false;

        lock.relock();
        committed = seq - 1;
        outstanding -= frame.bytes;
        if (frame.bytes > byteLimit) oversized = 0;
        changed.wakeAll();
    }
}

TileStore::TileStore(const QString &path, const QString &resumeDigest) : d(std::make_unique<State>())
{
    const auto fileName = QFileInfo(path).absoluteFilePath();
    d->path = fileName;
    if (resumeDigest.isEmpty()) {
        QFile file(fileName);
        if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly)) {
            d->failure = file.errorString();
            return;
        }
    } else if (!validDigest(resumeDigest) || !QFileInfo(fileName).isFile()) {
        d->failure = "Invalid KRA digest or missing history";
        return;
    }
    d->thread.reset(QThread::create([this, fileName, resumeDigest] {
        const auto name = QUuid::createUuid().toString();
        try {
            auto db = QSqlDatabase::addDatabase("QSQLITE", name);
            db.setConnectOptions("QSQLITE_BUSY_TIMEOUT=250");
            db.setDatabaseName(fileName);
            if (!db.open()) throw db.lastError().text();
            d->write(db, resumeDigest);
        } catch (const QString &message) {
            invalidate(message);
        } catch (...) {
            invalidate("Unexpected history writer failure");
        }
        // Closing rolls back a rejected claim or a failed transaction.
        QSqlDatabase::removeDatabase(name);
    }));
    QMutexLocker lock(&d->mutex);
    d->thread->start();
    if (!d->thread->isRunning()) d->failure = "Could not start history writer";
    while (!d->ready && d->failure.isEmpty()) d->changed.wait(&d->mutex);
}

TileStore::~TileStore()
{
    finish();
}

qint64 TileStore::firstStep() const
{
    QMutexLocker lock(&d->mutex);
    return d->first;
}

bool TileStore::append(HistoryFrame &&frame)
{
    QElapsedTimer timer;
    timer.start();
    auto detail = QJsonDocument(frame.metadata).toJson(QJsonDocument::Compact);
    const auto method = frame.metadata.value("method").toString();
    qint64 bytes = sizeof(PendingFrame) + detail.size() + frame.paintLayers.size() * 128;
    for (const auto &tile : std::as_const(frame.tiles))
        bytes += sizeof(HistoryTile) + tile.layer.size()*2 + tile.pixels.size();
    for (const auto &raw : std::as_const(frame.resources)) bytes += raw.size() + 128;

    QMutexLocker lock(&d->mutex);
    if (d->closing || !d->failure.isEmpty()) return false;
    const bool initial = d->accepted < d->first;
    if (method.isEmpty() || detail.size() > detailLimit ||
        (initial && (!frame.fullSnapshot || method != (d->first ? "session.begin" : "document.create"))) ||
        (!initial && (method == "session.begin" || method == "document.create"))) {
        d->failure = "Invalid history frame or session baseline";
        d->changed.wakeAll();
        return false;
    }
    // Count the transaction in progress too. One large snapshot may exceed
    // the budget without starving small edits while the baseline compresses.
    // Never wait indefinitely on a disk while the UI owns an image barrier.
    const auto full = [&] {
        return bytes > byteLimit ? d->oversized != 0 : d->outstanding - d->oversized + bytes > byteLimit;
    };
    const QDeadlineTimer deadline(75);
    while (!d->closing && d->failure.isEmpty() && full()) {
        if (!d->changed.wait(&d->mutex, deadline)) {
            d->failure = "History queue full. Recording interrupted";
            d->changed.wakeAll();
            return false;
        }
    }
    if (d->closing || !d->failure.isEmpty()) return false;
    d->queue.push_back({method, std::move(detail), std::move(frame.paintLayers), std::move(frame.tiles),
                        std::move(frame.resources), frame.captureNs, bytes, frame.fullSnapshot,
                        frame.metadata.value("mark_id").toString(),
                        frame.metadata.value("params").toObject().value("part").toString(), {}});
    ++d->accepted;
    if (bytes > byteLimit) d->oversized = bytes;
    d->outstanding += bytes;
    d->queue.back().captureNs += timer.nsecsElapsed();
    d->changed.wakeAll();
    return true;
}

bool TileStore::recordSave(const QString &sha256, qint64 step)
{
    QMutexLocker lock(&d->mutex);
    if (d->closing || !d->failure.isEmpty() || step < d->first || step != d->accepted ||
        !validDigest(sha256)) return false;
    PendingFrame save;
    save.saveDigest = sha256;
    save.bytes = sizeof(PendingFrame) + 128;
    if (d->outstanding - d->oversized + save.bytes > byteLimit) return false;
    d->outstanding += save.bytes;
    d->queue.push_back(std::move(save));
    d->changed.wakeAll();
    return true;
}

void TileStore::invalidate(const QString &reason)
{
    QMutexLocker lock(&d->mutex);
    if (d->failure.isEmpty()) d->failure = reason.isEmpty() ? QString("History capture failed") : reason;
    d->changed.wakeAll();
}

QString TileStore::error() const
{
    QMutexLocker lock(&d->mutex);
    return d->failure;
}

QJsonObject TileStore::status() const
{
    QMutexLocker lock(&d->mutex);
    QJsonObject info{{"path", d->path}, {"enabled", d->failure.isEmpty() && !d->closing},
                     {"version", 7}, {"committed_step", d->committed},
                     {"pending_frames", d->accepted - d->committed}, {"pending_bytes", d->outstanding}};
    if (!d->failure.isEmpty()) info["error"] = d->failure;
    return info;
}

void TileStore::finish()
{
    {
        QMutexLocker lock(&d->mutex);
        d->closing = true;
        d->changed.wakeAll();
    }
    if (d->thread) d->thread->wait();
}
}

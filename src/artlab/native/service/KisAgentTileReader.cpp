// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTileReader.h"
#include "KisAgentWorkspace.h"
#include <QCache>
#include <QCryptographicHash>
#include <QFileInfo>
#include <QJsonDocument>
#include <QScopeGuard>
#include <QSet>
#include <QSqlDatabase>
#include <QSqlError>
#include <QSqlQuery>
#include <QUuid>
#include <QtEndian>
#include <limits>
#include <zlib.h>

namespace KisAgent {
namespace {
constexpr int maxDetail = 64 * 1024 * 1024;
constexpr int mapLimit = 64 * 1024 * 1024;
constexpr int tileBytes = 64 * 64 * 4;

QSqlQuery prepare(const QSqlDatabase &db, const QString &sql)
{
    QSqlQuery query(db);
    query.setForwardOnly(true);
    if (!query.prepare(sql)) throw Error{-32003, "Invalid history database: " + query.lastError().text()};
    return query;
}

void execute(QSqlQuery &query, std::initializer_list<QVariant> values)
{
    int i = 0;
    for (const auto &value : values) query.bindValue(i++, value);
    if (!query.exec()) throw Error{-32003, "Could not read history: " + query.lastError().text()};
}

bool nextRow(QSqlQuery &query)
{
    if (query.next()) return true;
    if (query.lastError().isValid()) throw Error{-32003, "History read failed: " + query.lastError().text()};
    return false;
}

qint64 integer(const QVariant &value)
{
    require(!value.isNull() && (value.typeId() == QMetaType::LongLong || value.typeId() == QMetaType::Int),
            -32003, "Expected an integer in the history database");
    return value.toLongLong();
}

qint64 scalar(const QSqlDatabase &db, const QString &sql, std::initializer_list<QVariant> values = {})
{
    auto query = prepare(db, sql);
    execute(query, values);
    require(nextRow(query), -32003, "Missing history record");
    const auto result = integer(query.value(0));
    require(!nextRow(query), -32003, "Duplicate history record");
    return result;
}

// qCompress stores a big-endian length followed by zlib. Use a fixed output
// buffer so a corrupt stream cannot expand beyond its declared length.
QByteArray unpack(const QByteArray &packed, quint32 limit)
{
    require(packed.size() > 4, -32003, "Missing or invalid history payload");
    const quint32 size = qFromBigEndian<quint32>(packed.constData());
    require(size && size <= limit, -32003, "Invalid history payload size");
    QByteArray raw(size, Qt::Uninitialized);
    uLongf written = size;
    uLong consumed = packed.size() - 4;
    const int status = uncompress2(reinterpret_cast<Bytef *>(raw.data()), &written,
                                   reinterpret_cast<const Bytef *>(packed.constData() + 4), &consumed);
    require(status == Z_OK && written == size && consumed == uLong(packed.size() - 4),
            -32003, "Damaged history payload");
    return raw;
}

QJsonObject readEvent(QSqlQuery &events, qint64 seq, bool checkpoint)
{
    execute(events, {int(compressBound(maxDetail) + 4), seq});
    require(nextRow(events), -32003, "Missing history step " + QString::number(seq));
    const auto method = events.value(0).toString();
    const auto detail = QJsonDocument::fromJson(unpack(events.value(1).toByteArray(), maxDetail)).object();
    require(!method.isEmpty() && detail["method"] == method && (method == "document.create") == (seq == 0)
            && detail["params"].isObject() && detail["layers"].isArray()
            && (!detail["full_snapshot"].toBool() ||
                (checkpoint && detail["snapshot_step"].toInteger(-1) == seq))
            && (method != "session.begin" || (detail["full_snapshot"].toBool() &&
                detail["parent_step"].toInteger(-1) == seq - 1))
            && integer(events.value(2)) >= 0 && integer(events.value(3)) == int(checkpoint)
            && !nextRow(events), -32003, "Invalid history event " + QString::number(seq));
    return detail;
}

int tileIndex(qint64 index)
{
    // KisTileHashTableTraits2 reserves 0x7fff. Off-canvas indices are valid.
    require(index > -0x7fff && index < 0x7fff, -32003, "Invalid history tile coordinate");
    return int(index);
}

qint64 objectId(const QVariant &value)
{
    const auto id = integer(value);
    require(id > 0, -32003, "Invalid history object ID");
    return id;
}

void verify(const QByteArray &raw, const QVariant &hash)
{
    require(hash.typeId() == QMetaType::QByteArray && hash.toByteArray().size() == 32 &&
            QCryptographicHash::hash(raw, QCryptographicHash::Sha256) == hash.toByteArray(),
            -32003, "Damaged history object");
}

using LayerMap = QHash<QPoint, qint64>;
using Live = QHash<QString, LayerMap>;

LayerMap decodeMap(const QByteArray &packed, const QVariant &hash)
{
    LayerMap result;
    if (packed == QByteArray(4, 0)) {
        verify({}, hash);
        return result;
    }
    const auto raw = unpack(packed, mapLimit);
    verify(raw, hash);
    require(raw.size() % 16 == 0, -32003, "Invalid history layer map size");
    result.reserve(raw.size() / 16);
    QPoint last;
    for (qsizetype offset = 0; offset < raw.size(); offset += 16) {
        const auto *p = raw.constData() + offset;
        const QPoint point(tileIndex(qFromLittleEndian<qint32>(p)), tileIndex(qFromLittleEndian<qint32>(p + 4)));
        const auto id = qFromLittleEndian<quint64>(p + 8);
        require(id > 0 && id <= quint64(std::numeric_limits<qint64>::max()) &&
                (!offset || point.x() > last.x() || (point.x() == last.x() && point.y() > last.y())),
                -32003, "Invalid history layer map entry");
        result.insert(point, qint64(id));
        last = point;
    }
    return result;
}

void reconcileLayers(Live &state, const QJsonObject &metadata)
{
    // Only devices still in the layer tree keep their references.
    Live live;
    QSet<QString> ids;
    const auto layers = metadata.value("layers").toArray();
    for (const auto &value : layers) {
        const auto layer = value.toObject();
        const auto id = layer["uuid"].toString();
        const QUuid uuid(id);
        require(!uuid.isNull() && uuid.toString(QUuid::WithoutBraces) == id && !ids.contains(id),
                -32003, "Invalid or duplicate history layer UUID");
        ids.insert(id);
        const bool paint = layer["type"] == "KisPaintLayer";
        require(paint == layer.contains("default_pixel"), -32003, "Invalid history paint layer");
        const bool alpha = layer["type"] == "KisSelectionMask" ||
            layer["type"] == "KisTransparencyMask" || layer["type"] == "KisFilterMask";
        require(alpha == layer.contains("alpha_default") &&
                (!alpha || (layer["alpha_default"].toInt(-1) >= 0 && layer["alpha_default"].toInt() <= 255)),
                -32003, "Invalid history mask");
        if (paint || alpha) live.insert(id, state.take(id));
    }
    state = std::move(live);
}

void readMaps(Live &state, QSqlQuery &maps, qint64 seq)
{
    execute(maps, {int(compressBound(mapLimit) + 4), seq});
    QSet<QString> seen;
    while (nextRow(maps)) {
        objectId(maps.value(0));
        objectId(maps.value(2));
        const auto uuid = maps.value(1).toString();
        auto layer = state.find(uuid);
        require(layer != state.end() && !seen.contains(uuid), -32003, "Invalid history checkpoint layer");
        seen.insert(uuid);
        layer.value() = decodeMap(maps.value(4).toByteArray(), maps.value(3));
    }
    require(seen.size() == state.size(), -32003, "Missing history checkpoint layer");
}

void applyChanges(Live &state, QSqlQuery &tiles, qint64 seq)
{
    execute(tiles, {seq});
    while (nextRow(tiles)) {
        objectId(tiles.value(0));
        const auto layer = state.find(tiles.value(1).toString());
        require(layer != state.end(), -32003, "Unknown history tile layer");
        const QPoint index(tileIndex(integer(tiles.value(2))), tileIndex(integer(tiles.value(3))));
        if (tiles.isNull(4)) {
            require(layer->remove(index), -32003, "Missing deleted history tile");
        } else {
            layer->insert(index, objectId(tiles.value(4)));
        }
    }
}

struct DecodedBlock {
    QByteArray pixels;
    int depth;
};

class BlockReader
{
public:
    explicit BlockReader(const QSqlDatabase &db)
        : blocks(prepare(db, "SELECT CASE WHEN length(hash)=32 THEN hash END,"
                             "CASE WHEN typeof(payload)='blob' AND length(payload)<=? THEN payload END,"
                             "base,depth FROM block WHERE id=?"))
    {}

    DecodedBlock read(qint64 id, int size, int budget = 4)
    {
        if (auto *hit = cache.object(id)) {
            require(hit->pixels.size() == size && hit->depth <= budget, -32003, "Wrong history block format");
            return *hit;
        }
        execute(blocks, {int(compressBound(size) + 4), id});
        require(nextRow(blocks), -32003, "Missing history tile block");
        const auto hash = blocks.value(0);
        auto pixels = unpack(blocks.value(1).toByteArray(), size);
        const auto base = blocks.isNull(2) ? 0 : objectId(blocks.value(2));
        const auto depth = integer(blocks.value(3));
        require(pixels.size() == size && depth >= 0 && depth <= budget && base < id &&
                (base == 0) == (depth == 0) && !nextRow(blocks), -32003, "Invalid history block chain");
        if (base) {
            // Finish the current row before reusing the prepared query for its parent.
            const auto parent = read(base, size, int(depth) - 1);
            require(parent.depth + 1 == depth, -32003, "Wrong history block depth");
            auto *data = pixels.data();
            for (int i = 0; i < size; ++i) data[i] ^= parent.pixels[i];
        }
        verify(pixels, hash);
        const DecodedBlock decoded{pixels, int(depth)};
        cache.insert(id, new DecodedBlock(decoded), size);
        return decoded;
    }

private:
    QSqlQuery blocks;
    QCache<qint64, DecodedBlock> cache{16 * 1024 * 1024};
};

void resolvePixels(const QSqlDatabase &db, const Live &refs, RestoredHistory &state)
{
    BlockReader reader(db);
    for (const auto &value : state.metadata.value("layers").toArray()) {
        const auto layer = value.toObject();
        const auto uuid = layer["uuid"].toString();
        const auto it = refs.constFind(uuid);
        if (it == refs.cend()) continue;
        const int size = layer.contains("alpha_default") ? 64 * 64 : tileBytes;
        auto &pixels = state.tiles[uuid];
        for (auto tile = it->cbegin(); tile != it->cend(); ++tile)
            pixels.insert(tile.key(), reader.read(tile.value(), size).pixels);
    }
}

RestoredHistory restore(const QSqlDatabase &db, int step, bool allowIncomplete)
{
    require(scalar(db, "PRAGMA user_version") == 7, -32003, "Unsupported tile history version");
    const auto complete = scalar(db, "SELECT complete FROM status");
    require(complete == 1 || (allowIncomplete && complete == 0), -32003, "Incomplete tile history");
    require(scalar(db, "SELECT EXISTS(SELECT 1 FROM event WHERE seq=?)", {step}) == 1,
            -32602, "History step out of range");
    const qint64 first = scalar(db, "SELECT max(seq) FROM event WHERE checkpoint=1 AND seq<=?", {step});
    require(first >= 0 && first <= step && step - first < 128, -32003, "Invalid history checkpoint");
    require(!scalar(db, "SELECT EXISTS(SELECT 1 FROM tile WHERE seq=?)", {first}) &&
            !scalar(db, "SELECT EXISTS(SELECT 1 FROM checkpoint WHERE seq>? AND seq<=?)", {first, step}),
            -32003, "History checkpoint mixed with tile deltas");

    auto events = prepare(db, "SELECT method,CASE WHEN typeof(detail)='blob' AND length(detail)<=? THEN detail END,"
                              "capture_ns,checkpoint FROM event WHERE seq=?");
    auto maps = prepare(db, "SELECT c.layer,l.uuid,c.map,CASE WHEN length(m.hash)=32 THEN m.hash END,"
                            "CASE WHEN typeof(m.payload)='blob' AND length(m.payload)<=? THEN m.payload END "
                            "FROM checkpoint c LEFT JOIN layer l ON c.layer=l.id "
                            "LEFT JOIN map m ON c.map=m.id WHERE c.seq=?");
    auto tiles = prepare(db, "SELECT t.layer,l.uuid,t.x,t.y,t.block FROM tile t "
                             "LEFT JOIN layer l ON t.layer=l.id WHERE t.seq=?");
    Live refs;
    RestoredHistory result;
    result.metadata = readEvent(events, 0, true);
    result.creation = result.metadata.value("params").toObject();
    const auto &params = result.creation;
    int width = params["width"].toInt(), height = params["height"].toInt();
    require(width > 0 && height > 0 && (!params.contains("mode") || params["mode"] == "paint")
            && (!params.contains("name") || !params["name"].toString().isEmpty())
            && (!params.contains("resolution_ppi") || params["resolution_ppi"].toDouble() > 0)
            && result.metadata["width"] == width && result.metadata["height"] == height,
            -32003, "Invalid history creation parameters");

    for (qint64 seq = first; seq <= step; ++seq) {
        if (seq) result.metadata = readEvent(events, seq, seq == first);
        if (first > 0 && seq == first &&
            (result.metadata["width"] != width || result.metadata["height"] != height)) {
            // Cropping/resizing during a handoff is captured as a full
            // replacement. Later periodic checkpoints may point back to it.
            const auto origin = result.metadata["snapshot_step"].toInteger(-1);
            require(origin > 0 && origin <= first, -32003, "Missing canvas resize snapshot");
            const auto reset = origin == first ? result.metadata : readEvent(events, origin, true);
            width = reset["width"].toInt();
            height = reset["height"].toInt();
            require(reset["full_snapshot"].toBool() && reset["snapshot_step"].toInteger(-1) == origin &&
                    width > 0 && height > 0, -32003, "Invalid canvas resize snapshot");
            result.creation["width"] = width;
            result.creation["height"] = height;
        }
        require(result.metadata["width"] == width && result.metadata["height"] == height,
                -32003, "Inconsistent history dimensions");
        reconcileLayers(refs, result.metadata);
        if (seq == first) readMaps(refs, maps, seq);
        else applyChanges(refs, tiles, seq);
    }
    // Decode only blocks still referenced by the requested state.
    resolvePixels(db, refs, result);
    return result;
}
}

RestoredHistory readTileHistory(const QString &path, int step, bool allowIncomplete)
{
    require(step >= 0, -32602, "Invalid history step");
    const QFileInfo file(path);
    require(file.isFile(), -32003, "History file not found");
    const auto name = QUuid::createUuid().toString();
    const auto cleanup = qScopeGuard([&] { QSqlDatabase::removeDatabase(name); });
    auto db = QSqlDatabase::addDatabase("QSQLITE", name);
    db.setConnectOptions("QSQLITE_OPEN_READONLY;QSQLITE_BUSY_TIMEOUT=5000");
    db.setDatabaseName(file.absoluteFilePath());
    require(db.open() && db.transaction(), -32003, "Could not open history for reading");
    auto result = restore(db, step, allowIncomplete);
    require(db.commit(), -32003, "Could not finish reading history");
    return result;
}
}

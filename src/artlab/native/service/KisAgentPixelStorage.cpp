// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "kis_annotation.h"
#include "KoColorSpaceRegistry.h"
#include "kis_image.h"
#include "kis_node.h"
#include "kis_paint_layer.h"
#include <QCryptographicHash>
#include <QJsonDocument>
#include <QtEndian>
#include <cstring>

namespace KisAgent {
namespace {
const QString annotationType = "krita_agent_true_pixel";

class PixelStateCommand : public KUndo2Command
{
public:
    PixelStateCommand(KUndo2Command *parent, PixelState state, const TruePixelState &after)
        : KUndo2Command(parent), m_state(state), m_before(*state), m_after(after) {}
    void undo() override { *m_state = m_before; }
    void redo() override { *m_state = m_after; }
private:
    PixelState m_state;
    TruePixelState m_before, m_after;
};

void checkDimensions(const TruePixelState &s)
{
    require(s.width > 0 && s.height > 0 && s.scale > 0 && qint64(s.width)*s.height <= INT_MAX &&
            qint64(s.width)*s.scale <= INT_MAX && qint64(s.height)*s.scale <= INT_MAX,
            -32602, "Grid exceeds the supported dimensions");
}

// Compare native pixel bytes before any display color conversion.
QVector<QRgb> scan(KisPaintDeviceSP dev, const TruePixelState &s, bool binary)
{
    require(bool(dev), -32003, "Pixel grid requires a paint device");
    const int stride = dev->pixelSize();
    const int width = s.width * s.scale;
    QByteArray row(qsizetype(width)*stride, Qt::Uninitialized), first;
    QVector<QRgb> colors(s.cellCount());
    for (int gy = 0; gy < s.height; ++gy) {
        dev->readBytes(reinterpret_cast<quint8 *>(row.data()), 0, gy*s.scale, width, 1);
        first = row;
        for (int gx = 0; gx < s.width; ++gx) {
            const char *base = first.constData() + qsizetype(gx)*s.scale*stride;
            const KoColor native(reinterpret_cast<const quint8 *>(base), dev->colorSpace());
            const auto c = native.toQColor();
            require(!binary || (native.opacityF() == 0 || native.opacityF() == 1), -32003,
                    "Semi-transparent pixel in cell " + QString::number(gx) + "," + QString::number(gy));
            if (native.opacityF() > 0) {
                const KoColor encoded(QColor::fromRgba(c.rgba()), dev->colorSpace());
                require(std::memcmp(encoded.data(), native.data(), stride) == 0, -32003,
                        "Cell color cannot be represented exactly by the RGBA8 palette");
            }
            colors[gy*s.width+gx] = c.rgba();
            for (int x = 1; x < s.scale; ++x)
                require(std::memcmp(base, base + qsizetype(x)*stride, stride) == 0, -32003,
                        "Mixed pixels within logical cell " + QString::number(gx) + "," + QString::number(gy));
        }
        for (int y = 1; y < s.scale; ++y) {
            dev->readBytes(reinterpret_cast<quint8 *>(row.data()), 0, gy*s.scale+y, width, 1);
            require(row == first, -32003, "Mixed pixels within logical grid row " + QString::number(gy));
        }
    }
    return colors;
}

void checkLayer(KisNodeSP node)
{
    require(qobject_cast<KisPaintLayer *>(node.data()) && node->opacity() == 255 &&
            node->compositeOpId() == "normal", -32003, "True pixel documents require opaque normal paint layers");
}

QString digest(const QVector<QRgb> &colors)
{
    return QString::fromLatin1(QCryptographicHash::hash(
        QByteArrayView(reinterpret_cast<const char *>(colors.constData()), colors.size()*sizeof(QRgb)),
        QCryptographicHash::Sha256).toHex());
}

QByteArray encodeIndices(const QVector<int> &indices)
{
    QByteArray data(indices.size()*4, Qt::Uninitialized);
    qToLittleEndian<qint32>(indices.constData(), indices.size(), data.data());
    return data.toBase64();
}

QVector<int> restoreIndices(const QJsonObject &record, const QVector<QRgb> &colors, TruePixelState &s)
{
    QVector<int> indices(colors.size(), -1);
    const auto bytes = QByteArray::fromBase64(record["indices"].toString().toLatin1());
    if (bytes.size() == colors.size()*4 && record["rgba_sha256"].toString() == digest(colors)) {
        qFromLittleEndian<qint32>(bytes.constData(), indices.size(), indices.data());
        bool valid = true;
        for (qsizetype i = 0; i < indices.size(); ++i) {
            valid &= qAlpha(colors[i]) == 0 ? indices[i] == -1 : indices[i] >= 0 && indices[i] < s.palette.size();
        }
        if (valid) return indices;
    }
    for (qsizetype i = 0; i < indices.size(); ++i)
        indices[i] = qAlpha(colors[i]) ? registerColor(s, colors[i] | 0xff000000u) : -1;
    return indices;
}
}

void attachPixelState(KUndo2Command *parent, PixelState state, const TruePixelState &after)
{
    new PixelStateCommand(parent, state, after);
}

QJsonValue nullableIndex(int value) { return value < 0 ? QJsonValue::Null : QJsonValue(value); }

int registerColor(TruePixelState &state, QRgb rgb)
{
    const int existing = state.palette.indexOf(rgb);
    if (existing >= 0) return existing;
    require(!state.limit || state.palette.size() < state.limit, -32003,
            QString("Color limit reached (max_colors=%1)").arg(state.limit));
    state.palette.append(rgb);
    return state.palette.size()-1;
}

QRgb TruePixelState::cellColor(const QUuid &layer, int cell) const
{
    const int index = bindings.constFind(layer).value()[cell];
    if (index < 0) return 0;
    const auto it = overrides.constFind(layer);
    return it != overrides.cend() ? it->value(cell, palette[index]) : palette[index];
}

void TruePixelState::setCell(const QUuid &layer, int cell, int index, QRgb color)
{
    bindings[layer][cell] = index;
    if (index >= 0 && palette[index] != color) overrides[layer].insert(cell, color);
    else if (overrides.contains(layer)) {
        auto &entries = overrides[layer];
        entries.remove(cell);
        if (entries.isEmpty()) overrides.remove(layer);
    }
}

int TruePixelState::usedColors() const
{
    QSet<QRgb> used;
    for (auto it = bindings.begin(); it != bindings.end(); ++it)
        for (int i = 0; i < it->size(); ++i)
            if (it.value()[i] >= 0) used.insert(cellColor(it.key(), i));
    return used.size();
}

QJsonObject paletteInfo(const TruePixelState &s)
{
    QVector<qint64> counts(s.palette.size());
    for (const auto &grid : s.bindings)
        for (int index : grid) if (index >= 0) ++counts[index];
    QJsonArray palette;
    QSet<QRgb> used;
    for (int i = 0; i < s.palette.size(); ++i) {
        palette.append(QJsonObject{{"index",i},{"color",hexColor(QColor::fromRgb(s.palette[i]))},{"cell_count",counts[i]}});
        if (counts[i]) used.insert(s.palette[i]);
    }
    return {{"max_colors",s.limit ? QJsonValue(s.limit) : QJsonValue::Null},{"indexed_palette",s.indexed},
            {"used_color_count",s.overrides.isEmpty() ? used.size() : s.usedColors()},{"palette",palette}};
}

PixelState createPixelState(const QJsonObject &p)
{
    auto state = PixelState::create();
    state->scale = p["pixel_scale"].toInt(1);
    state->width = p["grid_width"].toInt(p["width"].toInt() / state->scale);
    state->height = p["grid_height"].toInt(p["height"].toInt() / state->scale);
    checkDimensions(*state);
    state->limit = p["max_colors"].toInt();
    state->indexed = p["indexed_palette"].toBool(true);
    for (const auto &v : p["palette"].toArray()) state->palette << parseColor(v.toString()).rgb();
    require(!state->limit || state->palette.size() <= state->limit, -32003, "Initial palette exceeds max_colors");
    const auto c = parseColor(p["fill_color"].toString("transparent"));
    if (c.alpha()) registerColor(*state, c.rgb());
    return state;
}

void verifyPixelImage(KisImageSP image, const TruePixelState &s)
{
    require(image->size() == QSize(s.width*s.scale, s.height*s.scale), -32003, "Canvas and grid dimensions differ");
    const bool binary = s.indexed || s.limit;
    QSet<QRgb> layerColors;
    for (auto node : layersOf(image->root())) {
        checkLayer(node);
        const auto colors = scan(node->paintDevice(), s, binary);
        const auto indices = s.bindings.value(node->uuid());
        require(indices.size() == colors.size(), -32003, "Layer grid dimensions differ");
        for (qsizetype i = 0; i < indices.size(); ++i) {
            const int index = indices[i];
            require(qAlpha(colors[i]) ? index >= 0 && index < s.palette.size() : index == -1,
                    -32003, "Layer transparency and palette bindings differ");
            if (qAlpha(colors[i])) {
                require(colors[i] == s.cellColor(node->uuid(),i), -32003, "Painted color and logical cell differ");
                layerColors.insert(colors[i]);
            }
        }
    }
    require(!s.limit || layerColors.size() <= s.limit, -32003, "Layer colors exceed max_colors");
    QSet<QRgb> merged;
    for (auto c : scan(image->projection(), s, binary)) if (qAlpha(c)) merged.insert(c);
    require(!s.limit || merged.size() <= s.limit, -32003, "Merged canvas exceeds max_colors");
}

PixelState readPixelState(KisImageSP image, const QJsonObject &p)
{
    const auto annotation = image->annotation(annotationType);
    if (!annotation && p["mode"] != "true_pixel") {
        require(!p.contains("max_colors") && !p.contains("indexed_palette") && p["pixel_scale"].toInt(1) == 1,
                -32602, "Pixel import parameters require true_pixel mode");
        return {};
    }
    QJsonObject config = p;
    QJsonObject data;
    if (annotation) {
        data = QJsonDocument::fromJson(annotation->annotation()).object();
        require(data["version"].toInt() == 1 && data["grid_width"].toInt() > 0 && data["grid_height"].toInt() > 0 &&
                data["pixel_scale"].toInt() > 0 && data["palette"].isArray(), -32003, "Invalid true_pixel annotation");
        require(p["mode"] != "paint", -32602, "KRA contains a true_pixel grid");
        for (const QString key : {"pixel_scale","max_colors","indexed_palette"})
            require(!p.contains(key) || p[key] == data[key], -32602, "Parameter conflicts with stored " + key);
        config = data;
    }
    const int scale = config["pixel_scale"].toInt(1);
    require(image->width()%scale == 0 && image->height()%scale == 0, -32003, "Image dimensions are not divisible by pixel_scale");
    config["width"] = image->width();
    config["height"] = image->height();
    auto state = createPixelState(config);
    require(state->width == image->width()/scale && state->height == image->height()/scale, -32003, "Stored grid dimensions differ");
    const auto records = data["layers"].toArray();
    for (auto node : layersOf(image->root())) {
        checkLayer(node);
        QJsonObject record;
        for (const auto &v : records) {
            const auto r = v.toObject();
            if (r["uuid"].toString() == node->uuid().toString()) { record = r; break; }
            if (r["name"].toString() == node->name()) record = r;
        }
        const auto colors = scan(node->paintDevice(), *state, !annotation || state->indexed || state->limit);
        const auto indices = restoreIndices(record, colors, *state);
        state->bindings[node->uuid()] = indices;
        for (int i = 0; i < indices.size(); ++i)
            if (indices[i] >= 0 && state->palette[indices[i]] != colors[i])
                state->overrides[node->uuid()].insert(i, colors[i]);
    }
    state->active = data["active"].toInt(-1);
    if (data.contains("unbound_rgba")) state->unboundForeground = QColor::fromRgba(data["unbound_rgba"].toInteger());
    require(state->active >= -1 && state->active < state->palette.size(), -32003, "Stored active slot is invalid");
    verifyPixelImage(image, *state);
    // A grayscale device cannot store an RGB brush color. Prepare editable
    // RGBA8 storage only when every existing layer and projection pixel survives exactly.
    const auto *rgba = KoColorSpaceRegistry::instance()->rgb8();
    const auto nodes = layersOf(image->root());
    const bool differentLayers = std::any_of(nodes.begin(), nodes.end(), [rgba](KisNodeSP n) {
        return !(*n->colorSpace() == *rgba);
    });
    if (!(*image->colorSpace() == *rgba) || differentLayers) {
        const bool binary = state->indexed || state->limit;
        const auto original = scan(image->projection(), *state, binary);
        QHash<QUuid,QString> layerDigests;
        for (auto node : nodes) layerDigests.insert(node->uuid(),digest(scan(node->paintDevice(),*state,binary)));
        if (!(*image->colorSpace() == *rgba)) {
            image->convertImageColorSpace(rgba, KoColorConversionTransformation::internalRenderingIntent(),
                                          KoColorConversionTransformation::internalConversionFlags());
        } else image->unifyLayersColorSpace();
        image->waitForDone();
        require(scan(image->projection(),*state,binary) == original, -32003, "RGBA8 storage would change the projection");
        for (auto node : nodes)
            require(*node->colorSpace() == *rgba && digest(scan(node->paintDevice(),*state,binary)) == layerDigests[node->uuid()],
                    -32003, "RGBA8 storage would change layer pixels");
    }
    return state;
}

void writePixelAnnotation(KisImageSP image, const TruePixelState &s)
{
    QJsonArray palette, layers;
    for (auto rgb : s.palette) palette << hexColor(QColor::fromRgb(rgb));
    for (auto node : layersOf(image->root())) {
        const auto &indices = s.bindings.value(node->uuid());
        layers << QJsonObject{{"uuid",node->uuid().toString()}, {"name",node->name()},
                              {"indices",QString::fromLatin1(encodeIndices(indices))},
                              {"rgba_sha256",digest(scan(node->paintDevice(), s, s.indexed || s.limit))}};
    }
    const QJsonObject data{{"version",1},{"grid_width",s.width},{"grid_height",s.height},{"pixel_scale",s.scale},
        {"max_colors",s.limit ? QJsonValue(s.limit) : QJsonValue::Null},{"indexed_palette",s.indexed},
        {"palette",palette},{"active",s.active},{"unbound_rgba",qint64(s.unboundForeground.rgba())},{"layers",layers}};
    image->addAnnotation(new KisAnnotation(annotationType, "Logical pixel grid and palette bindings",
                                           QJsonDocument(data).toJson(QJsonDocument::Compact)));
}
}

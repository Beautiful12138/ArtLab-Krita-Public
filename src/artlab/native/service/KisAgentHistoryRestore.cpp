// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTileReader.h"
#include "KisAgentWarp.h"
#include "KisAgentFilterMask.h"
#include "KisAgentWorkspace.h"
#include "KisDocument.h"
#include "KisMirrorAxisConfig.h"
#include "KoColorSpaceRegistry.h"
#include "KoColorProfile.h"
#include "KoDocumentInfo.h"
#include "kis_filter_mask.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_device.h"
#include "kis_paint_layer.h"
#include "kis_pixel_selection.h"
#include "kis_selection.h"
#include "kis_selection_mask.h"
#include "kis_transparency_mask.h"
#include <QBitArray>
#include <QSet>
#include <cmath>

namespace KisAgent {
namespace {
void check(bool ok, const QString &what)
{
    require(ok, -32003, "Invalid history " + what);
}

int coordinate(const QJsonValue &value)
{
    // Keep offsets and local tile positions inside Krita's signed tile grid.
    constexpr int limit = 0x7fff * 64;
    const int n = value.toInt(limit);
    check(n > -limit && n < limit, "coordinate");
    return n;
}

KoColor readColor(const QJsonValue &value, const KoColorSpace *cs)
{
    const auto hex = value.toString().toLatin1();
    const auto pixel = QByteArray::fromHex(hex);
    check(pixel.size() == 4 && pixel.toHex() == hex, "default pixel");
    return KoColor(reinterpret_cast<const quint8 *>(pixel.constData()), cs);
}

QBitArray channelBits(const QJsonArray &flags)
{
    check(flags.size() == 4, "channel count");
    QBitArray result(4);
    for (int i = 0; i < 4; ++i) {
        check(flags[i].isBool(), "channel flag");
        result.setBit(i, flags[i].toBool());
    }
    return result;
}

void restoreDevice(KisPaintDeviceSP device, const QJsonObject &description, const RestoredHistory &state)
{
    auto it = state.tiles.constFind(description["uuid"].toString());
    check(it != state.tiles.cend(), "paint device");
    if (description.contains("alpha_default")) {
        const int value = description["alpha_default"].toInt(-1);
        check(device->pixelSize() == 1 && value >= 0 && value <= 255, "mask default");
        const quint8 alpha = value;
        device->setDefaultPixel(KoColor(&alpha, device->colorSpace()));
    } else {
        check(device->pixelSize() == 4, "paint pixel size");
        device->setDefaultPixel(readColor(description["default_pixel"], device->colorSpace()));
    }
    const int dx = coordinate(description["x"]), dy = coordinate(description["y"]);
    // writeBytes takes image coordinates. Apply the device offset only after
    // writing local tiles, including those outside the visible canvas.
    for (auto tile = it->cbegin(); tile != it->cend(); ++tile) {
        const int x = tile.key().x() * 64, y = tile.key().y() * 64;
        check(tile->size() == 64 * 64 * device->pixelSize(), "tile size");
        device->writeBytes(reinterpret_cast<const quint8 *>(tile->constData()), x, y, 64, 64);
    }
    device->moveTo(dx, dy);
}

QRect selectionRect(const QJsonArray &a, const QRect &bounds)
{
    check(a.size() == 4, "selection");
    const QRect rect(coordinate(a[0]), coordinate(a[1]), coordinate(a[2]), coordinate(a[3]));
    check(rect.isValid() && bounds.contains(rect), "selection bounds");
    return rect;
}
}

void restoreHistory(KisDocument *doc, const QString &path, int step, bool allowIncomplete)
{
    const auto state = readTileHistory(path, step, allowIncomplete);
    const auto &meta = state.metadata;
    const auto &creation = state.creation;
    const int width = coordinate(meta["width"]), height = coordinate(meta["height"]);
    const auto title = creation["name"].toString("Untitled");
    const double resolution = creation["resolution_ppi"].toDouble(300.0) / 72.0;
    check(width > 0 && height > 0 && width == creation["width"].toInt() &&
          height == creation["height"].toInt() && creation["mode"].toString("paint") == "paint" &&
          std::isfinite(resolution) && resolution > 0, "canvas");

    const auto profile = meta["profile"].toString();
    const auto *cs = KoColorSpaceRegistry::instance()->rgb8(profile);
    check(cs && (!meta.contains("profile") || (!profile.isEmpty() && cs->profile() &&
          cs->profile()->name() == profile)), "color profile unavailable");
    KisImageSP image = new KisImage(doc->createUndoStore(), width, height, cs, title);
    const auto rx = meta["x_resolution"].toDouble(resolution);
    const auto ry = meta["y_resolution"].toDouble(resolution);
    check(std::isfinite(rx) && std::isfinite(ry) && rx > 0 && ry > 0, "resolution");
    image->setResolution(rx, ry);
    if (meta.contains("background")) image->setDefaultProjectionColor(readColor(meta["background"], cs));
    QVector<KisNodeSP> parents{image->root()};
    QSet<QUuid> ids;
    KisNodeSP active, firstPaint;
    bool globalSelection = false;
    const auto layers = meta["layers"].toArray();
    for (const auto &value : layers) {
        const auto layer = value.toObject();
        const auto name = layer["name"].toString();
        const auto type = layer["type"].toString();
        const QUuid uuid(layer["uuid"].toString());
        const int depth = layer["depth"].toInt(-1);
        check(!uuid.isNull() && !ids.contains(uuid), "layer ID");
        ids.insert(uuid);
        check(depth >= 0 && depth < parents.size(), "layer depth");
        parents.resize(depth + 1);
        check(depth == 0 ? layer["parent"].isNull() : layer["parent"].toString() == parents.last()->name(),
              "layer parent");
        if (depth && layer.contains("parent_uuid"))
            check(QUuid(layer["parent_uuid"].toString()) == parents.last()->uuid(), "layer parent ID");
        const bool filterCopy = type == "KisFilterMask" && layer["blend_mode"] == "copy";
        check(!name.isEmpty() && layer["opacity"].toDouble(-1) >= 0 && layer["opacity"].toDouble() <= 1 &&
              (filterCopy || validBlend(layer["blend_mode"].toString(), cs)), "layer properties");
        for (const auto key : {"active", "visible", "locked", "inherit_alpha", "alpha_locked", "group"})
            check(layer[key].isBool(), "layer flags");
        check(layer["group"].toBool() == (type == "KisGroupLayer"), "layer type");

        KisNodeSP node;
        if (type == "KisPaintLayer") {
            KisPaintLayerSP paint = new KisPaintLayer(image, name, 255);
            restoreDevice(paint->paintDevice(), layer, state);
            node = paint;
            if (!firstPaint) firstPaint = node;
        } else if (type == "KisGroupLayer") {
            KisGroupLayerSP group = new KisGroupLayer(image, name, 255);
            if (layer["pass_through"].toBool()) group->setPassThroughMode(true);
            node = group;
        } else if (layer.contains("alpha_default")) {
            KisMaskSP mask;
            if (type == "KisSelectionMask") {
                mask = new KisSelectionMask(image, name);
                check(layer["mask_active"].isBool(), "selection activity");
            } else if (type == "KisTransparencyMask" && depth > 0) {
                mask = new KisTransparencyMask(image, name);
            } else if (type == "KisFilterMask" && depth > 0) {
                mask = new KisFilterMask(image, name);
            } else {
                throw Error{-32003, "Invalid history mask parent or type"};
            }
            auto *parent = qobject_cast<KisLayer *>(parents.last().data());
            check(parent != nullptr, "mask parent");
            mask->initSelection(parent);
            auto selection = mask->selection();
            restoreDevice(selection->pixelSelection(), layer, state);
            selection->pixelSelection()->invalidateOutlineCache();
            selection->updateProjection();
            if (auto *filter = qobject_cast<KisFilterMask *>(mask.data()))
                restoreFilterMask(filter, layer["filter_settings"].toObject());
            node = mask;
        } else if (type == "KisSelectionMask" && !globalSelection && !depth) {
            // Formats 4 and 5 only stored a rectangular global selection.
            const QRect rect = selectionRect(meta["selection"].toArray(), image->bounds());
            KisSelectionMaskSP mask = new KisSelectionMask(image, name);
            mask->initSelection(image->rootLayer());
            KisSelectionSP selection = new KisSelection();
            selection->pixelSelection()->select(rect, 255);
            mask->setSelection(selection);
            node = mask;
        } else {
            throw Error{-32003, "Unsupported history layer: " + type};
        }

        node->setUuid(uuid);
        applyLayerProperties(node, layer, true);
        if (auto *base = qobject_cast<KisLayer *>(node.data()); base && layer.contains("channel_flags"))
            base->setChannelFlags(channelBits(layer["channel_flags"].toArray()));
        if (auto *paint = qobject_cast<KisPaintLayer *>(node.data()); paint && layer.contains("channel_locks"))
            paint->setChannelLockFlags(channelBits(layer["channel_locks"].toArray()));
        // layerList is top first. The null sibling inserts at the bottom.
        check(parents.last()->allowAsChild(node), "node type under parent");
        check(image->addNode(node, parents.last(), KisNodeSP()), "layer placement");
        if (layer.contains("warp")) restoreWarpRecipe(image, node, layer["warp"].toObject());
        if (auto *mask = qobject_cast<KisSelectionMask *>(node.data())) {
            if (layer["mask_active"].toBool(true)) {
                if (!depth) {
                    check(!globalSelection, "duplicate global selection");
                    globalSelection = true;
                }
                mask->setActive(true);
            }
        }
        if (type == "KisGroupLayer" || type == "KisPaintLayer") parents.append(node);
        if (layer["active"].toBool()) {
            check(!active, "active layer");
            active = node;
        }
    }
    check(bool(firstPaint) && globalSelection == meta.contains("selection"), "layer tree");
    if (!active) active = firstPaint;

    doc->documentInfo()->setAboutInfo("title", title);
    auto axis = doc->mirrorAxisConfig();
    axis.setAxisPosition(QRectF(image->bounds()).center());
    doc->setMirrorAxisConfig(axis);
    doc->setCurrentImage(image, true, active);
    doc->setPreActivatedNode(active);
    image->waitForDone();
    doc->resetPath();
    doc->undoStack()->clear();
    image->setModifiedWithoutUndo();
}
}

// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentFilterMask.h"
#include "KisAgentLayerGeometry.h"
#include "KisGlobalResourcesInterface.h"
#include "KisLevelsCurve.h"
#include "KoColorModelStandardIds.h"
#include "KoCompositeOpRegistry.h"
#include "KoUpdater.h"
#include "commands/kis_change_filter_command.h"
#include "commands/kis_image_layer_add_command.h"
#include "commands/kis_image_layer_remove_command.h"
#include "filter/kis_filter_configuration.h"
#include "filter/kis_filter_registry.h"
#include "kis_cubic_curve.h"
#include "kis_filter_mask.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_painter.h"
#include "kis_selection.h"
#include "kis_sequential_iterator.h"
#include "kis_transaction.h"
#include "kis_undo_adapter.h"
#include <QCryptographicHash>

namespace KisAgent {
namespace {
const QHash<QString, QString> &filterIds()
{
    static const QHash<QString, QString> ids{
        {"curves", "perchannel"}, {"levels", "levels"}, {"hsv", "hsvadjustment"},
        {"color_balance", "colorbalance"}, {"gaussian_blur", "gaussian blur"},
        {"unsharp", "unsharp"}, {"dodge", "dodge"}, {"burn", "burn"}
    };
    return ids;
}

KisFilterSP nativeFilter(const QString &effect)
{
    const auto filter = KisFilterRegistry::instance()->value(filterIds().value(effect));
    require(bool(filter), -32003, "Krita filter unavailable: " + effect);
    return filter;
}

KisFilterConfigurationSP configureFilter(KisFilterSP filter, const QJsonObject &p)
{
    // The curve and level plugins maintain lookup tables in their own
    // derived configurations. Setting properties on a generic config won't do.
    auto config = filter->factoryConfiguration(KisGlobalResourcesInterface::instance());
    require(bool(config), -32003, "Could not configure the native filter");
    const auto effect = p["effect"].toString();
    if (effect == "curves" || effect == "levels") {
        // Krita RGBA virtual channels: master, R, G, B, A, hue, saturation, lightness.
        // Four entries would instead select the legacy layout without a master.
        const QStringList channels{"rgb", "red", "green", "blue"};
        const int channel = channels.indexOf(p["channel"].toString("rgb"));
        if (effect == "curves") {
            QList<QPointF> points;
            for (const auto &point : p["points"].toArray()) {
                const auto pair = point.toObject();
                points.append(QPointF(pair["x"].toDouble(), pair["y"].toDouble()));
            }
            config->setProperty("nTransfers", 8);
            config->setProperty(QString("curve%1").arg(channel), KisCubicCurve(points).toString());
        } else {
            const KisLevelsCurve levels(p["input_black"].toDouble(), p["input_white"].toDouble(1),
                                        p["gamma"].toDouble(1), p["output_black"].toDouble(),
                                        p["output_white"].toDouble(1));
            config->setProperty("mode", QStringLiteral("channels"));
            config->setProperty("number_of_channels", 8);
            config->setProperty(QString("channel_%1").arg(channel), levels.toString());
        }
    } else if (effect == "hsv") {
        config->setProperty("type", 0);
        config->setProperty("colorize", false);
        config->setProperty("compatibilityMode", false);
        config->setProperty("h", p["hue"].toInt());
        config->setProperty("s", p["saturation"].toInt());
        config->setProperty("v", p["value"].toInt());
    } else if (effect == "color_balance") {
        for (const QString axis : {"cyan_red", "magenta_green", "yellow_blue"})
            config->setProperty(axis + "_" + p["tone"].toString(), p[axis].toInt());
        config->setProperty("preserve_luminosity", p["preserve_luminosity"].toBool(true));
    } else if (effect == "gaussian_blur") {
        config->setProperty("horizRadius", p["radius"].toDouble());
        config->setProperty("vertRadius", p["radius"].toDouble());
    } else if (effect == "unsharp") {
        config->setProperty("halfSize", p["radius"].toDouble());
        config->setProperty("amount", p["strength"].toDouble(.5));
        config->setProperty("threshold", p["threshold"].toInt());
        config->setProperty("lightnessOnly", p["lightness_only"].toBool(true));
    } else {
        const QStringList ranges{"shadows", "midtones", "highlights"};
        config->setProperty("type", int(ranges.indexOf(p["tone"].toString())));
        config->setProperty("exposure", p["exposure"].toDouble());
    }
    config->createLocalResourcesSnapshot();
    return config;
}

bool containsPaint(KisPaintDeviceSP device, KisSelectionSP selection, const QRect &area)
{
    if (area.isEmpty()) return false;
    const auto *cs = device->colorSpace();
    KisSequentialConstIterator pixels(device, area);
    if (selection) {
        KisSequentialConstIterator mask(selection->projection(), area);
        while (pixels.nextPixel() && mask.nextPixel())
            if (*mask.rawDataConst() && cs->opacityU8(pixels.rawDataConst())) return true;
    } else {
        while (pixels.nextPixel())
            if (cs->opacityU8(pixels.rawDataConst())) return true;
    }
    return false;
}

qint64 pixelCount(const QRect &r)
{
    return qint64(r.width()) * r.height();
}

class MaskVisibility final : public KUndo2Command
{
public:
    MaskVisibility(KisFilterMaskSP mask, bool visible)
        : KUndo2Command(kundo2_i18n("Change Filter Mask Visibility")),
          m_mask(mask), m_before(mask->visible()), m_after(visible) {}

    void redo() override { apply(m_after); }
    void undo() override { apply(m_before); }

private:
    void apply(bool visible)
    {
        m_mask->setVisible(visible);
        m_mask->setDirty();
    }

    KisFilterMaskSP m_mask;
    bool m_before, m_after;
};

QString configDigest(const QString &id, const QString &xml)
{
    const QByteArray bytes = id.toUtf8() + '\0' + xml.toUtf8();
    return QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
}
}

QJsonObject serializeFilterMask(KisFilterMask *mask)
{
    const auto config = mask->filter();
    if (!config || !filterIds().values().contains(config->name())) return {};
    const auto xml = config->toXML();
    if (xml.isEmpty() || xml.size() > 1024 * 1024) return {};
    return {{"id", config->name()}, {"xml", xml}, {"sha256", configDigest(config->name(), xml)}};
}

void restoreFilterMask(KisFilterMask *mask, const QJsonObject &settings)
{
    const auto id = settings["id"].toString();
    const auto xml = settings["xml"].toString();
    require(filterIds().values().contains(id) && !xml.isEmpty() && xml.size() <= 1024 * 1024 &&
            settings["sha256"] == configDigest(id, xml), -32003, "Invalid filter mask settings");
    const auto filter = nativeFilter(filterIds().key(id));
    auto config = filter->factoryConfiguration(KisGlobalResourcesInterface::instance());
    require(config && config->fromXML(xml) && config->name() == id, -32003, "Invalid filter mask configuration");
    filter->fixLoadedFilterConfigurationForMasks(config);
    require(filter->configurationAllowedForMask(config), -32003, "Filter does not support masks");
    config->createLocalResourcesSnapshot();
    mask->setFilter(config);
}

QJsonObject editFilterMask(KisImageSP image, KisNodeSP parent, const QJsonObject &p)
{
    const auto action = p["action"].toString();
    const bool create = action == "create", update = action == "update";
    const auto group = qobject_cast<KisGroupLayer *>(parent.data());
    const auto layer = qobject_cast<KisLayer *>(parent.data());
    require((group || qobject_cast<KisPaintLayer *>(parent.data())) && !parent->isAnimated() &&
            !image->wrapAroundModeActive(), -32003, "A filter mask requires a static paint layer or group");
    const auto *cs = layer->colorSpace();
    require(cs && cs->colorModelId() == RGBAColorModelID && cs->colorDepthId() == Integer8BitsColorDepthID,
            -32003, "Filter masks require RGBA8 paint");
    KisFilterMaskSP mask;
    if (create) {
        const auto name = p["mask_name"].toString();
        require(!name.isEmpty(), -32602, "Missing filter mask name");
        for (const auto &node : layersOf(image->root()))
            require(node->name() != name, -32602, "Duplicate layer name: " + name);
        mask = new KisFilterMask(image, name);
        require(parent->allowAsChild(mask), -32003, "The target cannot accept a filter mask");
    } else {
        const QUuid id(p["mask_uuid"].toString());
        for (auto child = parent->firstChild(); child; child = child->nextSibling()) {
            if (child->uuid() != id) continue;
            require(!mask, -32003, "Ambiguous mask UUID");
            mask = qobject_cast<KisFilterMask *>(child.data());
            require(bool(mask), -32003, "Expected a filter mask");
        }
        require(!id.isNull() && mask && !mask->userLocked() && !mask->isAnimated() && mask->filter(),
                -32003, "Expected an unlocked static filter mask on the specified parent");
    }

    auto *undo = image->undoAdapter();
    if (create || update) {
        require(!group || !group->passThroughMode(), -32003, "Pass-through groups bypass masks");
        const auto filter = nativeFilter(p["effect"].toString());
        const auto config = configureFilter(filter, p);
        require(filter->configurationAllowedForMask(config), -32003, "Filter does not support masks");
        if (create) {
            mask->setFilter(config);
            if (p["scope"] == "selection") {
                const auto selection = image->globalSelection();
                require(selection && selection->selectedExactRect().intersects(image->bounds()),
                        -32003, "A local filter mask requires a global selection");
                // Copy the current coverage. Later selection changes must not resize the mask.
                mask->initSelection(KisPaintDeviceSP(selection->projection()), layer);
            } else {
                mask->initSelection(layer);
            }
            using Add = KisImageLayerAddCommand;
            undo->addCommand(new Add(image, mask, parent, parent->lastChild(),
                                     Add::DoRedoUpdates | Add::DoUndoUpdates | Add::DontActivateOnAddition));
        } else {
            undo->addCommand(new KisChangeFilterCmd(mask, mask->filter(), config));
        }
    } else if (action == "visibility") {
        const bool visible = p["visible"].toBool();
        require(mask->visible() != visible, -32003, "The filter mask already has this visibility");
        undo->addCommand(new MaskVisibility(mask, visible));
    } else {
        require(action == "remove", -32602, "Unknown filter mask action");
        undo->addCommand(new KisImageLayerRemoveCommand(image, mask));
    }
    QJsonObject result{{"ok", true}, {"action", action}, {"layer_uuid", parent->uuid().toString()},
                       {"mask_uuid", mask->uuid().toString()}, {"mask_name", mask->name()},
                       {"visible", mask->visible()}};
    if (create || update) result["effect"] = p["effect"];
    return result;
}

QJsonObject filterPaint(KisImageSP image, KisNodeSP node, const QJsonObject &p, bool preview)
{
    auto *layer = qobject_cast<KisPaintLayer *>(node.data());
    require(layer && !node->isAnimated() && !image->wrapAroundModeActive(),
            -32003, "Filters require a static paint layer with wrap-around off");
    require(!layer->channelLockFlags().count(false), -32003, "Unlock paint channels before filtering");
    const auto source = layer->paintDevice();
    const auto *cs = source->colorSpace();
    require(cs->colorModelId() == RGBAColorModelID && cs->colorDepthId() == Integer8BitsColorDepthID,
            -32003, "Filters require RGBA8 paint");
    KisSelectionSP selection;
    if (p["scope"] == "selection") {
        selection = image->globalSelection();
        require(selection && layer->selection() == selection, -32003, "Expected an active global selection");
    }

    const auto effect = p["effect"].toString();
    const auto filter = nativeFilter(effect);
    const auto config = configureFilter(filter, p);
    const auto canvas = image->bounds();
    const auto ink = source->exactBounds().intersected(canvas);
    const auto limit = selection ? selection->selectedExactRect().intersected(canvas) : canvas;
    const auto area = filter->changedRect(ink, config, 0).intersected(limit);
    require(!area.isEmpty(), -32003, "No paint in the requested area");
    const auto needed = filter->neededRect(area, config, 0);
    // Bound the input, filtered surface, and (for a preview) full projection.
    const qint64 pixels = pixelCount(needed) + pixelCount(area) + (preview ? pixelCount(canvas) : 0);
    require(pixels <= (512LL << 20) / source->pixelSize(), -32003, "Filter exceeds the 512 MiB pixel budget");
    require(containsPaint(source, selection, ink.intersected(limit)), -32003, "No paint in the requested area");

    // Keep a complete read-only neighborhood outside the destination. The
    // transaction also supplies the old pixels needed by convolution filters.
    KisPaintDeviceSP filtered = new KisPaintDevice(*source);
    try {
        KisTransaction temp(filtered);
        KoDummyUpdaterHolder progress;
        filter->processImpl(filtered, area, config, progress.updater());
        temp.end();
    } catch (const std::bad_alloc &) {
        throw Error{-32003, "Insufficient memory for the native filter"};
    }

    const auto uuid = node->uuid().toString();
    QJsonObject result{{"ok", true}, {"effect", effect}, {"layer_uuid", uuid}, {"bounds", paintBounds(area)}};
    // Clone the complete graph for a preview so siblings, clipping, blending,
    // and masks produce the same projection as committing to the original.
    if (preview) {
        image = image->clone(true);
        node = foregroundLayer(image, uuid);
    }
    auto target = node->paintDevice();
    KisTransaction edit(kundo2_i18n("Filter Paint"), target);
    const double mix = p["mix"].toDouble(1);
    if (mix == 1) {
        KisPainter::copyAreaOptimized(area.topLeft(), filtered, target, area, selection);
    } else {
        KisPainter painter(target, selection);
        painter.setCompositeOpId(COMPOSITE_COPY);
        painter.setOpacityF(mix);
        painter.bitBlt(area.topLeft(), filtered, area);
        painter.end();
    }
    if (preview) edit.end();
    else edit.commit(image->undoAdapter());
    target->setDirty(area);
    if (preview) {
        image->waitForDone();
        const auto png = pngBlock(image->projection()->convertToQImage(nullptr, canvas));
        for (auto it = png.begin(); it != png.end(); ++it) result.insert(it.key(), it.value());
    }
    return result;
}
}

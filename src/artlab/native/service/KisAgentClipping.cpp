// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentLayerGeometry.h"
#include "KisAgentWorkspace.h"
#include "KisView.h"
#include "KoCompositeOpRegistry.h"
#include "commands/kis_image_layer_add_command.h"
#include "commands/kis_image_layer_move_command.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_psd_layer_style.h"
#include "kis_undo_adapter.h"
#include <QSet>

namespace KisAgent {
QJsonObject blendModes(KisImageSP image)
{
    const auto &registry = KoCompositeOpRegistry::instance();
    const auto ops = registry.getCompositeOps();
    QSet<QString> seen;
    QJsonArray modes;
    for (auto it = ops.cbegin(); it != ops.cend(); ++it) {
        const auto id = it.value().id();
        if (seen.contains(id) || !validBlend(id, image->colorSpace())) continue;
        seen.insert(id);
        modes.append(QJsonObject{{"id", id}, {"name", it.value().name()}, {"category", it.key().id()}});
    }
    return {{"modes", modes}};
}

QJsonObject createClippingGroup(KisView *view, KisNodeSP base, const QJsonObject &p)
{
    KisImageSP image = view->image();
    const auto groupName = p["group_name"].toString(), layerName = p["new_name"].toString();
    require(!groupName.isEmpty() && !layerName.isEmpty() && groupName != layerName,
            -32602, "Specify distinct group and paint layer names");
    for (const auto &node : layersOf(image->root())) {
        require(node->name() != groupName && node->name() != layerName,
                -32602, "Duplicate layer name: " + node->name());
    }

    // Moving a backdrop-dependent layer into an isolated group would change
    // its appearance even before the artist paints the first clipped stroke.
    auto *baseGroup = qobject_cast<KisGroupLayer *>(base.data());
    auto *layer = qobject_cast<KisLayer *>(base.data());
    require(baseGroup || qobject_cast<KisPaintLayer *>(base.data()), -32003,
            "Clipping requires a paint layer or group");
    require(!baseGroup || !baseGroup->passThroughMode(), -32003, "Cannot isolate a pass-through group");
    require(layer->compositeOpId() == COMPOSITE_OVER && !layer->channelFlags().count(false),
            -32003, "Clipping requires a normal base with all channels enabled and no alpha inheritance");
    const auto style = layer->layerStyle();
    require(!style || !style->isEnabled() || style->isEmpty(), -32003, "Cannot isolate a styled base");

    auto parent = base->parent();
    KisGroupLayerSP group = new KisGroupLayer(image, groupName, 255);
    KisPaintLayerSP paint = new KisPaintLayer(image, layerName, qRound(p["opacity"].toDouble(1) * 255));
    paint->setCompositeOpId(p["blend_mode"].toString(COMPOSITE_OVER));
    paint->disableAlphaChannel(true);
    require(parent && parent->allowAsChild(group) && group->allowAsChild(base) && group->allowAsChild(paint),
            -32003, "Invalid clipping group placement");

    // Inserting above the base preserves its previous sibling for undo.
    // Reparent the original node so its UUID, pixels and masks all survive.
    using Add = KisImageLayerAddCommand;
    auto *undo = image->undoAdapter();
    undo->beginMacro(kundo2_i18n("Create Clipping Group"));
    undo->addCommand(new Add(image, group, parent, base,
                             Add::DoRedoUpdates | Add::DoUndoUpdates | Add::DontActivateOnAddition));
    undo->addCommand(new KisImageLayerMoveCommand(image, base, group, KisNodeSP()));
    undo->addCommand(new Add(image, paint, group, base));
    undo->endMacro();
    return {{"ok", true}, {"group_uuid", group->uuid().toString()}, {"layer_uuid", paint->uuid().toString()}};
}
}

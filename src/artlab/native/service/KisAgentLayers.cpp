// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentSelection.h"
#include "KisAgentLayerGeometry.h"
#include "KisAgentWarp.h"
#include "KisDocument.h"
#include "KisView.h"
#include "KisViewManager.h"
#include "kis_image.h"
#include "kis_node_commands_adapter.h"
#include "kis_node_manager.h"
#include "kis_paint_layer.h"
#include "kis_undo_adapter.h"
#include "kis_group_layer.h"
#include "kis_paint_device.h"
#include "kis_meta_data_merge_strategy_registry.h"
#include <QFileInfo>
#include <QSet>
#include <functional>

namespace KisAgent {
KisNodeList layersOf(KisNodeSP parent)
{
    KisNodeList result;
    for (auto n = parent->lastChild(); n; n = n->prevSibling()) {
        if (n->isFakeNode()) continue;
        result << n;
        result.append(layersOf(n));
    }
    return result;
}

KisNodeSP namedLayer(KisImageSP image, const QString &name)
{
    KisNodeSP found;
    for (auto n : layersOf(image->root())) {
        if (n->name() != name) continue;
        require(!found, -32003, "Ambiguous layer name: " + name);
        found = n;
    }
    require(bool(found), -32003, "Unknown layer: " + name);
    return found;
}

KisNodeSP foregroundLayer(KisImageSP image, const QString &uuid)
{
    const QUuid id(uuid);
    KisNodeSP found;
    for (auto node : layersOf(image->root())) {
        if (node->uuid() != id) continue;
        require(!found, -32003, "Ambiguous layer UUID");
        found = node;
    }
    require(!id.isNull() && found &&
            (qobject_cast<KisPaintLayer *>(found.data()) || qobject_cast<KisGroupLayer *>(found.data())),
            -32003, "Expected an existing paint layer or group in the bound document");
    return found;
}

namespace {
void requireUnlocked(KisNodeSP node)
{
    for (auto n = node; n; n = n->parent())
        require(!n->userLocked(), -32003, "The target or its group is locked");
}

void requireUnlockedChildren(KisNodeSP node)
{
    for (const auto &child : layersOf(node))
        require(!child->userLocked(), -32003, "A child of the target is locked");
}

QJsonObject description(KisNodeSP n, KisNodeSP active, int depth)
{
    auto *paint = qobject_cast<KisPaintLayer *>(n.data());
    auto *layer = qobject_cast<KisLayer *>(n.data());
    return {{"group",bool(qobject_cast<KisGroupLayer *>(n.data()))},{"alpha_locked",paint && paint->alphaLocked()},
            {"inherit_alpha",layer && layer->alphaChannelDisabled()},
            {"parent",n->parent() && n->parent()->parent() ? QJsonValue(n->parent()->name()) : QJsonValue::Null},
            {"parent_uuid",n->parent() && n->parent()->parent() ? QJsonValue(n->parent()->uuid().toString()) : QJsonValue::Null},
            {"name",n->name()},{"uuid",n->uuid().toString()},{"type",n->metaObject()->className()},
            {"depth",depth},{"visible",n->visible()},{"locked",n->userLocked()},{"opacity",n->opacity()/255.0},
            {"blend_mode",n->compositeOpId()},{"active",n == active},{"editable",n->isEditable() && bool(n->paintDevice())}};
}

class LayerChange : public KUndo2Command
{
public:
    LayerChange(std::function<void(bool)> apply)
        : KUndo2Command(kundo2_i18n("Change Layer")), m_apply(std::move(apply)) {}
    void redo() override { m_apply(true); }
    void undo() override { m_apply(false); }
private:
    std::function<void(bool)> m_apply;
};

}

void applyLayerProperties(KisNodeSP node, const QJsonObject &p, bool loading)
{
    if (p.contains("name")) node->setName(p["name"].toString());
    if (p.contains("opacity")) node->setOpacity(qRound(p["opacity"].toDouble()*255));
    if (p.contains("blend_mode")) node->setCompositeOpId(p["blend_mode"].toString());
    if (p.contains("locked")) node->setUserLocked(p["locked"].toBool());
    if (p.contains("visible")) node->setVisible(p["visible"].toBool(), loading);
    if (p.contains("alpha_locked"))
        if (auto *paint = qobject_cast<KisPaintLayer *>(node.data())) paint->setAlphaLocked(p["alpha_locked"].toBool());
    if (p.contains("inherit_alpha"))
        if (auto *layer = qobject_cast<KisLayer *>(node.data())) layer->disableAlphaChannel(p["inherit_alpha"].toBool());
    if (!loading) node->setDirty();
}

namespace {
QString uniqueName(const QString &stem, QSet<QString> &used, bool exact)
{
    QString name = stem;
    for (int suffix = 2; used.contains(name); ++suffix) {
        require(!exact, -32602, "Duplicate layer name: " + name);
        name = stem + " " + QString::number(suffix);
    }
    used.insert(name);
    return name;
}

struct Position { KisNodeSP parent, anchor; };

Position relativePosition(KisNodeSP target, const QString &placement)
{
    if (placement == "inside") {
        require(qobject_cast<KisGroupLayer *>(target.data()), -32003, "Target layer for 'inside' placement must be a group layer");
        return {target, target->lastChild()};
    }
    return {target->parent(), placement == "above" ? target : target->prevSibling()};
}

Position insertPosition(KisView *view, const QJsonObject &p)
{
    const auto placement = p["placement"].toString("above");
    const auto name = p["reference_layer"].toString(p["above_layer"].toString());
    auto ref = p.contains("reference_uuid") ? foregroundLayer(view->image(), p["reference_uuid"].toString())
        : name.isEmpty() ? view->currentNode() : namedLayer(view->image(), name);
    auto root = view->image()->root();
    if (!ref || placement == "top" || placement == "bottom") {
        auto parent = ref && !name.isEmpty() ? ref->parent() : root;
        return {parent, placement == "bottom" ? KisNodeSP() : parent->lastChild()};
    }
    return relativePosition(ref, placement);
}

QImage importPixels(KisImageSP image, const QFileInfo &file, const QJsonObject &p)
{
    QImage pixels(file.absoluteFilePath());
    require(file.isFile() && !pixels.isNull(), -32003, "Could not load " + file.absoluteFilePath());
    if (p.contains("width") && p.contains("height"))
        pixels = pixels.scaled(p["width"].toInt(), p["height"].toInt(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    else if (p.contains("width")) pixels = pixels.scaledToWidth(p["width"].toInt(), Qt::SmoothTransformation);
    else if (p.contains("height")) pixels = pixels.scaledToHeight(p["height"].toInt(), Qt::SmoothTransformation);
    else if (p["fit_canvas"].toBool()) pixels = pixels.scaled(image->size(), Qt::KeepAspectRatio, Qt::SmoothTransformation);
    pixels = pixels.convertToFormat(QImage::Format_ARGB32);
    require(!pixels.isNull(), -32003, "Could not size the imported image");
    return pixels;
}
}

static QJsonArray describeLayers(KisView *v, bool includeBounds)
{
    QJsonArray layers;
    const auto root = v->image()->root();
    const auto nodes = layersOf(root);
    // Only an explicit list needs exact paint bounds. Do not scan each
    // device when saving a history frame after every stroke.
    QHash<KisNode *, QRect> bounds;
    if (includeBounds) {
        for (auto it = nodes.crbegin(); it != nodes.crend(); ++it) {
            auto node = *it;
            if (auto *paint = qobject_cast<KisPaintLayer *>(node.data()))
                bounds[node.data()] = paint->paintDevice()->exactBounds();
            if (auto parent = node->parent()) bounds[parent.data()] |= bounds.value(node.data());
        }
    }
    for (auto node : nodes) {
        int depth = 0;
        for (auto parent = node->parent(); parent && parent != root; parent = parent->parent()) ++depth;
        auto item = description(node, v->currentNode(), depth);
        const auto warp = warpRecipe(v->image(), node);
        if (!warp.isEmpty()) item["warp"] = warp;
        if (includeBounds) item["paint_bounds"] = paintBounds(bounds.value(node.data()));
        layers.append(item);
    }
    return layers;
}

QJsonArray layerList(KisView *v)
{
    return describeLayers(v, false);
}

QJsonObject Workspace::layers(const QString &method, const QJsonObject &p)
{
    auto *v = view();
    auto image = v->image();
    auto *undo = image->undoAdapter();
    auto *stack = v->document()->undoStack();
    flushCanvas();
    if (p.contains("expected_layer_uuid")) {
        require(namedLayer(image, p["name"].toString())->uuid() == QUuid(p["expected_layer_uuid"].toString()),
                -32004, "The target layer has changed");
    }
    if (method.startsWith("selection.")) {
        require(!pixelState(), -32003, "Global selections require paint mode");
        if (method == "selection.preview") return previewSelection(image, p);
        if (method == "selection.store") {
            const auto parent = m_foreground ? foregroundLayer(image, p["target_uuid"].toString())
                                             : namedLayer(image, p["name"].toString());
            if (p["action"] == "save") requireUnlocked(parent);
            const auto result = storeSelection(image, parent, p);
            flushCanvas();
            return result;
        }
        if (method != "selection.info") {
            changeSelection(image, method, p);
            flushCanvas();
        }
        return selectionInfo(image, p);
    }
    if (method.startsWith("history.")) {
        const bool backwards = method == "history.undo";
        int count = 0;
        for (int i = 0; i < p["steps"].toInt(1) && (backwards ? stack->canUndo() : stack->canRedo()); ++i) {
            const int index = stack->index();
            if (backwards) stack->undo(); else stack->redo();
            flushCanvas();
            if (index == stack->index()) break;
            ++count;
        }
        syncForeground();
        return {{"ok",true},{backwards ? "undone" : "redone",count},{"can_undo",stack->canUndo()},{"can_redo",stack->canRedo()}};
    }
    if (method == "layer.list") return {{"layers",describeLayers(v, true)}};
    if (method == "layer.blend_modes") {
        require(!pixelState(), -32003, "Blend modes require paint mode");
        return blendModes(image);
    }
    auto name = p["name"].toString();
    const bool import = method == "layer.import_image", duplicate = method == "layer.duplicate";
    const bool create = method == "layer.create" || import;
    const auto state = pixelState();
    require(!state || !import, -32003, "External image layer import requires paint mode");
    require(!state || method != "layer.merge_down", -32003, "Layer merge_down requires paint mode");
    require(!state || p["layer_type"] != "group", -32003, "Group layers require paint mode");
    require(!state || (!p["alpha_locked"].toBool() && !p["inherit_alpha"].toBool()), -32003,
            "Alpha locking and inheritance require paint mode");
    const auto blend = p["blend_mode"].toString("normal");
    require(!state || (p["opacity"].toDouble(1) == 1 && blend == "normal"), -32003,
            "True pixel documents require opaque normal layers");
    require(!p.contains("blend_mode") || validBlend(blend,image->colorSpace()), -32602, "Unknown layer blend mode");

    KisNodeSP node;
    if (!create) {
        node = m_foreground ? foregroundLayer(image, p["target_uuid"].toString()) : namedLayer(image, name);
        name = node->name();
        if (method == "layer.fill") {
            require(!state, -32003, "Lasso fill requires paint mode");
            requireUnlocked(node);
            require(node->visible(true), -32003, "The target layer or its group is hidden");
            const auto result = fillSelection(image, node, p);
            flushCanvas();
            return result;
        }
        if (method == "layer.filter" || method == "layer.filter_preview") {
            require(!state, -32003, "Filters require paint mode");
            requireUnlocked(node);
            require(node->visible(true), -32003, "The target layer or its group is hidden");
            const bool preview = method == "layer.filter_preview";
            auto result = filterPaint(image, node, p, preview);
            if (!preview) flushCanvas();
            return result;
        }
        if (method == "layer.clip" || method == "layer.transform") {
            require(!state, -32003, "Clipping and transforms require paint mode");
            requireUnlocked(node);
            requireUnlockedChildren(node);
            require(node->visible(true), -32003, "The target layer or its group is hidden");
            const bool clip = method == "layer.clip";
            auto result = clip ? createClippingGroup(v, node, p) : transformPaint(image, node, p);
            flushCanvas();
            if (clip) {
                auto created = foregroundLayer(image, result["layer_uuid"].toString());
                m_main->viewManager()->nodeManager()->slotNonUiActivatedNode(created);
            }
            return result;
        }
        if (method == "layer.mask" || method == "layer.filter_mask") {
            require(!state, -32003, "Masks require paint mode");
            if (method == "layer.mask" && p["action"] == "observe")
                return editTransparencyMask(v, node, p);
            requireUnlocked(node);
            auto result = method == "layer.mask" ? editTransparencyMask(v, node, p) : editFilterMask(image, node, p);
            flushCanvas();
            if (!v->currentNode()) m_main->viewManager()->nodeManager()->slotNonUiActivatedNode(node);
            return result;
        }
        if (m_foreground && method != "layer.select") {
            const bool unlocking = method == "layer.update" && p["locked"] == false;
            requireUnlocked(unlocking ? node->parent() : node);
            if (method == "layer.delete" || method == "layer.reorder" || method == "layer.merge_down")
                requireUnlockedChildren(node);
        }
    }
    QSet<QString> used;
    if (create || duplicate || p.contains("new_name")) {
        for (auto n : layersOf(image->root()))
            if (duplicate || n != node) used.insert(n->name());
    }
    QString newName = p["new_name"].toString(name);
    if (!duplicate && p.contains("new_name")) uniqueName(newName, used, true);
    auto *manager = m_main->viewManager()->nodeManager();
    KisNodeCommandsAdapter adapter(m_main->viewManager());
    QSize importedSize;
    if (create || duplicate) {
        const auto source = node;
        const Position pos = duplicate ? Position{node->parent(), node} : insertPosition(v, p);
        if (m_foreground) requireUnlocked(pos.parent);
        if (duplicate) {
            newName = uniqueName(p["new_name"].toString(name + " copy"), used, p.contains("new_name"));
            node = source->clone();
            for (auto child : layersOf(node)) child->setName(uniqueName(child->name() + " copy", used, false));
            node->setName(newName);
        } else {
            const QFileInfo file(p["path"].toString());
            QString stem = file.completeBaseName();
            if (stem.isEmpty()) stem = "Imported Image";
            newName = uniqueName(p["name"].toString(stem), used, p.contains("name"));
            if (p["layer_type"] == "group") {
                require(!p["alpha_locked"].toBool(), -32602, "Alpha locking requires a paint layer");
                node = new KisGroupLayer(image, newName, 255);
            } else {
                node = new KisPaintLayer(image, newName, 255);
                if (import) {
                    const auto pixels = importPixels(image, file, p);
                    const bool center = p["fit_canvas"].toBool() && !p.contains("offset_x") && !p.contains("offset_y");
                    const int x = center ? (image->width()-pixels.width())/2 : p["offset_x"].toInt();
                    const int y = center ? (image->height()-pixels.height())/2 : p["offset_y"].toInt();
                    node->paintDevice()->convertFromQImage(pixels, nullptr, x, y);
                    importedSize = pixels.size();
                }
            }
            applyLayerProperties(node,p);
        }
        require(pos.parent && pos.parent->allowAsChild(node), -32003, "Invalid parent for this layer");
        undo->beginMacro(duplicate ? kundo2_i18n("Duplicate Layer") : kundo2_i18n("Create Layer"));
        adapter.addNode(node, pos.parent, pos.anchor);
        if (state) {
            // True pixel documents contain only paint layers at the root.
            auto next = *state;
            next.bindings[node->uuid()] = duplicate ? next.bindings.value(source->uuid()) : QVector<int>(next.cellCount(), -1);
            if (duplicate && next.overrides.contains(source->uuid()))
                next.overrides[node->uuid()] = next.overrides.value(source->uuid());
            auto *command = new KUndo2Command();
            attachPixelState(command,state,next);
            undo->addCommand(command);
        }
        undo->endMacro();
        flushCanvas();
        manager->slotNonUiActivatedNode(node);
    } else if (method == "layer.select") {
        const auto previous = v->currentNode();
        if (node != previous) {
            QPointer<KisNodeManager> selection(manager);
            QPointer<KisView> origin(v);
            undo->addCommand(new LayerChange([selection,origin,node,previous](bool forward) {
                // Document undo can outlive a view or run in another window.
                if (selection && origin && origin->mainWindow() && origin->mainWindow()->activeView() == origin)
                    selection->slotNonUiActivatedNode(forward ? node : previous);
            }));
        }
        return {{"ok",true},{"active_layer",node->name()}};
    } else if (method == "layer.update") {
        require(!p["alpha_locked"].toBool() || qobject_cast<KisPaintLayer *>(node.data()), -32602, "Alpha locking requires a paint layer");
        auto after = p;
        after["name"] = newName;
        const auto before = description(node,v->currentNode(),0);
        undo->addCommand(new LayerChange([node,before,after](bool forward) { applyLayerProperties(node, forward ? after : before); }));
    } else if (method == "layer.merge_down") {
        if (m_foreground) {
            auto reference = foregroundLayer(image, p["reference_uuid"].toString());
            require(reference == node->prevSibling() && qobject_cast<KisPaintLayer *>(node.data()) &&
                    qobject_cast<KisPaintLayer *>(reference.data()), -32003, "Expected the adjacent lower paint layer");
            // Krita can discard a hidden input instead of merging its pixels.
            require(node->visible(true) && reference->visible(true), -32003, "Both paint layers must be visible");
            requireUnlockedChildren(reference);
        }
        auto *layer = qobject_cast<KisLayer *>(node.data());
        auto *below = qobject_cast<KisLayer *>(node->prevSibling().data());
        require(layer && below, -32003, "No layer below to merge into");
        require(!layer->userLocked() && !below->userLocked(), -32003, "Cannot merge locked layers");
        image->mergeDown(layer, KisMetaData::MergeStrategyRegistry::instance()->get("Drop"));
        image->waitForDone();
    } else if (method == "layer.delete") {
        const auto subtree = layersOf(node) << node;
        const auto all = layersOf(image->root());
        const auto survivor = std::find_if(all.cbegin(), all.cend(), [&](KisNodeSP n) {
            return qobject_cast<KisPaintLayer *>(n.data()) && !subtree.contains(n);
        });
        require(survivor != all.cend(), -32003, "The document must retain a paint layer");
        // Removing the active group can leave the view without a current node.
        if (m_foreground && subtree.contains(v->currentNode()))
            manager->slotNonUiActivatedNode(*survivor);
        undo->beginMacro(kundo2_i18n("Delete Layer"));
        adapter.removeNode(node);
        if (state) {
            auto next = *state;
            for (auto n : subtree) { next.bindings.remove(n->uuid()); next.overrides.remove(n->uuid()); }
            auto *command = new KUndo2Command();
            attachPixelState(command,state,next);
            undo->addCommand(command);
        }
        undo->endMacro();
    } else {
        const auto placement = p["placement"].toString();
        auto parent = node->parent();
        KisNodeSP anchor = node->prevSibling();
        if (placement == "above" || placement == "below" || placement == "inside") {
            const auto target = m_foreground ? foregroundLayer(image, p["reference_uuid"].toString())
                                             : namedLayer(image,p["reference_layer"].toString());
            const auto pos = relativePosition(target, placement);
            require(target != node && !layersOf(node).contains(target), -32602, "Invalid reference layer");
            parent = pos.parent;
            anchor = pos.anchor;
            require(parent->allowAsChild(node), -32003, "Invalid parent for this layer");
        } else if (placement == "top") anchor = parent->lastChild();
        else if (placement == "bottom") anchor.clear();
        else if (placement == "up" && node->nextSibling()) anchor = node->nextSibling();
        else if (placement == "down" && anchor) anchor = anchor->prevSibling();
        if (m_foreground) requireUnlocked(parent);
        if (anchor != node && (parent != node->parent() || anchor != node->prevSibling()))
            adapter.moveNode(node,parent,anchor);
    }
    flushCanvas();
    const auto list = layerList(v);
    QJsonObject result{{"ok",true},{"layers",list}};
    if (import) {
        result["imported_width"] = importedSize.width();
        result["imported_height"] = importedSize.height();
    }
    if (create || duplicate) for (const auto &n : list) if (n.toObject()["uuid"] == node->uuid().toString()) result["layer"] = n;
    return result;
}
}

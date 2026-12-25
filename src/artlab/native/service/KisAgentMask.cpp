// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentSelection.h"
#include "KisAgentWorkspace.h"
#include "KisView.h"
#include "commands/kis_image_layer_add_command.h"
#include "commands/kis_image_layer_remove_command.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_selection.h"
#include "kis_sequential_iterator.h"
#include "kis_transaction.h"
#include "kis_transparency_mask.h"
#include "kis_undo_adapter.h"

namespace KisAgent {

namespace {
QJsonObject observeMask(KisImageSP image, KisTransparencyMaskSP mask, const QJsonObject &p)
{
    const auto area = cropArea(image->size(), p["crop_rect"].toObject());
    require(qint64(area.width()) * area.height() <= 64LL * 1024 * 1024, -32602,
            "Reduce the mask crop to 64 Mi pixels or less");
    const int limit = p["max_side"].toInt(1024);
    QImage frame(area.size(), QImage::Format_Grayscale8);
    require(!frame.isNull(), -32003, "Cannot allocate mask image");
    const auto pixels = mask->paintDevice();
    // Grayscale scanlines can have padding, unlike readBytes' packed buffer.
    for (int y = 0; y < area.height(); ++y)
        pixels->readBytes(frame.scanLine(y), area.x(), area.y() + y, area.width(), 1);
    if (qMax(area.width(), area.height()) > limit) {
        const double factor = double(limit) / qMax(area.width(), area.height());
        frame = frame.scaled(qMax(1, qRound(area.width()*factor)), qMax(1, qRound(area.height()*factor)),
                             Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    }
    auto result = pngBlock(frame);
    result["mask_uuid"] = mask->uuid().toString();
    result["area"] = QJsonObject{{"x", area.x()}, {"y", area.y()}, {"width", area.width()}, {"height", area.height()}};
    return result;
}
}

QJsonObject editTransparencyMask(KisView *view, KisNodeSP parent, const QJsonObject &p)
{
    const KisImageSP image = view->image();
    const bool create = p["action"] == "create", remove = p["action"] == "remove";
    const bool paint = p["action"] == "paint", observe = p["action"] == "observe";
    require(create || remove || paint || observe || p["action"] == "replace", -32602, "Unknown mask action");
    auto *group = qobject_cast<KisGroupLayer *>(parent.data());
    require(group || qobject_cast<KisPaintLayer *>(parent.data()), -32003, "A mask requires a paint layer or group");

    KisTransparencyMaskSP mask;
    if (create) {
        const auto name = p["mask_name"].toString();
        require(!name.isEmpty(), -32602, "Missing mask name");
        for (const auto &node : layersOf(image->root()))
            require(node->name() != name, -32602, "Duplicate layer name: " + name);
        mask = new KisTransparencyMask(image, name);
        require(parent->allowAsChild(mask), -32003, "The target cannot accept a transparency mask");
    } else {
        const QUuid id(p["mask_uuid"].toString());
        for (auto node = parent->firstChild(); node; node = node->nextSibling()) {
            if (node->uuid() != id) continue;
            require(!mask, -32003, "Ambiguous mask UUID");
            mask = qobject_cast<KisTransparencyMask *>(node.data());
            require(bool(mask), -32003, "Expected a transparency mask");
        }
        require(!id.isNull() && mask && (observe || !mask->userLocked()), -32003,
                "Missing or locked transparency mask on the specified parent");
        if (!remove)
            require(!mask->isAnimated() && mask->selection() && !mask->selection()->hasShapeSelection() &&
                    mask->paintDevice() && mask->paintDevice()->pixelSize() == 1,
                    -32003, "Expected a static pixel transparency mask");
        if (observe) return observeMask(image, mask, p);
    }

    auto *undo = image->undoAdapter();
    if (remove) {
        undo->addCommand(new KisImageLayerRemoveCommand(image, mask));
    } else if (paint) {
        require(!group || !group->passThroughMode(), -32003, "Pass-through groups bypass masks");
        require(mask->isEditable() && mask->visible(true), -32003, "Mask is hidden or cannot be edited");
        auto stroke = p;
        if (!stroke.contains("preset_name")) stroke["preset_name"] = "b) Basic-1";
        stroke["blend_mode"] = "normal";
        paintMaskLine(view, mask, stroke);
    } else {
        require(!group || !group->passThroughMode(), -32003, "Pass-through groups bypass masks");
        const auto selection = image->globalSelection();
        require(bool(selection), -32003, "A transparency mask requires a global selection");
        const auto pixels = selection->projection();
        // A nonzero default pixel can make even an empty inverted selection
        // report full image bounds. Check actual coverage before changing a mask.
        const QRect area = selection->selectedExactRect().intersected(image->bounds());
        const auto hasCoverage = [&] {
            if (area.isEmpty()) return false;
            KisSequentialConstIterator it(pixels, area);
            while (it.nextPixel())
                if (*it.rawDataConst()) return true;
            return false;
        };
        require(hasCoverage(), -32003, "No selected pixels inside the canvas");
        if (create) {
            // Snapshot the raster projection, keeping the global selection and
            // the active paint layer available for the following brush stroke.
            mask->initSelection(KisPaintDeviceSP(pixels), qobject_cast<KisLayer *>(parent.data()));
            using Add = KisImageLayerAddCommand;
            undo->addCommand(new Add(image, mask, parent, parent->lastChild(),
                                     Add::DoRedoUpdates | Add::DoUndoUpdates | Add::DontActivateOnAddition));
        } else {
            auto target = mask->selection()->pixelSelection();
            KisSelectionTransaction change(kundo2_i18n("Replace Transparency Mask"), target);
            target->applySelection(pixels, SELECTION_REPLACE);
            change.commit(undo);
            target->setDirty(image->bounds());
        }
    }
    return {{"ok", true}, {"mask_uuid", mask->uuid().toString()}, {"mask_name", mask->name()}};
}

}

// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentLayerGeometry.h"
#include "KisAgentWorkspace.h"
#include "KisAgentValidation.h"
#include "KisAgentWarp.h"
#include "KisAgentWarpField.h"
#include "KoColorSpaceRegistry.h"
#include "KoCompositeOpRegistry.h"
#include "commands/kis_image_layer_add_command.h"
#include "commands/kis_image_layer_move_command.h"
#include "kis_annotation.h"
#include "kis_default_bounds.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_painter.h"
#include "kis_perspectivetransform_worker.h"
#include "kis_psd_layer_style.h"
#include "kis_selection.h"
#include "kis_sequential_iterator.h"
#include "kis_transaction.h"
#include "kis_transparency_mask.h"
#include "kis_undo_adapter.h"
#include <QJsonDocument>
#include <QPolygonF>
#include <cmath>

namespace KisAgent {
namespace {
// The worker clips to the device bounds. Use the mapped extent, including
// pixels outside the canvas, so the next edit can bring them back.
class TransformBounds final : public KisDefaultBounds
{
public:
    explicit TransformBounds(QRect rect) : m_rect(rect) {}
    QRect bounds() const override { return m_rect; }
private:
    QRect m_rect;
};

QPointF coordinate(const QJsonValue &value)
{
    const auto point = value.toObject();
    return {point["x"].toDouble(), point["y"].toDouble()};
}

QTransform mapping(const QRectF &source, const QJsonObject &params)
{
    QTransform transform;
    if (params.contains("corners")) {
        QPolygonF dest;
        for (const auto &value : params["corners"].toArray()) dest << coordinate(value);
        // Both orientations are valid, but a folded quad has a pole inside
        // the source. Never feed it to the native perspective worker.
        double previous = 0;
        for (int i = 0; i < 4; ++i) {
            const auto a = dest[(i+1)%4] - dest[i];
            const auto b = dest[(i+2)%4] - dest[(i+1)%4];
            const double turn = a.x()*b.y() - a.y()*b.x();
            require(std::abs(turn) > 1e-6 && (!i || turn*previous > 0), -32602,
                    "Expected four ordered corners of a convex quadrilateral");
            previous = turn;
        }
        const QPolygonF src{source.topLeft(), source.topRight(), source.bottomRight(), source.bottomLeft()};
        require(QTransform::quadToQuad(src, dest, transform), -32602, "Degenerate perspective transform");
        // Equivalent homographies can have opposite signs. Qt clips points
        // whose homogeneous coordinate is negative.
        const auto center = source.center();
        if (transform.m13()*center.x() + transform.m23()*center.y() + transform.m33() < 0)
            transform *= -1.;
    } else {
        const auto pivot = params.contains("pivot") ? coordinate(params["pivot"]) : source.center();
        transform.translate(pivot.x() + params["dx"].toDouble(), pivot.y() + params["dy"].toDouble());
        transform.rotate(params["angle"].toDouble());
        transform.scale(params["scale_x"].toDouble(1), params["scale_y"].toDouble(1));
        transform.translate(-pivot.x(), -pivot.y());
    }
    require(transform.isInvertible() && !transform.isIdentity(), -32602, "Expected a nontrivial invertible transform");
    // API coordinates describe pixel edges. The worker samples integer centers.
    return QTransform::fromTranslate(.5, .5) * transform * QTransform::fromTranslate(-.5, -.5);
}

QRect outputArea(const QTransform &matrix, const QRect &input)
{
    // Include the one-pixel interpolation margin used by the worker.
    const QPolygonF region(QRectF(input.adjusted(-1, -1, 1, 1)));
    QPolygonF mapped;
    for (const auto &pt : region) {
        const double w = pt.x()*matrix.m13() + pt.y()*matrix.m23() + matrix.m33();
        require(w > 1e-8, -32602, "Perspective horizon crosses the paint bounds");
        const auto dst = matrix.map(pt);
        require(std::abs(dst.x()) <= 1000000 && std::abs(dst.y()) <= 1000000,
                -32602, "Transform exceeds the supported pixel coordinates");
        mapped << dst;
    }
    return mapped.boundingRect().toAlignedRect().adjusted(-1,-1,1,1);
}

struct Plane {
    KisPaintDeviceSP target;
    KisPixelSelectionSP mask;
    KisPaintDeviceSP scratch;
    QRect before, after;
};

QVector<Plane> collectPlanes(KisNodeSP root, KisSelectionSP selection, QRect *source)
{
    QVector<Plane> planes;
    KisNodeList nodes{root};
    if (!selection) nodes.append(layersOf(root));
    for (auto node : nodes) {
        require(!node->isAnimated(), -32003, "Only static layers can be transformed");
        Plane plane;
        if (auto *paint = qobject_cast<KisPaintLayer *>(node.data())) {
            require(!paint->channelLockFlags().count(false),
                    -32003, "Unlock paint channels before transforming");
            require(!selection || paint->selection() == selection, -32003, "A local selection takes precedence");
            plane.target = paint->paintDevice();
        } else if (auto *group = qobject_cast<KisGroupLayer *>(node.data())) {
            require(!selection && !group->passThroughMode(), -32003, "Expected an ordinary group and layer scope");
            continue;
        } else if (auto *mask = qobject_cast<KisTransparencyMask *>(node.data()); mask && node != root) {
            require(mask->selection() && !mask->selection()->hasShapeSelection(), -32003,
                    "Only pixel transparency masks can follow the layer");
            plane.mask = mask->selection()->pixelSelection();
            plane.target = plane.mask;
        } else {
            throw Error{-32003, "Expected static paint layers, ordinary groups and pixel transparency masks"};
        }
        require(plane.target && (selection || plane.target->defaultPixel().opacityF() == 0),
                -32003, "An entire layer or mask must have a transparent default pixel");
        plane.before = plane.target->exactBounds();
        if (plane.before.isEmpty()) continue;
        if (!plane.mask) *source |= plane.before;
        planes.append(plane);
    }
    require(!source->isEmpty(), -32003, "No paint to transform");
    if (selection) *source = selection->selectedExactRect();
    require(!source->isEmpty(), -32003, "The selection is empty");
    return planes;
}

bool hasPaintOnCanvas(const Plane &plane, const QRect &canvas)
{
    if (canvas.contains(plane.after)) return true;
    const auto overlap = plane.after.intersected(canvas);
    if (overlap.isEmpty()) return false;
    // Disconnected shapes can straddle the canvas with all paint outside.
    const auto *cs = plane.scratch->colorSpace();
    KisSequentialConstIterator it(plane.scratch, overlap);
    while (it.nextPixel())
        if (cs->opacityF(it.rawDataConst()) > 0) return true;
    return false;
}

void applyPlane(Plane &plane, KisSelectionSP selection, bool integerShift, KisUndoAdapter *undo)
{
    if (plane.mask) {
        KisSelectionTransaction change(plane.mask);
        if (integerShift) {
            plane.mask->moveTo(plane.scratch->offset());
        } else {
            plane.mask->clear();
            KisPainter::copyAreaOptimized(plane.after.topLeft(), plane.scratch, plane.mask, plane.after);
        }
        plane.mask->invalidateOutlineCache();
        change.commit(undo);
    } else {
        KisTransaction change(plane.target);
        if (selection) {
            plane.target->clearSelection(selection);
            KisPainter painter(plane.target);
            painter.bitBlt(plane.after.topLeft(), plane.scratch, plane.after);
            painter.end();
        } else if (integerShift) {
            // Move the actual device. Recopying exactBounds() would drop
            // RGB data in fully transparent pixels outside the visible ink.
            plane.target->moveTo(plane.scratch->offset());
        } else {
            plane.target->clear();
            KisPainter::copyAreaOptimized(plane.after.topLeft(), plane.scratch, plane.target, plane.after);
        }
        change.commit(undo);
    }
    // clearSelection already invalidates the selected source area.
    plane.target->setDirty(selection ? plane.after : (plane.before | plane.after));
}

QString recipeKey(KisNodeSP node)
{
    return "artlab_warp_" + node->uuid().toString(QUuid::WithoutBraces);
}

KisAnnotationSP recipeAnnotation(KisNodeSP result, const QJsonObject &recipe)
{
    return new KisAnnotation(recipeKey(result), "ArtLab local warp",
                             QJsonDocument(recipe).toJson(QJsonDocument::Compact));
}

// Reopening a KRA must never turn arbitrary image annotations into commands.
// Accept only the two identifiers and one bounded numerical control array.
bool validRecipe(KisNodeSP node, const QJsonObject &recipe)
{
    if (!node->parent() || !qobject_cast<KisPaintLayer *>(node.data())
        || !qobject_cast<KisGroupLayer *>(node->parent().data()) || recipe.size() != 3
        || recipe["group_uuid"] != node->parent()->uuid().toString()
        || !recipe.contains("source_uuid") || QUuid(recipe["source_uuid"].toString()).isNull()
        || recipe.contains("mesh") == recipe.contains("pushes")) return false;
    auto check = recipe;
    check.remove("group_uuid");
    check["name"] = "group";
    check["new_name"] = "output";
    check["previous_uuid"] = node->uuid().toString();
    check["scope"] = "layer";
    try {
        validate("layer.transform", check);
    } catch (const Error &) {
        return false;
    }
    return true;
}

class WarpState final : public KUndo2Command
{
public:
    WarpState(KisImageSP image, KisNodeSP hidden, KisAnnotationSP annotation)
        : m_image(image), m_hidden(hidden), m_annotation(annotation) {}
    void redo() override
    {
        m_hidden->setVisible(false);
        m_hidden->setDirty();
        m_image->addAnnotation(m_annotation);
    }
    void undo() override
    {
        m_image->removeAnnotation(m_annotation->type());
        m_hidden->setVisible(true);
        m_hidden->setDirty();
    }
private:
    KisImageWSP m_image;
    KisNodeSP m_hidden;
    KisAnnotationSP m_annotation;
};

void requirePlain(KisNodeSP node)
{
    auto *layer = qobject_cast<KisLayer *>(node.data());
    require(layer && !layer->isAnimated() && layer->compositeOpId() == COMPOSITE_OVER
            && !layer->channelFlags().count(false) && !layer->layerStyle(),
            -32003, "Warp requires ordinary static layers with all channels enabled");
}

QJsonObject localWarp(KisImageSP image, KisNodeSP node, const QJsonObject &p)
{
    require(!image->globalSelection(), -32003, "Clear the selection before warping");
    const auto newName = p["new_name"].toString(), groupName = p["group_name"].toString();
    const bool create = p.contains("group_name");
    for (const auto &other : layersOf(image->root()))
        require(other->name() != newName && (!create || other->name() != groupName),
                -32602, "Duplicate warp layer name");
    requirePlain(node);
    KisNodeSP source = node, hide = node, group;
    if (create) {
        group = new KisGroupLayer(image, groupName, 255);
        require(node->parent() && node->parent()->allowAsChild(group) && group->allowAsChild(node),
                -32003, "Invalid warp group placement");
    } else {
        group = node;
        const auto *g = qobject_cast<KisGroupLayer *>(group.data());
        require(g && !g->passThroughMode(), -32003, "Target the original warp group");
        source = foregroundLayer(image, p["source_uuid"].toString());
        hide = foregroundLayer(image, p["previous_uuid"].toString());
        require(source->parent() == group && !source->visible() && hide->parent() == group && hide->visible()
                && warpRecipe(image, hide)["source_uuid"] == source->uuid().toString(),
                -32003, "Expected the hidden source and visible previous output of this group");
        for (auto child = group->firstChild(); child; child = child->nextSibling())
            require(child == hide || (!child->visible() && qobject_cast<KisPaintLayer *>(child.data())),
                    -32003, "Keep only the previous result visible inside the warp group");
        requirePlain(source);
        requirePlain(hide);
        require(!hide->firstChild(), -32003, "Preserve masks on the previous result");
    }
    const auto *paint = qobject_cast<KisPaintLayer *>(source.data());
    require(paint && !source->firstChild() && !paint->channelLockFlags().count(false)
            && paint->paintDevice() && *paint->paintDevice()->colorSpace() == *image->colorSpace()
            && image->colorSpace()->id() == KoColorSpaceRegistry::instance()->rgb8()->id(),
            -32003, "Select an RGBA8 paint layer without masks or channel locks");

    Warp::Field field;
    const QString key = p.contains("mesh") ? "mesh" : "pushes";
    if (key == "mesh") field.mesh(p[key].toArray(), image->bounds());
    else field.liquify(p[key].toArray(), image->bounds());
    // Copy-on-write keeps off-canvas paint and unaffected tiles intact.
    KisPaintDeviceSP pixels = new KisPaintDevice(*paint->paintDevice());
    const auto affected = field.apply(pixels, image->bounds());
    require(!pixels->exactBounds().isEmpty(), -32003, "Warp would clear the whole layer");
    KisPaintLayerSP result = new KisPaintLayer(image, newName, source->opacity(), pixels);
    require(group->allowAsChild(result) && !image->annotation(recipeKey(result)),
            -32003, "Cannot insert the warp output here");
    const QJsonObject recipe{{"group_uuid", group->uuid().toString()},
                             {"source_uuid", source->uuid().toString()}, {key, p[key]}};
    auto *undo = image->undoAdapter();
    using Add = KisImageLayerAddCommand;
    undo->beginMacro(kundo2_i18n("Create Local Warp"));
    if (create) {
        undo->addCommand(new Add(image, group, node->parent(), node,
                                 Add::DoRedoUpdates | Add::DoUndoUpdates | Add::DontActivateOnAddition));
        undo->addCommand(new KisImageLayerMoveCommand(image, node, group, KisNodeSP()));
    }
    undo->addCommand(new WarpState(image, hide, recipeAnnotation(result, recipe)));
    undo->addCommand(new Add(image, result, group, hide));
    undo->endMacro();
    return {{"ok",true}, {"layer_uuid",result->uuid().toString()}, {"group_uuid",group->uuid().toString()},
            {"source_uuid",source->uuid().toString()}, {"hidden_uuid",hide->uuid().toString()},
            {"warp",recipe}, {"affected_bounds",paintBounds(affected)}, {"devices",1}};
}
}

QJsonObject warpRecipe(KisImageSP image, KisNodeSP node)
{
    if (!qobject_cast<KisPaintLayer *>(node.data())) return {};
    const auto annotation = image->annotation(recipeKey(node));
    if (!annotation || annotation->annotation().size() > 32768) return {};
    const auto recipe = QJsonDocument::fromJson(annotation->annotation()).object();
    if (!validRecipe(node, recipe)) return {};
    for (auto n = node->parent()->firstChild(); n; n = n->nextSibling())
        if (n != node && qobject_cast<KisPaintLayer *>(n.data()) && recipe["source_uuid"] == n->uuid().toString())
            return recipe;
    return {};
}

void restoreWarpRecipe(KisImageSP image, KisNodeSP node, const QJsonObject &recipe)
{
    require(validRecipe(node, recipe), -32003, "Invalid warp history");
    image->addAnnotation(recipeAnnotation(node, recipe));
}

QJsonObject transformPaint(KisImageSP image, KisNodeSP node, const QJsonObject &p)
{
    require(!image->wrapAroundModeActive(), -32003, "Disable wrap-around mode before transforming");
    if (p.contains("mesh") || p.contains("pushes")) return localWarp(image, node, p);
    KisSelectionSP selection;
    if (p["scope"] == "selection") {
        selection = image->globalSelection();
        require(selection && qobject_cast<KisPaintLayer *>(node.data()), -32003,
                "Selection transforms require a paint layer and an active global selection");
    }
    QRect source, result;
    auto planes = collectPlanes(node, selection, &source);
    const auto transform = mapping(source, p);
    const bool integerShift = transform.type() == QTransform::TxTranslate &&
        transform.dx() == std::round(transform.dx()) && transform.dy() == std::round(transform.dy());
    using Worker = KisPerspectiveTransformWorker;
    const auto sample = p["interpolation"] == "nearest" ? Worker::NearestNeighbour : Worker::Bilinear;
    // Preflight each participating device and prepare every output before
    // touching the document. Count source and destination work on all layers.
    qint64 remaining = 512LL * 1024 * 1024;
    bool paintOnCanvas = false;
    for (auto &plane : planes) {
        const auto area = selection ? source : plane.before;
        const auto mapped = outputArea(transform, area);
        remaining -= (qint64(area.width())*area.height() + qint64(mapped.width())*mapped.height())
                     * plane.target->pixelSize();
        require(remaining >= 0, -32003, "Transform exceeds the 512 MiB working pixel budget");
        if (selection) {
            plane.scratch = new KisPaintDevice(plane.target->colorSpace());
            KisPainter painter(plane.scratch, selection);
            painter.bitBlt(area.topLeft(), plane.target, area);
            painter.end();
            require(!plane.scratch->exactBounds().isEmpty(), -32003, "No selected paint to transform");
        } else {
            plane.scratch = new KisPaintDevice(*plane.target);
        }
        plane.scratch->setDefaultBounds(new TransformBounds(mapped));
        if (integerShift) {
            plane.scratch->moveTo(plane.scratch->offset() + QPoint(int(transform.dx()), int(transform.dy())));
        } else {
            Worker worker(plane.scratch, transform, true, nullptr);
            worker.run(sample);
        }
        plane.after = plane.scratch->exactBounds();
        require(!plane.after.isEmpty(), -32003, "Transform would erase all pixels of a layer or mask");
        if (!plane.mask) {
            result |= plane.after;
            paintOnCanvas = paintOnCanvas || hasPaintOnCanvas(plane, image->bounds());
        }
    }
    require(paintOnCanvas, -32003, "Transformed paint lies outside the canvas");
    auto *undo = image->undoAdapter();
    undo->beginMacro(kundo2_i18n("Transform Paint"));
    for (auto &plane : planes) applyPlane(plane, selection, integerShift, undo);
    undo->endMacro();
    return {{"ok",true}, {"layer_uuid",node->uuid().toString()}, {"source_bounds",paintBounds(source)},
            {"result_bounds",paintBounds(result)}, {"devices",int(planes.size())}};
}
}

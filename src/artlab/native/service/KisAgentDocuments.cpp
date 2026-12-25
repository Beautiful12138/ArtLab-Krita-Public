// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentForegroundProjects.h"
#include "KisAgentTileHistory.h"
#include "KisDocument.h"
#include "KisPart.h"
#include "KisView.h"
#include "KisViewManager.h"
#include "kis_node_manager.h"
#include "KoColorSpaceRegistry.h"
#include "KoDocumentInfo.h"
#include "kis_canvas2.h"
#include "kis_canvas_resource_provider.h"
#include "kis_image.h"
#include "kis_node.h"
#include "kis_paint_device.h"
#include "kis_zoom_manager.h"
#include <QCoreApplication>
#include <QFileInfo>
#include <QScopeGuard>
#include <QTemporaryDir>
#include <algorithm>
#include <memory>

namespace KisAgent {
QJsonObject Workspace::info()
{
    auto *v = view();
    auto *doc = v->document();
    auto image = v->image();
    const auto state = pixelState();
    const auto *resources = v->resourceProvider();
    auto name = doc->documentInfo()->aboutInfo("title");
    if (name.isEmpty()) name = doc->caption();
    QJsonObject result{{"name",name},{"mode",state ? "true_pixel" : "paint"},
        {"width",image->width()},{"height",image->height()},{"resolution_ppi",image->xRes()*72},
        {"path",doc->path()},{"modified",doc->isModified()},{"can_undo",doc->undoStack()->canUndo()},{"can_redo",doc->undoStack()->canRedo()},
        {"foreground_color",hexColor(resources->fgColor().toQColor())},{"background_color",hexColor(resources->bgColor().toQColor())},
        {"active_palette_index",nullableIndex(state ? state->active : -1)},{"brush",brushInfo(v)},{"layers",layerList(v)}};
    if (state) {
        auto grid = paletteInfo(*state);
        grid["grid_width"] = state->width;
        grid["grid_height"] = state->height;
        grid["pixel_scale"] = state->scale;
        result["true_pixel"] = grid;
    }
    return result;
}

QJsonObject Workspace::document(const QString &method, const QJsonObject &p)
{
    if (method == "document.create" || method == "document.open") {
        auto *part = KisPart::instance();
        std::unique_ptr<KisDocument> doc(part->createDocument());
        if (!m_foreground) doc->setFileBatchMode(true);
        PixelState state;
        QSharedPointer<TileHistory> continuation;
        const bool restoring = method == "document.open" && p.contains("history_step");
        if (method == "document.create") {
            if (p["mode"] == "true_pixel") state = createPixelState(p);
            const auto *cs = KoColorSpaceRegistry::instance()->rgb8();
            const auto fill = parseColor(p["fill_color"].toString(state ? "transparent" : "#FFFFFF"));
            const bool created = doc->newImage(p["name"].toString("Untitled"),
                state ? state->width*state->scale : p["width"].toInt(),
                state ? state->height*state->scale : p["height"].toInt(), cs,
                KoColor(state ? QColor(Qt::transparent) : fill, cs),
                state ? KisConfig::CANVAS_COLOR : KisConfig::RASTER_LAYER, state ? 1 : 2, {},
                p["resolution_ppi"].toDouble(state ? 72 : 300) / 72);
            require(created, -32003, "Could not create the document");
            if (state) {
                auto image = doc->image();
                auto layer = image->root()->lastChild();
                layer->setName("Layer 1");
                const int slot = fill.alpha() ? state->palette.indexOf(fill.rgb()) : -1;
                state->bindings.insert(layer->uuid(), QVector<int>(state->cellCount(),slot));
                if (fill.alpha()) {
                    layer->paintDevice()->fill(image->bounds(),KoColor(fill,cs));
                    if (fill.alpha() != 255)
                        for (int i = 0; i < state->cellCount(); ++i) state->overrides[layer->uuid()].insert(i,fill.rgba());
                }
                layer->setDirty(image->bounds());
                image->waitForDone();
            }
        } else if (restoring) {
            restoreHistory(doc.get(), QFileInfo(p["path"].toString()).absoluteFilePath(), p["history_step"].toInt(),
                           p["history_allow_incomplete"].toBool());
        } else {
            const auto path = QFileInfo(p["path"].toString()).absoluteFilePath();
            QByteArray original;
            if (m_foreground || p.contains("continue_history")) {
                // Avoid recovery dialogs and do not discard an autosave beside a KRA.
                doc->setFileBatchMode(true);
                original = projectDigest(path);
            }
            if (p.contains("continue_history")) {
                const QFileInfo archive(p["continue_history"].toString());
                require(qEnvironmentVariable("ARTLAB_TILE_HISTORY_DIR") != "off" &&
                        archive.isAbsolute() && archive.isFile() && !archive.isSymLink() &&
                        !QFileInfo(path).isSymLink(), -32004, "Choose an existing local v7 archive and KRA");
                for (const auto &other : KisPart::instance()->documents())
                    require(!other || other->path().isEmpty() || QFileInfo(other->path()) != QFileInfo(path),
                            -32004, "Close the existing KRA view before continuing its history");
                continuation = QSharedPointer<TileHistory>::create(archive.absoluteFilePath(),
                                                                  QString::fromLatin1(original.toHex()));
                continuation->check();
            }
            require(QFileInfo(path).isFile() && doc->openPath(path), -32003, "Could not open " + path);
            doc->image()->waitForDone();
            state = readPixelState(doc->image(), p);
            if (m_foreground || continuation) {
                if (m_foreground) doc->setFileBatchMode(false);
                require(!state && doc->mimeType() == "application/x-krita",
                        -32003, "Choose a native paint KRA");
                require(doc->warningMessage().isEmpty(), -32003, "KRA needs manual review: " + doc->warningMessage());
                require(original == projectDigest(path), -32004, "KRA changed while opening");
                rememberProject(doc.get(), original);
            }
            doc->undoStack()->clear();
            doc->setModified(false);
            if (continuation)
                require(TileHistory::supports(doc->image()), -32004, "Unsupported layers for history continuation");
        }
        require(m_main, -32003, "Window closed during document load");
        const auto *previous = m_main->activeView();
        auto invalidateOnError = qScopeGuard([&] {
            if (!m_foreground && (!m_main || m_main->activeView() != previous)) {
                m_references.clear();
                m_focus.clear();
                ++m_documentGeneration;
                ++m_frameRevision;
            }
        });
        auto *opened = doc.release();
        part->addDocument(opened);
        auto *active = m_main->addViewAndNotifyLoadingCompleted(opened);
        require(active && m_main->activeView() == active, -32003, "Could not activate the document view");
        if (state) {
            m_pixels.insert(opened,state);
            connect(opened, &QObject::destroyed, this, [this,opened] { m_pixels.remove(opened); });
        }
        // Deliver Krita's queued shape and active-node notifications inside this RPC.
        flushCanvas();
        if (!active->currentNode() || (restoring && opened->preActivatedNode() &&
                                       active->currentNode() != opened->preActivatedNode())) {
            auto initial = opened->preActivatedNode();
            if (!initial) initial = opened->image()->root()->lastChild();
            m_main->viewManager()->nodeManager()->slotNonUiActivatedNode(initial);
        }
        require(bool(active->currentNode()), -32003, "Initial layer activation failed");
        if (state && !state->unboundForeground.isValid())
            state->unboundForeground = active->resourceProvider()->fgColor().toQColor();
        syncForeground();
        if (!m_foreground) active->canvasBase()->canvasWidget()->setFocus(Qt::OtherFocusReason);
        active->zoomManager()->slotZoomToFit();
        flushCanvas();
        if (continuation) {
            require(m_main && m_main->activeView() == active && !opened->isModified() &&
                    TileHistory::supports(active->image()), -32004,
                    "KRA changed or contains unsupported layers. History was not resumed");
            m_histories.insert(opened, continuation);
        }
        if (restoring) opened->setModified(true);
        invalidateOnError.dismiss();
        auto details = info();
        if (method == "document.open" && !opened->warningMessage().isEmpty())
            details["load_warning"] = true;
        return {{"ok",true},{"document",details}};
    }
    auto *v = view();
    auto *doc = v->document();
    auto image = v->image();
    flushCanvas();
    if (method == "document.close") {
        require(p["force"].toBool(true) || !doc->isModified(), -32004, "Document has unsaved changes");
        if (m_recording.running()) m_recording.stop();
        doc->waitForSavingToComplete();
        doc->setModified(false);
        v->closeView();
        QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
        if (!m_main->activeView() && m_project.priority > 1) {
            m_project.priority = std::min(m_project.priority, 1);
            ++m_project.revision;
            ++m_metaRevision;
        }
        syncForeground();
        return {{"ok",true}};
    }
    if (method == "document.save" || method == "document.export") {
        const QFileInfo file(p["path"].toString());
        const bool kra = file.suffix().compare("kra",Qt::CaseInsensitive) == 0;
        const QByteArray mime = kra ? "application/x-krita" : "image/png";
        const bool copy = p["copy_only"].toBool() || method == "document.export";
        const auto history = m_histories.value(doc);
        if (!m_foreground && kra && history) {
            const QFileInfo target(file.absoluteFilePath());
            const bool update = !copy && !doc->path().isEmpty() &&
                (target.absoluteFilePath() == QFileInfo(doc->path()).absoluteFilePath() ||
                 target == QFileInfo(doc->path()));
            if (update) history->check();
            checkDestination(target, doc, update);
            require(target.absoluteDir().mkpath("."), -32003, "Could not create output directory");
            QTemporaryDir dir(target.absolutePath() + "/.artlab-XXXXXX");
            require(dir.isValid(), -32003, "Could not stage KRA");
            const QString staged = dir.filePath("copy.kra");
            require(doc->exportDocumentSync(staged, mime), -32003, "Could not stage KRA");
            QJsonObject saved{{"ok", true}, {"path", file.absoluteFilePath()},
                              {"width", image->width()}, {"height", image->height()}};
            checkDestination(QFileInfo(target.absoluteFilePath()), doc, update);
            if (copy) {
                require(QFile::rename(staged, target.absoluteFilePath()), -32003, "Could not publish a new copy");
            } else {
                const auto digest = projectDigest(staged);
                if (update) history->checkUpdate();
                publishProject(doc, staged, target, update, saved);
                history->recordProject(digest, saved);
            }
            return saved;
        }
        if (copy) {
            require(doc->path().isEmpty() || file != QFileInfo(doc->path()), -32602, "A copy requires a separate output path");
            require(file.absoluteDir().mkpath("."), -32003, "Could not create output directory");
        }
        if (method == "document.export" && !kra) {
            const auto area = cropArea(image->size(), p["crop_rect"].toObject());
            const auto pixels = observationDevice(image, p, area)->convertToQImage(nullptr, area);
            return {{"ok",true},{"path",savePng(pixels,file.absoluteFilePath())},{"width",pixels.width()},{"height",pixels.height()}};
        }
        std::unique_ptr<KisDocument> snapshot;
        if (m_foreground) {
            snapshot.reset(doc->lockAndCloneForSaving());
            require(bool(snapshot), -32003, "Could not snapshot the foreground document");
            doc = snapshot.get();
        }
        if (auto state = pixelState()) {
            verifyPixelImage(image,*state);
            // Adding the palette annotation marks its image modified. Annotate only the copy.
            if (copy && kra) {
                snapshot.reset(doc->lockAndCloneForSaving());
                require(bool(snapshot), -32003, "Could not snapshot the document for export");
                doc = snapshot.get();
            }
            if (kra) writePixelAnnotation(doc->image(),*state);
        }
        const auto path = file.absoluteFilePath();
        doc->setFileBatchMode(true);
        require(doc->exportDocumentSync(path, mime), -32003, "Could not write " + path + " " + doc->errorMessage());
        QJsonObject saved{{"ok",true},{"path",path},{"width",image->width()},{"height",image->height()}};
        if (kra && !copy) {
            doc->setPath(path);
            doc->setMimeType(mime);
            doc->setModified(false);
        }
        return saved;
    }
    auto details = info();
    details["history"] = historyStatus(v->document());
    return details;
}
}

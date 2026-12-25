// SPDX-License-Identifier: GPL-2.0-or-later
// Drive the production writer with deterministic blocks, without a brush engine.
#include "KisAgentTileStore.h"
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QDebug>
#include <QThread>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    if (argc != 3) return 2;
    const int count = app.arguments().at(2).toInt();
    if (count < 1 || count > 1000000) return 2;
    const QString id = "55a26036-63fd-4335-8059-c920b2ee5f05";
    const QJsonObject layer{{"uuid", id}, {"name", "Ink"}, {"type", "KisPaintLayer"},
        {"x", 0}, {"y", 0}, {"depth", 0}, {"parent", QJsonValue::Null}, {"group", false},
        {"active", true}, {"visible", true}, {"locked", false}, {"alpha_locked", false},
        {"inherit_alpha", false}, {"opacity", 1.0}, {"blend_mode", "normal"}, {"default_pixel", "00000000"}};
    const QJsonObject creation{{"width", 64}, {"height", 64}, {"name", "Synthetic"}};
    const auto archive = app.arguments().at(1);
    const QString digest(64, 'a'); // Synthetic KRA save anchor for the second session.
    KisAgent::TileStore writer(archive);
    QElapsedTimer timer;
    timer.start();
    QByteArray texture(64 * 64 * 4, Qt::Uninitialized);
    for (int i = 0; i < texture.size(); ++i) texture[i] = char(i * 31);
    for (int step = 0; step <= count; ++step) {
        // A synthetic tight loop can outrun synchronous disk commits. Throttle
        // this producer outside the UI writer's bounded enqueue wait.
        while (writer.error().isEmpty() && writer.status()["pending_bytes"].toInteger() > 16 * 1024 * 1024)
            QThread::msleep(1);
        KisAgent::HistoryFrame frame;
        frame.fullSnapshot = !step;
        frame.paintLayers.insert(id);
        frame.metadata = {{"width", 64}, {"height", 64}, {"layers", QJsonArray{layer}},
                          {"method", step ? "test.block" : "document.create"}, {"snapshot_step", 0},
                          {"params", step ? QJsonObject{{"step", step}} : creation}};
        if (!step) {
            frame.metadata["full_snapshot"] = true;
            frame.metadata["session_id"] = QString(32, 'b');
        }
        // One materialized BGRA8 block per step, each pixel encodes the sequence.
        QByteArray pixels(64*64*4, Qt::Uninitialized);
        for (int i = 0; i < pixels.size(); i += 4) {
            pixels[i] = char(step);
            pixels[i+1] = char(step >> 8);
            pixels[i+2] = char(step >> 16);
            pixels[i+3] = char(255);
        }
        frame.tiles.append({id, QPoint(0, 0), pixels});
        if (step <= 5) {
            // A small edit to a patterned off-canvas tile favors XOR over full compression.
            texture[0] = char(step);
            frame.tiles.append({id, QPoint(-1, 0), texture});
        }
        if (!writer.append(std::move(frame))) {
            qCritical() << "History rejected synthetic step" << step << writer.error();
            return 1;
        }
    }
    if (!writer.recordSave(digest, count)) {
        qCritical() << "History rejected synthetic save" << writer.error();
        return 1;
    }
    writer.finish();
    if (!writer.error().isEmpty()) {
        qCritical() << writer.error();
        return 1;
    }
    qInfo() << count + 1 << "native transactions in" << timer.elapsed() << "ms";
    KisAgent::TileStore resumed(archive, digest);
    if (resumed.firstStep() != count + 1) return 1;
    KisAgent::HistoryFrame baseline;
    baseline.fullSnapshot = true;
    baseline.paintLayers.insert(id);
    baseline.metadata = {{"width", 64}, {"height", 64}, {"layers", QJsonArray{layer}},
                         {"method", "session.begin"}, {"params", QJsonObject{}}, {"parent_step", count},
                         {"session_id", QString(32, 'c')}, {"kra_sha256", digest},
                         {"full_snapshot", true}, {"snapshot_step", count + 1}};
    // A full snapshot also drops old references, including a now empty layer.
    if (!resumed.append(std::move(baseline))) return 1;
    resumed.finish();
    if (!resumed.error().isEmpty()) {
        qCritical() << resumed.error();
        return 1;
    }
}

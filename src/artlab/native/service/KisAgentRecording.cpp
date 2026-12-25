// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentRecording.h"
#include "KisAgentWorkspace.h"
#include <QCryptographicHash>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QSaveFile>
#include <QtEndian>
#include <cmath>
#include <cstring>

namespace KisAgent {
namespace {
QString hash(QByteArrayView bytes)
{
    return QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
}
QByteArray json(const QJsonObject &value)
{
    return QJsonDocument(value).toJson(QJsonDocument::Compact) + '\n';
}
}

void Recording::checkIO(bool success, const QString &operation)
{
    if (!success) {
        m_error = "Recording I/O failed: " + operation;
        throw Error{-32003, m_error};
    }
}

void Recording::start(const QJsonObject &p)
{
    require(!running(), -32004, "Recording is already running");
    QDir dir(QFileInfo(p["output_dir"].toString()).absoluteFilePath());
    require(dir.mkpath("."), -32602, "Could not create recording directory");
    auto lock = std::make_unique<QLockFile>(dir.filePath(".recording.lock"));
    require(lock->tryLock(0), -32004, "Recording directory is in use");
    const auto entries = dir.entryList(QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot);
    for (const auto &name : entries) {
        if (name == ".recording.lock") continue;
        require(p["overwrite"].toBool(), -32602, "Recording directory must be empty");
        static const QRegularExpression base("^base_[0-9]{4,}\\.png$");
        const auto info = QFileInfo(dir.filePath(name));
        require(info.isFile() && !info.isSymLink() &&
                (name == "manifest.json" || name == "events.jsonl" || name == "patches.bin" || base.match(name).hasMatch()),
                -32602, "Directory contains files outside the recording bundle");
    }
    m_dir = dir;
    m_error.clear();
    m_bases = {};
    m_indexHash.reset();
    m_previous = {};
    m_finalHash.clear();
    m_mode = "none";
    m_operations = m_frames = 0;
    m_baseBytes = 0;
    m_inOperation = false;
    m_scale = 1;
    m_substrokes = p["substrokes"].toBool(true);
    m_limit = p["max_substrokes"].toInt(12);
    m_stepCells = p["substroke_step_cells"].toInt(4);
    m_stepPx = p["substroke_step_px"].toDouble(48.0);
    // Invalidate the old completion marker before replacing any old data.
    manifest(false);
    for (const auto &name : entries)
        if (name.startsWith("base_")) checkIO(dir.remove(name), name);
    m_events.setFileName(dir.filePath("events.jsonl"));
    m_patches.setFileName(dir.filePath("patches.bin"));
    checkIO(m_events.open(QIODevice::WriteOnly | QIODevice::Truncate), m_events.fileName());
    if (!m_patches.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        m_events.close();
        checkIO(false, m_patches.fileName());
    }
    m_lock = std::move(lock);
}

qint64 Recording::bytesWritten() const
{
    if (m_dir.path() == ".") return 0;
    return m_baseBytes + m_events.size() + m_patches.size() + QFileInfo(m_dir.filePath("manifest.json")).size();
}
QJsonObject Recording::status() const
{
    return {{"ok",m_error.isEmpty()}, {"active",running() && !m_bases.isEmpty()}, {"armed",running() && m_bases.isEmpty()},
            {"output_dir",m_dir.path() == "." ? QJsonValue::Null : QJsonValue(m_dir.absolutePath())},
            {"substrokes",m_substrokes}, {"recorded_operations",m_operations}, {"recorded_frames",m_frames},
            {"bytes_written",bytesWritten()}, {"mode",m_mode}, {"error",m_error},
            {"canvas_width",m_bases.isEmpty() ? QJsonValue(QJsonValue::Null) : m_bases.last().toObject().value("width")},
            {"canvas_height",m_bases.isEmpty() ? QJsonValue(QJsonValue::Null) : m_bases.last().toObject().value("height")}};
}
void Recording::flush()
{
    if (running()) checkIO(m_events.flush() && m_patches.flush(), "flush");
}

QJsonObject Recording::inspect(const QJsonObject &p)
{
    QJsonObject result{{"ok",true},{"active",running()},{"recorded_operations",m_operations},
                       {"recorded_frames",m_frames},{"operations",QJsonArray()}};
    const bool snapshot = p.contains("at_op");
    if (m_dir.path() == "." || m_bases.isEmpty()) {
        require(!snapshot, -32003, "No recording available");
        return result;
    }
    const int at = p["at_op"].toInt(), from = p["from_op"].toInt(), to = p["to_op"].toInt(INT_MAX);
    require(!snapshot || at <= m_operations, -32602, "at_op exceeds recorded_operations");
    flush();
    QFile events(m_dir.filePath("events.jsonl")), patches(m_dir.filePath("patches.bin"));
    require(events.open(QIODevice::ReadOnly), -32003, "Could not open recording events");
    auto baseImage = [&](const QString &name) {
        require(QFileInfo(name).fileName() == name && name.startsWith("base_"), -32003, "Invalid recording baseline");
        QImage image(m_dir.filePath(name));
        require(!image.isNull(), -32003, "Could not read recording baseline");
        return image.convertToFormat(QImage::Format_RGBA8888);
    };
    QImage image;
    if (snapshot) {
        image = baseImage(m_bases.first().toObject()["file"].toString());
        require(patches.open(QIODevice::ReadOnly), -32003, "Could not open recording patches");
    }
    QJsonArray operations;
    QJsonObject summary;
    QRect dirty;
    const int limit = p["limit"].toInt(100);
    auto finish = [&] {
        if (summary.isEmpty()) return;
        if (dirty.isValid()) summary["dirty_rect"] = QJsonArray{dirty.x(),dirty.y(),dirty.width(),dirty.height()};
        operations.append(summary);
        summary = {};
        dirty = {};
    };
    while (!events.atEnd()) {
        const auto row = QJsonDocument::fromJson(events.readLine()).object();
        require(row.contains("op_seq") && row.contains("seq"), -32003, "Invalid recording event");
        const int op = row["op_seq"].toInt(), seq = row["seq"].toInt();
        if (!summary.isEmpty() && summary["op_seq"].toInt() != op) finish();
        const auto rect = row["dirty_rect"].toArray();
        QRect frame;
        if (rect.size() == 4) frame = QRect(rect[0].toInt(), rect[1].toInt(), rect[2].toInt(), rect[3].toInt());
        if (snapshot && op < at) {
            if (row["kind"] == "reset") image = baseImage(row["base"].toString());
            else {
                const qint64 offset = row["patch_offset"].toInteger(-1), length = row["patch_length"].toInteger();
                require(frame.isValid() && image.rect().contains(frame) && length >= 4 && offset >= 0 &&
                        length <= patches.size() - offset && patches.seek(offset), -32003, "Invalid recording patch");
                const QByteArray packed = patches.read(length);
                const qint64 expected = qint64(frame.width()) * frame.height() * 4;
                require(packed.size() == length && qFromBigEndian<quint32>(packed.constData()) == expected,
                        -32003, "Invalid recording patch size");
                const auto raw = qUncompress(packed);
                require(raw.size() == expected, -32003, "Could not decode recording patch");
                const qsizetype stride = qsizetype(frame.width()) * 4;
                for (int y = 0; y < frame.height(); ++y)
                    std::memcpy(image.scanLine(frame.y()+y) + qsizetype(frame.x())*4, raw.constData()+y*stride, stride);
            }
        }
        if (operations.size() >= limit || op > to) {
            if (!snapshot || op >= at) break;
            continue;
        }
        if (op < from || (p.contains("layer") && row["layer"] != p["layer"])) continue;
        if (summary.isEmpty()) {
            summary = {{"op",op+1},{"op_seq",op},{"method",row["method"]},{"kind",row["kind"]},{"layer",row["layer"]},
                       {"first_seq",seq},{"path_len_px",row["path_len_px"]},{"dirty_rect",QJsonValue::Null}};
        }
        dirty |= frame;
        summary["last_seq"] = seq;
        summary["frame_count"] = summary["frame_count"].toInt()+1;
        summary["changed_pixels"] = summary["changed_pixels"].toInteger()+row["changed_pixels"].toInteger();
    }
    finish();
    result["operations"] = operations;
    if (snapshot) {
        const auto area = cropArea(image.size(), p["crop_rect"].toObject());
        const QImage region = area == image.rect() ? image : image.copy(area);
        result["snapshot_op"] = at;
        if (p.contains("output_path")) result["output_path"] = savePng(region, p["output_path"].toString());
        if (p["return_image"].toBool(true)) {
            auto block = pngBlock(region);
            block["origin_x"] = area.x();
            block["origin_y"] = area.y();
            block["canvas_width"] = image.width();
            block["canvas_height"] = image.height();
            result["canvas"] = block;
        }
    }
    return result;
}

void Recording::manifest(bool complete)
{
    QJsonObject header{{"format","krita-agent-recording"}, {"version",1}, {"complete",complete},
                       {"bases",m_bases}, {"events","events.jsonl"}, {"patches","patches.bin"},
                       {"pixel_format","RGBA8"}, {"compression","qCompress"}, {"recorded_frames",m_frames},
                       {"recorded_operations",m_operations}, {"patch_bytes",m_patches.isOpen() ? m_patches.pos() : 0},
                       {"final_rgba_sha256",m_finalHash}, {"events_sha256",QString::fromLatin1(m_indexHash.result().toHex())}, {"error",m_error}};
    QSaveFile out(m_dir.filePath("manifest.json"));
    const auto data = json(header);
    checkIO(out.open(QIODevice::WriteOnly) && out.write(data) == data.size() && out.commit(), out.fileName());
}
void Recording::append(const QJsonObject &event)
{
    const auto data = json(event);
    checkIO(m_events.write(data) == data.size() && m_events.flush(), m_events.fileName());
    m_indexHash.addData(data);
}
void Recording::reset(const QImage &input, const QString &method, const QString &mode, int scale)
{
    require(m_error.isEmpty(), -32003, m_error);
    const QImage image = input.convertToFormat(QImage::Format_RGBA8888);
    checkIO(!image.isNull(), "read projection");
    QString name = QString("base_%1.png").arg(m_bases.size(), 4, 10, QChar('0'));
    QSaveFile out(m_dir.filePath(name));
    checkIO(out.open(QIODevice::WriteOnly) && image.save(&out,"PNG") && out.commit(), name);
    QJsonObject base{{"file",name}, {"width",image.width()}, {"height",image.height()},
                     {"mode",mode}, {"pixel_scale",scale},
                     {"rgba_sha256",hash({reinterpret_cast<const char *>(image.constBits()),image.sizeInBytes()})}};
    m_bases.append(base);
    m_baseBytes += QFileInfo(out.fileName()).size();
    m_mode = mode;
    m_scale = scale;
    // The initial baseline precedes the timeline. Later documents are explicit reset events.
    if (m_bases.size() > 1) {
        auto row = event(method,"reset",{});
        row.insert("base",name);
        row.insert("previous_rgba_sha256",hash({reinterpret_cast<const char *>(m_previous.constBits()),m_previous.sizeInBytes()}));
        row.insert("seq",m_frames);
        row.insert("op_seq",m_operations);
        append(row);
        ++m_frames;
        ++m_operations;
    }
    m_previous = image;
    manifest(false);
}
QJsonObject Recording::stop()
{
    if (!running()) return status();
    if (!m_previous.isNull())
        m_finalHash = hash({reinterpret_cast<const char *>(m_previous.constBits()),m_previous.sizeInBytes()});
    if (m_error.isEmpty()) checkIO(m_patches.flush() && m_events.flush(), "flush");
    manifest(m_error.isEmpty());
    m_events.close();
    m_patches.close();
    m_lock.reset();
    m_previous = {};
    return status();
}
int Recording::paintSteps(double length) const
{
    if (!running() || !m_substrokes || length < m_stepPx || m_limit == 1) return 1;
    return int(qBound(2.0, std::ceil(length / m_stepPx), double(m_limit)));
}
QJsonObject Recording::event(const QString &method, const QString &kind, const QString &layer)
{
    return {{"method",method}, {"kind",kind}, {"layer",layer}, {"path_len_px",0.0},
            {"sub_index",1}, {"sub_total",1}, {"cursor",QJsonValue::Null}, {"path_points",QJsonArray()},
            {"dirty_rect",QJsonValue::Null}, {"patch_offset",QJsonValue::Null}, {"patch_length",0}, {"changed_pixels",0}};
}
void Recording::frame(const QImage &next, QJsonObject row, int step, int total)
{
    require(m_error.isEmpty(), -32003, m_error);
    require(next.format() == QImage::Format_RGBA8888 && next.size() == m_previous.size(), -32003, "Projection size or format changed");
    int left = next.width(), right = -1, top = next.height(), bottom = -1;
    qint64 count = 0;
    for (int y = 0; y < next.height(); ++y) {
        const auto *a = reinterpret_cast<const quint32 *>(m_previous.constScanLine(y));
        const auto *b = reinterpret_cast<const quint32 *>(next.constScanLine(y));
        if (std::memcmp(a,b,next.bytesPerLine()) == 0) continue;
        for (int x = 0; x < next.width(); ++x) if (a[x] != b[x]) {
            ++count;
            left = qMin(left,x);
            right = qMax(right,x);
        }
        top = qMin(top,y);
        bottom = y;
    }
    if (count) {
        const QRect bounds(QPoint(left,top),QPoint(right,bottom));
        const QImage patch = next.copy(bounds);
        const QByteArray raw = QByteArray::fromRawData(reinterpret_cast<const char *>(patch.constBits()),patch.sizeInBytes());
        const auto data = qCompress(raw,1);
        row["seq"] = m_frames;
        row["op_seq"] = m_operations;
        row["sub_index"] = step;
        row["sub_total"] = total;
        row["changed_pixels"] = count;
        row["dirty_rect"] = QJsonArray{left,top,bounds.width(),bounds.height()};
        row["patch_offset"] = m_patches.pos();
        row["patch_length"] = data.size();
        row["patch_sha256"] = hash(data);
        checkIO(!data.isEmpty() && m_patches.write(data) == data.size() && m_patches.flush(), m_patches.fileName());
        append(row);
        ++m_frames;
        m_inOperation = true;
        m_previous = next;
    }
    if (step == total && m_inOperation) {
        ++m_operations;
        m_inOperation = false;
    }
}

void Recording::pixelFrames(const QImage &final, QJsonObject row, const QVector<RecordedCell> &ordered)
{
    if (!changed(final)) return;
    const int gridWidth = final.width() / m_scale;
    QVector<RecordedCell> visible;
    for (const auto &cell : ordered) {
        int x = cell.index % gridWidth * m_scale, y = cell.index / gridWidth * m_scale;
        if (final.pixel(x,y) != m_previous.pixel(x,y)) visible.append(cell);
    }
    const int steps = m_substrokes && visible.size() >= m_stepCells && visible.size() >= 2
        ? qMin(qMin(m_limit,int(visible.size())), qMax(2,int((visible.size()+m_stepCells-1)/m_stepCells))) : 1;
    QImage partial = m_previous;
    int pos = 0;
    for (int step = 1; step <= steps; ++step) {
        const int end = (qint64(visible.size()) * step + steps - 1) / steps;
        QJsonArray path;
        for (; pos < end; ++pos) {
            const auto &cell = visible[pos];
            if (step < steps) {
                const int x = cell.index % gridWidth * m_scale, y = cell.index / gridWidth * m_scale;
                for (int line = y; line < y + m_scale; ++line)
                    std::memcpy(partial.scanLine(line) + 4*x, final.constScanLine(line) + 4*x, 4*m_scale);
            }
            QJsonArray xy{cell.center.x(),cell.center.y()};
            if (path.isEmpty() || path.last() != xy) path.append(xy);
        }
        if (!path.isEmpty()) {
            row["cursor"] = path.last();
            row["path_points"] = path;
        }
        frame(step == steps ? final : partial, row, step, steps);
    }
}
}

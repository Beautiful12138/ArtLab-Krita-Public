// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QImage>
#include <QJsonArray>
#include <QJsonObject>
#include <QLockFile>
#include <memory>

namespace KisAgent {
struct RecordedCell {
    int index;
    QPoint center;
};

class Recording
{
public:
    void start(const QJsonObject &params);
    void reset(const QImage &image, const QString &method, const QString &mode, int scale);
    QJsonObject stop();
    QJsonObject inspect(const QJsonObject &params);
    void flush();
    QJsonObject status() const;
    bool running() const { return bool(m_lock); }
    bool changed(const QImage &frame) const { return frame != m_previous; }
    int paintSteps(double length) const;
    void frame(const QImage &frame, QJsonObject event, int step = 1, int total = 1);
    void pixelFrames(const QImage &final, QJsonObject event, const QVector<RecordedCell> &ordered);
    static QJsonObject event(const QString &method, const QString &kind, const QString &layer);
private:
    void checkIO(bool success, const QString &operation);
    void append(const QJsonObject &event);
    void manifest(bool complete);
    qint64 bytesWritten() const;

    std::unique_ptr<QLockFile> m_lock;
    QDir m_dir;
    QFile m_events, m_patches;
    QCryptographicHash m_indexHash{QCryptographicHash::Sha256};
    QImage m_previous;
    QJsonArray m_bases;
    QString m_mode = "none", m_error, m_finalHash;
    int m_operations = 0, m_frames = 0, m_scale = 1;
    int m_limit = 12, m_stepCells = 4;
    double m_stepPx = 48.0;
    bool m_substrokes = true, m_inOperation = false;
    qint64 m_baseBytes = 0;
};
}

// SPDX-FileCopyrightText: 2026 ArtLab Contributors
// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchReference.h"
#include <QDirIterator>
#include <QFile>
#include <QFutureWatcher>
#include <QImageReader>
#include <QtConcurrentRun>
#include <utility>

namespace KisAgent {
namespace {
constexpr qint64 maxBytes = 32LL * 1024 * 1024;
constexpr qint64 maxPixels = 25LL * 1024 * 1024;
constexpr int maxDimension = 16384;
constexpr int maxEntries = 512;

bool localPath(const QString &path)
{
    const QString name = QDir::fromNativeSeparators(path);
    if (name.isEmpty() || name.contains(QLatin1Char('\0')) || name.startsWith("//")) return false;
#ifdef Q_OS_WIN
    const auto drive = name.front().toLower();
    return drive >= QLatin1Char('a') && drive <= QLatin1Char('z') &&
           name.mid(1, 2) == ":/" && name.indexOf(':', 2) < 0;
#else
    return name.startsWith('/');
#endif
}

bool regular(const QFileInfo &info)
{
    return localPath(info.filePath()) && info.isFile() && !info.isSymLink() &&
           localPath(info.canonicalFilePath());
}

bool validSize(const QSize &size)
{
    return !size.isEmpty() && size.width() <= maxDimension && size.height() <= maxDimension &&
           qint64(size.width()) * size.height() <= maxPixels;
}

struct Result { QImage image; QString error; };

Result decode(const QFileInfo &info)
{
    if (!regular(info)) return {{}, QStringLiteral("请选择本地普通图片文件")};
    QByteArray format = info.suffix().toLower().toLatin1();
    if (format == "jpg") format = "jpeg";
    if (format != "png" && format != "jpeg" && format != "webp")
        return {{}, QStringLiteral("支持 PNG、JPEG 和 WebP 参考图")};
    QFile file(info.canonicalFilePath());
    if (!file.open(QIODevice::ReadOnly) || file.isSequential() || file.size() <= 0)
        return {{}, QStringLiteral("无法读取参考图")};
    if (file.size() > maxBytes) return {{}, QStringLiteral("参考图文件超过 32 MiB")};

    QImageReader reader(&file, format);
    reader.setAutoDetectImageFormat(false);
    reader.setAutoTransform(true);
    if (!reader.canRead()) return {{}, QStringLiteral("当前环境无法解码此参考图")};
    if (!validSize(reader.size())) return {{}, QStringLiteral("参考图超过尺寸限制或图像头无效")};
    auto image = reader.read();
    if (!validSize(image.size())) return {{}, QStringLiteral("参考图解码失败或图像过大")};
    image.setDevicePixelRatio(1.);
    return {image, {}};
}

// Do not guess the artist's reference if more than one image is present.
Result discoverOne(const QString &projectPath)
{
    const QFileInfo project(projectPath);
    if (!regular(project)) return {};
    const QFileInfo dir(project.canonicalPath() + "/reference");
    if (dir.isSymLink() || dir.isJunction() || !dir.isDir() || !localPath(dir.canonicalFilePath())) return {};
    QDirIterator it(dir.canonicalFilePath(), QDir::Files | QDir::NoSymLinks);
    int scanned = 0;
    QFileInfo candidate;
    while (it.hasNext()) {
        if (++scanned > maxEntries) return {};
        it.next();
        const auto info = it.fileInfo();
        const auto suffix = info.suffix().toLower();
        if (suffix != "png" && suffix != "jpg" && suffix != "jpeg" && suffix != "webp") continue;
        if (!candidate.filePath().isEmpty()) return {};
        candidate = info;
    }
    return candidate.filePath().isEmpty() ? Result{} : decode(candidate);
}
}

void WatchReference::load(const QString &path)
{
    schedule({path, true});
}

void WatchReference::discover(const QString &projectPath)
{
    if (!m_manual && (!m_pending || !m_pending->manual)) schedule({projectPath, false});
}

void WatchReference::schedule(const Request &request)
{
    if (m_inFlight) {
        m_pending = request;
        return;
    }
    m_inFlight = true;
    auto *job = new QFutureWatcher<Result>(this);
    connect(job, &QFutureWatcher<Result>::finished, this, [this, job, request] {
        job->deleteLater();
        m_inFlight = false;
        if (m_pending) {
            const auto next = std::exchange(m_pending, std::nullopt);
            if (!request.manual || next->manual) {
                schedule(*next);
                return;
            }
        }
        const auto result = job->result();
        if (request.manual && !result.image.isNull()) m_manual = true;
        if (ready) ready(result.image, result.error);
    });
    // Destroying the receiver removes the delivery without waiting on the decoder.
    job->setFuture(QtConcurrent::run([request] {
        try {
            return request.manual ? decode(QFileInfo(request.path)) : discoverOne(request.path);
        } catch (...) {
            return Result{{}, QStringLiteral("无法载入参考图")};
        }
    }));
}
}

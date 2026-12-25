// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentForegroundProjects.h"
#include "KisAgentWorkspace.h"
#include "KisDocument.h"
#include "KisPart.h"
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QSaveFile>

namespace KisAgent {
namespace {
constexpr auto baselinePath = "artlab_saved_path";
constexpr auto baselineHash = "artlab_saved_sha256";
}

QByteArray projectDigest(const QString &path)
{
    QFile input(path);
    QCryptographicHash digest(QCryptographicHash::Sha256);
    require(input.open(QIODevice::ReadOnly) && digest.addData(&input) && input.error() == QFileDevice::NoError,
            -32003, "Cannot verify the KRA");
    return digest.result();
}

void rememberProject(KisDocument *doc, const QByteArray &digest)
{
    doc->setProperty(baselinePath, QFileInfo(doc->path()).canonicalFilePath());
    doc->setProperty(baselineHash, digest);
}

bool hasProjectBaseline(KisDocument *doc)
{
    return !doc->path().isEmpty() && !doc->property(baselineHash).toByteArray().isEmpty() &&
           doc->property(baselinePath).toString() == QFileInfo(doc->path()).canonicalFilePath();
}

void checkDestination(const QFileInfo &file, KisDocument *current, bool update)
{
    require(file.isAbsolute() && !file.isSymLink(), -32004, "Choose an absolute path without a file link");
    for (const auto &doc : KisPart::instance()->documents()) {
        if (!doc || doc->path().isEmpty() || (update && doc == current)) continue;
        require(QFileInfo(doc->path()) != file, -32004, "Output belongs to an open document");
    }
    if (!update) {
        require(!file.exists(), -32004, "Choose an unused output path");
        return;
    }
    require(file.isFile() && file.isWritable() && current->isReadWrite() && hasProjectBaseline(current) &&
            current->property(baselinePath).toString() == file.canonicalFilePath(),
            -32004, "Only the current verified working KRA can be updated. Save to a new path");
}

void publishProject(KisDocument *doc, const QString &staged, const QFileInfo &file,
                    bool update, QJsonObject &result)
{
    const auto path = file.absoluteFilePath();
    const auto digest = projectDigest(staged);
    if (update) {
        // Never truncate a live project. Keep the replaced bytes in a distinct
        // KRA, and check the disk version again immediately before committing.
        const auto expected = doc->property(baselineHash).toByteArray();
        const QDir versions(file.absoluteDir().filePath(".artlab-versions"));
        require(versions.mkpath("."), -32003, "Cannot create the KRA backup directory");
        const auto backup = versions.filePath(file.completeBaseName() + "-" +
                                              QUuid::createUuid().toString(QUuid::Id128) + ".kra");
        require(projectDigest(path) == expected, -32004, "KRA changed on disk. Save to a new path");
        require(QFile::copy(path, backup) && projectDigest(backup) == expected,
                -32004, "Could not verify the previous KRA. Current file left intact");
        QFile input(staged);
        QSaveFile output(path);
        output.setDirectWriteFallback(false);
        require(input.open(QIODevice::ReadOnly) && output.open(QIODevice::WriteOnly),
                -32003, "Could not prepare the KRA update");
        QByteArray buffer(1024 * 1024, Qt::Uninitialized);
        while (!input.atEnd()) {
            const auto size = input.read(buffer.data(), buffer.size());
            require(size > 0 && output.write(buffer.constData(), size) == size, -32003, "KRA write failed");
        }
        require(input.error() == QFileDevice::NoError && output.pos() == input.size(),
                -32003, "Incomplete KRA update");
        checkDestination(QFileInfo(path), doc, true);
        require(projectDigest(path) == expected, -32004, "KRA changed during save");
        require(output.commit(), -32003, "Cannot replace the current KRA");
        result["backup_path"] = backup;
    } else {
        require(QFile::rename(staged, path), -32003, "Could not publish a new KRA");
    }

    // Mirror KisDocument's successful save bookkeeping on the real tab only
    // after the clone has been published. Keep the whole undo/redo stack.
    doc->setPath(path);
    doc->setLocalFilePath(path);
    doc->setMimeType("application/x-krita");
    doc->setReadWrite(QFileInfo(path).isWritable());
    doc->updateEditingTime(true);
    doc->setModified(false);
    doc->undoStack()->setClean();
    doc->setRecovered(false);
    rememberProject(doc, digest);
    result["modified"] = doc->isModified();
    result["updated"] = update;
}
}

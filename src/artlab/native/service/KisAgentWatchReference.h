// SPDX-FileCopyrightText: 2026 ArtLab Contributors
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QImage>
#include <QObject>
#include <functional>
#include <optional>

namespace KisAgent {
// One decode at a time. Only immutable path data crosses the thread boundary.
class WatchReference final : public QObject
{
public:
    explicit WatchReference(QObject *parent) : QObject(parent) {}
    void load(const QString &path);
    void discover(const QString &projectPath);
    std::function<void(const QImage &image, const QString &message)> ready;
private:
    struct Request { QString path; bool manual; };
    void schedule(const Request &request);
    bool m_manual = false;
    bool m_inFlight = false;
    std::optional<Request> m_pending;
};
}

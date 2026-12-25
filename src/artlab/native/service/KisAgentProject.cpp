// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include <QDir>

namespace KisAgent {
Workspace::Project Workspace::projectFor(QString root, const QString &name, const QString &source) const
{
    Project project;
    root = QDir::fromNativeSeparators(root);
    while (root.size() > 1 && root.endsWith('/') && !(root.size() == 3 && root[1] == ':')) root.chop(1);
    project.root = root;
    project.id = root.isEmpty() ? "name:" + name.trimmed().toLower() : root.toLower();
    project.name = name.isEmpty() ? root.section('/', -1) : name;
    if (project.name.isEmpty()) project.name = root;
    project.source = source;
    project.priority = source == "explicit" ? 3 : source == "path_inferred" ? 2 : 1;
    return project;
}

QJsonObject Workspace::projectJson() const
{
    return {{"project_id",m_project.id},{"project_name",m_project.name},
            {"project_root",m_project.root.isEmpty() ? QJsonValue::Null : QJsonValue(m_project.root)},
            {"source",m_project.source},{"revision",m_project.revision}};
}

void Workspace::assignProject(const QJsonObject &p)
{
    if (!p.contains("project_root") && !p.contains("project_name")) return;
    auto next = projectFor(p["project_root"].toString(), p["project_name"].toString(),
                           p["project_source"].toString("explicit"));
    if (next.priority < m_project.priority) return;
    if (next.id == m_project.id && next.name == m_project.name && next.root == m_project.root &&
        next.source == m_project.source && next.priority == m_project.priority) return;
    next.revision = m_project.revision + 1;
    m_project = std::move(next);
    ++m_metaRevision;
}
}

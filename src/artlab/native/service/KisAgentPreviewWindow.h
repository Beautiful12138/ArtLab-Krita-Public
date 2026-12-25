// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QImage>
#include <qt_windows.h>
#include <atomic>
#include <condition_variable>
#include <functional>
#include <mutex>
#include <thread>
#include <utility>

class KisAgentPreviewWindow
{
public:
    explicit KisAgentPreviewWindow(std::function<void()> onClosed) : m_onClosed(std::move(onClosed)) {}
    ~KisAgentPreviewWindow();
    bool setVisible(bool show, const QString &instance);
    bool visible() const;
    bool takeClosedByUser() { return m_closedByUser.exchange(false); }
    void update(const QImage &image, bool pixelGrid);

private:
    struct Viewer;
    void run(QString instance);

    std::mutex m_visibilityRequest;
    std::mutex m_mutex;
    std::condition_variable m_changed;
    std::thread m_thread;
    HWND m_window = nullptr;
    bool m_ready = false;
    bool m_acknowledged = false;
    bool m_framePosted = false;
    std::atomic_bool m_visible {false};
    std::atomic<bool> m_closedByUser{false};
    const std::function<void()> m_onClosed;
    QImage m_frame;
    bool m_pixelGrid = false;
};

// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentPreviewWindow.h"
#include <windowsx.h>
#include <algorithm>
#include <cmath>
#include <system_error>
#include <utility>
#include <vector>

namespace {
constexpr UINT ShowPreview = WM_APP + 1;
constexpr UINT FrameReady = WM_APP + 2;
constexpr UINT Shutdown = WM_APP + 3;

struct BackBuffer {
    HDC dc = nullptr;
    HBITMAP bitmap = nullptr;
    QRgb *pixels = nullptr;
    int width = 0;
    int height = 0;

    ~BackBuffer()
    {
        if (dc) DeleteDC(dc);
        if (bitmap) DeleteObject(bitmap);
    }

    bool resize(HDC target, int w, int h)
    {
        if (w <= 0 || h <= 0) return false;
        if (w == width && h == height) return true;
        if (!dc) dc = CreateCompatibleDC(target);
        if (!dc) return false;
        BITMAPINFO info {};
        info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        info.bmiHeader.biWidth = w;
        info.bmiHeader.biHeight = -h;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        info.bmiHeader.biCompression = BI_RGB;
        void *data = nullptr;
        HBITMAP next = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &data, nullptr, 0);
        if (!next) return false;
        if (!SelectObject(dc, next)) {
            DeleteObject(next);
            return false;
        }
        if (bitmap) DeleteObject(bitmap);
        bitmap = next;
        pixels = static_cast<QRgb *>(data);
        width = w;
        height = h;
        return true;
    }

    void borderStrip(qint64 left, qint64 top, qint64 right, qint64 bottom)
    {
        const int x1 = std::clamp<qint64>(left, 0, width);
        const int x2 = std::clamp<qint64>(right, 0, width);
        const int y1 = std::clamp<qint64>(top, 0, height);
        const int y2 = std::clamp<qint64>(bottom, 0, height);
        for (int y = y1; y < y2; ++y) {
            auto *row = pixels + size_t(y) * width;
            std::fill(row + x1, row + x2, 0xff4b5262);
        }
    }
};

QRgb overChecker(QRgb src, QRgb bg)
{
    const int inv = 255 - qAlpha(src);
    if (inv == 0) return src;
    if (inv == 255) return bg;
    return qRgb(qRed(src) + (qRed(bg) * inv + 127) / 255,
                qGreen(src) + (qGreen(bg) * inv + 127) / 255,
                qBlue(src) + (qBlue(bg) * inv + 127) / 255);
}
}

// All viewer state and GDI objects belong to the thread running GetMessageW.
struct KisAgentPreviewWindow::Viewer {
    KisAgentPreviewWindow &owner;
    const QString instance;
    QImage frame;
    BackBuffer buffer;
    std::vector<int> sourceX;
    bool fitMode = true;
    double zoom = 1.0;
    double panX = 0.0;
    double panY = 0.0;
    bool dragging = false;
    POINT lastMouse {};

    Viewer(KisAgentPreviewWindow &preview, QString name)
        : owner(preview), instance(std::move(name))
    {
    }

    HWND create()
    {
        WNDCLASSEXW wc {};
        wc.cbSize = sizeof(wc);
        wc.style = CS_HREDRAW | CS_VREDRAW | CS_DBLCLKS;
        wc.lpfnWndProc = windowProc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.lpszClassName = L"KritaAgentPreviewWindow";
        wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        wc.hIcon = LoadIconW(wc.hInstance, MAKEINTRESOURCEW(1));
        if (!wc.hIcon) wc.hIcon = LoadIconW(nullptr, IDI_APPLICATION);
        wc.hIconSm = wc.hIcon;
        if (!RegisterClassExW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return nullptr;

        RECT work {0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
        SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
        const int width = std::min<LONG>(900, work.right - work.left);
        const int height = std::min<LONG>(640, work.bottom - work.top);
        const int offset = 32 * (qHash(instance, 0) % 8);
        const int x = std::min<LONG>(work.left + offset, work.right - width);
        const int y = std::min<LONG>(work.top + offset, work.bottom - height);
        return CreateWindowExW(WS_EX_APPWINDOW, wc.lpszClassName, L"Krita Agent",
                               WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, x, y, width, height,
                               nullptr, nullptr, wc.hInstance, this);
    }

    void takeFrame(HWND hwnd)
    {
        bool pixelGrid;
        {
            std::lock_guard lock(owner.m_mutex);
            if (frame.size() != owner.m_frame.size()) fitMode = true;
            frame = owner.m_frame;
            pixelGrid = owner.m_pixelGrid;
            owner.m_framePosted = false;
        }
        QString title = QStringLiteral("Krita Agent [%1]").arg(instance);
        if (!frame.isNull())
            title += QStringLiteral(" - %1x%2 (%3)").arg(frame.width()).arg(frame.height())
                     .arg(pixelGrid ? QStringLiteral("true_pixel") : QStringLiteral("paint"));
        SetWindowTextW(hwnd, reinterpret_cast<LPCWSTR>(title.utf16()));
        InvalidateRect(hwnd, nullptr, FALSE);
    }

    void fit(HWND hwnd)
    {
        if (!fitMode || frame.isNull()) return;
        RECT rc {};
        GetClientRect(hwnd, &rc);
        zoom = std::min(std::max(1.0, rc.right - 32.0) / frame.width(),
                        std::max(1.0, rc.bottom - 32.0) / frame.height());
        panX = (rc.right - frame.width() * zoom) / 2.0;
        panY = (rc.bottom - frame.height() * zoom) / 2.0;
    }

    void drawFrame()
    {
        const qint64 x = std::llround(panX), y = std::llround(panY);
        const qint64 right = x + std::max(1LL, std::llround(frame.width() * zoom));
        const qint64 bottom = y + std::max(1LL, std::llround(frame.height() * zoom));
        const int left = std::clamp<qint64>(x, 0, buffer.width);
        const int top = std::clamp<qint64>(y, 0, buffer.height);
        const int endX = std::clamp<qint64>(right, 0, buffer.width);
        const int endY = std::clamp<qint64>(bottom, 0, buffer.height);

        sourceX.resize(endX - left);
        for (int sx = left; sx < endX; ++sx)
            sourceX[sx - left] = std::min(frame.width() - 1, int((sx - x) / zoom));
        for (int sy = top; sy < endY; ++sy) {
            const int iy = std::min(frame.height() - 1, int((sy - y) / zoom));
            const auto *src = reinterpret_cast<const QRgb *>(frame.constScanLine(iy));
            auto *dst = buffer.pixels + size_t(sy) * buffer.width;
            for (int sx = left; sx < endX; ++sx) {
                const QRgb bg = (((sx >> 3) + (sy >> 3)) & 1) ? 0xffd8dce3 : 0xfff4f6f9;
                dst[sx] = overChecker(src[sourceX[sx - left]], bg);
            }
        }
        buffer.borderStrip(x - 1, y - 1, right + 1, y);
        buffer.borderStrip(x - 1, bottom, right + 1, bottom + 1);
        buffer.borderStrip(x - 1, y, x, bottom);
        buffer.borderStrip(right, y, right + 1, bottom);
    }

    void paint(HWND hwnd, HDC target)
    {
        RECT rc {};
        GetClientRect(hwnd, &rc);
        if (!buffer.resize(target, rc.right, rc.bottom)) return;
        GdiFlush();
        std::fill_n(buffer.pixels, size_t(buffer.width) * buffer.height, 0xff23262e);
        if (frame.isNull()) {
            const auto text = QStringLiteral("Krita Agent [%1]  |  Waiting for canvas...").arg(instance);
            SetBkMode(buffer.dc, TRANSPARENT);
            SetTextColor(buffer.dc, RGB(224, 228, 236));
            SelectObject(buffer.dc, GetStockObject(DEFAULT_GUI_FONT));
            DrawTextW(buffer.dc, reinterpret_cast<LPCWSTR>(text.utf16()), -1, &rc,
                      DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
        } else {
            fit(hwnd);
            drawFrame();
        }
        BitBlt(target, 0, 0, rc.right, rc.bottom, buffer.dc, 0, 0, SRCCOPY);
    }

    static LRESULT CALLBACK windowProc(HWND hwnd, UINT message, WPARAM w, LPARAM l)
    {
        auto *view = reinterpret_cast<Viewer *>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (message == WM_NCCREATE) {
            view = static_cast<Viewer *>(reinterpret_cast<CREATESTRUCTW *>(l)->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(view));
        }
        return view ? view->handle(hwnd, message, w, l) : DefWindowProcW(hwnd, message, w, l);
    }

    LRESULT handle(HWND hwnd, UINT message, WPARAM w, LPARAM l)
    {
        switch (message) {
        case ShowPreview: {
            owner.m_closedByUser.store(false);
            if (w) {
                takeFrame(hwnd);
            }
            if (bool(IsWindowVisible(hwnd)) != bool(w)) ShowWindow(hwnd, w ? SW_SHOWNOACTIVATE : SW_HIDE);
            if (w) UpdateWindow(hwnd);
            std::lock_guard lock(owner.m_mutex);
            owner.m_visible = IsWindowVisible(hwnd);
            owner.m_acknowledged = true;
            owner.m_changed.notify_all();
            return 0;
        }
        case FrameReady: takeFrame(hwnd); return 0;
        case Shutdown: DestroyWindow(hwnd); return 0;
        case WM_DESTROY: PostQuitMessage(0); return 0;
        case WM_SHOWWINDOW: owner.m_visible = bool(w); break;
        case WM_CLOSE:
            ShowWindow(hwnd, SW_HIDE);
            owner.m_visible = false;
            owner.m_closedByUser.store(true);
            owner.m_onClosed();
            return 0;
        case WM_ERASEBKGND: return 1;
        case WM_PRINTCLIENT: paint(hwnd, reinterpret_cast<HDC>(w)); return 0;
        case WM_PAINT: {
            PAINTSTRUCT ps {};
            BeginPaint(hwnd, &ps);
            paint(hwnd, ps.hdc);
            EndPaint(hwnd, &ps);
            return 0;
        }
        case WM_LBUTTONDOWN:
        case WM_MBUTTONDOWN:
            if (frame.isNull()) return 0;
            fit(hwnd);
            lastMouse = {GET_X_LPARAM(l), GET_Y_LPARAM(l)};
            dragging = true;
            SetCapture(hwnd);
            SetCursor(LoadCursorW(nullptr, IDC_SIZEALL));
            return 0;
        case WM_MOUSEMOVE:
            if (dragging) {
                const POINT pt {GET_X_LPARAM(l), GET_Y_LPARAM(l)};
                if (pt.x != lastMouse.x || pt.y != lastMouse.y) {
                    fitMode = false;
                    panX += pt.x - lastMouse.x;
                    panY += pt.y - lastMouse.y;
                    lastMouse = pt;
                    InvalidateRect(hwnd, nullptr, FALSE);
                }
            }
            return 0;
        case WM_SETCURSOR:
            if (LOWORD(l) == HTCLIENT && dragging) {
                SetCursor(LoadCursorW(nullptr, IDC_SIZEALL));
                return TRUE;
            }
            break;
        case WM_LBUTTONUP:
        case WM_MBUTTONUP:
            if (GetCapture() == hwnd) ReleaseCapture();
            dragging = false;
            return 0;
        case WM_CAPTURECHANGED:
            dragging = false;
            return 0;
        case WM_MOUSEWHEEL: {
            if (frame.isNull()) return 0;
            fit(hwnd);
            POINT pt {GET_X_LPARAM(l), GET_Y_LPARAM(l)};
            ScreenToClient(hwnd, &pt);
            const double factor = std::pow(1.18, GET_WHEEL_DELTA_WPARAM(w) / double(WHEEL_DELTA));
            const double next = std::clamp(zoom * factor, 0.05, 64.0);
            panX = pt.x - (pt.x - panX) * next / zoom;
            panY = pt.y - (pt.y - panY) * next / zoom;
            zoom = next;
            fitMode = false;
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        case WM_KEYDOWN:
            if (w != '0' && w != 'F' && w != VK_HOME) break;
            [[fallthrough]];
        case WM_LBUTTONDBLCLK:
            fitMode = true;
            fit(hwnd);
            InvalidateRect(hwnd, nullptr, FALSE);
            return 0;
        }
        return DefWindowProcW(hwnd, message, w, l);
    }
};

void KisAgentPreviewWindow::run(QString instance)
{
    Viewer viewer(*this, std::move(instance));
    HWND hwnd = viewer.create();
    {
        std::lock_guard lock(m_mutex);
        m_window = hwnd;
        m_ready = true;
        m_changed.notify_all();
    }
    if (hwnd) {
        MSG msg {};
        while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (IsWindow(hwnd)) DestroyWindow(hwnd);
    }
    std::lock_guard lock(m_mutex);
    m_window = nullptr;
    m_visible = false;
    m_framePosted = false;
    m_changed.notify_all();
}

KisAgentPreviewWindow::~KisAgentPreviewWindow()
{
    if (m_thread.joinable()) {
        HWND hwnd;
        {
            std::lock_guard lock(m_mutex);
            hwnd = m_window;
        }
        if (hwnd && !PostMessageW(hwnd, Shutdown, 0, 0)) SendMessageW(hwnd, Shutdown, 0, 0);
        m_thread.join();
    }
}

bool KisAgentPreviewWindow::visible() const
{
    return m_visible.load();
}

bool KisAgentPreviewWindow::setVisible(bool show, const QString &instance)
{
    std::lock_guard request(m_visibilityRequest);
    m_closedByUser.store(false);
    std::unique_lock lock(m_mutex);
    if (!m_window) {
        if (!show) return true;
        if (m_thread.joinable()) {
            lock.unlock();
            m_thread.join();
            lock.lock();
        }
        m_ready = false;
        try {
            m_thread = std::thread(&KisAgentPreviewWindow::run, this, instance);
        } catch (const std::system_error &) {
            return false;
        }
        m_changed.wait(lock, [this] { return m_ready; });
        if (!m_window) return false;
    }
    m_acknowledged = false;
    if (!PostMessageW(m_window, ShowPreview, show, 0)) return false;
    m_changed.wait(lock, [this] { return m_acknowledged || !m_window; });
    return m_acknowledged && visible() == show;
}

void KisAgentPreviewWindow::update(const QImage &image, bool pixelGrid)
{
    QImage frame = image.isNull() ? QImage() : image.convertToFormat(QImage::Format_ARGB32_Premultiplied).copy();
    std::lock_guard lock(m_mutex);
    m_frame = std::move(frame);
    m_pixelGrid = pixelGrid;
    if (m_window && !m_framePosted) m_framePosted = PostMessageW(m_window, FrameReady, 0, 0);
}

// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentMode.h"
#include "KisAgentPreviewWindow.h"
#include "KisAgentRecording.h"
#include "KisAgentService.h"
#include "KisAgentTransport.h"
#include "KisMainWindow.h"
#include "kis_types.h"
#include <QCache>
#include <QJsonArray>
#include <QMap>
#include <QMutex>
#include <QQueue>
#include <KoColor.h>
#include <QSharedPointer>
#include <QThread>
#include <kundo2command.h>

class KisView;
namespace KisAgent {
class TileHistory;
struct Error { int code; QString message; };
inline void require(bool condition, int code, const QString &message)
{
    if (!condition) throw Error{code, message};
}

struct TruePixelState {
    int width = 0, height = 0, scale = 1, limit = 0, active = -1;
    bool indexed = true;
    QColor unboundForeground;
    QVector<QRgb> palette;
    QHash<QUuid, QVector<int>> bindings;
    // Actual RGBA for cells retained by an unsynchronized palette edit.
    QHash<QUuid, QHash<int, QRgb>> overrides;
    QRgb cellColor(const QUuid &layer, int cell) const;
    void setCell(const QUuid &layer, int cell, int index, QRgb color);
    int usedColors() const;
    int cellCount() const { return width * height; }
    QRect block(int cell) const { return QRect((cell % width) * scale, (cell / width) * scale, scale, scale); }
};
using PixelState = QSharedPointer<TruePixelState>;
struct AgentSession {
    KisAgentMode::InputState input;
    quint64 timestamp = 0;
    quint32 strokeNumber = 0;
};

QColor parseColor(const QString &text);
QString hexColor(const QColor &color);
QJsonValue nullableIndex(int value);
KisNodeList layersOf(KisNodeSP parent);
KisNodeSP namedLayer(KisImageSP image, const QString &name);
KisNodeSP foregroundLayer(KisImageSP image, const QString &uuid);
QJsonArray layerList(KisView *view);
void applyLayerProperties(KisNodeSP node, const QJsonObject &p, bool loading = false);
QRect cropArea(QSize size, const QJsonObject &rect, int unit = 1, bool grid = false);
KisPaintDeviceSP observationDevice(KisImageSP image, const QJsonObject &params, const QRect &area);
QJsonObject canvasHistogram(KisImageSP image, const QJsonObject &params);
QJsonObject layerContribution(KisImageSP image, const QJsonObject &params);
QJsonObject filterPaint(KisImageSP image, KisNodeSP target, const QJsonObject &params, bool preview);
QJsonObject editFilterMask(KisImageSP image, KisNodeSP target, const QJsonObject &params);
QJsonObject pngBlock(const QImage &image);
QString savePng(const QImage &image, const QString &path);
bool validBlend(const QString &id, const KoColorSpace *cs);
void restoreHistory(KisDocument *doc, const QString &path, int step, bool allowIncomplete = false);
QJsonObject brushInfo(KisView *view);
struct BrushState {
    KisPaintOpPresetSP preset;
    KisPaintOpSettingsSP settings;
    QJsonObject controls;
    bool dirty = false;
};
BrushState captureBrush(KisView *view);
void restoreBrush(KisMainWindow *window, const BrushState &state);
bool localPreset(KisPaintOpPresetSP preset);
inline constexpr char PresetNameProperty[] = "krita_agent_preset_name";
QString presetDisplayName(KisPaintOpPresetSP preset);
KisPaintOpPresetSP findPreset(const QString &name);
QJsonObject brushInfoFromPreset(KisPaintOpPresetSP preset);
void configurePreset(KisPaintOpPresetSP preset, const QJsonObject &params);
void applyBrush(KisMainWindow *window, const QJsonObject &params);
QJsonObject presets(const QJsonObject &params);
QJsonObject paletteInfo(const TruePixelState &state);
int registerColor(TruePixelState &state, QRgb rgb);
void attachPixelState(KUndo2Command *parent, PixelState state, const TruePixelState &after);
PixelState createPixelState(const QJsonObject &params);
PixelState readPixelState(KisImageSP image, const QJsonObject &params);
void verifyPixelImage(KisImageSP image, const TruePixelState &state);
void writePixelAnnotation(KisImageSP image, const TruePixelState &state);

class Workspace : public QObject
{
public:
    explicit Workspace(KisMainWindow *main);
    ~Workspace() override;
    bool start(const KisAgentService::StartConfig &config);
protected:
    bool event(QEvent *event) override;
private:
    friend class Foreground;
    bool m_foreground = false;
    struct PendingRequest { quint64 connection; QJsonObject request; };
    void processRequest(const PendingRequest &request);
    QJsonObject executeRequest(const QString &method, const QJsonObject &params);
    QJsonObject dispatch(const QString &method, const QJsonObject &params, AgentSession &session);
    QJsonObject document(const QString &method, const QJsonObject &params);
    QJsonObject info();
    QJsonObject layers(const QString &method, const QJsonObject &params);
    QJsonObject brushResource(const QString &method, const QJsonObject &params);
    QJsonObject colors(const QString &method, const QJsonObject &params);
    QJsonObject stroke(const QJsonObject &params, AgentSession &session);
    QJsonObject pixel(const QString &method, const QJsonObject &params);
    QJsonObject observe(const QJsonObject &params);
    QJsonObject study(const QJsonObject &params);
    struct StudyReference {
        QString id, owner, layer;
        QPointer<KisDocument> document;
        qint64 generation, revision;
        QRect area;
        QImage pixels;
    };
    QList<StudyReference> m_references;
    struct Focus {
        QString id, owner;
        QPointer<KisDocument> document;
        qint64 generation, revision;
        QSize size;
        QList<QRect> areas;
        QList<QImage> pixels;
    };
    QList<Focus> m_focus;
    QJsonObject focus(const QJsonObject &params);
    QImage projection() const;
    KisView *view() const;
    PixelState pixelState() const;
    void syncForeground();
    void flushCanvas();
    bool syncPreviewState();
    void setPreviewState(bool enabled);
    QJsonObject previewStatus();
    bool m_previewEnabled = false;
    qint64 m_previewGeneration = 0;
    QString m_runId, m_desktopName;
    bool m_interactiveDesktop = false;

    struct Project {
        QString id = "unassigned", name = "Unassigned", root, source = "unassigned";
        int priority = 0;
        qint64 revision = 0;
    };
    Project projectFor(QString root, const QString &name, const QString &source) const;
    void assignProject(const QJsonObject &params);
    QJsonObject projectJson() const;
    Project m_project;

    struct ObserverSnapshot {
        QJsonObject ping;
        bool hasDoc = false;
        int pixelScale = 0;
        qint64 docGen = 0, frameRev = 0;
    };
    QJsonObject publishObserverSnapshot(bool refreshImage);
    std::optional<QJsonObject> observerRequest(const QJsonObject &request, bool readOnlyPipe);
    QJsonObject encodedObservation(const ObserverSnapshot &snapshot, const QImage &image);
    qint64 m_documentGeneration = 0, m_frameRevision = 0, m_metaRevision = 0;
    QMutex m_observerMutex;
    ObserverSnapshot m_observerSnapshot;
    QImage m_observerImage;
    QMutex m_encodeMutex;
    bool m_encodedValid = false;
    qint64 m_encodedDocGen = 0, m_encodedFrameRev = 0;
    QJsonObject m_encodedObserveJson;
    QPointer<KisMainWindow> m_main;
    QHash<KisDocument *, PixelState> m_pixels;
    QHash<KisDocument *, QSharedPointer<TileHistory>> m_histories;
    // Immutable, versioned tip and texture exports only. Preset settings
    // themselves can change between two strokes with the same display name.
    QCache<QString, QByteArray> m_brushExports{8 * 1024 * 1024};
    void startHistory(KisView *view, const QString &method, const QJsonObject &params, const QJsonObject &result);
    QJsonObject historyStatus(KisDocument *doc) const;
    QMap<QString, AgentSession> m_sessions {{"default", {}}};
    bool m_closing = false;
    QQueue<PendingRequest> m_requestQueue;
    bool m_processingRequest = false;
    Recording m_recording;
    void resetRecording(const QString &method);
    KisAgentPreviewWindow m_preview;
    QThread m_thread;
    Transport *m_transport = nullptr;
};
}

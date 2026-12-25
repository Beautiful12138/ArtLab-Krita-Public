/*
 *  SPDX-FileCopyrightText: 2016 Dmitry Kazakov <dimula73@gmail.com>
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#pragma once
#include <KisBrushModel.h>
#include <brushengine/kis_paintop_registry.h>
#include "kis_roundmarkerop.h"
#include "kis_roundmarkerop_settings.h"
#include "kis_roundmarkerop_settings_widget.h"
#include "kis_simple_paintop_factory.h"

namespace ArtLab {
class MarkerSettings final : public KisRoundMarkerOpSettings
{
public:
    using KisRoundMarkerOpSettings::KisRoundMarkerOpSettings;
    bool needsAsynchronousUpdates() const override { return getBool("Agent/UseStructuredTip"); }
};

using MarkerFactory = KisSimplePaintOpFactory<KisRoundMarkerOp, MarkerSettings, KisRoundMarkerOpSettingsWidget>;

class RoundMarkerFactory : public MarkerFactory
{
public:
    using MarkerFactory::MarkerFactory;

    KisPaintOp *createOp(KisPaintOpSettingsSP settings, KisPainter *painter, KisNodeSP node, KisImageSP image) override
    {
        // Standard round markers have no brush tip. A structured tip uses Krita's
        // native dab renderer while retaining the marker preset and toolbar size.
        if (settings->getBool("Agent/UseStructuredTip")) {
            auto *pixelBrush = KisPaintOpRegistry::instance()->value("paintbrush");
            auto tip = KisBrushModel::BrushData::read(settings.data(), settings->resourcesInterface());
            if (pixelBrush && tip && tip->type == KisBrushModel::Auto) {
                auto brushSettings = pixelBrush->createSettings(settings->resourcesInterface());
                brushSettings->setCanvasResourcesInterface(settings->canvasResourcesInterface());
                const auto properties = settings->getProperties();
                for (auto it = properties.begin(); it != properties.end(); ++it) brushSettings->setProperty(it.key(),it.value());
                brushSettings->setProperty("paintop","paintbrush");
                tip->autoBrush.generator.diameter = settings->paintOpSize();
                tip->write(brushSettings.data());
                return pixelBrush->createOp(brushSettings,painter,node,image);
            }
        }
        return MarkerFactory::createOp(settings,painter,node,image);
    }
};
}

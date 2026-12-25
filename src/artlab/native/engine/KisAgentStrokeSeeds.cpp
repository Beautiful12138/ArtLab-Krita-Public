/*
 *  SPDX-FileCopyrightText: 2015 Dmitry Kazakov <dimula73@gmail.com>
 *
 *  SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "KisAgentStrokeSeeds.h"
#include <QRandomGenerator>
#include <atomic>

namespace {
enum SeedMode { Native, Capture, Replay };
std::atomic<SeedMode> seedMode{Native};
std::atomic<quint32> dabSeed{0}, strokeSeed{0};

quint32 nextSeed(std::atomic<quint32> &slot)
{
    const auto mode = seedMode.load();
    if (mode == Replay) return slot.load();
    const quint32 seed = QRandomGenerator::global()->generate();
    if (mode == Capture) slot.store(seed);
    return seed;
}
}
namespace KisAgentStrokeSeeds {
void capture() { seedMode = Capture; }
void use(quint32 dab, quint32 stroke) { dabSeed = dab; strokeSeed = stroke; seedMode = Replay; }
void clear() { seedMode = Native; }
quint32 dab() { return dabSeed.load(); }
quint32 stroke() { return strokeSeed.load(); }
bool ordered() { return seedMode.load() == Replay; }
quint32 nextDabSeed() { return nextSeed(dabSeed); }
quint32 nextPerStrokeSeed() { return nextSeed(strokeSeed); }

quint32 seedForDab(quint32 sequence)
{
    quint32 seed = dab() ^ (0x9e3779b9u * (sequence + 1));
    seed = (seed ^ (seed >> 16)) * 0x85ebca6bu;
    seed = (seed ^ (seed >> 13)) * 0xc2b2ae35u;
    return seed ^ (seed >> 16);
}
}

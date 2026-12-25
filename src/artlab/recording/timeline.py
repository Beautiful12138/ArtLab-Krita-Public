"""Allocate constant-rate presentation frames to visible native drawing operations."""

from heapq import heapify, heappop, heappush
from itertools import groupby
import math


def apportion(weights, total):
    if not weights:
        return []
    unit = total / sum(weights)
    quotas = [w * unit for w in weights]
    counts = [math.floor(q) for q in quotas]
    order = sorted(range(len(weights)), key=lambda i: quotas[i] - counts[i], reverse=True)
    for i in order[:total - sum(counts)]:
        counts[i] += 1
    return counts


def sample_steps(group, count):
    if count == len(group):
        return group
    chosen = []
    start = 0
    for k in range(1, count):
        index = min(range(start, len(group) - (count-k)),
                    key=lambda i: abs(group[i]["sub_index"]/group[i]["sub_total"] - k/count))
        chosen.append(group[index])
        start = index + 1
    return [*chosen, group[-1]]


def schedule(events, *, fps, timing_mode, target_duration_s, min_duration_s, max_duration_s,
             strokes_per_second, frames_per_stroke, path_pixels_per_second, phase_pause_s, intro_hold_s, outro_hold_s):
    groups = [list(g) for _, g in groupby(events, key=lambda e: e["op_seq"])]
    intro, outro = round(intro_hold_s * fps), round(outro_hold_s * fps)
    pauses = []
    layer = None
    for group in groups:
        end = group[-1]
        phase = end["kind"] == "stroke" and layer is not None and layer != end["layer"]
        pauses.append(round(phase_pause_s * fps) if phase else 0)
        if end["kind"] == "stroke":
            layer = end["layer"]
        if end["kind"] == "reset":
            layer = None
    minimum = intro + outro + sum(pauses) + len(groups)
    if timing_mode == "fixed_rate":
        rate = frames_per_stroke if frames_per_stroke is not None else max(1., fps / strokes_per_second)
        budgets = [math.floor((i+1)*rate+.5) - math.floor(i*rate+.5) for i in range(len(groups))]
        if path_pixels_per_second is not None:
            budgets = [max(b, math.ceil(g[-1]["path_len_px"] * fps / path_pixels_per_second))
                       for b, g in zip(budgets, groups)]
        counts = [min(b, len(g)) for b, g in zip(budgets, groups)]
    else:
        weights = [1 + math.log1p(g[-1]["path_len_px"]/48) + .6*math.log1p(sum(e["changed_pixels"] for e in g)/96)
                   for g in groups]
        extras = len(events) - len(groups)
        target = minimum + extras if target_duration_s is None else round(target_duration_s * fps)
        target = max(target, math.ceil((min_duration_s or 0) * fps))
        reserve = min(extras, max(1, round(len(groups)*.025)))
        limit = math.floor(max_duration_s * fps) if max_duration_s is not None else None
        if limit is not None and max(1, minimum) > limit:
            raise ValueError(f"max_duration_s allows {limit} frames. At least {max(1, minimum)} are required.")
        goal = max(target, minimum + reserve)
        if limit is not None:
            goal = min(goal, limit)
        remaining = min(extras, goal-minimum)
        counts = [1]*len(groups)
        candidates = [(-weights[i], i) for i, g in enumerate(groups) if len(g) > 1]
        heapify(candidates)
        while remaining:
            _, i = heappop(candidates)
            take = min(remaining, len(groups[i])-counts[i], 3 if minimum > target else 1)
            counts[i] += take
            remaining -= take
            if counts[i] < len(groups[i]):
                heappush(candidates, (-weights[i]/counts[i], i))
        dwell = apportion(weights, goal-minimum-(sum(counts)-len(groups)))
        budgets = [a+b for a, b in zip(counts, dwell)]
    # Map each source event to (cursor-eligible dwell, following clean phase hold).
    spans = {}
    for i, (group, budget, count) in enumerate(zip(groups, budgets, counts)):
        selected = sample_steps(group, count)
        weights = [1]*count
        if timing_mode == "fixed_rate" and path_pixels_per_second:
            progress = [0., *(e["sub_index"]/e["sub_total"] for e in selected[:-1]), 1.]
            weights = [b-a for a, b in zip(progress, progress[1:])]
        for e, extra in zip(selected, apportion(weights, budget-count)):
            spans[e["seq"]] = (extra+1, 0)
        if i+1 < len(groups):
            seq = selected[-1]["seq"]
            spans[seq] = (spans[seq][0], pauses[i+1])
    if not groups:
        outro = max(1-intro, outro)
    return intro, spans, outro

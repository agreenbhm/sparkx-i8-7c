#!/usr/bin/env python3
"""OrcaSlicer post-processing for the Creality SPARKX i8 (and i8-7c).

The i8 firmware computes print progress and time remaining only from
";TIME_ELAPSED:<seconds>" comments (written by Creality Print), and counts a
layer for every line starting with ";LAYER_CHANGE" *or* "; layer #". Orca
writes no TIME_ELAPSED and writes both layer markers, so the screen and
Fluidd show 0 % progress and too many layers.

This script, run by Orca after slicing:
  * adds ";TIME_ELAPSED:<s>" after every "M73 P.. R.." line,
  * renames "; layer #N" to "; orca_layer N" (one layer marker per layer),
  * counts lane-4 (CFS Nano) slot swaps for i8-7c files (T3-T6) and adds their
    time to the estimate, so progress and time remaining include them,
  * writes a short summary comment at the top of the file.

Orca: Process settings -> Others -> Post-processing Scripts:
    "C:\\Path\\To\\python.exe" "C:\\Path\\To\\i8_postprocess.py";
Options: --swap-seconds N (default 90, time of one Nano swap).

Copyright (C) 2026  sparkx-i8-7c contributors.  GPL-3.0.
"""
import argparse
import itertools
import os
import re
import sys

FAST_TOOLS = ('T0', 'T1', 'T2')
NANO_TOOLS = {'T3', 'T4', 'T5', 'T6'}
EST_RE = re.compile(r'^; estimated printing time \(normal mode\) = (.+)$')
M73_RE = re.compile(r'^M73 P(\d+(?:\.\d+)?) R(\d+(?:\.\d+)?)')
TOOL_RE = re.compile(r'^(T[0-6])\s*(?:;.*)?$')
COLOR_RE = re.compile(r'^; filament_colou?r = (.+)$')


def parse_duration(text):
    secs = 0
    for num, unit in re.findall(r'(\d+)\s*([dhms])', text):
        secs += int(num) * {'d': 86400, 'h': 3600, 'm': 60, 's': 1}[unit]
    return secs


def fmt_duration(secs):
    secs = int(round(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return ('%dh %dm %ds' % (h, m, s)) if h else ('%dm %ds' % (m, s))


def _count_nano_swaps(tool_seq, nano_set):
    """Count Nano slot transitions for a given set of Nano tools."""
    cur = None
    swaps = 0
    for t in tool_seq:
        if t in nano_set:
            if cur is not None and t != cur:
                swaps += 1
            cur = t
    return swaps


def _extract_layers_tools_colors(lines):
    """Return (tool_seq, layer_tools, colors) where colors maps 'T0'..'T6'
    to hex strings from '; filament_colour = ...' when present."""
    tool_seq = []
    layers = [[]]
    colors = {}
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(';LAYER_CHANGE'):
            layers.append([])
            continue
        mc = COLOR_RE.match(stripped)
        if mc:
            cols = [c.strip().strip('"') for c in mc.group(1).split(';')]
            for idx, c in enumerate(cols[:7]):
                if c:
                    colors['T%d' % idx] = c
            continue
        m = TOOL_RE.match(stripped)
        if m:
            t = m.group(1)
            tool_seq.append(t)
            layers[-1].append(t)
    return tool_seq, [lay for lay in layers if lay], colors


def count_avoidable_cross_layer_swaps(layer_tools, nano_set):
    """Count layers where the previously loaded Nano tool is also used on this
    layer, yet another Nano tool is printed first (caused by the slicer
    optimizing continuity of fast lanes instead of the Nano lane)."""
    avoidable = 0
    prev_last_nano = None
    for lay in layer_tools:
        nano_in_lay = [t for t in lay if t in nano_set]
        if not nano_in_lay:
            continue
        if (prev_last_nano is not None
                and prev_last_nano in nano_in_lay
                and nano_in_lay[0] != prev_last_nano):
            avoidable += 1
        prev_last_nano = nano_in_lay[-1]
    return avoidable


def analyze_lanes(lines):
    """Evaluate all C(N, 3) choices of fast lanes (T0-T2) vs Nano (T3-T6)
    on the current tool sequence (apples-to-apples, no initial-slot bias) and
    count avoidable cross-layer Nano swaps.

    Returns a dict with current_swaps, best_swaps, best_fast, used_tools,
    colors, and avoidable_cross_layer.
    """
    tool_seq, layer_tools, colors = _extract_layers_tools_colors(lines)
    used_tools = sorted(set(tool_seq), key=lambda t: int(t[1]))
    current_swaps = _count_nano_swaps(tool_seq, NANO_TOOLS)
    avoidable = count_avoidable_cross_layer_swaps(layer_tools, NANO_TOOLS)

    default_fast = tuple(t for t in FAST_TOOLS if t in used_tools)
    best_fast = default_fast
    best_swaps = current_swaps

    k = min(3, len(used_tools))
    if len(used_tools) > 3:
        for fast_comb in itertools.combinations(used_tools, k):
            nano_set = set(used_tools) - set(fast_comb)
            s = _count_nano_swaps(tool_seq, nano_set)
            if s < best_swaps or (s == best_swaps and fast_comb == default_fast):
                best_swaps = s
                best_fast = fast_comb
    else:
        best_fast = tuple(used_tools)
        best_swaps = 0

    return {
        'used_tools': used_tools,
        'colors': colors,
        'current_swaps': current_swaps,
        'best_swaps': best_swaps,
        'best_fast': best_fast,
        'avoidable_cross_layer': avoidable,
    }


def format_lane_advice(info, swap_seconds):
    """Format human-readable advice lines (as G-code comments)."""
    out = []
    saved = info['current_swaps'] - info['best_swaps']
    if saved > 0:
        cols = info['colors']
        picks = ', '.join(
            '%s (%s)' % (t, cols[t]) if t in cols else t
            for t in info['best_fast'])
        out.append(
            '; i8-7c-opt: put %s on lanes 1-3 (reassign in Orca and slice '
            'again) -> est. %d Nano swaps instead of %d (est. saving %d '
            'swaps, ~%s; re-slicing may change tool order)\n'
            % (picks, info['best_swaps'], info['current_swaps'],
               saved, fmt_duration(saved * swap_seconds)))
    else:
        out.append(
            '; i8-7c-opt: current lanes 1-3 assignment is already optimal on '
            'this tool sequence (%d Nano swaps)\n' % (info['current_swaps'],))
    if info['avoidable_cross_layer']:
        out.append(
            '; i8-7c-opt: %d avoidable cross-layer Nano swaps from layer '
            'tool ordering (est. ~%s)\n'
            % (info['avoidable_cross_layer'],
               fmt_duration(info['avoidable_cross_layer'] * swap_seconds)))
    return out


def process(lines, swap_seconds, analyze_lanes_flag=False):
    # pass 1: Orca's own estimate and where the Nano swaps happen
    total = None
    for line in lines:
        m = EST_RE.match(line.rstrip('\r\n'))
        if m:
            total = parse_duration(m.group(1))
            break
    swap_lines = []
    cur = None
    for i, line in enumerate(lines):
        m = TOOL_RE.match(line.strip())
        if m and m.group(1) in NANO_TOOLS:
            if cur is not None and m.group(1) != cur:
                swap_lines.append(i)
            cur = m.group(1)
    swaps = len(swap_lines)
    extra = swaps * swap_seconds

    # pass 2: rewrite
    out = []
    done_swaps = 0
    next_swap = iter(swap_lines + [None])
    upcoming = next(next_swap)
    for i, line in enumerate(lines):
        if upcoming is not None and i == upcoming:
            done_swaps += 1
            upcoming = next(next_swap)
        stripped = line.rstrip('\r\n')
        eol = line[len(stripped):] or '\n'
        if stripped.startswith('; layer #'):
            out.append('; orca_layer ' + stripped[len('; layer #'):] + eol)
            continue
        if stripped.startswith(';TIME_ELAPSED:'):
            continue  # ours only
        m = EST_RE.match(stripped)
        if m and total is not None and extra:
            out.append('; estimated printing time (normal mode) = %s%s'
                       % (fmt_duration(total + extra), eol))
            continue
        out.append(line)
        m = M73_RE.match(stripped)
        if m and total is not None:
            elapsed = max(0., total - float(m.group(2)) * 60.)
            elapsed += done_swaps * swap_seconds
            out.append(';TIME_ELAPSED:%.1f%s' % (elapsed, eol))
    summary = ['; i8_postprocess: TIME_ELAPSED markers added, layer markers '
               'deduplicated\n']
    if swaps:
        summary.append('; i8-7c: %d Nano slot swaps, ~%s added to the '
                       'estimate (%ds each)\n'
                       % (swaps, fmt_duration(extra), swap_seconds))
    if analyze_lanes_flag:
        info = analyze_lanes(lines)
        summary.extend(format_lane_advice(info, swap_seconds))
    # after Orca's header block, so slicer detection on the printer is untouched
    at = next((i + 1 for i, l in enumerate(out)
               if l.startswith('; HEADER_BLOCK_END')), 0)
    return out[:at] + summary + out[at:], swaps, total, extra


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('gcode')
    ap.add_argument('--swap-seconds', type=int, default=90)
    ap.add_argument('--analyze-lanes', action='store_true',
                    help='report optimal T0-T2 fast-lane assignment and '
                         'avoidable cross-layer Nano swaps (advice only)')
    args = ap.parse_args()
    with open(args.gcode, encoding='utf-8', errors='surrogateescape',
              newline='') as f:
        lines = f.readlines()
    if any(l.startswith('; i8_postprocess:') for l in lines[:400]):
        print('already processed: %s' % args.gcode)
        return 0
    out, swaps, total, extra = process(
        lines, args.swap_seconds, analyze_lanes_flag=args.analyze_lanes)
    tmp = args.gcode + '.i8tmp'
    with open(tmp, 'w', encoding='utf-8', errors='surrogateescape',
              newline='') as f:
        f.writelines(out)
    os.replace(tmp, args.gcode)
    print('i8_postprocess: %d Nano swaps, estimate %s -> %s'
          % (swaps, fmt_duration(total or 0), fmt_duration((total or 0) + extra)))
    if args.analyze_lanes:
        for line in out[:400]:
            if line.startswith('; i8-7c-opt:'):
                print(line[2:].rstrip('\r\n'))
    return 0


if __name__ == '__main__':
    sys.exit(main())

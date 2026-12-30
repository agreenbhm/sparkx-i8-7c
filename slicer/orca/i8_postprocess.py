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
import math
import os
import re
import sys

FAST_TOOLS = ('T0', 'T1', 'T2')
NANO_TOOLS = {'T3', 'T4', 'T5', 'T6'}
FILAMENT_AREA_MM2 = math.pi * (1.75 / 2.0) ** 2  # ~2.4053 mm^2
EST_RE = re.compile(r'^; estimated printing time \(normal mode\) = (.+)$')
M73_RE = re.compile(r'^M73 P(\d+(?:\.\d+)?) R(\d+(?:\.\d+)?)')
TOOL_RE = re.compile(r'^(T[0-6])\s*(?:;.*)?$')
COLOR_RE = re.compile(r'^; filament_colou?r = (.+)$')
TYPE_RE = re.compile(r'^;\s*(?:TYPE|FEATURE):(.+)$', re.I)
E_PARAM_RE = re.compile(r'(?:^|\s)E([+-]?(?:\d+(?:\.\d*)?|\.\d+))')
MAX_HEADER_PURGE_WARNS = 20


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


def _classify_feature(feat):
    """Classify an Orca ;TYPE:/;FEATURE: label into tower, infill, visible,
    or other."""
    if feat is None:
        return 'unknown'
    low = feat.strip().lower()
    if 'tower' in low:
        return 'tower'
    if ('infill' in low and 'top' not in low and 'bottom' not in low) or (
            'internal bridge' in low):
        return 'infill'
    if any(k in low for k in (
            'wall', 'perimeter', 'top', 'bottom', 'surface', 'bridge',
            'overhang', 'ironing', 'skirt', 'brim', 'support')):
        return 'visible'
    return 'other'


def check_nano_purges(lines, min_purge_mm3=80.0):
    """Measure G-code extrusion purged after each Nano-to-Nano swap across
    prime tower, infill, and chute flush blocks before the first visible model
    feature.

    Handles M82/M83, G92 E resets, signed/leading-dot E values (E-.8, E+.8,
    E.8, E5.), and nets out retractions/unretracts (including pre-toolchange
    retractions) so unretracting is not counted as purge volume.

    Limitations (cannot be determined from G-code alone):
      - color contrast (dark-to-light needs more flush than light-to-dark),
      - the infill total counts ALL infill before the first visible feature,
        not only what Orca intended as flush,
      - whether infill shows through thin/translucent outer walls,
      - the printer's live purge_mode / blade_to_nozzle_mm / retract_before_cut_mm,
      - files missing ;TYPE: feature markers (counted as unknown).
    """
    _, _, colors = _extract_layers_tools_colors(lines)
    rel_e = False
    cur_e = 0.0
    retract_debt = 0.0
    layer = 0
    feature = None
    in_flush = False
    cur_tool = None
    cur_nano = None
    active = None
    records = []

    def finish_active():
        nonlocal active
        if active is None:
            return
        active['tower_mm3'] = active['tower_mm'] * FILAMENT_AREA_MM2
        active['infill_mm3'] = active['infill_mm'] * FILAMENT_AREA_MM2
        active['chute_mm3'] = active['chute_mm'] * FILAMENT_AREA_MM2
        active['unknown_mm3'] = active['unknown_mm'] * FILAMENT_AREA_MM2
        active['total_mm3'] = (active['tower_mm3'] + active['infill_mm3']
                               + active['chute_mm3'])
        active['below_limit'] = active['total_mm3'] < min_purge_mm3
        records.append(active)
        active = None

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if s.startswith(';LAYER_CHANGE'):
            layer += 1
            continue
        if s.startswith('; FLUSH_START'):
            in_flush = True
            continue
        if s.startswith('; FLUSH_END'):
            in_flush = False
            continue
        mt = TYPE_RE.match(s)
        if mt:
            feature = mt.group(1).strip()
            if active is not None and _classify_feature(feature) == 'visible':
                finish_active()
            continue
        if s.startswith(';'):
            continue
        code = s.split(';', 1)[0].strip()
        if not code:
            continue
        mtool = TOOL_RE.match(code)
        if mtool:
            t = mtool.group(1)
            finish_active()
            if t in NANO_TOOLS:
                if cur_nano is not None and t != cur_nano:
                    active = {
                        'swap_index': len(records) + 1,
                        'layer': layer,
                        'old': cur_nano,
                        'new': t,
                        'direct': (cur_tool == cur_nano),
                        'tower_mm': 0.0,
                        'infill_mm': 0.0,
                        'chute_mm': 0.0,
                        'unknown_mm': 0.0,
                    }
                cur_nano = t
            cur_tool = t
            continue
        toks = code.split()
        cmd = toks[0].upper()
        if cmd == 'M82':
            rel_e = False
            continue
        if cmd == 'M83':
            rel_e = True
            continue
        if cmd == 'G92':
            me = E_PARAM_RE.search(code)
            if me:
                cur_e = float(me.group(1))
            continue
        if cmd in ('G0', 'G1', 'G2', 'G3'):
            me = E_PARAM_RE.search(code)
            if not me:
                continue
            e_val = float(me.group(1))
            if rel_e:
                de = e_val
                cur_e += de
            else:
                de = e_val - cur_e
                cur_e = e_val
            if de < 0.0:
                retract_debt += -de
                continue
            if de <= 0.0:
                continue
            if retract_debt > 0.0:
                used = min(retract_debt, de)
                retract_debt -= used
                de -= used
            if active is None or de <= 0.0:
                continue
            if in_flush:
                active['chute_mm'] += de
            else:
                kind = _classify_feature(feature)
                if kind == 'tower':
                    active['tower_mm'] += de
                elif kind == 'infill':
                    active['infill_mm'] += de
                elif kind == 'unknown':
                    active['unknown_mm'] += de
                elif kind == 'visible':
                    finish_active()

    finish_active()
    return {
        'min_purge_mm3': float(min_purge_mm3),
        'colors': colors,
        'swaps': records,
        'warnings': [r for r in records if r['below_limit']],
    }


def format_purge_report(report, max_warnings=MAX_HEADER_PURGE_WARNS):
    """Format human-readable purge-check lines (as G-code comments).
    max_warnings caps header lines (None prints all warnings, e.g. stdout)."""
    swaps = report['swaps']
    limit = report['min_purge_mm3']
    colors = report['colors']
    if not swaps:
        return ['; i8-7c-purge: 0 Nano-to-Nano swaps found\n']
    totals = [r['total_mm3'] for r in swaps]
    warns = report['warnings']
    out = [
        '; i8-7c-purge: checked %d Nano swaps (limit %.0f mm3, starting guess): '
        'min=%.1f mm3 max=%.1f mm3, %d below limit\n'
        % (len(swaps), limit, min(totals), max(totals), len(warns))
    ]
    shown = warns if max_warnings is None else warns[:max_warnings]
    for r in shown:
        old_s = ('%s (%s)' % (r['old'], colors[r['old']])
                 if r['old'] in colors else r['old'])
        new_s = ('%s (%s)' % (r['new'], colors[r['new']])
                 if r['new'] in colors else r['new'])
        path_s = 'direct' if r['direct'] else 'via L1-L3'
        unk = (' unknown=%.1f mm3' % r['unknown_mm3']
               if r['unknown_mm3'] > 0.05 else '')
        out.append(
            '; i8-7c-purge: WARN swap #%d L%d %s -> %s (%s): '
            'total=%.1f mm3 < %.0f mm3 (tower=%.1f infill=%.1f chute=%.1f%s)\n'
            % (r['swap_index'], r['layer'], old_s, new_s, path_s,
               r['total_mm3'], limit, r['tower_mm3'], r['infill_mm3'],
               r['chute_mm3'], unk))
    if max_warnings is not None and len(warns) > max_warnings:
        out.append(
            '; i8-7c-purge: ... and %d more warnings (run on command line for '
            'full list)\n' % (len(warns) - max_warnings,))
    out.append(
        '; i8-7c-purge: note: infill counts ALL infill before the first '
        'visible feature (not only Orca flush); cannot know color contrast, '
        'wall show-through, live printer purge_mode/blade_to_nozzle_mm, '
        'or untagged moves without ;TYPE: comments\n')
    return out


def process(lines, swap_seconds, analyze_lanes_flag=False,
            check_purge_flag=False, min_purge_mm3=80.0):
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
    if check_purge_flag:
        report = check_nano_purges(lines, min_purge_mm3=min_purge_mm3)
        summary.extend(format_purge_report(
            report, max_warnings=MAX_HEADER_PURGE_WARNS))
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
    ap.add_argument('--check-purge', action='store_true',
                    help='measure G-code purge volume (prime tower + infill) '
                         'after each Nano swap and warn below --min-purge-mm3')
    ap.add_argument('--min-purge-mm3', type=float, default=80.0,
                    help='warning floor in mm3 for --check-purge (default 80, '
                         'starting guess until proven on hardware)')
    args = ap.parse_args()
    with open(args.gcode, encoding='utf-8', errors='surrogateescape',
              newline='') as f:
        lines = f.readlines()
    if any(l.startswith('; i8_postprocess:') for l in lines[:400]):
        print('already processed: %s' % args.gcode)
        return 0
    out, swaps, total, extra = process(
        lines, args.swap_seconds,
        analyze_lanes_flag=args.analyze_lanes,
        check_purge_flag=args.check_purge,
        min_purge_mm3=args.min_purge_mm3)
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
    if args.check_purge:
        full_report = check_nano_purges(lines, min_purge_mm3=args.min_purge_mm3)
        for line in format_purge_report(full_report, max_warnings=None):
            print(line[2:].rstrip('\r\n'))
    return 0


if __name__ == '__main__':
    sys.exit(main())

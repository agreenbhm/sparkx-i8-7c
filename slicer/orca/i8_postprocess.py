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
import os
import re
import sys

NANO_TOOLS = {'T3', 'T4', 'T5', 'T6'}
EST_RE = re.compile(r'^; estimated printing time \(normal mode\) = (.+)$')
M73_RE = re.compile(r'^M73 P(\d+(?:\.\d+)?) R(\d+(?:\.\d+)?)')
TOOL_RE = re.compile(r'^(T[0-6])\s*(?:;.*)?$')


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


def process(lines, swap_seconds):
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
    # after Orca's header block, so slicer detection on the printer is untouched
    at = next((i + 1 for i, l in enumerate(out)
               if l.startswith('; HEADER_BLOCK_END')), 0)
    return out[:at] + summary + out[at:], swaps, total, extra


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('gcode')
    ap.add_argument('--swap-seconds', type=int, default=90)
    args = ap.parse_args()
    with open(args.gcode, encoding='utf-8', errors='surrogateescape',
              newline='') as f:
        lines = f.readlines()
    if any(l.startswith('; i8_postprocess:') for l in lines[:400]):
        print('already processed: %s' % args.gcode)
        return 0
    out, swaps, total, extra = process(lines, args.swap_seconds)
    tmp = args.gcode + '.i8tmp'
    with open(tmp, 'w', encoding='utf-8', errors='surrogateescape',
              newline='') as f:
        f.writelines(out)
    os.replace(tmp, args.gcode)
    print('i8_postprocess: %d Nano swaps, estimate %s -> %s'
          % (swaps, fmt_duration(total or 0), fmt_duration((total or 0) + extra)))
    return 0


if __name__ == '__main__':
    sys.exit(main())

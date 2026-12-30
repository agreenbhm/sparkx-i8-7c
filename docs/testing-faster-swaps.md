# Testing the faster Nano swaps on a real printer

**Status: nothing on this branch has run on a printer.** All times and all "it works" statements come from offline
simulation against a fake Klipper, calibrated to the timings in [`recon.md`](recon.md). Treat this as a first hardware
test: stay at the printer, with the power switch or emergency stop in reach.

This page is the procedure. The reasoning, numbers and sources are in [`faster-swaps.md`](faster-swaps.md).

## What the branch adds

| Feature | Option | Default | Simulated Nano → Nano swap |
|---|---|---|---:|
| Nothing enabled | – | – | ~79 s (measured before with `purge_mm: 60`: 84–90 s) |
| Fewer bus frames, 2-round sync | stage 1 | off | ~64 s |
| 1-round sync, faster and overlapping moves | stage 2 | off | ~54 s |
| Pull back before the cut, no chute, purge in tower and infill | `purge_mode: slicer` | off | ~48 s |
| Extruder and Nano push together at ~30 mm/s | `fast_push: True` | off | ~34 s, **only** if the Nano acknowledges "stop" within ~0.5 s |

**Changed even with every option off** (error handling only, a normal swap sends the same commands as before):
- `SEVENC_ENGAGE` restores the G-code state if it fails.
- A failed swap no longer pauses twice, raises an error if you started it by hand while paused, and names one recovery command.
- A swap aborted during a Nano move releases the Nano's clamp.

New commands: `SEVENC_BENCH_PUSH`. `SEVENC_STATUS` also shows `fast_push` statistics when it is enabled.

## Known limitations

- **Chute-free only applies to a direct Nano → Nano swap during a print**, at temperature. A swap that comes after
  `T0`–`T2`, the first load, a cold nozzle and any idle swap still use the chute. Where lane 4's tip sits after another lane has
  printed is unknown.
- **It cannot be tested idle.** `SEVENC_CHANGE` while idle always takes the chute path.
- **The prime tower must be on.** With the tower off, the Orca preset's own tool-change G-code drives to the chute and
  flushes there, which defeats the chute-free mode.
- **The purge volume is a guess** (80 mm³). Too little gives mixed colors. The printer does not check it.
- **It needs a pull-back of about 20 mm**, so at least 25 mm from cutter blade to nozzle tip (with the 5 mm margin).
  That distance has never been measured. If yours is shorter, stop after stage 2.
- **`fast_push` can be slower than the normal push.** If the stop is acknowledged late, that swap falls back to the
  chute and takes about 20 s longer. After 2 failures in a row it switches itself off for the rest of the print.
- **`SEVENC_BENCH_PUSH` cannot be cancelled** except by emergency stop.
- Not known: whether the stock `T3` moves the head at X-7, whether the head touches the cutter lever there, how much
  the nozzle oozes there, and whether `fast_push`'s timing calls behave the same on Creality's Klipper fork.
- Written for the versions in the README (i8 firmware 2.0.1.8.1, Nano 1.5.4). Tested in simulation only for PLA settings.

The full list is in [`faster-swaps.md`, section 6](faster-swaps.md#6-what-could-not-be-checked-without-hardware).

## Stop the test if

- the cut end of a removed strand is stringy, tapered or uncut,
- the head moves or extrudes when it should not (stage 3),
- filament buckles, grinds or clicks at the hub or the Nano,
- a swap pauses twice for the same reason,
- Klipper shuts down.

To recover from a paused swap, run the command named in the console message (`SEVENC_ENGAGE SLOT=…` or
`SEVENC_CHANGE SLOT=…`), then `RESUME`. Do not resume first.

## Install and roll back

Get the branch from whichever fork you were pointed to: `git fetch <fork-url> faster-swaps && git checkout FETCH_HEAD`.
Optional: `python3 -m unittest discover -s tests -t .` runs the offline tests (no printer).

With the printer **idle**, back up first. If you changed `i8_7c.cfg`, keep your version and only add the options below.

```sh
P=root@<printer>
ssh $P 'cp /usr/share/klipper/klippy/extras/i8_7c.py /mnt/user_data/i8_7c.py.before;
        cp /mnt/user_data/printer_data/config/i8_7c.cfg /mnt/user_data/i8_7c.cfg.before'
cat klipper/extras/i8_7c.py | ssh $P 'cat > /usr/share/klipper/klippy/extras/i8_7c.py'
ssh $P 'rm -rf /usr/share/klipper/klippy/extras/__pycache__/i8_7c*; /etc/init.d/klipper restart'
```

`RESTART` and `FIRMWARE_RESTART` reload the config but **not** the Python file.

**Roll back one feature:** comment its options out in `i8_7c.cfg` and restart. **Roll back everything:**

```sh
ssh $P 'cp /mnt/user_data/i8_7c.py.before /usr/share/klipper/klippy/extras/i8_7c.py;
        cp /mnt/user_data/i8_7c.cfg.before /mnt/user_data/printer_data/config/i8_7c.cfg;
        rm -rf /usr/share/klipper/klippy/extras/__pycache__/i8_7c*; /etc/init.d/klipper restart'
```

## The stages

Do them in order. Each one adds to the last, and each is useful without the next. Options go in the existing `[i8_7c]`
section. Each option may appear only once, so replace the line if it is already there. Restart Klipper after every change.

### Stage 0: new code, all options off
Run `SEVENC_STATUS`, then `SEVENC_CHANGE SLOT=B`, `C`, `D` and `A`, idle.
**Pass:** it behaves and takes as long as before. If not, roll back and report; nothing below is worth testing.

### Stage 1: fewer bus frames, 2-round sync
```ini
trim_redundant_frames: True
sync_stop_each_round: False
sync_count: 2
sync_e_mm: 19.5
sync_nano_mm: 20
preload_per_swap: False
```
10 idle swaps through all four slots, then a short print. **Pass:** no "retrying once", no "purge weak", no pause.

### Stage 2: 1-round sync, faster moves
Replace the sync values and add the rest:
```ini
sync_count: 1
sync_e_mm: 35
sync_nano_mm: 36
cut_retract_speed: 1800
travel_speed: 24000
overlap_chute_unload: True
skip_warm_chute_before_cut: True
skip_redundant_select: True
```
Same test and pass condition. If the grab becomes unreliable, first remove `skip_redundant_select` (we do not know if the second
stock `T3` re-seats the lane drive), then go back to the 2-round values. **The chute-free config below uses both the
1-round sync and `skip_redundant_select`, so stage 2 must be solid before stage 5.**

### Stage 3: measure, and check the parking position
1. **Hotend cold, printer off:** measure from the cutter blade to the nozzle tip. Never round up. The method is in
   [`faster-swaps.md`, section 3.3](faster-swaps.md#33-retract-before-cut-pull-out-of-melt-zone--cut-only-the-tip).
2. **Idle, homed, nozzle at print temperature.** Run `SEVENC_CHANGE SLOT=A` so that `T3` (slot A) needs no swap. Then:
   ```gcode
   G90
   G1 X-7 Y130 F6000
   M400
   T3
   M400
   M114
   ```
   **Pass:** no contact with the cutter lever on arrival, and `T3` neither moves the head nor extrudes.
3. Run `BOX_MOVE_TO_CUT`, `M400`, `M114` and note the X position it ends at (expected about -7). This cuts the
   filament, so run `SEVENC_CHANGE SLOT=B` afterwards.
4. Useful if you can: after `T3` and then `T0`, look at where lane 4's filament tip ends up. If it is always in a known place,
   swaps after `T0`–`T2` could skip the chute too.

### Stage 4: pull back before the cut, still at the chute
```ini
blade_to_nozzle_mm: 0            # your measurement; Klipper refuses to start while this is 0
retract_before_cut_margin_mm: 5
retract_before_cut_mm: 5         # then 10, 15, 20
retract_before_cut_speed: 1800
retract_before_cut_dwell: 0.5
```
For each value: with slot A in lane 4 and slot B loaded, run `SEVENC_CHANGE SLOT=B`. Then look at the end of A. It is parked just behind the hub.
`SEVENC_NANO_UNLOAD_ALL SLOTS=A FORCE=1` pulls only slot A further back and releases it, so you can wind it out by
hand (`FORCE=1` is needed because lane 4 now holds B; list only the parked slot).
**Pass:** a clean, square cut. At the first bad one, go back 5 mm and stay there. This stage is slower than stage 2; that is expected.
If you do not reach 20 mm, stop here and remove these options.

### Stage 5: chute-free swaps, normal push
1. Use config **(e)** in [`faster-swaps.md`](faster-swaps.md#copy-paste-starting-configs-replace-blade_to_nozzle_mm-with-your-cold-measurement)
   as the whole `[i8_7c]` section, with your measurement.
2. In Orca, use the process preset `0.20mm Standard Chute-Free @SPARKX i8 (i8-7c)`, **prime tower on**, flush multiplier
   0.13. Raise the flushing volumes between filaments 4–7 only (about 615 per cell for ~80 mm³; see
   [`slicer/orca/README.md`](../slicer/orca/README.md)).
3. Slice a small two-color model that uses **only filaments 4 and 5** (`T3`, `T4`), so every swap is direct. Pick a dark and a
   light color. Check it with `i8_postprocess.py --check-purge --min-purge-mm3 80 file.gcode` (this rewrites the file; use a copy).
4. Print it and watch every swap.

**Pass:** the log says `purge_mode=slicer -> chute-free path` for the swaps, the head never goes to the chute after the first
load, no pause, no string dragged across the part, and the light color is clean after the tower. If the colors mix, raise the volume
for that pair. `-> chute path (…)` in the log gives the reason a swap did not qualify.

### Stage 6: bench the fast push
Idle, `fast_push` still off: `SEVENC_BENCH_PUSH` (8 swaps, about 6 minutes, about 480 mm of filament). It prints its
plan, one line per attempt, a summary and a verdict.
**Pass:** 8 of 8 OK, no `WEAK`, `NO`, `LATE_START` or `LATE_STOP`, and the highest `stop_ack` clearly below 0.50 s. Otherwise stay on stage 5.

### Stage 7: chute-free with fast push
Use config **(g)** from the same page and repeat the stage 5 print. The bus is busier in a print than idle, so run `SEVENC_STATUS`
**right after the print** and look at `ok`, `late_stop` and `ack(min/med/max)`.
**Pass:** nearly all `ok`, and swaps faster than in stage 5. Leave `fast_fill_below_blade` off.

## What to report

For each stage, pass or fail, plus:
- blade-to-nozzle distance, how it was measured, and the largest pull-back with a clean cut,
- the X position after `BOX_MOVE_TO_CUT`, and what `T3` did at X-7,
- seconds per swap, and photos of the cut ends and the color change on the part,
- the full `SEVENC_BENCH_PUSH` output and `SEVENC_STATUS` after a stage 7 print,
- firmware versions, filament, and the options used,
- the add-on's log lines, collected **after** the print (reading the log during a print can stall the printer):
  ```sh
  ssh $P "grep -E 'i8[-_]7c' /mnt/UDISK/printer_data/logs/klippy.log | tail -n 400" > i8-7c.log
  ```
  Check it for private file names before posting it.

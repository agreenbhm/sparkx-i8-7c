# Phase 2 design — automatic T3–T6 (draft for review)

Status: **draft, not implemented**. Based on bench/hot tests 1–5 (`docs/recon.md`).

## Goal
A sliced 7-colour file (`T0`–`T6`) prints unattended:
- `T0`–`T2` → lanes 1–3 (bare spools), stock behaviour untouched.
- `T3`–`T6` → lane 4, Nano slots A–D. Same slot as already on lane 4 → stock `T3` (fast, ~5 s).
  Different slot → **lane-4 changeover** (~4 min), then stock `T3`.

## What we know (from tests)
| Fact | Source |
|---|---|
| In-print T change = selector switch only (no cut); slicer's toolchange block retracts the old filament | coaster log 10:42:22 |
| Stock routes `Tn → virtual T1x → physical T1x` (screen filament mapping) | same |
| Stock unload (touchscreen) = heat, switch, cut, retract 50 mm, nozzle clean; leaves tip 40–60 mm past port-4 sensor | test 5 |
| Nano unload: sensor clears after ~60 mm; +120 mm parks tip behind hub merge | tests 4–5 |
| Nano load from park: ~150 mm to port-4 sensor | test 5 |
| Extruder alone can't grab Nano-fed filament; **sync load** (E13 @3 mm/s + Nano 14, ×6) works | test 5 |
| Nano extrude cmd hard limit ~15 s (≤ 40 mm/command); use 30 mm steps | test 3–4 |
| Stock building blocks: `BOX_MOVE_TO_CUT`, `BOX_NOZZLE_CLEAN`, chute at `PRINTER_PARAM.extrude_position / max_y_position` | gcode_macro.cfg |
| Commands must not start letter+digit (`I8_…`) | probe naming bug |

## Module
`klipper/extras/i8_7c.py` + `klipper/i8_7c.cfg` (`[include]`; replaces the probe include). GPL-3.
Prefix for our commands: **`SEVENC_`**.

## Tool mapping & state
- `lane4_slot` (A–D or `none`) persisted in `i8_7c_state.json` next to printer.cfg; written after every
  completed changeover. `SEVENC_STATUS` shows it; `SEVENC_SET_SLOT SLOT=B` fixes it after manual meddling.
- Config `tool_map: T3=A, T4=B, T5=C, T6=D` (editable).

## T-command wrapping
At `klippy:ready`: `orig_T3 = gcode.register_command('T3', None)`; register our `T3`–`T6`.
Our handler:
1. `slot = tool_map[Tn]`.
2. If `slot == lane4_slot` → `orig_T3(gcmd)` and return.
3. Else → `SEVENC_CHANGE SLOT=<slot>` then `orig_T3(gcmd)`.
If stock T4–T9 exist they are replaced the same way (keep originals for uninstall).
Open: does stock routing (`T3 → virtual`) still behave when we call `orig_T3` from inside a wrapper? Test 6a.

## Lane-4 changeover (`SEVENC_CHANGE SLOT=x`)
```
SAVE_GCODE_STATE NAME=sevenc ; M400
Z-hop, move to chute (stock positions)
heat to current print temp (keep target)
if lane-4 filament is at/inside head:
    select lane 4 (orig_T3) ; BOX_MOVE_TO_CUT ; retract E-50   # == stock unload core
Nano UNLOAD old slot  (until sensor4 clear, +120 mm)          # ~1 min
Nano LOAD new slot    (30 mm steps to sensor4, then +40 mm)   # ~1 min
select lane 4 ; SYNC LOAD (E13 + Nano 14) ×6                  # ~45 s
purge P mm at chute (default 60) ; BOX_NOZZLE_CLEAN
lane4_slot = x ; save state
return to saved XY, restore Z ; RESTORE_GCODE_STATE NAME=sevenc
```
Any step failure (sensor never triggers, Nano error other than 0x03 at contact, timeout) → `PAUSE`
with a clear message; Nano left unclamped; `SEVENC_RESUME_CHANGE` retries from the failed step.

## Slicer (Phase 3, Orca)
7 filaments; `change_filament_gcode` emits `T{next_extruder}`; flush matrix marks T3–T6 cross-swaps as
cheap on the prime tower (the chute purge already cleared the colour). Docs: put the 3 most-used colours on T0–T2.

## Open questions → tests (in order)
| # | Question | Test |
|---|---|---|
| 6a | Can we wrap stock T3 and call it back cleanly (idle + in print)? | deploy wrapper, idle `T3`, then 4-colour print |
| 6b | `SEVENC_CHANGE` end-to-end while **idle** | A→B→A, 5× |
| 6c | Is the cut needed mid-print, or does the slicer retraction leave a clean tip? (cut = safer, default on) | inspect tip after `T0` away from lane 4 |
| 6d | Does stock print-start (filament mapping, prepare-channels purge, self-check) choke on T4–T6 in the file? | slice a 5-colour test with Orca |
| 6e | Mid-print changeover inside a real print (state save/restore, Z-hop, prime tower) | small 5-colour print |
| 6f | Air-print/odometer detection false-positives during the changeover | watch log in 6e |

## Risks
- Closed `quad_rack` engine state drift (it believes lane 4 = one PLA colour). Mitigation: keep `T1D`
  material data generic; never touch Tn_map.
- Long changeover (~4 min) → oozing/stringing at chute; mitigation: drop temp to 180 during Nano moves.
- Creality OTA could rename internals (`box_action`, extDev). Pin tested firmware version in README.

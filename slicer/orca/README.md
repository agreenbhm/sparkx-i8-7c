# OrcaSlicer presets for the Creality SPARKX i8 (and i8-7c)

OrcaSlicer has no SPARKX i8 profile yet. These **user presets** build on Orca's built-in
**Creality SPARKX i7** system presets (same 260 × 260 × 255 frame and chute) and override everything that differs
on the i8, taken from Creality Print 7.3's `SPARKX i8 0.4 nozzle` profile:

- the i8 start/end G-code and the i8 color-change G-code (park at the purge chute, `T[next_extruder]`, flush, wipe);
  no i7-only `M8200` commands,
- i8 machine limits, retraction-when-cut, and nozzle volume,
- `0.20mm Standard`: prime tower on (Creality Print's default; turn it off to flush into the chute instead),
  flush into infill/objects/support off, i8 prime volume, 3 walls, i8 accelerations,
- `Hyper PLA`: i8 flow ratio (0.97) and pressure advance (0.1). `Generic PLA` keeps the i7 values.

| File | Preset |
|---|---|
| `presets/machine/SPARKX i8 0.4 nozzle (i8-7c).json` | printer |
| `presets/process/0.20mm Standard @SPARKX i8 (i8-7c).json` | process (default, chute mode) |
| `presets/process/0.20mm Standard Chute-Free @SPARKX i8 (i8-7c).json` | process (optional, for `purge_mode: slicer`: prime tower + flush into infill on; keep the tower on, without it the tool-change G-code flushes at the chute) |
| `presets/filament/Hyper PLA @SPARKX i8 (i8-7c).json`, `Generic PLA …` | filaments |

## Install
1. In OrcaSlicer, add the system printer **Creality → SPARKX i7 0.4 nozzle** once (the presets inherit from it).
2. **File → Import → Import Configs…** and select the `.json` files (the Chute-Free process is optional).
3. Select the printer **SPARKX i8 0.4 nozzle (i8-7c)**.

## Flush multiplier (important for waste and chute-free mode)
Creality Print currently uses a flush multiplier of **0.13** for the i8. In Orca this
is a per-project setting (default 0.3 = about double the purge): open **Flushing volumes** next to the filament list and
set **Multiplier = 0.13**. A printer preset cannot set it.

**Why `0.13` works in default (`purge_mode: chute`) mode, and what changes in `purge_mode: slicer`:**
- Stock lane changes (`T0`–`T2`) do **not** flush at the chute when the prime tower is enabled: stock `quad_rack` runs a
  ~1.6 s cam-selector switch with no cut and purges on the **prime tower** (~27 mm³ in Creality Print G-code, matching
  the `0.13` multiplier).
- In default `purge_mode: chute`, `i8_7c.py` already runs a chute purge (`purge_mm: 30` = ~72 mm³) for every Nano swap
  (`T3`–`T6`), so `0.13` works across all 7 filaments.
- In **`purge_mode: slicer`** (chute-free, direct Nano-to-Nano swaps only — *untested on hardware*), `i8_7c.py` does
  **no chute purge**. The prime tower and flush-into-infill must clear the entire cut-off old stub
  (`(blade_to_nozzle_mm - retract_before_cut_mm) × 2.405 mm³`, e.g. ~12 mm³ for a 5 mm stub or ~24 mm³ for a 10 mm
  stub) plus melt-zone wall residue (and up to ~18 mm³ of priming if `fast_push` leaves `37 mm/s` overshoot headroom).
  The exact purge needed is **unknown until tested on hardware**; `80 mm³` is only a rough starting guess.
  Do **not** raise the global flush multiplier, because that would also raise stock lanes `T0`–`T2`; instead keep
  `Multiplier = 0.13` and edit the **`T3`–`T6` × `T3`–`T6`** cells **per pair** in Orca's **Flushing volumes** matrix
  (higher for dark-to-light pairs, lower for light-to-dark, tuned by color-transition test prints). Note *(to be
  checked in your Orca version)*: Orca multiplies each cell by the global multiplier, so use
  `cell = wanted_mm3 / multiplier` (for example, `80 / 0.13 ≈ 615` for a ~80 mm³ starting guess) and **confirm the
  actual flushed volume in the sliced G-code** with `i8_postprocess.py --check-purge --min-purge-mm3 80`. Use the
  separate `0.20mm Standard Chute-Free @SPARKX i8 (i8-7c)` process preset (prime tower ON, flush into infill ON). Note
  that `--check-purge`'s infill total counts **all** infill extruded before the first visible model feature (not only
  what Orca intended as flush).

## Colors
- 4 colors: works on stock firmware, exactly like Creality Print.
- 5–7 colors: needs the i8-7c Klipper add-on. In Orca, add filaments up to 7. **Filament 1–3 → T0–T2** (lanes 1–3,
  fast swaps). **Filament 4–7 → T3–T6** (CFS Nano slots A–D on lane 4, ~1.5 min per swap between them).
  Put the colors used on the most layers on filaments 1–3.

## Upload from Orca
Use the printer's own Creality Print service (tested):
1. Click the Wi-Fi/connection icon next to the printer name → **Print Host upload**.
2. **Host Type: Creality Print**. **Hostname:** your printer's IP or hostname (no port, no `http://`). Leave **API Key**
   empty. **Test** → "Connected to CrealityPrint successfully!".
3. **Device UI:** `http://<printer>:4408` (Fluidd). That gives the Device tab a full dashboard (camera, console,
   files). Without it, the tab loads port 80, which has no web page.

`Octo/Klipper` doesn't work: Moonraker's OctoPrint emulation is off on the i8 (`/api/version` returns 404).

## Progress bar, time remaining and layer count (post-processing script)
The i8 firmware computes progress and time remaining only from `;TIME_ELAPSED:` comments, which Creality Print writes
and Orca doesn't. Without them, the screen and Fluidd stay at 0 %. It also counts a layer for both `;LAYER_CHANGE`
and `; layer #`, which Orca writes both of ("layer 13 of 10").
[`i8_postprocess.py`](i8_postprocess.py) fixes both after slicing. For 7-color files, it also counts the Nano slot
swaps and adds their time (90 s each by default) to the estimate.

1. Install Python 3 (python.org; on Windows tick "Add to PATH").
2. Save `i8_postprocess.py` somewhere permanent.
3. Orca → process settings → **Others → Post-processing Scripts**:
   ```
   "C:\Path\To\python.exe" "C:\Path\To\i8_postprocess.py";
   ```
   (macOS/Linux: `/usr/bin/python3 /path/to/i8_postprocess.py;`). Add `--swap-seconds 100` to change the swap time,
   `--analyze-lanes` to report which three filaments would minimize Nano swaps on lanes 1–3 (advice only; reassign
   in Orca and slice again) and how many cross-layer Nano swaps came from layer tool ordering, or
   `--check-purge --min-purge-mm3 80` (starting guess) to measure prime-tower + all pre-wall infill volume after each
   Nano swap and warn when it falls below the limit (caps header warnings at 20, full list on stdout; cannot judge
   color contrast, wall show-through, Orca-flush vs regular infill, or live printer `purge_mode`).
4. Re-slice. The G-code now has a line `; i8_postprocess: …`, plus `; i8-7c: N Nano slot swaps …` for 7-color files.

## Known upload issue
Orca's Creality Print upload adds a folder field that the i8's upload service mishandles. The saved G-code then
starts with 4 lines of upload wrapper (`--------------------------…`, `Content-Disposition: …`). Klipper skips them
and prints normally, but the screen may not show the file's thumbnail or info. For a clean file, upload through
Fluidd instead (Jobs → upload).


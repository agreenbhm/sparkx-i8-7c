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
| `presets/process/0.20mm Standard @SPARKX i8 (i8-7c).json` | process |
| `presets/filament/Hyper PLA @SPARKX i8 (i8-7c).json`, `Generic PLA …` | filaments |

## Install
1. In OrcaSlicer, add the system printer **Creality → SPARKX i7 0.4 nozzle** once (the presets inherit from it).
2. **File → Import → Import Configs…** and select the four `.json` files.
3. Select the printer **SPARKX i8 0.4 nozzle (i8-7c)**.

## Flush multiplier (important for waste)
Creality Print currently uses a flush multiplier of **0.13** for the i8. In Orca this
is a per-project setting (default 0.3 = about double the purge): open **Flushing volumes** next to the filament list and
set **Multiplier = 0.13**. A printer preset cannot set it.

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
   or `--analyze-lanes` to report which three filaments would minimize Nano swaps on lanes 1–3 (advice only; reassign
   in Orca and slice again) and how many cross-layer Nano swaps came from layer tool ordering.
4. Re-slice. The G-code now has a line `; i8_postprocess: …`, plus `; i8-7c: N Nano slot swaps …` for 7-color files.

## Known upload issue
Orca's Creality Print upload adds a folder field that the i8's upload service mishandles. The saved G-code then
starts with 4 lines of upload wrapper (`--------------------------…`, `Content-Disposition: …`). Klipper skips them
and prints normally, but the screen may not show the file's thumbnail or info. For a clean file, upload through
Fluidd instead (Jobs → upload).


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

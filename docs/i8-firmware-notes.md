# SPARKX i8 stock firmware notes

Collected by read-only inspection of a stock i8 (Dec 2026 firmware, Klipper fork `09faed31-dirty`).
Facts only; interpretations are marked *(inferred)*.

## Toolhead / filament hardware (from printer.cfg)
- Single extruder (`[extruder]`, TMC2208) + **cam lane selector** `[filament_selector_opt]`
  (motor on nozzle_mcu PB0/PB1, 3 photo-interrupters PC6–PC8 encode position, 4 lane LEDs,
  `display_order: 1, 2, 4, 3`).
- Per-lane filament sensors: `filament_sensor` (PC2), `_2` (PC3), `_3` (PC0), `_4` (PC1) on nozzle_mcu.
- Per-lane odometers `filament_odometer position_1..4` (PB12, PC15, PA1, PB15) — used for
  air-print (empty extrusion) and clog detection.
- **Fixed cutter**: head drives into a blade at `cut_pos_x ≈ -36.9` (autosaved), cutter switch
  `nozzle_mcu:PC10`, StallGuard-calibrated (`limit_pos_detect`).
- Purge/wipe: extrude position X277 Y130, PTFE wiper X263–266.
- MCUs: main `/dev/ttyS5` (GD32F303RET6), nozzle `/dev/ttyS1` (GD32F303CBT6), bed `/dev/ttyS0`, host `rpi`.

## Filament-management software stack
| Module | Form | Role |
|---|---|---|
| `quad_rack_wrapper` | closed `.so` | Bare-spool 4-lane mode ("QuadRack"). **Current mode.** Commands `QUAD_RACK_*`. |
| `quad_lite_wrapper` | closed `.so` | CFS-Lite mode ("QuadLite"). Overrides `BOX_*` + Tnn map; hard-maps Lite slot A–D → lane 1–4. |
| `box_wrapper` | closed `.so` | Shared Creality box engine (CFS / CFS-Lite / **CFS-Nano** code paths), `BOX_*` commands. |
| `filament_selector_opt_wrapper` | closed `.so` | Cam selector control. |
| `feeder_manager.py` | (loaded module) | Load/unload step pipeline: heating → channel_switch → cut → retrude → extrude → flush → end. `auto_discover = cfs_lite`. |
| `serial_485_wrapper` | closed `.so` | RS485 transport (`serial_485 serial485`). |
| `auto_addr_wrapper.py` | **readable Python** | RS485 auto-addressing of boxes. |
| `external_material_wrapper.py` | **readable Python** | Example of a plain extra sending raw frames via `serial_485.cmd_send_data_threadsafe`. |
| `smart_filament_rack_wrapper`, `filament_rack_wrapper` | closed `.so` | Other rack types, disabled on i8. |

Mode flags are visible at `printer.feeder_manager`: `lite_box`, `box_active`, `normal_quad_rack`, `quad_active`.

## RS485 bus
- `box.cfg`: `[serial_485 serial485]` `port_type: auto`, `port_485: /dev/ttyS4` @ 230400, `port_can: can0` @ 500k.
  **The live transport is CAN:** `/dev/ttyS4` doesn't exist, klippy logs `Serial_485: Starting CAN connect`,
  `can0` is up at 500 kbit/s. Creality's "485" frames ride on CAN. `candump` + python-can 4.5.0 are on the printer.
- Kernel: `CH341` USB-serial built in; `gs_usb`, `slcan`, `USB_ACM` are **not** built.
- `feeder_manager` enables Nano handlers only if `cfs_nano` ∈ `auto_discover` (i8 ships `cfs_lite` only);
  `box_wrapper` still polls for a Nano continuously (`nano state None`).
- Frame: `F7 ADDR LEN STATUS FUNC DATA… CRC8` (CRC poly 0x07).
- Address tables (auto_addr): full CFS ("MB") 0x01–0x04 (broadcast 0xF9); CFS-Lite 0x31 (broadcast 0xFA);
  RFID reader 0xFB. Commands: `A0` set addr, `A1` get slave info, `A2` online check, `A3` get addr table, `0B` loader→app.
- auto_addr skips LITE/MINI addressing when `box.boxcfg.type == "CFS-Nano"` and the Nano is connected
  (Nano shares the bus) *(→ the i8 build can host a Nano)*.

## Tool-change contract (Creality Print G-code)
- Plain `T0`–`T3` inside `; CP TOOLCHANGE START … ; CP TOOLCHANGE WIPE` prime-tower blocks.
- ~27 mm³ tower purge per change (`;TOWER_PURGE_VOLUME`). `M8200` (P/C/R/L/F/O) is the CR box-swap
  mapping macro; `M8200 L I=n` → `T{n//4+1}{A..D}` (multi-box addressing already supported).
- Typical in-print lane switch: ~1.6 s (`feeder_manager channel_switch` timing in klippy.log).

## Open questions (Phase 0)
- Where `T0–T3` are registered and whether `rename_existing` works on them.
- Which UART is the accessory RS485 port; is there a free USB path for an isolated adapter.
- What triggers the stock engine to attach a box (Nano/CFS) and whether it can be kept off.

## Klipper command naming gotcha
Command names must contain **no digits anywhere**: Klipper splits at the first digit (`I8_X` → `I8`, `SEVENC_LANE4_CHANGE` → `SEVENC_LANE`). Use names like `NANO_PROBE_*` / `SEVENC_*`. The plan's `I8_TOOL`, `I8_7C_STATUS`, `I8_7C_SET_SLOT` must be renamed.

## Deploying Python extras
`RESTART` / `FIRMWARE_RESTART` keep already-imported modules in memory. After changing an extras `.py`, delete `extras/__pycache__/<name>*` and run `/etc/init.d/klipper restart` (printer idle).

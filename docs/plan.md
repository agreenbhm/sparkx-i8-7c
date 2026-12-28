# SPARKX i8 → 7 colors ("i8-7C")

## Context
The SPARKX i8 is a 4-lane, single-nozzle color printer. A cam selector in the toolhead picks a lane (~1.6 s per switch, measured), and a fixed blade cuts the filament. Creality says it has no plans to go past 4 colors. Brett wants **7 colors** for models whose extra colors are used only lightly. It should be delivered as an open-source, **no-flash** Klipper add-on, an OrcaSlicer profile and hardware files, and contributed back to the community.

**Topology: "3 fixed + 1 multiplexed lane"**
- Lanes 1–3: bare spools → T0–T2, using the stock fast lane switch.
- Lane 4: a 4-slot feeder box (CFS Nano or Lite) → T3–T6. A swap within lane 4 is the slow path: cut → unload lane 4 → the box retracts the old slot → feeds the new one → reload lane 4 → purge on the prime tower.

**Constraint (Brett):** no MCU flashing, no modifying Creality binaries, and reversible with a single `[include]` line.

## Recon done so far (SSH key auth, read-only)
- OpenWrt/Tina. Klipper fork `09faed31-dirty`. Config is in `/mnt/user_data/printer_data/config/`, extras in `/usr/share/klipper/klippy/extras/`.
- **Closed `.so` engines:** `box_wrapper`, `quad_rack_wrapper` (bare-spool mode, Brett's current mode), `quad_lite_wrapper` (CFS Lite mode), `filament_selector_opt_wrapper`, `serial_485_wrapper`. **Readable Python:** `auto_addr_wrapper.py`, `external_material_wrapper.py`.
- **The CFS Lite is a poor fit on the stock bus.** `quad_lite` takes over all 4 lanes, overrides the `BOX_*` commands and Tnn map, and hard-maps slots A–D → lanes 1–4 ("CFS-lite only support T1X"). A mix of 3 bare spools + the Lite on lane 4 would fight the closed engine.
- **CFS-Nano code exists in the i8's `box_wrapper`:** `nano_attach/detach/check`, `box_extrude_material_part_cfs_nano`, `box_retrude_material_cfs_nano` and buffer state, shared with the i7. The Nano merges 4 slots into 1 output with a buffer, which is the lane-4 multiplexer role.
- **Bus:** RS485 at 230400, frame `F7 ADDR LEN STATUS FUNC DATA CRC8(poly 0x07)`. Address tables: full CFS 0x01–0x04, CFS-Lite 0x31 (broadcast 0xFA), RFID 0xFB. Auto-address commands: `A0` set-addr, `A1` info, `A2` online, `A3` table, `0B` loader→app. `external_material_wrapper.py` shows that a plain Python extra can send raw frames through `serial_485.cmd_send_data_threadsafe`.
- **Hardware buses:** `/dev/ttyS0,1,3,5` exist (`box.cfg` names `ttyS4`, which is absent, so check which UART is the accessory port). There is a USB host, currently only the camera and Wi-Fi, so a hub inline on the camera cable could add a USB-RS485 adapter.
- **Slicer contract:** Creality Print 4-color G-code uses plain `T0–T3` inside `; CP TOOLCHANGE` prime-tower blocks, ~27 mm³ purge.

## Phase 0: finish recon and choose the box (read-only, no purchase yet)
1. Back up the whole config directory and `extras/` listing into `recon/` in this repo (never modified on the printer).
2. Map the accessory RS485 port: `port_type: auto` logic, which `/dev/ttyS*` is live, and klippy.log lines for `serial_485`.
3. Find out where `T0–T3` are registered (quad_rack `.so` strings, `gcode.register_command` traces in klippy.log) and whether `[gcode_macro T3] rename_existing:` works on them. Test only in a scratch include that is removed afterwards. That's the first and only config change, and it's done after approval.
4. Learn what makes the stock engine "claim" a box: `auto_discover`, the `auto_addr` loop (`A1` broadcast to 0xF9/0xFA) and the `nano_check` triggers. Decide on a **bus path**:
   - **Path S (stock bus):** our extra sends raw frames on `serial_485`, and the stock engines are kept from attaching (config-level settings only).
   - **Path U (isolated bus):** USB hub + CH341 USB-RS485 adapter + 24 V supply. Our extra owns the box, and the stock firmware never sees it.
5. **Decide which box (Brett owns none, so it's a purchase):**
   - **Original CFS:** best open driver (gitstonelabs, tested on the Hi + USB-RS485). The i8 auto-address table already covers 0x01–0x04. Single output, enclosed spools (no cross bar), and boxes chain for >7 colors later. Its cons: it needs the external K2-style buffer whose switch is a GPIO (check whether the host `mcu rpi` GPIO or a spare nozzle/main MCU pin is free), it is almost certainly Path U plus its own 24 V supply (the stock firmware would claim addresses 0x01–0x04), and it is big and the most expensive.
   - **Nano:** single output with a built-in buffer reported over RS485, Nano code is present in `box_wrapper`, small and cheap. Its cons: the open driver is unproven on the Nano, and the spools need the cross bar.
   - **Lite:** rejected. The `quad_lite` engine owns all 4 lanes, and it would need a 4→1 merger.
   - Decision criteria: GPIO available for the CFS buffer? Path S feasible for the Nano? Cost and footprint.
   - **Current lean: the Nano.** It reuses the mature CFS 1.0 driver as a template, its buffer is reported over the bus (no GPIO wiring), and the i8 firmware already has Nano code we can learn from by passive sniffing.
   - **Shopping list if the Nano is chosen:** CFS Nano, CH341 USB-RS485 adapter (sniffing and Path U), small USB hub (inline on the camera cable, Path U only), and a 24 V supply (Path U only).
6. Deliverable: `docs/recon.md` with the go/no-go and a parts list.
7. **Purchase gate: feasibility/confidence score.** Before Brett buys hardware, report an overall % confidence that 7 colors works with the chosen box. Show it as a weighted breakdown, with the evidence for each item and what would raise or lower it:
   - T3 can be wrapped and T4–T6 added on top of the closed engine (the `rename_existing` test)
   - A lane-4 full unload/reload can be driven from macros (stock cut + retrude + load path)
   - A bus path exists (S or U), including a physical USB/UART route for Path U
   - Box protocol coverage (CFS driver reuse; the expected gaps for the Nano)
   - The air-print/clog detection and the closed engine's state stay consistent after an out-of-band lane-4 swap
   - Mechanical: the lane-4 path accepts filament fed from the box (inlet geometry, PTFE fit)
   - Slicer: Orca 7-filament profile with the i8 tool-change contract
   Also report a separate score for the alternative box, and any remaining unknowns that only hardware can settle.

## Phase 1: hardware bring-up (after buying)
- Connect only **with the printer powered off**. Verify pinout and 24 V/GND with a multimeter before the first power-on.
- Bench test with the hotend cold and the output tube disconnected from the head: status → feed/retract each slot 20×. Read/status frames come first. **Never send `A0`/`0B` (address set / loader).**
- **Driver strategy: use the CFS 1.0 driver as the guide for the Nano.** Fork `gitstonelabs/creality-cfs-klipper` (GPL-3). It shares the framing `F7…CRC8(0x07)`, 230400 8N1, the serial and CRC code, retries, the feed/retract state machines and the Klipper command layer.
- **Expected Nano differences:** discovery and address (the Nano is not in the i8 auto-address tables, and the engine has separate `nano_check`/`nano_attach` logic); buffer state over RS485 (`communication_get_buffer_state`) rather than a GPIO; possibly remapped function codes and Nano-specific feed/retract variants.
- **Fill the gaps by passive sniffing:** a USB-RS485 adapter in **receive-only** mode on the stock port while the i8's own Nano code attaches to and drives the Nano (load/unload from the screen). Log the frames to `docs/nano-protocol.md`. Use the `.so` strings only as a map of message names; no disassembly of Creality code.
- Implement the Nano as a "device profile" in the fork (address, function codes, buffer-over-bus) and **upstream it to gitstonelabs**.

## Phase 2: Klipper add-on (no stock file edits besides one `[include]`)
```
klipper/i8_7c.cfg               # [include] to enable; delete to revert
klipper/extras/i8_lane_mux.py   # GPL-3: tool→lane/slot map, lane-4 state machine, box driver
install.sh / uninstall.sh       # idempotent; re-run after Creality OTA updates
```
- `T0–T2` stay stock. `T3` is wrapped (`rename_existing`), and `T4–T6` are new. All of them go to `I8_TOOL T=n`. If the target is on lane 1–3, or lane 4 with its slot already loaded, it calls the stock T. If it needs a different slot on lane 4, it runs `_I8_LANE4_SWAP`: select lane 4 → stock cut + retrude → box retracts the old slot → box feeds the new slot to `filament_sensor_4` → stock lane-4 load → return for the slicer purge.
- `lane4_slot` is persisted with `[save_variables]`. Sensor timeouts → `PAUSE` with a clear message. `I8_7C_STATUS` and `I8_7C_SET_SLOT` are for recovery. Suppress the lane-4 air-print false positive only during a swap.

## Phase 3: OrcaSlicer profiles
- `Creality SPARKX i8` (stock 4-color) ported from Creality Print 7. **Upstream PR to OrcaSlicer**, which has no i8 profile today.
- `…i8 7C`: 7 filaments, `change_filament_gcode` → `T{next_extruder}`. The flush matrix makes swaps among T3–T6 expensive so the slicer groups them. Ships in our repo. The docs say to put the top colors on T0–T2.

## Phase 4: hardware CAD (OpenSCAD, parametric)
- **Original CFS:** a mount for the K2-style buffer near the lane-4 inlet, with a PTFE route from the box. No cross bar.
- **Nano:** a cross bar clamping between the two top spool holders, holding 3 spools, with an optional 8 mm rod core. This needs Brett's caliper measurements and photos of the holders.
- **Lite (if chosen):** a 4→1 PTFE merger instead of the bar.

## Phase 5: release
Public repo `sparkx-i8-7c`: GPL-3 code, CC-BY-SA CAD, pinned tested firmware versions, and a safety section (hot-plug, wiring, warranty). Upstream the profile to Orca and protocol notes to gitstonelabs. Post on the Creality forum and r/Creality. Keep personal work details out.

## Safety and reversibility
- **No flashing**; MCU firmware and Creality `.so` files are untouched. Worst software failure: Klipper won't start, while SSH and Fluidd stay up → remove the `[include]` or restore the backup.
- The real hardware risk is electrical (RS485 hot-plug, adapter wiring), handled by the procedures above.

## Verification
- Phase 0: `docs/recon.md` committed, with a path S/U decision and the box choice.
- Phase 1: 20× feed/retract per slot, with zero faults logged.
- Phase 2: 200 random `T0–T6` swaps purging into the chute with no faults, timing logged. Then a 7-color calibration print.
- Phase 3: the Orca 7C profile slices a 7-color model with `T4–T6` and the expected flush. The stock i8 profile's output matches Creality Print's tool-change structure for the Yoshi file.
- Uninstall test: remove the include → restart → a stock 4-color print works.

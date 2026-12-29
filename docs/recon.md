# Phase 0 recon — findings & purchase gate

Date: 2026-12-24 · Printer: stock SPARKX i8, Klipper fork `09faed31-dirty` · Method: read-only
(Moonraker API + SSH `cat/grep/ls`, one harmless `HELP`). No files on the printer were changed.
Snapshots: `recon/stock-config/`, `recon/extras-listing.txt`, `recon/gcode-help.txt`.

## Findings by question

### 1. Can we intercept T3 and add T4–T6? — **Yes (source-verified)**
- `T0–T9` are registered by the closed `quad_rack_wrapper` (and `box_wrapper`) through the stock
  `gcode.register_command`. Creality's `gcode.py` keeps mainline semantics:
  `register_command(cmd, None)` removes and returns the old handler — the mechanism behind
  `rename_existing` (present in `gcode_macro.py`). `feeder_manager.py` itself uses this trick to
  take over macros.
- Our Python extra can, at `klippy:ready`, grab the stock `T3` handler and register our own
  `T3–T6` — independent of load order. Runtime test still pending (needs a Klipper restart).

### 2. Can a lane-4 full unload / reload be driven by commands? — **Yes (commands exist)**
- `FEEDER_UNLOAD_FILAMENT TYPE=quad_rack TNN=T1D` → heating → channel_switch → **cut** → retrude → end.
- `FEEDER_LOAD_FILAMENT TYPE=quad_rack TNN=T1D END=0` → heating → channel_switch (switch + grab) → flush → end.
- Both are asynchronous (reactor timer); progress is observable at `printer.feeder_filament_op`
  (`active`, per-step `results`). Mid-print primitives also exist (`QUAD_RACK_CR_CUT`,
  `QUAD_RACK_CR_RETRUDE`, `QUAD_RACK_CR_EXTRUDE`, `QUAD_RACK_CR_FLUSH` via `M8200`).
- `QUAD_RACK_MODIFY_TN_DATA` exists to update lane 4's color/material after a swap.
- Stock retrude is only 20 mm (out of the drive gears); the box must pull the rest — expected.

### 3. Bus path — **the accessory bus is CAN, not RS485**
- `box.cfg` `port_type: auto`; `/dev/ttyS4` doesn't exist, klippy logs `Serial_485: Starting CAN connect`.
  `can0` is up at **500 kbit/s**, carrying Creality's "485" frames (`F7 ADDR LEN …`) over CAN.
  With nothing attached, every TX errors (no ACK) — the port is idle and free.
- Plain Python extras can send/receive frames on it via `serial_485.cmd_send_data_threadsafe`
  (`external_material_wrapper.py` does exactly this).
- **Path S (stock bus): preferred.** `feeder_manager` only enables its Nano handler if `cfs_nano` is
  in `auto_discover`; the i8 ships `auto_discover = cfs_lite`, so the stock load/unload pipeline will
  **not** adopt a Nano. However `box_wrapper` polls for a Nano continuously (`nano state None`
  ×49k in the log) and will likely notice one at bus level → unknown side effects (LEDs, preload,
  state flags). Also possible upside: stock `BOX_*`/Nano routines might be callable directly.
- **Path U (isolated): weaker than assumed.** Kernel has `CH341` USB-serial built in, but **no
  USB-CAN drivers** (`gs_usb`, `slcan`, `USB_ACM` all off). If the Nano is CAN-only, Path U needs a
  CH340-based "USB-CAN analyzer" + python-can's userspace `seeedstudio` interface (python-can 4.5.0
  is installed). Physical USB access means an inline hub on the camera cable (unverified).

### 4. Protocol coverage — **much better than assumed: sniff on the printer itself**
- `candump` is installed and python-can 4.5.0 is in klippy-env. Once a Nano is plugged in (power
  off!), the stock firmware's own Nano code will talk to it and we can record **both directions** on
  `can0` locally (`candump -L can0`) — no adapter, no wiring, receive-only.
- Framing/CRC/addressing constants confirmed in readable `auto_addr_wrapper.py`; the CFS 1.0 driver
  (gitstonelabs) supplies the command-layer template.

### 5. Engine state consistency — **main residual risk**
- Swaps go through the stock unload/load commands, so `quad_rack` lane state should stay coherent.
- Unknowns: how `box_wrapper` reacts to an attached-but-unused Nano; lane-4 air-print/odometer
  detection during box-driven feeding (`air_print_detect_*` thresholds; may need suppression).

### 6. Mechanical — **likely fine, needs eyes**
- The official i8 Combo feeds all 4 lanes from a powered box (CFS Lite), so lane inlets accept
  box-fed filament through PTFE. Need Brett to confirm the lane-4 inlet fitting (4 mm OD PTFE
  coupler?) and measure the tube run from the spool area to the head.

### 7. Slicer — **straightforward**
- Stock contract is plain `T0–T3` + prime tower. Orca supports N filaments on one extruder with
  `change_filament_gcode`; 7C profile just emits `T4–T6`. No i8 profile in Orca yet (we write it).

## Purchase gate — confidence scores

| # | Requirement | Weight | Nano | Evidence / what moves it |
|---|---|---|---|---|
| 1 | Intercept T3, add T4–T6 | 15% | 90% | Stock `register_command` semantics. ↑ runtime test. |
| 2 | Lane-4 unload/reload by command | 15% | 85% | `FEEDER_*` / `QUAD_RACK_CR_*` exist. ↓ if they refuse mid-print. |
| 3 | A working bus path | 15% | 75% | Free CAN port + raw-frame API. ↓ if box_wrapper fights an attached Nano and Path U is needed. |
| 4 | Nano protocol coverage | 15% | 80% | Local candump sniffing + CFS driver template. |
| 5 | Engine state / air-print consistency | 20% | 60% | Biggest unknown; only hardware settles it. |
| 6 | Mechanical feed into lane 4 | 10% | 85% | Combo proves box-fed lanes. ↑ Brett confirms fitting. |
| 7 | Orca 7-filament profile | 10% | 90% | Simple tool-change contract. |
| | **Weighted** | | **~78%** | |

**Overall confidence: ~70% for the Nano** that we reach reliable 7-color prints without flashing.
(The weighted average is 78%; I discount it because items 3 and 5 are coupled and must all hold —
a pessimistic all-must-pass product is ~25%, but most items have workarounds, so it's not a fair floor.)

**Alternative — original CFS 1.0: ~55%.** Same software path, plus: needs the external buffer
switch on a spare GPIO (unverified), the i8 auto-addresses CFS IDs 0x01–0x04 so the stock box
engine is more likely to claim it, larger/pricier. Advantage: most-proven open driver.

**CFS Lite: ~25%** for 7 colors (stock `quad_lite` owns all four lanes).

## Remaining unknowns only hardware can settle
1. What `box_wrapper` does when a Nano appears on the bus while the printer is in `quad_rack` mode.
2. Whether the Nano answers on CAN at the i8 port (very likely — the i8 build includes Nano code).
3. Air-print/clog detection behavior during lane-4 box feeding.
4. Nano feed length/speed to reach the lane-4 sensor through the i8's PTFE path.

## Update 2026-12-24 — Nano hardware facts (from Creality's i7 kit listing)
- The Nano is a **4-in / 4-out feeder**; it does **not** merge internally. On the i7 the 4→1 merge is
  built into the toolhead. → For the i8 we need a **4-in-1 PTFE merger** right at the Nano outputs,
  then one tube to lane 4. Each slot retracts just past the merger.
- The Nano mounts on the **top frame crossbar** with a T-bracket (kit part); the i8 frame appears to
  share the i7 crossbar → stock mount likely fits.
- Whether the Nano has an internal buffer is unconfirmed (box engine references Nano buffer state).

## Recommendation
Buy the **CFS Nano** (only item needed for Path S; hold off on adapters/hubs). First power-on test
is pure observation: plug in with printer off, boot, `candump` the bus, see how stock firmware
treats it. If the result is hostile, Path U parts (USB hub + CH340 USB-CAN analyzer or CH341
USB-RS485) are cheap follow-ups.

## Test 1 — Nano attached to stock i8 (2026-12-27/28, passive observation only)
Connected with printer off; booted; observed log + state. Nothing was sent by us.
Log excerpt: `recon/nano/attach-log.txt`; state snapshot: `recon/nano/state-after-attach.json`.

- **Stock firmware detects and attaches the Nano natively**: `nano state True` → `nano_attach !!!!!`
  ~8 s after boot. Box engine reports `type: CFS-Nano`, `state: connect`, fw **1.5.4**, preload enabled.
- **Nano bus address `0x35`** (second Nano would be `0x36`), outside the auto-addr tables. Heartbeat
  frame: `F7 35 07 00 0A 00 00 00 00 CE` → `state OK`.
- **Hybrid state, no takeover**: `feeder_manager` = `box_active: True, quad_active: True,
  normal_quad_rack: False`; `quad_rack` still active (current `T1A`), load/unload pipeline still only
  offers `quad_rack` (cfs_nano not in `auto_discover`). RFID reader source role flipped
  `quad_rack → cfs_nano` (UI path only).
- **Readable Nano driver**: `extras/box_cfs_nano.py` + transport `extras/extDev.py` (copied to
  `recon/creality-src/`, gitignored — study only). Opcodes: `0x0A` heartbeat, `0x0C` get mode,
  `0x0D` preload ctrl, `0x0E` measuring wheel, `0x10` extrude, `0x11` retrude/clamp/unclamp/stop,
  `0x1F` custom retrude, `0x20` pre-extrude/retrude lengths. Primitives callable from our extra via
  `box_wrapper.dev_manager` (`extrude_filament_slow`, `retrude_filament(_slow)`, `stop_extrude`,
  `unclamp_filament`, `clamp_filament`, `get_measuring_wheel`) and `box_action.communication_*`.
- **Creality is testing a Nano through a 4-in-1 hub**: `box_retrude_material_with_tnn_cfs_nano`
  has `# 临时添加: for 手改五通` ("temporary: for hand-modified 5-way") adding a 70 mm extra retract.
- Bundled Nano FW `/usr/share/klipper/fw/cfsnano/cfs4_015_G31-cfs4_154_000.bin` = 1.5.4 = installed,
  so no auto-update expected. Watch for this after Creality OTAs.
- Caveat: stock Nano code uses `box_action.get_filament_sensor_detect()` (box.cfg
  `filament_sensor: filament_sensor` = lane 1). Our lane-4 flow must gate on `filament_sensor_4`.

### Updated confidence (Nano): ~85%
| # | Requirement | Before | Now | Why |
|---|---|---|---|---|
| 1 | Intercept T3, add T4–T6 | 90 | 90 | unchanged |
| 2 | Lane-4 unload/reload | 85 | 85 | unchanged |
| 3 | Bus path | 75 | **95** | Stock bus, native attach, no takeover |
| 4 | Nano protocol | 80 | **97** | Readable driver + callable primitives |
| 5 | Engine state consistency | 60 | **70** | Hybrid state stable at idle; untested while printing |
| 6 | Mechanical | 85 | 85 | pending fit |
| 7 | Slicer | 90 | 90 | unchanged |

### Next tests
1. **Passive**: run a normal 4-color print with the Nano attached — confirm `box_active` doesn't
   change stock print behavior (START_PRINT calls BOX_START_PRINT / prepare checks).
2. **Passive**: insert filament into Nano slots; observe preload events (`update_state_process`).
3. **Active (needs approval)**: feed/retract one slot via stock primitives with the output tube
   disconnected from the head.

## Test 2 — normal 4-color print with Nano attached (2026-12-28) → **paused at self-check**
- Prep phase OK: quad_rack purged C→D→A→B, homing fine; `retarget box filament_switch_sensor -> sensor N`
  on every lane switch (box engine's sensor follows the active lane — good for lane-4 Nano flow).
- **Paused at self_check step [11] `sg_flow_calibrate`**: `SG_FLOW_CALIBRATE MATERIAL_ID={filament_id}`
  (placeholder unfilled) → "filament ID not found in material_database.json". Before the Nano
  (Dec 23–25 logs) the same step always got `MATERIAL_ID=000001` and passed.
- **Root cause (stock bug)**: `virtual_sdcard._get_first_filament_type()` sets
  `normal_quad_rack = quad_rack_enabled and not box_enabled`, where `box_enabled` = any box
  `state==connect and enable==1`. The Nano attach sets `enable=1` ("enable box print"), so the code
  assumes CFS-Lite mode and reads material from the (empty) Nano → `filament_id=None`.
- Resume won't fix (params captured at session start). Candidate workaround:
  `BOX_ENABLE_CFS_PRINT ENABLE=0` after attach → normal quad_rack material path. Add-on must do this
  at startup. Report upstream to Creality.
- **Workaround confirmed (2026-12-28 10:27)**: cancelled, ran `BOX_ENABLE_CFS_PRINT ENABLE=0`
  ("disable box print"), restarted → `feeder_manager.box_active=false, normal_quad_rack=true`,
  `quad_rack first material ... type=000001`, `SG_FLOW_CALIBRATE MATERIAL_ID=000001` **done** (149 s),
  print running. Nano stays attached on the bus; only "box print" is disabled.
- Note: Moonraker POST endpoints (`/printer/print/cancel`, `/printer/gcode/script`) return 502 from
  outside; Fluidd's websocket path works. Read-only GETs work.
- **Add-on requirement**: at `klippy:ready` (and after any Nano re-attach), run
  `BOX_ENABLE_CFS_PRINT ENABLE=0` so stock print-start uses the quad_rack path. Our lane-4 code drives
  the Nano through `dev_manager` primitives directly, independent of "box print".
- **Does not persist across reboot** (verified 2026-12-28 11:58): on boot, `nano_attach` → ~6 s later
  "enable box print" → `box_active=true, normal_quad_rack=false` again. The add-on must re-apply
  `BOX_ENABLE_CFS_PRINT ENABLE=0` after every Nano attach event, not just once at ready.
- Test 1 conclusion: with box print disabled, a full 4-color print ran normally with the Nano attached
  (it ended on a genuine T1A runout, handled by stock quad_rack logic → pause).

## Test 2 — filament inserted into Nano slots A, B (2026-12-28 12:01, passive)
- Nano pushes slot changes as status `0x30` (UPDATE_STATE) in its heartbeat (`0x0A`) reply, data = 4 bytes
  per slot ABCD: `0x01` insert, `0x02` extract, `0x03` preload completed.
  - A: `F7 35 07 30 0A 01 00 00 00 7D` (insert 12:01:51) → `…0A 03 00 00 00 51` (preloaded 12:02:03, ~12 s)
  - B: `…0A 00 01 00 00 00` (insert 12:02:09) → `…0A 00 03 00 00 D6` (preloaded 12:02:24, ~15 s)
- Box state: `vender/material_type/color_value = unknown` for A,B (no RFID; RFID reader "module offline");
  C,D `-1/none`. `filament_loaded` stays `0` (= not loaded to toolhead), as expected.
- Noise: `addr[2..4] is not in CFS-Nano` warnings on every refresh — harmless (iterates CFS addrs 1–4).
- Implication: our add-on can learn slot presence passively from box state; no extra polling needed.

## Test 3 — first active Nano commands via `i8_7c_probe` (2026-12-28 12:09)
- `NANO_PROBE_FEED SLOT=A MM=20`: `35 06 FF 10 01 05 14` → `F7 35 03 00 10 CD` (OK). The extrude reply
  arrived after **6.5 s**, so 0x10 is synchronous (it replies after feeding, ~3 mm/s). stop + unclamp OK.
- `NANO_PROBE_RETRACT SLOT=A MM=20`: custom retract `35 08 FF 1F 01 03 0F 00 14` → OK immediately (async).
  The following **unclamp (0x11 stage 2) got no reply** → stock transport waits 150 s × 3 retries, holding
  the bus lock (stock heartbeats stopped). Cleared by `/etc/init.d/klipper restart`; Nano re-attached OK.
- Fix: set the box to IDLE (`box_action.communication_set_box_mode(0x35,"IDLE")`, as stock does) before
  unclamp, and send unclamp with a 5 s timeout. **Lesson: never call extDev with stock timeouts from the
  add-on; use short timeouts.**
- **Fix confirmed (12:14)**: retract A 20 mm → OK, IDLE + unclamp → OK about 9 s later. Feed and retract both work via stock primitives.
- **Feed 50 mm → status 0x03** (`F7 35 04 03 10 00 B2`) after exactly **15.0 s**, so the Nano has its own ~15 s
  per-extrude limit (≈ 45 mm at ~3 mm/s). Stock code never asks for more than 14 mm per 0x10 call.
  → Add-on must feed in chunks of ≤ 40 mm, or use another mechanism for long tube runs.
- Set-IDLE frame (via stock box_action): `35 05 FF 04 00 01` → `F7 35 03 00 04 A1` (OK).
- Retract 50 mm: custom 0x1F OK; unclamp after the 18 s wait → OK. Brett confirmed visible motion both ways.

## Lane-4 path geometry (Brett, 2026-12-28)
Nano outputs → 4 × ~350 mm PTFE → 4-to-1 hub (~61 mm) → ~22 mm PTFE → **toolhead selector port 4**
(the i8's lane inlets are on the toolhead selector; per-port LEDs 1–4 = lane filament sensors).
- Nano output → port 4 ≈ **433 mm**; merge point → port 4 ≈ **83 mm**.
- Swap concept ("park behind the merge"): after the stock cut, the old slot retracts until
  `filament_sensor_4` clears, plus about 120 mm to get its tip about 40 mm behind the merge. The new slot then feeds
  about 100–120 mm in ≤40 mm chunks until `filament_sensor_4` triggers, then a fixed push to the stock park point.
  Estimate: about 80–90 s per swap at 3 mm/s, versus about 300 s if tips go back to the Nano.
- Open: sensor/park offsets inside the selector; whether the tube length allows full toolhead travel;
  where the hub is mounted (on the moving head or on the tube bundle).

## Box-print auto-disable (2026-12-28 12:47)
`i8_7c_probe` checks every 5 s and, when idle and the box is `connect` with `Tn_data.enable==1`, runs `BOX_ENABLE_CFS_PRINT ENABLE=0`.
Verified: nano_attach 12:46:57 → "enable box print" 12:47:00 → auto "disable box print" 12:47:05 → `normal_quad_rack=true`.
This lives in the add-on, not the slicer: the self-check reads material at print start, probably before the start G-code runs, and it must also cover prints from other slicers and the screen.
Restart note: `/etc/init.d/klipper restart` can leave `nozzle_mcu` shut down ("key298"); `FIRMWARE_RESTART` recovers it.

## Test 4: path length through the hub (2026-12-28 12:48–12:59, hotend cold)
| Step | Result |
|---|---|
| LOAD A | port-4 sensor triggered at ≤320 mm (40 mm steps, about 14.5 s each) |
| UNLOAD A | sensor clear after 60 mm; total 180 mm pulled (tip behind the merge) |
| LOAD B | sensor triggered between 280 and 320 mm; the last 40 mm step hit the 15 s limit → `0x03` |
| UNLOAD B | sensor clear after 60 mm; total 180 mm |
- Preloaded tips sit about 100 mm inside the outputs, so Nano → port-4 sensor is about 300–320 mm, not 433.
- **A hand-run A→B lane-4 changeover through the 4-to-1 hub works.** Feed ~2 min plus retract ~1 min at a 40 mm step. Faster steps or larger chunks
  aren't possible (15 s limit per command); a shorter park distance (tip about 40 mm behind the merge) is the main speed lever.
- Probe fixed: 30 mm steps (about 11 s), 10 mm after 240 mm, sensor checked even after a step error.

## Test 5: hot lane-4 changeover A→B, run by hand (2026-12-28 13:12–13:41)
1. `NANO_PROBE_LOAD A` (150 mm from park) → `T3` → `G1 E60`: **slot A extruded**.
2. Touchscreen Unload lane 4 (stock: heat, switch, cut, retrude 50 mm, nozzle clean; 59 s). The tip is left 40–60 mm past the port-4 sensor.
3. `NANO_PROBE_UNLOAD A` (sensor clear at 60 mm, total 180) → `NANO_PROBE_LOAD B` (150 mm).
4. Extruder alone **could not** grab B (`T3`+`G1 E60` spun; stock touchscreen Load → key1307 "no filament
   movement during first flush of manual feeding"). That stock load expects the user to push by hand.
5. `NANO_PROBE_SYNC_LOAD B` (6 × [E13 @3 mm/s + Nano 14 mm], Creality's own sync pattern): all OK → **extruding**.
**Changeover recipe for Phase 2:** stock unload (cut and retrude) → Nano unload old slot → Nano load new slot to the sensor →
select lane 4 → sync-load (extruder and Nano together) → purge. The plain stock lane-4 load can't be used; we replace that step.

## Test 6b — first automatic `SEVENC_CHANGE SLOT=A` (idle, 2026-12-28 13:55–14:03) → **success**
Timeline: homing 37 s · heat + select + cut 71 s · Nano unload B 83 s (sensor clear 40, total 160) ·
Nano load A 71 s (150 mm + 40 past sensor, 30 mm steps take ~11 s) · **stop_extrude hang 155 s** ·
sync load 56 s (3 of 6 rounds `0x0A` EXTRUDE_ERR6, still loaded) · purge 60 + nozzle clean 18 s.
Total 8 min 13 s; ~4–5 min expected after the fix below (and no homing/heating mid-print).
- Fix: `stop_extrude` after a stalled (0x03) extrude gets no reply → stock 150 s timeout. Replaced with
  IDLE + short-timeout stop frame (same bytes).
- New code: `0x0A` (EXTRUDE_ERR6) on sync-load rounds — likely the Nano detects that the extruder is
  already pulling (slip). Treated as non-fatal; watch it.

## Test 6b-2 — `SEVENC_CHANGE SLOT=B` failed (2026-12-28 14:09)
- **Cause: Brett loaded spools into slots C/D during the changeover.** Slot C insert/extract/insert
  (`UPDATE_STATE` data byte 2) → the Nano started **auto-preload**
  (mode 1 = PRELOADING), and during preload it rejects every command at once with `0x03` / data `0x01`
  (`STATE_ERR`). That differs from the slow `0x03` / `0x00` 15 s stall.
- (First theory, wrong: the retract pushing filament back up the input tube looked like a re-insert.)
- Our load loop treated `0x03` as a stall and spun through 600 mm in about 1 s. **Fixes:** turn auto-preload off for
  the changeover (`0x0D 0F 00`, back on with `0F 01` at the end and on startup, 5 s timeout); an instant
  rejection → wait for mode ≠ PRELOADING (like stock `wait_box_preloading`) and retry ×3; otherwise fail fast.
- Stock helpers `filament_preload_*` use 300 s × 3 timeouts, so we send the same frame with a short timeout.

## Test 6b-3 — fixes verified (2026-12-28 14:22 and 14:28)
- `? → B` (empty lane): 3 min 22 s. `B → A` (full cycle): 5 min 18 s incl. 23 s homing.
  B→A breakdown: chute + heat + select + cut 56 s · unload B 84 s · load A 78 s · sync 60 s (6/6 OK) · purge + wipe 17 s.
- No stop_extrude hang; auto-preload off/on OK; all waiting over the chute (277,130), nothing on the bed.
- Mid-print estimate: ~4.5 min per intra-lane-4 swap (no homing; nozzle already hot).

## Test 6a — wrapped tool commands (`wrap_tools: True`, 2026-12-28 14:37)
- Startup: `wrapped T3-T6` (stock defines T3–T6 originals; wrapper always ends with stock **T3** = lane 4).
- `T3` with slot A loaded → no change, `Switched to L4` in <1 s. ✅
- `T4` (A→B) → full changeover by itself, 5 min 15 s incl. 23 s homing, sync 6/6 OK, ends with stock T3. ✅

## Test 6e — first in-print lane-4 swap (2026-12-28 14:48, SevenColour_Test_2L) → **paused**
- Layer 1: T0→T1→T2→T4 (B already loaded, stock switch) OK. T5 (B→C) started 15:02:20.
- `_select_lane4()` calls stock T3, which **while printing** re-enables `filament_sensor_4` + its runout
  pause and re-arms the `position_4` odometer air-print check — undoing our `SET_FILAMENT_SENSOR ENABLE=0`.
- Nano unload of B cleared the sensor → `quad_rack begin silent recovery reason=switch_sensor_refill` →
  "park/feed failed: stream hold did not reach safe boundary" → print **paused** (15:03:20); pause cooled
  the nozzle to 140 °C. Our change kept going, loaded C, then sync load hit `key111 Extrude below minimum temp`.
- Stock gate (filament_switch_sensor.note_filament_present): events are dropped when `sensor_enabled` is 0
  (unless smart_filament_rack forces it) — pause_enabled=0 is NOT enough, since quad_rack accepts runout
  from the "current" lane even when its pause flag is off.
- Fix: mute after **every** lane-4 select (sensor ENABLE=0 + `filament_odometer position_4`.set_enabled(False)),
  restore in finally (before the final stock T3 re-arms both); abort the change at once if print_stats
  leaves `printing` (pause/cancel under us).

## Test 6e-2 — rerun paused in print-start self-check (2026-12-28 15:21) — recovery-state issue
- Stock print start `self_check` feeds every lane ~13 s and requires odometer pulses. L1–L3 OK; **L4 failed**
  (`position_4 feed failed: pulses 153 -> 153`, `key1302`), print paused in phase `print_check`.
- Cause: after the cancelled 6e run, slot C sat only at sensor+40 mm (Nano load, no sync load). From there the
  lane-4 drive alone cannot pull it, so the odometer sees no motion. A completed change always ends sync-loaded in
  the nozzle; the stock cut/park then leaves it engaged (why 6e's print-start check passed with B).
- Recovery: cancel → `SEVENC_CHANGE SLOT=<current>` (idle) → reprint. TODO: a `SEVENC_ENGAGE` (sync load +
  purge only) recovery command; document that `SEVENC_NANO_LOAD` alone leaves lane 4 not print-ready.

## Test 6e-3 — **first complete 7-color print** (2026-12-28 15:31–16:13, SevenColour_Test_2L_C) ✅
- 2 layers, 12 tool changes, **6 in-print Nano swaps** (C→D, D→A, A→B, B→A, A→D, D→C), zero pauses/errors.
- Print 40.4 min / total 42.7 min. Each swap 4 min 15 s – 4 min 49 s (unload ~87 s, load ~76 s, sync ~60 s,
  purge+wipe ~18 s). Sync load: 30/36 rounds OK, rest `0x0A` ERR6 (harmless).
- Print-start self_check passed on L4 after the full `SEVENC_CHANGE SLOT=C` recovery.
- Sensor/odometer mute after every lane-4 select works: no runout/air-print events during swaps.

## Bench — Nano fast primitives (2026-12-29, idle, slot A parked, C on lane 4)
- **Fast retract** `0x11 chn len` (extDev.retrude_filament, async): 20 mm and 37 mm both complete within the
  first 0.5 s wheel sample → ≥ 40–75 mm/s (vs ~2 mm/s effective with 0x1F custom retract). Reported len 19 → 21 mm.
- **Measuring wheel** via stock `box_action.communication_measuring_wheel(0x35,"GET")` → `measuring_wheel_list[A..D]`
  (mm, float). Read is fast when the bus is quiet, ~6 s when queued behind heartbeats.
- **Straight feed** `0x10 chn 00 00` (extDev.extrude_filament_straight): ack 0.01 s; **~1 s spin-up with no motion**
  (0.5 s and 1.0 s runs: 0 mm), 2.0 s run: 18.6 mm → ≥ 18 mm/s once moving (Creality comment: 37 mm/s).
- **Stop straight feed**: `0x10 chn 02 00` (stock `communication_extrude_process(stage=2)`), ack OK in ~0.03 s.
  Do NOT send IDLE (0x04) first: the Nano ignores mode changes while feeding → first try overran ~7 s / 98 mm
  (A ran into the hub against C; harmless, retracted back with the fast retract).
- Projection: Nano unload 160 mm ≈ 5 s (was ~85 s), load 150 mm ≈ 10 s (was ~76 s) → swap ≈ 2 min.

## Fast swap (fast_moves=True) — idle results (2026-12-29 01:42–02:05)
| run | swap (excl. homing) | unload | load | sync | notes |
|---|---|---|---|---|---|
| C→A (cold) | 3:45 | 39 s | 31 s | 58 s | 4 wheel reads + slow +40 mm |
| A→B (warm) | 2:28 | 41 s | 33 s | 57 s | same |
| B→A | 2:53 (heat) | 20 s | **10 s** | 62 s | wheel reads off, +40 mm fed fast (timed) |
| A→B | 2:37 | (160 mm retract rejected → slow park) | 10 s | 58 s | Nano answers long 0x11 only when done → bus resent → dup 0x03 |
| B→A (warm) | **~2:00** | **7.3 s** | 13.8 s (A parked far) | 59 s | one 160 mm retract, timeout sized to move |
- Every Nano frame costs 2–5 s on the shared RS485 bus (stock heartbeat polling) → minimise frame count.
- Remaining big item: sync load (6 × E13/Nano14, ~58 s). Purge + wipe ~17 s; cut + E-50 + moves ~25 s.

## sync_count 3 + odometer-checked purge (2026-12-29 02:17–02:21, idle, warm) ✅
- 3 consecutive swaps A→B, B→A, A→B: **87–89 s each**. Unload ~8 s, load ~11 s, sync ~30 s (3 rounds), purge+wipe ~18 s.
- Purge now verified: lane-4 odometer +18/+19 pulses per 60 mm purge (`min_purge_pulses: 2`) → the extruder had
  the filament every time. No grip → ChangeError (pause in a print) instead of printing air.
- Config on printer: `sync_count: 3` (backup i8_7c.cfg.bak-<ts>).

## 7-color print with fast swaps (2026-12-29 02:34–03:02, SevenColour_Test_2L_C) ✅
- **7 in-print Nano swaps** (B→C, C→D, D→A, A→B, B→A, A→D, D→C), each **84–90 s**, zero pauses/fallbacks.
- Print 25.9 min / total 28.2 min (was 40.4 / 42.7 with 6 slow swaps). Purge odometer +18/+19 every swap.
- Per swap: unload 7.8–8.9 s, load 10.3–11.7 s (sensor after 6.3–8.0 s), sync 3 rounds ~30 s, purge+wipe ~17 s.

## Mario: first OrcaSlicer 7-color print (2026-12-29, 10 layers, 44 changes, 24 Nano swaps) ✅ with pauses
- Sliced in Orca 2.5.5 with the repo presets (flush multiplier 0.13, prime tower). Finished, ~4 h.
- Swaps ~1.5 min each, purge odometer +17–19 per 60 mm.
- **2 false pauses, slot A:** sync load returned EXTRUDE_ERR6 on all 3 rounds, which the old code treated as failure,
  yet the odometer moved +11 during sync. Recovered by hand (set slot, reheat, purge, wipe, RESUME).
- **1 real pause, slot B:** purge odometer +0 (cyan just before: +3). A 20 mm test extrusion moved 1 pulse and
  extruded very little. Cause: the blue spool was dragging in the Nano. Freed it → 5 pulses per 20 mm, resumed.
- Fixes deployed after the print: ERR6 is logged only; grab + purge retried once before pausing; "purge weak"
  warning below half the expected pulses (`purge_pulses_per_mm` 0.3); slot recorded before the grab;
  `SEVENC_ENGAGE` allowed while paused; gcode state restored on a failed change; `purge_mm` 60 → 30;
  `[smart_flush] restore_length: 20` from our include (moved to the end of printer.cfg).
- Idle check after deploy: C→A in 184 s from a cold nozzle (~100 s heating), sync ['ERR6','OK','ERR6'] → no pause,
  30 mm purge +9 pulses (expected 9).
- Correction (same day): `[smart_flush] restore_length: 20` did **not** stop the double poop on a screen load (white,
  lane 2: still 2 × 60 mm). That flush is the closed `quad_rack` load flush (3 × [5 mm @ 50 + 15 mm @ 240], wipe,
  repeat). `restore_length` is the purge after RESUME, so the override was removed again (back to stock 40).
- Stock Klipper tree + configs snapshotted to `recon/creality-src/fw-2.0.1.8.1/` (gitignored) before any OTA.

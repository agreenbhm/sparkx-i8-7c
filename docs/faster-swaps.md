# Faster CFS Nano Swaps (`T3`–`T6`) on SPARKX i8 (`sparkx-i8-7c`)

Analysis, time budget, ranked optimizations, code changes (branch `faster-swaps`), and offline simulation
results for cutting the measured **84–90 s** warm in-print lane-4 swap time (`docs/recon.md`, *7-color print
with fast swaps*) without reducing grab reliability or compromising flush completeness.

> **Scope & verification notice:** No printer or lab host was contacted. Every number from `docs/recon.md` or
> stock configs is marked **measured** (citing section/test/option name); every derived figure or simulator
> output is marked **estimated (simulated)** or **(inferred)** and **untested on hardware**.

---

## Recommended Hardware Test Order

Enable and prove one group at a time (start idle warm, then short test print):

1. **Slicer analysis first (zero firmware risk):** Run `slicer/orca/i8_postprocess.py --analyze-lanes` on a
   sliced 7-color file, reassign the recommended 3 filaments to lanes 1–3 in Orca, and re-slice.
2. **Frame deduplication:** Enable `trim_redundant_frames: True` alone (5 exact duplicate frames + 2 pre-sync
   unclamp frames dropped). Confirm clean swaps, standalone `SEVENC_NANO_LOAD`, and abort unclamp.
3. **2-round sync & per-print preload:** Enable `sync_stop_each_round: False`, `sync_count: 2`,
   `sync_e_mm: 19.5`, `sync_nano_mm: 20`, then `preload_per_swap: False`. Confirm 0 grab retries across all
   4 slots (including slot A with `EXTRUDE_ERR6`).
4. **Motion overlaps, one option at a time:** `cut_retract_speed: 1800` -> `travel_speed: 24000` ->
   `overlap_chute_unload: True` -> `skip_warm_chute_before_cut: True` (test both warm and cold starts).
5. **Higher-risk speedups last:** `sync_count: 1` (`sync_e_mm: 35`, `sync_nano_mm: 36`), and separately
   `skip_redundant_select: True` (10 consecutive swaps across A–D to verify lane-4 drive seating).
6. **`retract_before_cut` as its own separate series:** Measure `blade_to_nozzle_mm` cold on the powered-off
   hotend, step `retract_before_cut_mm` up from 5 mm checking every unloaded strand for a square cut end, and
   run dark-to-light purge tests on the printer before considering any change to `purge_mm`.

---

## 1. Per-Step Time Budget & Per-Frame Bus Arithmetic

### 1.1 Reconciling Bus Frame Cost Against Measured Timings

`docs/recon.md` (*Fast swap (fast_moves=True) — idle results*) notes *"Every Nano frame costs 2–5 s on the
shared RS485 bus"*. Checking that against the measured step durations in `docs/recon.md` (*Fast swap* and
*7-color print with fast swaps*) shows **2–5 s/frame is too high for unload/load and slightly high on average
for sync**:

1. **Unload (`_nano_unload_fast`, 5 frames)** — measured **7.8–8.9 s** in print (*7-color print with fast
   swaps*), **7.3 s** warm idle (*Fast swap*, B→A):
   - Physical `0x11` fast retract of `160 mm` at bench-measured `>= 40–75 mm/s` (*Bench — Nano fast
     primitives*): **2.1–4.0 s** (estimated ~3.5 s at 45 mm/s).
   - Fixed debounce pause in `_nano_unload_fast`: **0.50 s** (exact).
   - Remaining time across **5 frames** (`IDLE`, `0x11 160`, `IDLE`, `IDLE`, `0x11 02`):
     `(7.3..8.9) - (3.5 + 0.5)` = **3.3–4.9 s** -> **0.66–0.98 s/frame** (roughly **0.6–0.9 s/frame**).
2. **Load (`_nano_load_fast`, 7 frames)** — measured **10.3–11.7 s** total, with `sensor after 6.3–8.0 s`
   (*7-color print with fast swaps*):
   - In `_nano_load_fast`, `t_feed` spans from right after `_feed_straight` until after `_stop_straight`:
     ~1.0 s straight-feed spin-up (*Bench — Nano fast primitives*) + ~150 mm travel from park (*Test 5*) at
     ~30–33 mm/s (`fast_rate` comment in `I8SevenColor.__init__`) ≈ 4.5–5.0 s + `40 / 30 = 1.33 s`
     `load_past_sensor` pause + `_stop_straight` `0x10/02` (~0.03 s ack on quiet bus, *Bench — Nano fast
     primitives*) ≈ **6.9–7.4 s** (matches measured 6.3–8.0 s).
   - Time *outside* `t_feed`: `(10.3..11.7) - (6.3..8.0)` ≈ **3.7–4.0 s** across **6 frames**
     (`IDLE`, `IDLE`, `0x10/00` before `start`; `IDLE`, `IDLE`, `0x11/02` after `t_feed`):
     `3.7..4.0 / 6` = **0.62–0.67 s/frame**.
3. **Sync (`sync_load`, 3 rounds = 11 frames; 6 rounds = 20 frames)** — measured **~30 s** for 3 rounds
   (*sync_count 3 + odometer-checked purge* and *7-color print with fast swaps*) and **57–62 s** for 6 rounds
   (*Fast swap* table):
   - Bench slow feed `0x10/05` (*Test 3 — first active Nano commands*): 20 mm replied in **6.5 s**
     (**~3.08 mm/s**), and 50 mm hit the **15.0 s** limit (~45 mm at **~3 mm/s**).
   - Physical feed time per 14 mm round at ~3.0 mm/s: **~4.67 s** (overlapped with `G0 E13 F180` = 4.33 s).
   - For **3 rounds**: `3 × 4.67 = 14.0 s` physical feed. Remaining `30.0 - 14.0 = 16.0 s` across **11 frames**
     = **1.45 s/frame** (~**1.5 s/frame**).
   - Cross-check on **6 rounds**: `6 × 4.67 = 28.0 s` physical feed. Remaining `(57..62) - 28.0 = 29–34 s`
     across **20 frames** = **1.45–1.70 s/frame** (~**1.5 s/frame**).
4. **Why sync frames cost ~1.5 s while unload/load frames cost ~0.6–0.9 s** *(inferred)*:
   - Stock `box_wrapper` continuously polls `can0` (*Test 2 — filament inserted*, `addr[2..4] is not in
     CFS-Nano`; `recon/nano/attach-log.txt`, `cmd = 0x1 0x3 0x0 0xa3`), and *Bench — Nano fast primitives*
     notes measuring-wheel reads are fast when the bus is quiet vs **~6 s** when queued behind heartbeats.
   - In `sync_load`, every `0x10/05` waits ~4.7 s, letting the stock poller re-acquire the bus lock before the
     following `_stop` frames; in unload/load, back-to-back frames often slip in between poll cycles.

### 1.2 Note on `purge_mm`: Measured Baseline (60 mm) vs Current `i8_7c.cfg` (30 mm)

- The **84–90 s** total and **~17–18 s** purge+wipe in `docs/recon.md` (*sync_count 3* and *7-color print with
  fast swaps*) were measured at `purge_mm: 60` and `purge_speed: 240` mm/min (4.0 mm/s = 9.62 mm³/s):
  `60 / 4.0 = 15.0 s` extrusion + `0.8 s` odometer counter lag (`_purge_checked`) + `~1.2–2.0 s`
  `BOX_NOZZLE_CLEAN` = **~17.0–17.8 s**.
- After the Mario print (`docs/recon.md`, *Mario: first OrcaSlicer 7-color print*), `klipper/i8_7c.cfg` was
  already updated to `purge_mm: 30` (still at `F240` = 9.62 mm³/s): `30 / 4.0 = 7.5 s + 0.8 s + ~1.8 s`
  ≈ **~10.1 s** (estimated).
- That **7.5 s** difference is **already banked** on `main` (commit `1d02f75`). We report both the 60 mm
  measured baseline (~86.8 s simulated) and the current 30 mm config (~79.3 s simulated) and claim **zero new
  savings from reducing purge volume or raising purge speed above ~9.6 mm³/s**.

### 1.3 Step-by-Step Time Budget (One Warm In-Print Swap, Commit `1d02f75`)

| Phase | Sub-step | Bus frames | Time (s) | Source / Basis |
|---|---|---:|---:|---|
| **Setup & moves** | `SAVE_GCODE_STATE`, `Z-hop` (+2 mm @ F600) | 0 | 0.2 | estimated (`2 / 10`) |
| | `_preload(False)` (`0x0D 0F 00`) | 1 | 0.6–0.9 | estimated (unload/load frame rate) |
| | Pre-cut `go_chute` (part -> X277 Y130 @ F12000) | 0 | 0.8–1.5 | estimated (`~150 mm / 200 mm/s`) |
| | `M109` (already at print temp) | 0 | 0.2–1.0 | estimated |
| | `_select_lane4()` (stock `T3`, e.g. L1 -> L4) | 0 | 1.6 | **measured** (`docs/i8-firmware-notes.md`, *Tool-change contract*) |
| | `BOX_MOVE_TO_CUT` (X277 -> -7 -> -36.9 -> -7) | 0 | 6.0–7.5 | estimated (`recon/stock-config/box.cfg` `pre_cut_velocity: 10000`, `cut_velocity: 600`) |
| | `cut_retract` (`G1 E-50 F600`) | 0 | 5.0 | exact (`50 / 10`) |
| | Cut -> chute (`go_chute`, X-7 -> X277 @ F12000) | 0 | 1.6 | estimated (`284 / 200 + accel`) |
| | Post-load `go_chute` (no-op) + `_select_lane4()` (already L4) | 0 | 0.3–1.6 | estimated |
| | `_preload(True)` (`0x0D 0F 01`) | 1 | 0.6–0.9 | estimated (unload/load frame rate) |
| | Return XY + Z (`F12000` + `F600`) + final `orig('T3')` | 0 | 1.2–1.8 | estimated |
| *Subtotal: Cut & moves* | | *2* | *~19–22* | **measured ~20 s** (`README.md`, *Performance*; `docs/recon.md`, *Fast swap* ~25 s idle) |
| **Nano unload** (`_nano_unload_fast`) | `IDLE` + `0x11 160` + `0.5 s` pause + `IDLE` + `IDLE` + `0x11 02` | 5 | 7.8–8.9 | **measured** (`docs/recon.md`, *7-color print with fast swaps*); 3.5 s move + 0.5 s + 5×0.75 s ≈ 7.8 s |
| **Nano load** (`_nano_load_fast`) | `IDLE` + `IDLE` + `0x10/00` + spin-up/feed/past (`6.3–8.0 s`) + `0x10/02` + `IDLE` + `IDLE` + `0x11 02` | 7 | 10.3–11.7 | **measured** (`docs/recon.md`, *7-color print with fast swaps*); 7.6 s feed + 6×0.65 s ≈ 11.5 s |
| **Sync load** (`sync_load`, 3 rounds) | 3 × (`E13 F180` ∥ `0x10/05 14` + `IDLE` + `0x11 02`) + dup `IDLE` + `0x11 02` | 11 | ~30 | **measured** (`docs/recon.md`, *sync_count 3* & *7-color print with fast swaps*); 14.0 s feed + 11×1.5 s ≈ 30.5 s |
| **Purge + wipe** (60 mm baseline) | `G1 E60 F240` (15.0 s) + 0.8 s lag + `BOX_NOZZLE_CLEAN` (~1.8 s) | 0 | ~17–18 | **measured** (`docs/recon.md`, *sync_count 3* & *7-color print with fast swaps*) |
| *(Current `i8_7c.cfg`: 30 mm)* | `G1 E30 F240` (7.5 s) + 0.8 s lag + `BOX_NOZZLE_CLEAN` (~1.8 s) | 0 | *~10.1* | estimated (7.5 s already banked in `klipper/i8_7c.cfg`) |
| **Total (60 mm measured baseline)** | | **25** | **84–90** | **measured** (`docs/recon.md`, *7-color print with fast swaps*); simulated **86.8 s** |
| **Total (30 mm current `i8_7c.cfg`)** | | **25** | **~76–83** | estimated; simulated **79.3 s** |

### 1.4 Complete 25-Frame Bus Inventory (Commit `1d02f75`, `sync_count=3`)

| # | Phase | Method in `klipper/extras/i8_7c.py` | Frame | Elimination Opportunity |
|---:|---|---|---|---|
| 1 | Setup | `lane4_change` -> `_preload(False)` | `0x0D 0F 00` | Avoidable on swaps 2..N (`preload_per_swap: False`) |
| 2 | Unload | `_nano_unload_fast` -> `_set_idle()` | `0x04 00 01` | Kept (pre-retract IDLE) |
| 3 | Unload | `_nano_unload_fast` -> `_retract_fast(160)` | `0x11 chn A0` | **Essential** (physical unload) |
| 4 | Unload | `_nano_unload_fast` -> `_set_idle()` | `0x04 00 01` | **Exact duplicate** of #5 (`trim_redundant_frames`) |
| 5 | Unload | `_unclamp` -> `_set_idle()` | `0x04 00 01` | Kept (pre-unclamp IDLE) |
| 6 | Unload | `_unclamp` | `0x11 chn 02` | **Essential** (release old slot) |
| 7 | Load | `_nano_load_fast` -> `_set_idle()` | `0x04 00 01` | **Exact duplicate** of #8 (`trim_redundant_frames`) |
| 8 | Load | `_feed_straight` -> `_set_idle()` | `0x04 00 01` | Kept (pre-feed IDLE) |
| 9 | Load | `_feed_straight` | `0x10 chn 00 00` | **Essential** (start straight feed) |
| 10 | Load | `_stop_straight` | `0x10 chn 02 00` | **Essential** (stop straight feed) |
| 11 | Load | `_nano_load_fast` -> `_set_idle()` | `0x04 00 01` | **Exact duplicate** of #12 (`trim_redundant_frames`) |
| 12 | Load | `_unclamp` -> `_set_idle()` | `0x04 00 01` | Unnecessary before `sync_load` on same slot (`trim_redundant_frames`) |
| 13 | Load | `_unclamp` | `0x11 chn 02` | Unnecessary before `sync_load` on same slot (`trim_redundant_frames`) |
| 14 | Sync #1 | `sync_load` -> `_feed(14)` | `0x10 chn 05 0E` | **Essential** (sync push) |
| 15 | Sync #1 | `sync_load` -> `_stop` -> `_set_idle()` | `0x04 00 01` | Avoidable (`sync_stop_each_round: False` or fewer rounds) |
| 16 | Sync #1 | `sync_load` -> `_stop` | `0x11 chn 02` | Avoidable (`sync_stop_each_round: False` or fewer rounds) |
| 17 | Sync #2 | `sync_load` -> `_feed(14)` | `0x10 chn 05 0E` | Mergeable into 1–2 longer rounds (`sync_count`, `sync_nano_mm`) |
| 18 | Sync #2 | `sync_load` -> `_stop` -> `_set_idle()` | `0x04 00 01` | Avoidable (`sync_stop_each_round: False` or fewer rounds) |
| 19 | Sync #2 | `sync_load` -> `_stop` | `0x11 chn 02` | Avoidable (`sync_stop_each_round: False` or fewer rounds) |
| 20 | Sync #3 | `sync_load` -> `_feed(14)` | `0x10 chn 05 0E` | Mergeable into 1–2 longer rounds (`sync_count`, `sync_nano_mm`) |
| 21 | Sync #3 | `sync_load` -> `_stop` -> `_set_idle()` | `0x04 00 01` | Kept as single final unclamp IDLE |
| 22 | Sync #3 | `sync_load` -> `_stop` | `0x11 chn 02` | **Essential** (final release before extruder-only purge) |
| 23 | Sync end | `sync_load` -> `_unclamp` -> `_set_idle()` | `0x04 00 01` | **Exact duplicate** of #21 (`trim_redundant_frames`) |
| 24 | Sync end | `sync_load` -> `_unclamp` | `0x11 chn 02` | **Exact duplicate** of #22 (`trim_redundant_frames`) |
| 25 | Cleanup | `lane4_change` -> `_preload(True)` | `0x0D 0F 01` | Avoidable on swaps 1..N-1 (`preload_per_swap: False`) |

**Result:** 15 of the 25 bus frames (**60%**) can be eliminated with opt-in config flags (`25 -> 10` frames).

---

## 2. Ranked Optimization Ideas

Savings below are **estimated ranges** relative to today's `klipper/i8_7c.cfg` (`purge_mm: 30`, `sync_count: 3`,
~79 s estimated; add the already-banked 7.5 s when comparing to the 84–90 s 60 mm baseline in `docs/recon.md`,
*7-color print with fast swaps*).

| Rank | Idea / Config Option | Est. Saved / Swap | Frames Saved | Risk | Hardware Test That Proves It |
|---:|---|---:|---:|---|---|
| **1** | **Fewer/longer sync rounds + skip mid-loop `_stop`** (`sync_stop_each_round: False`, `sync_count: 1–2`, `sync_e_mm: 19.5–35`, `sync_nano_mm: 20–36`) | **8–15 s** (sync ~30 s -> ~15–22 s) | **4–6** (beyond #2) | **Low–Med** (odometer purge + retry guards grab; keep `<= 36–38 mm` to stay safely below 15 s `0x10/05` cap) | 10 consecutive warm `SEVENC_CHANGE` cycles across A–D (incl. slot A with `EXTRUDE_ERR6`): verify 10/10 first-try grabs (0 retries) and normal purge pulses (~9 @ 30 mm) |
| **2** | **Drop duplicate IDLE/unclamp frames & pre-sync unclamp** (`trim_redundant_frames: True`) | **5.5–8.0 s** | **7** (25 -> 18) | **Very Low** (5 frames are byte-identical duplicates; 2 skip unclamp right before `sync_load` on same slot) | 5 warm swaps A→B→C→D→A + 1 standalone `SEVENC_NANO_LOAD` + 1 manual pause during load/sync: confirm clean unclamp and zero new errors |
| **3** | **Faster post-cut retract** (`cut_retract_speed: 1800` vs `600`, within `[extruder]` `max_extrude_only_velocity: 40`) | **3.3 s** (exact E-move: 5.0 -> 1.7 s) | 0 | **Low** (filament is already severed; no melt-zone backpressure) | 5 warm swaps: verify `E-50 F1800` clears gears without slipping and unload clears sensor on the first 160 mm retract (0 top-ups) |
| **4** | **Motion overlaps & travel speed** (`overlap_chute_unload: True`, `skip_warm_chute_before_cut: True`, `travel_speed: 24000`) | **2.5–4.5 s** | 0 | **Low–Med** (warm shortcut auto-disables when cold or `retract_before_cut_mm > 0`; `M400` runs before sync/purge) | 1 warm in-print swap + 1 cold idle swap: verify cold still heats at chute, no ooze on part, no PTFE snag during parallel X-travel + fast retract |
| **5** | **Hold auto-preload off across print swaps** (`preload_per_swap: False`) | **1.2–1.8 s** (swaps 2..N) | **2** | **Low** (restored on pause/cancel/end/error; inserting a spool mid-print defers preload until print ends) | Multi-swap test print: check Nano stays off during print, then insert a spool after print completes/pauses and confirm auto-preload triggers |
| **6** | **Skip redundant post-load `go_chute` & `_select_lane4`** (`skip_redundant_select: True`) | **0.3–1.6 s** | 0 | **Medium — hardware unknown** (we do not know whether the second stock `T3` re-seats/re-tensions the lane-4 drive cam after Nano loading) | 10 consecutive swaps across A–D with `skip_redundant_select: True`: verify 0 grab retries and normal purge odometer counts |
| **7** | **Slicer lane assignment & cross-layer ordering** (`i8_postprocess.py --analyze-lanes` + Orca Filament Sequence) | **Depends on the model** (0 s/swap, fewer swaps overall; see made-up example in §3.7) | N/A | **Very Low** (advice-only; user reassigns spools in Orca and re-slices) | Run `--analyze-lanes` on a real 7-color Orca file (e.g. Mario), reassign suggested 3 colors to lanes 1–3, re-slice and compare swap count |
| **8** | **Retract before cut** (`blade_to_nozzle_mm`, `retract_before_cut_mm/speed/dwell`) | **-2.8 to -1.5 s** (adds pre-cut move/dwell; **old-colour volume removed reported separately**, see §3.3) | 0 | **Medium–High** if `blade_to_nozzle_mm` is overestimated (mitigated by 5 mm startup guard) | Measure cold `blade_to_nozzle_mm` directly, step `retract_before_cut_mm` up from 5 mm inspecting cut tips, then run colour-transition purge tests before touching `purge_mm` |
| **9** | **Background pre-stage while lanes 1–3 print** (analysis only, **no code**) | **Up to ~14–19 s** (only on swaps preceded by an L1–L3 segment) | 0 | **High** (unverified L4 unpinch/tip without cut; `serial_485` reactor-blocking `key93` shutdown risk) | First prove (a) `serial_485` never stalls Klipper reactor during print moves, (b) L4 filament pulls out cleanly after stock `T3->T0` without `BOX_MOVE_TO_CUT` |
| **10** | **Shorten `park_behind_mm`** (120 -> 90 mm) | **1.5–1.8 s** | 0 | **High** (if sensor clears at 60 mm, tip stops at 70 mm < 83 mm hub -> hub jam) | Not recommended unless hub+PTFE run is shortened and measured |
| **—** | **Smaller `purge_mm` or faster `purge_speed > F240`** | **0 s claimed** (disallowed by flush & ~9.6 mm³/s limit) | 0 | **High** (incomplete colour flush / extruder slip) | Do not shrink `purge_mm` without colour-transition purge tests on hardware; do not exceed ~9.6 mm³/s (`F240`) |

---

## 3. Detailed Assessment of Required Topics

### 3.1 Fewer/Longer Sync Rounds & Dropping Needless Stop/IDLE Frames

- **Duplicate frames (`trim_redundant_frames: True`, commit `b153525`):**
  - `_unclamp()` and `_stop()` in `klipper/extras/i8_7c.py` send the **exact same two frames** (`SET_MODE IDLE`
    `0x04` + `0x11 chn 02`). Today's code calls `_set_idle()` immediately before `_unclamp()` or
    `_feed_straight()` (3 duplicate `0x04` frames) and calls `_unclamp()` immediately after the final `_stop()`
    in `sync_load()` (2 exact duplicate frames), plus unclamps the newly loaded slot at the end of
    `_nano_load_fast()` only to re-clamp the same slot seconds later in `sync_load()` (2 frames).
  - Dropping those **7 frames** saves **~5.5–8.0 s** with near-zero risk (explicit `try/finally` and
    `clamped_before_sync` guards ensure an abort between `nano_load` and `sync_load` or in any sync round still
    unclamps the slot).
- **Sync cadence (`sync_stop_each_round`, `sync_e_mm`, `sync_nano_mm`, `sync_e_speed`, commit `047a196`):**
  - Today's `sync_load()` runs 3 × (`E13 @ F180` + `Nano 14` + `IDLE` + `0x11 02`) + duplicate unclamp =
    **11 frames (~30 s)** for **39 mm** of extruder travel and **42 mm** of Nano feed.
  - `_nano_load_slow()` already sends back-to-back `0x10/05` slow-feed frames with no `_stop`/`IDLE` between
    steps (proven across Tests 4, 5, 6b, and 6e-3 in `docs/recon.md`). Setting `sync_stop_each_round: False`
    drops 4 mid-loop frames (while still calling `_stop` mid-loop on errors other than `RES_OK`/`0x0A`).
  - Hardware limit: `0x10/05` times out with `0x03` at **15.0 s (~45 mm)** (`docs/recon.md`, *Test 3*), and a
    40 mm step hit `0x03` in *Test 4*. Therefore:
    - **Conservative 2-round sync** (`sync_count: 2`, `sync_e_mm: 19.5`, `sync_nano_mm: 20`,
      `sync_stop_each_round: False`): **39 mm / 40 mm** total (same total push), ~6.7 s per round (well inside
      15 s), **4 sync frames** instead of 11 -> **~19–20 s** (~10 s saved).
    - **Aggressive 1-round sync** (`sync_count: 1`, `sync_e_mm: 35`, `sync_nano_mm: 36`,
      `sync_stop_each_round: False`): **35 mm / 36 mm** total, ~12.0 s physical feed (3 s safety margin below
      the 15 s cap), **3 sync frames** instead of 11 -> **~16–17 s** (~13–14 s saved).
  - **Reliability guard:** Odometer-checked purge (`_purge_checked`) + automatic single retry
    (`_grab_and_purge`) remain untouched; if a shorter sync ever misses a grab, the retry automatically runs a
    second sync push before pausing.
- **Per-print preload hold-off (`preload_per_swap: False`, commit `b8581a8`):**
  - Disables auto-preload (`0x0D 0F 00`) on the first swap of a print, skips both preload frames on swaps 2..N
    (-2 frames, ~1.2–1.8 s/swap), and restores auto-preload (`0x0D 0F 01`) immediately on any swap failure or
    pause, or within 5 s of print completion via `_preload_restore_timer`.

### 3.2 Overlapping Steps That Wait on Each Other Now

Implemented behind opt-in config flags in commit `5632186`:

1. **`cut_retract_speed` (default `600`, try `1800` mm/min = 30 mm/s):**
   - `G1 E-50 F600` takes **5.0 s** sequentially at the cut position even though the filament is already
     severed (zero melt-zone backpressure) and `recon/stock-config/printer.cfg` (`[extruder]`
     `max_extrude_only_velocity: 40`) permits up to F2400. At `F1800`, `E-50` takes **1.67 s** (**3.3 s saved**).
2. **`overlap_chute_unload` (default `False`):**
   - Today `lane4_change()` waits for `go_chute` (`X-7 -> X277`, ~1.6 s + `M400`) *before* sending the Nano
     unload retract. Once `G1 E-50` + `M400` finishes, the filament is clear of the extruder gears; queueing
     `G90\nG1 X277 Y130 F<travel_speed>` **without `M400`** lets the 284 mm travel run in parallel with
     `nano_unload(old)` (**~1.0–1.6 s saved**). `M400` still runs before `sync_load` so the nozzle is
     guaranteed over the chute before any extrusion.
3. **`skip_warm_chute_before_cut` (default `False`):**
   - Mid-print when the nozzle is already within ±3 °C of target (`>= 180 °C`), today's code still detours from
     the print to X277 (~1 s), runs `M109` (~0.2–1 s), and then travels 314 mm back across the bed to
     `BOX_MOVE_TO_CUT` (`cut_pos_x = -36.91` in `recon/stock-config/printer.cfg` `SAVE_CONFIG`). Skipping that
     detour saves **~1.5–2.5 s** (and auto-disables whenever the nozzle is cold/heating OR
     `retract_before_cut_mm > 0`, so heating and pre-cut retract/dwell always happen over the chute, never over
     the printed part).
4. **`travel_speed` (existing option, default `12000`, try `24000`–`30000` mm/min):**
   - `recon/stock-config/printer.cfg` (`[printer]` `max_velocity: 500`) and Orca's machine preset (`G0 X266
     F30000`) run travel at 500 mm/s. Raising `travel_speed` trims ~0.5–1.0 s across chute and return moves.
5. **`skip_redundant_select` (default `False`) — hardware risk noted:**
   - Inside `lane4_change()`, `_select_lane4()` is called before cutting (selecting `T1D`) and called a second
     time after `nano_load()` even though `quad_rack.current_tnn` is still `T1D`. Skipping the second
     `go_chute` + `_select_lane4()` saves **~0.3–1.6 s** (the final `orig('T3')` in `_cmd_tool` is kept so
     stock runout/odometer re-arming runs unchanged).
   - **Hardware risk:** Because `quad_rack_wrapper` and `filament_selector_opt_wrapper` are closed binaries, we
     **do not know** whether calling stock `T3` a second time after `nano_load` performs any extra cam
     re-seating or lane-drive engagement even when `current_tnn == 'T1D'`. Test with 10 consecutive swaps
     before keeping enabled.

### 3.3 Retract Before Cut (Pull Out of Melt Zone & Cut Only the Tip)

Implemented behind opt-in config options in commit `e58f224` (`blade_to_nozzle_mm`, `retract_before_cut_mm`,
`retract_before_cut_speed`, `retract_before_cut_dwell`; defaults `0`, keeping today's behavior). Stock
`recon/stock-config/box.cfg` and `recon/stock-config/quad_rack.cfg` carry the same knob
(`retract_len_before_cut: 0 #30`).

- **Why the geometry guard is mandatory:**
  - `retract_before_cut_mm` MUST stay strictly shorter than the physical distance from the cutter blade plane
    to the nozzle orifice (`blade_to_nozzle_mm`). If it equals or exceeds that distance, the tip pulls above
    the blade, `BOX_MOVE_TO_CUT` closes on empty air, and a softened/bulbous/strung uncut tip is retracted into
    the cam selector and 4-to-1 hub -> **jam**.
  - Startup validation in `I8SevenColor.__init__` **refuses to start** (`config.error`) if
    `retract_before_cut_mm > 0` and either `blade_to_nozzle_mm == 0` (unmeasured) or
    `retract_before_cut_mm > blade_to_nozzle_mm - 5` (minimum 5 mm safety margin).
- **How to measure `blade_to_nozzle_mm` safely *(inferred, untested)*:**
  - That distance is **not in this repo** (`buffer_empty_len: 30` in `box.cfg`/`quad_rack.cfg` is cutter-blade
    to extruder gears, *not* blade to nozzle tip).
  - **Prefer direct cold measurement on the powered-off hotend** (cutter blade plane to nozzle orifice) so the
    entered value is **never larger than the real distance** (an overestimate is the unsafe direction).
  - A hot dark-to-light cut-and-extrude check is only a rough cross-check because molten flow and contact slack
    can shift it either way; if you do both, enter the **smallest** reading.
  - **Real hardware proof:** Step `retract_before_cut_mm` up from **5 mm** in small increments, inspecting
    every removed filament strand for a clean square cut end; stop and back off 5 mm at the first uncut or
    stringy end.
- **Speed, dwell, snippet, and wall residue:**
  - Fast retract (`retract_before_cut_speed: 1800` mm/min = 30 mm/s) pulls molten filament cleanly out of the
    melt zone before stringing stretches. An optional brief dwell (`retract_before_cut_dwell`, e.g. `0.5 s`)
    lets the narrowed neck cool slightly before shearing. When enabled, `skip_warm_chute_before_cut` is
    automatically disabled so the pre-cut retract and dwell always happen over the chute, never over the part.
  - The short cut-off tip snippet remains below the blade and is pushed out by the incoming filament. Because a
    thin film of old colour (**wall residue**) still coats the melt-zone walls, a purge is **still required**.
  - Because the cut still occurs at the fixed blade plane, the upper strand starts at the exact same position
    as a normal cut — post-cut `E-50` and `unload_clear_mm: 40` do not change.
- **Old-colour volume removed vs time saved (reported separately):**
  - Pulling back `L` mm before cutting removes **`L × 2.405 mm³`** of bulk old colour from the hotend before
    the cut (e.g. `L = 15 mm` removes **36.1 mm³**; `L = 20 mm` removes **48.1 mm³**; `L = 25 mm` removes
    **60.1 mm³**).
  - However, the emptied `L` mm of hotend must be **refilled** when the new filament arrives, and the pre-cut
    retract + dwell + chute move adds **~1.5–2.8 s** before the cut.
  - Therefore, **retract-before-cut saves zero swap time on its own**: a lower `purge_mm` may follow **only
    from actual colour-transition purge tests on the printer** confirming that the shorter stub plus wall
    residue clears cleanly (never assumed offline, and never by exceeding ~9.6 mm³/s).

### 3.4 Background Preparation While Lanes 1–3 Print (Analysis Only — No Code)

Idea: when G-code transitions `T3 (Nano A) -> T0/T1/T2 (lanes 1–3 printing for ≥ 20 s) -> T4 (Nano B)`,
unload slot A and load slot B up to `filament_sensor_4 + 40 mm` in the background while lanes 1–3 print.

**Exact ceiling on savings:** Because the cam selector and extruder are busy printing lanes 1–3, background
prep can **never** run `sync_load`, `purge`, or `wipe`. At most it could overlap `nano_unload` (~6–8 s) +
`nano_load` (~8–11 s) = **~14–19 s** — and **only** on swaps separated by a sufficiently long L1–L3 segment
(on a layer printing `T0->T1->T2->T3->T4->T5->T6`, only 1 of 4 Nano swaps is preceded by L1–L3).

**Exact blockers (all 5 must be solved before writing any code):**

1. **Cut & tip shape:** When stock `T0`/`T1`/`T2` switches away from lane 4 mid-print, we do **not** know
   whether stock `quad_rack` leaves a clean cut tip or a warm-pulled/strung tip in lane 4
   (`docs/phase2-design.md`, *What we know* and *Open questions* item 6c). Pulling an uncut or bulbous tip back
   through the 4-to-1 hub risks jamming the hub. Cutting *when leaving* `T3` would add ~8–12 s at every
   `T3 -> T0` transition (negating much of the gain whenever the next Nano tool is still `T3`).
2. **Cam selector (`filament_selector_opt`):** The cam must stay on L1/L2/L3 while those lanes print. While
   it is *(inferred)* that lane 4's pinch roller is disengaged when the cam selects L1–L3, it is unverified on
   hardware that the Nano can pull lane 4's filament free from the toolhead selector while L1–L3 is clamped
   without dragging or disturbing the cam/extruder. `sync_load` + `purge` remain 100% blocked until `T4`.
3. **Runout sensor & odometer:** `filament_sensor_4` (`recon/stock-config/printer.cfg`,
   `[filament_switch_sensor filament_sensor_4]`) and `position_4` odometer are monitored by `quad_rack` and
   polled every 0.2 s by `rfd1_reader` (`[rfd1_reader]` `sensor_poll_time = 0.2`, `recon/nano/attach-log.txt`).
   Emptying `filament_sensor_4` during L1–L3 printing without muting risks `quad_rack` marking lane 4 empty or
   triggering a silent refill/pause, and muting asynchronously complicates pause/cancel recovery (a pause
   mid-background-unload leaves lane 4 half-unloaded).
4. **Shared CAN/RS485 bus (`serial_485_wrapper`, HIGHEST RISK):** Every Nano call (`send_data`,
   `communication_set_box_mode`) uses the closed `serial_485_wrapper.so` transport. A missing reply holds the
   bus lock (`docs/recon.md`, *Test 3*), and `recon/nano/attach-log.txt` already logs
   `REACTOR STALL detected: dispatch not advanced for 1.62s`. Running blocking Nano bus I/O (especially a
   4–5 s `0x11` retract or `0x10/00` poll loop) inside Klipper's single-threaded reactor while the toolhead is
   actively printing risks starving the MCU step queue and triggering **`key93 "Stepper too far in past"` MCU
   shutdown** (`AGENTS.md`, *Gotchas*; `recon/stock-config/gcode_macro.cfg`, `PAUSE_EXTERNAL` comment). Safe
   execution would require proving non-blocking reactor behavior or moving bus I/O off the reactor thread.
5. **Host load & G-code lookahead:** Scanning a large G-code file (e.g. `Size:64277302` ≈ 64 MB in
   `recon/gcode-help.txt`) from Klipper on Tina Linux ARMv7 / microSD mid-print risks I/O stalls (`AGENTS.md`,
   *Gotchas*). Lookahead would need to be pre-computed offline by `i8_postprocess.py` as explicit hint
   commands.

**Verdict:** High complexity and high `key93`/jam risk for conditional gain (~14–19 s only on swaps preceded by
L1–L3). Prioritize the low-risk in-swap cuts and slicer lane analysis first.

### 3.5 Purge Speed and Volume

- **Hard constraint:** After cutting at the blade plane, the entire hotend from cutter blade to nozzle tip is
  filled with old colour and must be flushed completely plus margin.
- **No time savings claimed here:**
  - Current `klipper/i8_7c.cfg` runs `purge_mm: 30` at `purge_speed: 240` mm/min = 4.0 mm/s = **9.62 mm³/s**
    (for 1.75 mm filament, cross-section `2.405 mm²`), taking **7.5 s** + 0.8 s odometer lag + ~1.8 s wipe
    ≈ **10.1 s**.
  - We claim **no savings** from purging faster than ~9.6 mm³/s (higher flow risks extruder slip on lower-flow
    filaments or slightly dragging spools, causing false "purge weak" / "did not grab" pauses) or from
    shrinking `purge_mm` below what full melt-zone clearing + margin requires.
- **Interaction with `sync_load` pushes (explicit accounting):**
  - During `sync_load`, the extruder turns `39 mm` (`3 × 13 mm`) at `F180` (3.0 mm/s = 7.2 mm³/s). Only the
    portion *after* the extruder gears actually grip advances and partially flushes the old melt-zone plug;
    grip timing varies with tip shape and spool drag (`docs/recon.md`, *Mario*: odometer moved `+11` pulses
    during sync on slot A, whereas a marginal grab may grip only late in sync). Thus `sync_load` assists flush
    on good grabs, **cannot** be relied on as guaranteed flush volume on every swap, and **cannot** replace the
    odometer-checked `purge_mm`.
- **Slicer double-purge caveat (`slicer/orca/presets/machine/SPARKX i8 0.4 nozzle (i8-7c).json`,
  `change_filament_gcode`):**
  - When `enable_prime_tower` is **OFF**, Orca's `change_filament_gcode` executes `T[next_extruder]` (which
    runs `i8_7c.py`'s chute purge + `BOX_NOZZLE_CLEAN`) and then **immediately flushes another 37+ mm + 2 s
    cool + 5 wipe passes** at the chute (~10–12 s of redundant second chute flush). Keeping the prime tower ON
    (the repo preset default) avoids this double chute flush.

### 3.6 Park Distance (`park_behind_mm`, `unload_clear_mm`, `load_past_sensor_mm`)

- Geometry (`docs/recon.md`, *Lane-4 path geometry*, *Test 4*, *Test 5*): 4-to-1 hub (~61 mm) + ~22 mm PTFE ->
  **~83 mm** from `filament_sensor_4` to behind the merge; sensor cleared at **40–60 mm** in Tests 4–6b.
- With `fast_moves: True` (fast retract `>= 40–75 mm/s`, straight feed `~30 mm/s`), shortening `park_behind_mm`
  from `120 mm` to `90 mm` saves only `30/45 + 30/30` ≈ **1.5–1.8 s/swap** (unlike *Test 4*'s slow 2.8 mm/s
  mode where 30 mm saved ~21 s).
- **Risk outweighs gain:** If `first = unload_clear_mm + park_behind_mm = 40 + 90 = 130 mm` and a slot clears
  the sensor at 60 mm (observed in *Test 4* and *Test 5*), the tip stops only **70 mm** behind the sensor —
  **inside the 83 mm hub**, risking a hard hub jam on the next slot's load.
- Similarly, `load_past_sensor_mm: 40` takes only `40 / 30 = 1.33 s`; shortening it risks stopping short of the
  lane drive gears and hurting grab reliability. **Recommendation: keep `park_behind_mm: 120` and
  `load_past_sensor_mm: 40`.**

### 3.7 Swap Order & Tool-to-Slot Assignment in the Slicer Script (`slicer/orca/i8_postprocess.py`)

Implemented in commit `61f05f7` behind opt-in `--analyze-lanes` (default output stays byte-identical to commit
`1d02f75`, verified by `tests/test_postprocess.py`):

1. **Optimal 3-fast / 4-Nano lane assignment (exhaustive `C(N, 3) <= 35` search):**
   - How many swaps this saves **depends on the model**. Total Nano swaps depend on **transitions between Nano
     tools**, not raw layer count: a color used alone on 30 layers causes 0 Nano swaps, while two colors
     co-occurring on 15 layers cause 15–30 swaps.
   - **Counted example (made up, from `tests/test_postprocess.py` `SAMPLE_GCODE`):** In a synthetic 4-layer
     7-color sequence where `T3, T4, T5` all appear on every layer while `T0, T1, T2, T6` appear on only 1–2
     layers each, leaving `T3, T4, T5` on the Nano causes **12 Nano swaps**; moving `T3, T4, T5` to fast lanes
     1–3 leaves `T0, T1, T2, T6` on the Nano with only **3 Nano swaps** (`T0 -> T1 -> T2 -> T6`, an estimated
     saving of **9 swaps**, ~13m 30s at 90 s/swap).
   - `--analyze-lanes` checks all `C(N, 3)` subsets on the sliced tool sequence and emits clear advice with hex
     colours from `; filament_colour = ...` telling the user which 3 filaments to put on lanes 1–3, reassign in
     Orca, and slice again (marking savings as an **estimate** because re-slicing can change tool order).
   - We intentionally **do not** rewrite `T0`–`T6` in place: mutating tool numbers makes the G-code diverge
     from Orca's UI and only partially updates Orca's per-filament metadata, where one spool mix-up ruins a
     print.
2. **Avoidable cross-layer Nano swaps from Orca's layer tool ordering:**
   - Orca treats all 7 tools as equal cost and optimizes continuity of the **last tool of layer `k`**. When
     layer `k` ends on a fast lane (`T0`–`T2`), Orca sees no penalty in starting layer `k+1`'s Nano colors on a
     *different* Nano slot than the one still loaded in lane 4 — wasting up to **1 Nano swap per layer** (in
     the made-up 4-layer example above, **3 avoidable cross-layer swaps**).
   - `--analyze-lanes` counts these layers and estimates the lost time. Users can recover them in Orca via
     **Plate settings -> Filament sequence (Customize)** for affected layer ranges.

---

## 4. Real Bugs Found & Fixed (With Code Locations)

| # | File & Function (in `1d02f75`) | Problem Shown in Code | Status on `faster-swaps` |
|---|---|---|---|
| **1** | `klipper/extras/i8_7c.py`: `_nano_unload_fast`, `_nano_load_fast`, `sync_load`, `cmd_BENCH_RETRACT`, `cmd_NANO_UNLOAD_ALL`, `cmd_NANO_STOP` | 5 exact duplicate Nano bus frames per swap (`_set_idle()` right before `_unclamp()`/`_feed_straight()` which also call `_set_idle()`; `_unclamp()` right after `_stop()` which sends identical `IDLE + 0x11 02`). | Fixed behind opt-in `trim_redundant_frames` (commit `b153525`) |
| **2** | `klipper/extras/i8_7c.py`: `lane4_engage` | Saves `SEVENC_CHANGE`, switches to `M83` in `_purge_checked`, and has no `except` block to run `RESTORE_GCODE_STATE` on failure — leaving the printer in relative extrusion mode (`M83`). | Fixed (commit `d02473e`) |
| **3** | `klipper/extras/i8_7c.py`: `_fail` | Uses `self._printing()` (`in ('printing', 'paused')`): (a) mid-print pause abort calls `PAUSE` a second time; (b) failed manual `SEVENC_CHANGE` while already paused silently runs no-op `PAUSE` instead of raising `gcmd.error`; (c) recovery message could suggest `SEVENC_ENGAGE` when the *old* slot was still at the sensor (recording/printing the wrong colour). | Fixed: checks `state == 'printing'`, names exactly one safe command (`SEVENC_ENGAGE SLOT=<req>` only when `lane4_slot == req and sensor`, else `SEVENC_CHANGE SLOT=<req>`), raises `gcmd.error` when invoked while paused (commit `d02473e`) |
| **4** | `klipper/extras/i8_7c.py`: `_nano_unload_fast`, `_nano_load_fast` | Aborting via `_check_abort()` inside the `_nano_unload_fast` top-up loop or `_nano_load_fast` sensor-wait loop skipped `_unclamp(slot)`, leaving the Nano clamped. | Fixed (`try/finally` unclamp on abort, commit `d02473e`) |
| **5** | `klipper/extras/i8_7c.py`: `_feed` | `quick = monotonic() - t0 < 3.` can misclassify an immediate `PRELOADING` rejection (`0x03 / 0x01`) as a real stall if the frame waited > 3 s in the bus queue. | Documented only (raising `< 3.` blindly could misclassify real `0x0A` ERR6 on short feeds; needs status data-byte inspection) |
| **6** | `klipper/extras/i8_7c.py`: `_nano_unload_fast` | (a) `first = min(255, unload_clear_mm + park_extra)` silently truncates if sum > 255; (b) late-clear fallback calls `_retract_fast` (which already waits until done) and then pauses an extra `park_extra / 40 + 0.5` s. | Documented only (does not trigger at default `40 + 120 = 160` and normal 0-top-up unloads) |

---

## 5. Offline Simulation Comparison (Before vs After)

Generated directly by `python3 tests/test_comparison.py` running the real `klipper/extras/i8_7c.py` against
the fake Klipper harness (`tests/fake_klipper.py`). **All times are simulated estimates calibrated to
`docs/recon.md` (low / nominal / high bus-overhead profiles: `0.60/1.25 s`, `0.75/1.50 s`, `0.90/1.75 s` for
unload-load / sync frames) — never hardware measurements.**

| Configuration (warm in-print swap, `purge_speed: 240` = 9.6 mm³/s) | Nano Bus Frames | Sim. Low | Sim. Nominal | Sim. High | Est. Delta vs `current_cfg_30mm` (nom.) |
|---|---:|---:|---:|---:|---:|
| `baseline_60mm` (`1d02f75` defaults, `purge_mm: 60`, matches *7-color print with fast swaps*) | **25** | 82.5 s | **86.8 s** | 91.9 s | +7.5 s *(already banked in `i8_7c.cfg`)* |
| `current_cfg_30mm` (`1d02f75` code + `i8_7c.cfg` `purge_mm: 30`) | **25** | 75.0 s | **79.3 s** | 84.4 s | baseline (`0.0 s`) |
| `tier1_trim_frames` (+ `trim_redundant_frames: True`) | **18** (-7) | 69.5 s | **72.9 s** | 76.4 s | **-6.4 s** |
| `tier2_sync2_nopreload` (+ `sync_stop_each_round: False`, `sync_count: 2`, `E19.5/Nano 20`, `preload_per_swap: False`, swap 2+) | **11** (-14) | 62.4 s | **64.3 s** | 66.4 s | **-15.0 s** |
| `tier3_sync1_overlaps` (+ `sync_count: 1`, `E35/Nano 36`, `cut_retract_speed: 1800`, `travel_speed: 24000`, `skip_warm_chute_before_cut`, `overlap_chute_unload`, `skip_redundant_select`) | **10** (-15) | 52.3 s | **53.9 s** | 55.8 s | **-25.4 s** *(~-32.9 s vs 60 mm baseline)* |
| `tier3_plus_retract_before_cut` (Tier 3 + `blade_to_nozzle_mm: 30`, `retract_before_cut_mm: 20`, `dwell: 0.5`, `purge_mm: 30` held constant) | **10** (-15) | 55.1 s | **56.7 s** | 58.6 s | **-22.6 s** *(removes 48.1 mm³ old colour before cut; purge unchanged pending hardware tests)* |

---

## 6. What Could Not Be Checked Without Hardware

1. **All physical swap timings and grab reliability** under `trim_redundant_frames`,
   `sync_stop_each_round: False`, 1-round / 2-round sync, `cut_retract_speed: 1800`, `overlap_chute_unload`,
   and `skip_redundant_select`.
2. **Closed binary internals** (`quad_rack_wrapper.so`, `box_wrapper.so`, `filament_selector_opt_wrapper.so`,
   `serial_485_wrapper.so`):
   - Whether a second stock `T3` call (`skip_redundant_select`) re-seats or re-tensions the lane-4 drive.
   - Exact `BOX_MOVE_TO_CUT` ending X coordinate and internal timing.
   - Whether `serial_485_wrapper` blocks the Klipper reactor thread while waiting for bus lock / replies
     (critical blocker for background pre-staging).
   - What tip state and pinch-roller state stock `quad_rack` leaves in lane 4 after a mid-print `T3 -> T0`
     switch without a manual cut.
3. **Actual `blade_to_nozzle_mm` distance** on the SPARKX i8 hotend, optimal `retract_before_cut_mm` / `dwell`
   before tip stringing occurs, and whether pre-cut retraction lets `purge_mm` safely drop on dark-to-light
   colour transitions (must be proven by physical purge tests).
4. **Nano firmware 1.5.4 protocol edge cases:**
   - Whether `0x10/05` (`sync_load`) accepts immediate consecutive `0x10/05` frames after `0x0A`
     (`EXTRUDE_ERR6`) without an intervening `IDLE + 0x11 02`.
   - Whether `0x10/05` works directly after `0x10/02` (`_stop_straight`) with no intervening unclamp
     (`trim_redundant_frames`).
   - Whether keeping auto-preload off (`0x0D 0F 00`) stays sticky across an entire multi-hour print without
     being reset by Nano heartbeats.
5. **Real 7-color OrcaSlicer G-code corpus:** No real sliced Mario G-code file is in the repository, so
   `--analyze-lanes` was tested on synthetic multi-layer G-code fixtures rather than the actual Mario file.

<div align="center">

# 🌈 sparkx-i8-7c

### 7 colors on a Creality SPARKX i8: three fast lanes plus a CFS Nano on lane 4

![colors](https://img.shields.io/badge/colors-7-ff3d7f?style=for-the-badge)
![no flash](https://img.shields.io/badge/firmware_flash-none-2ea043?style=for-the-badge)
![klipper](https://img.shields.io/badge/Klipper-add--on-b12f36?style=for-the-badge)
![orcaslicer](https://img.shields.io/badge/OrcaSlicer-presets-009688?style=for-the-badge)
![license](https://img.shields.io/badge/license-GPL--3.0-blue?style=for-the-badge)

⬛ ⬜ 🟥 &nbsp;+&nbsp; 🟫 🟦 🩵 🟨

</div>

---

Print **7 colors** on a stock SPARKX i8. You keep its fast 4-lane switching for your main colors, and **lane 4**
gets a **Creality CFS Nano** (4 slots) through a 4-to-1 PTFE hub.

```mermaid
flowchart LR
    S1(["⬛ Spool 1"]) --> L1["Lane 1 · T0"]
    S2(["⬜ Spool 2"]) --> L2["Lane 2 · T1"]
    S3(["🟥 Spool 3"]) --> L3["Lane 3 · T2"]
    subgraph NANO["📦 CFS Nano"]
        A(["🟫 A · T3"])
        B(["🟦 B · T4"])
        C(["🩵 C · T5"])
        D(["🟨 D · T6"])
    end
    A & B & C & D --> HUB{{"4-in-1 hub"}} --> L4["Lane 4"]
    L1 & L2 & L3 & L4 --> HEAD["🖨️ i8 toolhead<br/>cam selector + cutter"] --> N(("nozzle"))

    classDef fast fill:#23CF9F,stroke:#16825f,color:#0b2b20
    classDef nano fill:#FFA44F,stroke:#c46a12,color:#3a1d00
    classDef head fill:#5293FF,stroke:#2a5fbf,color:#ffffff
    class L1,L2,L3 fast
    class L4,HUB nano
    class HEAD,N head
```

| | Tools | Swap time | Driven by |
|---|---|---|---|
| ⚡ **Lanes 1–3** | `T0` `T1` `T2` | ~2 s | stock firmware |
| 🐢 **Nano A–D on lane 4** | `T3` `T4` `T5` `T6` | ~1.5 min | this add-on |

## ✨ Highlights
- 🔓 **No firmware flashing. No modified Creality binaries.** It installs as a Klipper extra plus one `[include]` line,
  and deleting that line returns the printer to stock.
- 🎨 **Your slicer sees 7 filaments.** `T0`–`T2` stay stock. `T3`–`T6` are wrapped: when the requested Nano slot isn't the
  one on lane 4, the add-on cuts, parks the old slot behind the hub, feeds the new one, syncs it into the
  extruder, purges and wipes. Then it hands back to the stock `T3`.
- 🛡️ **Mid-print swaps are safe from the stock runout and air-print checks.** Lane 4's sensor and odometer are muted
  only for the duration of a swap.
- 🧩 **OrcaSlicer presets and a post-processing script.** Orca has no i8 profile yet. The script gives you a working
  progress bar and time estimate on the i8.

> [!WARNING]
> **Status: working, early.** Tested on one printer: 7-color test plates with zero pauses, and a 3.5-hour, 24-swap
> OrcaSlicer print (Mario) that finished after two recoverable pauses. Expect rough edges. Read [Safety](#safety) before plugging anything in.

## 🧪 Tested with
| Item | Version |
|---|---|
| SPARKX i8 firmware | 2.0.1.8.1 (Klipper fork `09faed31`) |
| CFS Nano firmware | 1.5.4 (the version bundled with this i8 firmware) |
| Slicers | OrcaSlicer 2.5.5 (presets in this repo, 7 colors) · Creality Print 7.x (4 colors) |

> [!CAUTION]
> A Creality OTA update may change any of this. See [After a Creality update](#after-update).

## ⏱️ Performance (measured)
| | |
|---|---|
| Lanes 1–3 ↔ anything | stock, ~2 s plus the slicer's purge |
| Nano slot ↔ Nano slot (warm, mid-print) | **84–90 s**: cut and moves ~20 s, unload ~8 s, load ~11 s, sync ~30 s, purge and wipe ~17 s |
| 2-layer 7-color test plate, 12 changes, 7 of them Nano swaps | 25.9 min |
| 10-layer 7-color Mario (OrcaSlicer), 44 changes, 24 of them Nano swaps | ~4 h (Orca estimate 3 h 23 min without swaps) |

> [!TIP]
> **Rule of thumb:** put the colors used on the most layers in lanes 1–3, and the accent colors in the Nano.

> [!IMPORTANT]
> **Nano spools must turn freely.** During the purge the extruder pulls filament off the spool on its own. A dragging
> spool (tangle, rubbing, badly seated) makes it slip, and the add-on pauses with "extruder did not grab".

## 🔩 Hardware
- SPARKX i8, stock firmware.
- **CFS Nano.** The i8 firmware already detects it and talks to it but doesn't print from it, which is what makes
  this approach possible. See [Why the Nano?](#why-nano).
- **4-in-1 PTFE hub** (passive 4-to-1 merger, 4 mm OD PTFE fittings).
- PTFE tube, 4 × 2 mm. The test rig uses 4 × 350 mm from the Nano to the hub, and 22 mm from the hub to the
  lane-4 inlet. Other lengths work: the add-on loads by sensor, not by fixed length.
- Somewhere to put the Nano. The test rig sits on the frame's top cross bar. Printable mounts are planned.

## 🚀 Install
> [!IMPORTANT]
> You need SSH access to the printer (root; the password is shown in the printer's Settings menu).
> Back up `printer.cfg` first. **Power the printer off before connecting the Nano.**

1. With the printer **off**, connect the Nano's cable to the i8's accessory port. Run the 4 Nano outputs into the
   hub, and the hub output into **lane 4**. Power on: the i8 detects the Nano by itself within a few seconds.
2. Copy the files to the printer:
   ```sh
   scp klipper/extras/i8_7c.py root@<printer>:/usr/share/klipper/klippy/extras/
   scp klipper/i8_7c.cfg       root@<printer>:/mnt/user_data/printer_data/config/
   ```
3. Add this line at the **end** of `printer.cfg` (Fluidd → Configuration, or over SSH), just above the
   `#*# <--- SAVE_CONFIG --->` block if there is one:
   ```ini
   [include i8_7c.cfg]
   ```
4. Restart Klipper with the printer idle: `/etc/init.d/klipper restart` over SSH, or a firmware restart from Fluidd.
5. Load spools into Nano slots A–D. Tell the add-on which slot (if any) is currently in lane 4:
   `SEVENC_SET_SLOT SLOT=NONE` if lane 4 is empty, or `SEVENC_SET_SLOT SLOT=A`.
6. Test it idle: `SEVENC_CHANGE SLOT=B`, then `SEVENC_CHANGE SLOT=A`. Each run should end with a purge into the chute
   and the message `lane 4 now on slot …`.

### ↩️ Uninstall
Remove the `[include i8_7c.cfg]` line and restart Klipper. You can also delete the two files. The Nano can stay
connected: stock firmware ignores it for printing.

<a id="after-update"></a>

### 🔄 After a Creality update
Firmware updates may replace `/usr/share/klipper/klippy/extras/`. If `SEVENC_STATUS` is an unknown command after an
update, copy `i8_7c.py` back and restart. Check the Nano firmware version on the screen: if it changed, open an issue
with the new version before printing.

## 🎨 Slicing
- 🐳 **OrcaSlicer:** use the presets in [`slicer/orca/`](slicer/orca/README.md) (Orca has no i8 profile yet). Add up to 7
  filaments: filaments 1–3 → lanes 1–3, filaments 4–7 → Nano A–D. Set the flushing-volume multiplier to the
  Creality Print value (0.13). Add [`i8_postprocess.py`](slicer/orca/i8_postprocess.py) as a post-processing script
  for a working progress bar and a time estimate that includes the Nano swaps.
- 🟦 **Creality Print:** stays limited to 4 colors (T0–T3). It still works with the add-on installed: `T3` loads
  whichever Nano slot `slot_t3` maps to.
- The prime tower works normally. The add-on does its own purge at the chute for Nano swaps, then returns the head to
  where the slicer left it.

## ⌨️ Commands
| Command | What it does |
|---|---|
| `SEVENC_STATUS` | Lane-4 slot, sensor, Nano state, settings |
| `SEVENC_CHANGE SLOT=A..D` | Full lane-4 swap: cut, unload, load, sync, purge, wipe. Works idle or mid-print. |
| `SEVENC_SET_SLOT SLOT=A..D\|NONE` | Correct the add-on's record of what's in lane 4 (after manual fiddling) |
| `SEVENC_ENGAGE [SLOT=]` | Recovery: filament sits at the lane-4 sensor but isn't in the nozzle → pull it in and purge (idle or paused) |
| `SEVENC_NANO_UNLOAD_ALL [MM=250] [SLOTS=ABCD]` | Park every Nano slot back from the hub (idle only; refuses if lane 4 holds filament unless `FORCE=1`) |
| `SEVENC_NANO_UNLOAD SLOT=` / `SEVENC_NANO_LOAD SLOT=` / `SEVENC_NANO_STOP SLOT=` | Drive one Nano slot directly |
| `SEVENC_BENCH_PUSH [SLOTS=ABCD] [SPEEDS=30] [REPEAT=2]` | Test `fast_push` with real swaps at the chute (idle only, about 6 min; only an emergency stop cancels it) |
| `T3`–`T6` | Wrapped when `wrap_tools: True`: swap the Nano slot if needed, then run the stock `T3` |

Main settings in `i8_7c.cfg`: `wrap_tools`, `slot_t3`…`slot_t6` (tool → slot map), `purge_mm`, `sync_count`,
`park_behind_mm`, `load_past_sensor_mm`, `fast_moves`. Opt-in swap tuning options (commented out in `i8_7c.cfg`,
default keeps stock behavior): `trim_redundant_frames`, `sync_stop_each_round`, `sync_e_mm`, `sync_nano_mm`,
`sync_e_speed`, `preload_per_swap`, `cut_retract_speed`, `skip_warm_chute_before_cut`, `overlap_chute_unload`,
`skip_redundant_select`, and pre-cut tip retract (`blade_to_nozzle_mm`, `retract_before_cut_mm`,
`retract_before_cut_speed`, `retract_before_cut_dwell`). Before enabling `retract_before_cut_mm`, measure
`blade_to_nozzle_mm` on your hotend *(inferred, untested)*: prefer measuring cutter-blade plane to nozzle orifice
directly on the cold, powered-off hotend so the reading is never larger than the real distance; a hot dark-to-light
cut/extrude check is only a rough cross-check (molten flow and contact slack shift it either way) — if you do both,
enter the smallest reading. Startup enforces
`retract_before_cut_mm <= blade_to_nozzle_mm - retract_before_cut_margin_mm` (default 5, minimum 2); prove it on hardware
by stepping `retract_before_cut_mm` up from 5 mm and inspecting every removed strand for a square cut end, stopping
and backing off 5 mm at the first uncut or stringy end.

**Experimental faster swaps (simulation only, not yet run on a printer, off by default):** `purge_mode: slicer` (direct Nano → Nano
swaps skip the chute and purge in the prime tower and infill) and `fast_push`. Limitations, staged test procedure and roll-back:
[`docs/testing-faster-swaps.md`](docs/testing-faster-swaps.md). Analysis: [`docs/faster-swaps.md`](docs/faster-swaps.md).

Every option and its default is in [`klipper/extras/i8_7c.py`](klipper/extras/i8_7c.py).

## 🩺 Troubleshooting
| Symptom | Fix |
|---|---|
| Print start pauses at the self-check (key 1302) | A Nano slot is at the lane-4 sensor but not engaged. Cancel, then run `SEVENC_ENGAGE`. |
| `sensor not triggered after … mm` | A jam at the hub, or a spool was inserted mid-swap (the Nano auto-preloads and ignores commands). Check the path, then run `SEVENC_CHANGE` again. |
| Pause: `extruder did not grab the filament` | The purge saw no filament motion (after one automatic retry). Most often the spool is dragging: make it turn freely. Otherwise check the 22 mm hub→lane-4 tube is seated and the nozzle isn't clogging. Then `SEVENC_ENGAGE` and `RESUME`. |
| Console: `purge weak` | The purge moved less than half the expected filament. Same causes as above; fix before it becomes a pause. |
| Box-print errors at print start after attaching the Nano | The add-on runs `BOX_ENABLE_CFS_PRINT ENABLE=0` automatically (`auto_disable_box_print`). If it reappears, run it by hand. |
| Anything else | `SEVENC_STATUS` plus the `i8-7c:` lines from `klippy.log` (`/mnt/UDISK/printer_data/logs/`). Open an issue with both. |

<a id="why-nano"></a>

## 🤔 Why the Nano, and not the CFS Lite or CFS?
- ✅ **CFS Nano:** "half-supported" on the i8. The firmware detects it and can drive it, but doesn't hand it any lanes.
  That leaves lanes 1–3 stock, and lets the add-on drive the Nano with the firmware's own primitives. It's also
  small and cheap, and the add-on needed no reverse engineering of closed binaries.
- 🚧 **CFS Lite:** *fully* supported, which is the problem. When a Lite attaches, the i8's closed `quad_lite` engine
  takes over **all four lanes** and maps slots A–D onto lanes 1–4. Getting "3 bare lanes + a Lite on lane 4" means
  working around that engine. It may be possible, but it's harder, and the author has no Lite to test with. If you
  do: [`docs/porting-cfs-lite.md`](docs/porting-cfs-lite.md) is a brief written for you (and your AI assistant).
- ❌ **CFS (original):** needs an external buffer, extra wiring and power, and it uses bus addresses the stock
  firmware auto-claims.
- ❌ **SPARKX i7:** the Nano *is* the i7's whole 4-color system, through one input. There's no spare lane to multiplex.

## ⚙️ How it works
See [`docs/phase2-design.md`](docs/phase2-design.md) for the design, [`docs/recon.md`](docs/recon.md) for the full
test log, and [`docs/i8-firmware-notes.md`](docs/i8-firmware-notes.md) for what's known about the stock firmware.
In short:
- The Nano is driven through the firmware's own readable Nano driver (`box_cfs_nano.py`/`extDev.py`): continuous
  feed with a sensor-timed stop, fast retract, unclamp.
- The swap order: cut at the stock cutter → retract → park the old slot behind the hub → feed the new slot to
  `filament_sensor_4` → stock lane-4 select → sync extruder and Nano → purge with odometer-checked grab → wipe.
- Lane 4's runout sensor and odometer are muted during the swap. The stock `T3` re-arms them, so the add-on mutes them
  again after every lane select.

<a id="safety"></a>

## ⚠️ Safety
> [!CAUTION]
> **Never plug or unplug accessory cables with the printer powered.** Hot-plugging the bus is reported to destroy both
> boards.

- The add-on never sends bus address-set or bootloader frames, and never flashes anything.
- This modifies how your printer behaves. It may affect your warranty, and you use it at your own risk. Watch your
  first prints.

## 🤝 Contributing
Issues and PRs are welcome, especially test reports from other i8s and firmware versions.
🤖 **Using an AI coding assistant?** Point it at [`AGENTS.md`](AGENTS.md) first: it has the project's hard rules, the
printer environment and the deploy procedure. The CFS Lite port is the big open item: see
[`docs/porting-cfs-lite.md`](docs/porting-cfs-lite.md).

## 📜 License
Code: GPL-3.0 (see [`LICENSE`](LICENSE)), matching Klipper. Printable hardware (when added): CC-BY-SA 4.0.
Not affiliated with or endorsed by Creality. "Creality", "SPARKX" and "CFS" are trademarks of their owners.

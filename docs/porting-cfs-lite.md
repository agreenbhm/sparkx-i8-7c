# Porting i8-7c to the CFS Lite: a brief for contributors and their AI assistants

**Status: not started. The maintainer has no CFS Lite.** This page collects what is known so someone who has one
can try, with an AI assistant doing the heavy reading. Read `AGENTS.md` (hard rules) first. Everything below marked
*(inferred)* is unverified.

## The goal
The same "3 + 4" layout as the Nano build: lanes 1–3 bare spools (`T0`–`T2`), and a **CFS Lite** feeding **lane 4**
through a 4-to-1 hub (`T3`–`T6` = Lite slots A–D).

## Why it's harder than the Nano
| | CFS Nano | CFS Lite |
|---|---|---|
| Stock i8 support | Detected and drivable, but **not used for printing** (`cfs_nano` not in `feeder_manager` `auto_discover`) | **Fully supported**: the i8 "Combo" is an i8 + Lite (`auto_discover = cfs_lite`) |
| What the firmware does when it attaches | Hybrid state: `quad_rack` stays active, lanes untouched | The closed `quad_lite_wrapper` engine takes over **all four lanes**, overrides `BOX_*` commands and the Tnn map, and hard-maps Lite A–D → lanes 1–4 |
| Driver code readable? | Yes: `box_cfs_nano.py`, `extDev.py` | Engine is closed (`quad_lite_wrapper*.so`), so behaviour has to be learned from logs, `strings` names and bus traffic |
| Bus address | `0x35` | `0x31` (CFS-Lite table, broadcast `0xFA`), assigned by stock `auto_addr` |

The Nano works because the firmware leaves it alone. With a Lite, the firmware *wants* it, and switches the whole
printer into "Lite mode". There, lanes 1–3 are expected to be fed from Lite slots, not bare spools.

## Mode flags to watch
`printer.feeder_manager` exposes `lite_box`, `box_active`, `normal_quad_rack` and `quad_active`. Bare-spool mode
(today) is `quad_rack` and `normal_quad_rack: True`. With a Nano attached: `box_active: True, quad_active: True,
normal_quad_rack: False`, with `quad_rack` still serving loads. **Record these flags with the Lite attached; that's
the first thing to learn.**

## Candidate approaches (all *(inferred)*, most promising first)
1. **Stay in bare-spool (`quad_rack`) mode and drive the Lite from our extra**, the way the Nano is driven.
   Questions to answer:
   - Can the Lite takeover be prevented from **our own include**, without editing stock files? Klipper merges
     duplicate config sections, so a later `[feeder_manager]` option (`auto_discover`) may override the stock value.
     Check which options `feeder_manager.cfg` and `box.cfg` really expose.
   - Even if `feeder_manager` doesn't adopt it, does `box_wrapper` / `auto_addr` still attach the Lite at bus level
     (`0x31`) and flip the mode flags?
   - Are the Lite's feed and retract primitives reachable through `box_wrapper.box_action.communication_*` (as for
     the Nano), or only inside the closed `quad_lite` engine?
2. **Let `quad_lite` run, and remap its slots onto lane 4.** Look for a configurable slot→lane map (`box.cfg`,
   `quad_rack.cfg`, the `M8200 L I=n` → `T{n//4+1}{A..D}` path). The string "CFS-lite only support T1X" suggests the
   map is hard-wired, so this is likely a dead end, but cheap to check.
3. **i8 Combo owners (Lite already on lanes 1–4):** adding a Nano to lane 4 is a different project. Lite slot D and
   the Nano would share lane 4, inside the closed `quad_lite` engine. Out of scope here, but notes are welcome.

## A safe investigation plan (with a Lite in hand)
1. Snapshot first: `printer.cfg` and every include, `extras/` listing, `gcode/help` output, `printer.feeder_manager`
   status, and the last 2000 lines of `klippy.log`. Commit the cfg/status snapshots under `recon/lite/`, scrubbed of
   serials and UUIDs.
2. **Power off**, connect the Lite (no hub yet), boot, don't touch anything. Capture: the log around attach, the
   `feeder_manager` flags, `box` status, and a passive bus capture on the printer (`candump -L can0 > lite.candump`,
   **receive-only**). Note which frames the stock engine sends (heartbeat, mode, feed/retract function codes) and
   compare them with the Nano opcodes in `docs/recon.md` (`0x0A`, `0x0C`, `0x0D`, `0x0E`, `0x10`, `0x11`, `0x1F`,
   `0x20`).
3. Use the stock UI to load and unload one Lite slot, with `candump` running. Those frames are your primitives.
4. Only then try sending **read/status** frames from a probe extra (see `klipper/extras/i8_7c_probe.py`). Feed and
   retract come later, hotend cold, output tube disconnected from the head.
5. Write findings into a new section of `docs/recon.md` (or `docs/lite.md`), with timings, and open a PR, even if
   the answer is "no".

## Code you can reuse
- `i8_7c.py` is split into **policy** (swap sequence, muting, sync, checked purge, T3–T6 wrapping) and **Nano
  primitives** (`_feed`, `_retract`, `_stop`, `_preload`, `nano_load`/`nano_unload`). A Lite port should keep the
  policy and swap in a Lite primitive set, ideally behind a small interface (`load(slot)`, `unload(slot)`, `stop()`,
  `sync_feed(mm)`).
- The lane-4 swap sequence, sensor and odometer muting, and recovery (`SEVENC_ENGAGE`) are box-independent.

## Prompt starter for your assistant
> Read `AGENTS.md`, `docs/i8-firmware-notes.md`, `docs/recon.md` and `docs/porting-cfs-lite.md` in this repo. I have
> a SPARKX i8 on firmware `<version>` and a CFS Lite on firmware `<version>`. Follow the safe investigation plan
> step by step. Never send address-set (`0xA0`) or loader (`0x0B`) frames, never edit stock config files, and ask
> me before every restart or any frame that moves filament. Start with step 1 and tell me exactly what to run.

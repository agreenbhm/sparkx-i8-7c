# CLAUDE.md — sparkx-i8-7c

Project: extend the Creality **SPARKX i8** (4-lane single-nozzle colour printer) to **7 colours** by
multiplexing lane 4 with a Creality 4-slot feeder box (CFS Nano preferred), as an open-source,
**no-flash** Klipper add-on + OrcaSlicer profile + printable hardware. Intended to be published and
contributed back to the community.

- Full plan: `docs/plan.md`
- Recon findings / feasibility gate: `docs/recon.md`
- Hardware/firmware facts: `docs/i8-firmware-notes.md`
- Local-only details (printer IP, credentials): `CLAUDE.local.md` (gitignored — never commit)

## Topology ("3 fixed + 1 multiplexed lane")
- Lanes 1–3: bare spools → `T0–T2` (stock fast cam-selector switch, ~1.6 s).
- Lane 4: CFS Nano (4-in/4-out feeder) → 4-in-1 PTFE merger → lane 4 inlet → `T3–T6` (slots A–D). Intra-lane-4 swaps are the slow path:
  cut → unload lane 4 → box retracts old slot → box feeds new slot → reload lane 4 → purge.

## Hard rules
1. **No flashing** MCU firmware, **no modifying Creality binaries** (`*_wrapper.cpython-39.so`).
   Everything ships as an `[include]`-able cfg + Python extras; removing one line returns to stock.
2. **Printer access is read-only unless Brett approves a specific change.** Back up any file
   before touching it; never edit stock `.cfg` files in place (use our own include).
3. **Never send RS485 address-set (`0xA0`) or loader (`0x0B`) frames** to any box.
   Status/read frames first; sniffing is receive-only.
4. **Never hot-plug RS485** — printer powered off for any accessory/cable change (documented to
   kill both boards).
5. No disassembly of Creality `.so` files. `strings`-style name maps and passive bus sniffing only.
6. Keep Brett's employer name/email out of all public artifacts (code, docs, commits, profiles).
   Check `git config user.email` before the first public push.

## Printer environment (stock firmware, Dec 2026)
- OS: Tina 5.0 (OpenWrt 21.02), BusyBox ash, 2-core ARMv7. Hostname `i8-90D7`.
- Klipper: `/usr/share/klipper` (Creality fork `09faed31-dirty`), python `/usr/share/klippy-env/bin/python`.
- Config: `/mnt/user_data/printer_data/config/` (`printer.cfg` includes `box.cfg`, `quad_rack.cfg`,
  `feeder_manager.cfg`, `gcode_macro.cfg`, …). Logs: `/mnt/UDISK/printer_data/logs/klippy.log`.
- Moonraker API on :7125 (read configs/logs/gcodes without SSH), Fluidd on :4408.
- SSH: `root@<printer>` with key auth (Brett's `~/.ssh/id_ed25519`).

## Conventions
- Code: GPL-3.0 (matches Klipper and gitstonelabs/creality-cfs-klipper). CAD: CC-BY-SA, OpenSCAD, parametric.
- Layout: `klipper/` (cfg + extras), `slicer/orca/`, `hardware/`, `docs/`, `recon/` (stock snapshots).

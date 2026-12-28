# AGENTS.md: guide for AI coding assistants (and humans)

Read this before changing code or touching a printer. It applies to Claude Code, Codex, Cursor, Copilot, Aider and
anything else. (`CLAUDE.md` imports this file.)

## What this project is
A **no-flash** Klipper add-on that gives the Creality SPARKX i8 seven colors:
- lanes 1–3 are bare spools (`T0`–`T2`, stock),
- lane 4 is fed by a CFS Nano through a 4-to-1 hub (`T3`–`T6` = Nano slots A–D).

Shipped as `klipper/extras/i8_7c.py` + `klipper/i8_7c.cfg` (enabled by one `[include]` line), plus OrcaSlicer presets
in `slicer/orca/`. User docs: `README.md`. Design: `docs/phase2-design.md`. Evidence and test log: `docs/recon.md`.
Stock firmware facts: `docs/i8-firmware-notes.md`.

## Hard rules (do not break these, even if asked to "just try")
1. **No flashing** of any MCU, box or Nano firmware. **No modifying Creality binaries** (`*_wrapper*.so`), and **no
   disassembling** them. Only `strings`-style name maps, readable `.py` sources, logs and passive bus observation.
2. **Reversible:** everything ships as our own cfg + Python extra. Never edit stock `.cfg` files in place. Removing the
   `[include]` line must return the printer to stock.
3. **Never send bus address-set (`0xA0`) or loader/bootloader (`0x0B`) frames** to any box. Read and status frames
   first, then only the feed and retract primitives the stock driver itself uses.
4. **Never hot-plug** accessory or bus cables. The printer must be powered off. Reported to kill both boards.
5. **A human owns the printer.** Treat it as read-only unless the owner approves a specific change. Before any
   Klipper restart or deploy, confirm the printer is idle and the owner is not mid-test. Back up any file before
   replacing it.
6. **Privacy:** no printer IPs, passwords, serial numbers, UUIDs, or personal names, emails or employers in
   committed files. Put local details in `CLAUDE.local.md` / `*.local.md` (gitignored).
7. **Don't redistribute Creality sources.** Copies for study go in `recon/creality-src/` (gitignored).

## Printer environment (stock i8, firmware 2.0.1.8.1)
- Tina Linux (OpenWrt 21.02), BusyBox `ash`, ARMv7. SSH as `root` (key auth recommended).
- Klipper: `/usr/share/klipper` (Creality fork). Python: `/usr/share/klippy-env/bin/python` (3.9).
  Extras: `/usr/share/klipper/klippy/extras/`. Config: `/mnt/user_data/printer_data/config/`.
  Log: `/mnt/UDISK/printer_data/logs/klippy.log` (its timestamps may be offset from the UI clock).
  G-code files: `/mnt/UDISK/printer_data/gcodes/`.
- Moonraker `:7125` (GET works from the LAN; POST may be rejected), Fluidd `:4408`.
- Send G-code without Moonraker: on the printer, write
  `{"id":1,"method":"gcode/script","params":{"script":"SEVENC_STATUS"}}` + `\x03` to the Unix socket `/tmp/klippy_uds`.
  `gcode/help` lists the commands.
- Accessory bus: Creality's "485" frames (`F7 ADDR LEN STATUS FUNC DATA… CRC8`, poly 0x07) run over **CAN** (`can0`,
  500 kbit/s) on the i8. Nano address `0x35`.

## Deploying a change to `i8_7c.py` (printer idle, owner OK'd)
```sh
cat klipper/extras/i8_7c.py | ssh root@<printer> 'cat > /usr/share/klipper/klippy/extras/i8_7c.py'
ssh root@<printer> 'rm -rf /usr/share/klipper/klippy/extras/__pycache__/i8_7c*; /etc/init.d/klipper restart'
```
`RESTART` / `FIRMWARE_RESTART` do **not** reload Python modules. If Klipper comes up in an error state
(`nozzle_mcu` key298), send `FIRMWARE_RESTART` once.

## Gotchas learned the hard way
- **Klipper command names can't contain digits.** Klipper splits the name at the first digit, so `I8_FOO` → `I8`.
  Use the `SEVENC_` prefix.
- **Every Nano frame costs 2–5 s** on the shared bus (stock heartbeat polling). Prefer one long move over many short
  ones.
- **Fast retract (`0x11 chn len`, len ≤ 255) replies only when the move finishes.** Size the timeout to the move
  (`3 + mm/30` s). A short timeout makes the transport resend, and the Nano rejects the duplicate.
- **Stop a continuous feed with `0x10 chn 02 00`, without setting IDLE first.** The Nano ignores mode changes while
  feeding, which caused a 98 mm overrun.
- **The Nano auto-preloads a newly inserted spool** and rejects every command while it does (status 0x03/0x01). The
  add-on turns auto-preload off during swaps and retries rejected commands.
- **The stock `T3` re-arms `filament_sensor_4` and the lane-4 odometer while printing.** A Nano unload then looks like
  a runout and pauses the print. Mute both after *every* lane-4 select. `pause_enabled=0` is not enough;
  `SET_FILAMENT_SENSOR ... ENABLE=0` is.
- **The print-start self-check feeds every lane** and fails (key 1302) if lane 4 has filament at the sensor but not
  engaged. Recovery: `SEVENC_ENGAGE`.
- **Attaching a Nano enables "box print"**, which breaks print start. The add-on runs
  `BOX_ENABLE_CFS_PRINT ENABLE=0` (`auto_disable_box_print`).
- `0x0A` EXTRUDE_ERR6 replies during sync rounds are harmless.
- **Keep load off the printer's host while it prints.** Don't poll by reading the whole `klippy.log` (often >10 MB)
  or run heavy SSH work mid-print. Host stalls during homing caused an MCU shutdown (key93 "Stepper too far in past")
  while a monitor did exactly that. Use `tail -c` on the log or query the Klipper socket, at most every 30 s.

## Working style
- Hardware tests: idle first, hotend cold where possible, then hot idle, then a short print. Log results with
  timings in `docs/recon.md` (date, what ran, what happened, the fix).
- Keep `i8_7c.py` importable on Python 3.9 and free of extra dependencies.
- Klipper extras are GPL-3.0. Keep the license header.
- Don't invent protocol facts. Mark guesses as *(inferred)* and say how to verify them.

## Open work (good first tasks)
- **Purge tuning (next restart, owner-approved plan):**
  - Add-on Nano-swap purge: `purge_mm` 60 → ~30 in `i8_7c.cfg`. The slicer's prime-tower purge follows each swap
    anyway, so 60 mm double-purges.
  - Stock screen-load flush double-poops: `[smart_flush]` runs 15 slow + 20 fast + `restore_length` 40 = 75 mm, and
    anything over 60 mm adds a second drop. Set `restore_length: 20` (55 mm, one drop) **from our include**. That
    needs `[include i8_7c.cfg]` moved to the end of `printer.cfg`, just above the `SAVE_CONFIG` block: the stock
    `[smart_flush]` section sits below the include and would otherwise win. Back up `printer.cfg` first.
- **CFS Lite port:** see `docs/porting-cfs-lite.md`. Needs someone with a Lite.
- Spool runout of a Nano slot mid-print; resume after a pause during a swap.
- Survival across Creality OTA updates (an `install.sh` / `uninstall.sh`).
- An Orca post-processing script that reports Nano swap count and time.
- Printable Nano mount / spool bar (OpenSCAD, CC-BY-SA).

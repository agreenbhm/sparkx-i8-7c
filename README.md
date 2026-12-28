# sparkx-i8-7c

**Status: research / Phase 0 (recon). Nothing here is ready to install.**

Goal: let the Creality SPARKX i8 print **7 colours** while keeping its fast 4-lane switching for
the main colours. Lanes 1–3 take spools directly; lane 4 is fed by a Creality 4-slot feeder box
(CFS Nano planned), so slots A–D become tools T3–T6.

- No firmware flashing, no modified Creality binaries — a Klipper `[include]` add-on you can remove.
- OrcaSlicer profiles (stock i8 4-colour + 7-colour variant).
- Printable hardware (spool cross bar, mounts), parametric OpenSCAD.

See [`docs/plan.md`](docs/plan.md) for the roadmap and [`docs/i8-firmware-notes.md`](docs/i8-firmware-notes.md)
for what we know about the stock firmware.

## Safety
Never connect or disconnect RS485 accessories while the printer is powered — this is documented to
damage both boards. Use at your own risk; may affect warranty.

## License
Code: GPL-3.0. Hardware/CAD: CC-BY-SA 4.0. (Final license files added before first release.)

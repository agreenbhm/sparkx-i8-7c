# i8_7c.py - 7-color support for the Creality SPARKX i8 using a CFS Nano
#
# Lanes 1-3: bare spools (T0-T2, stock).  Lane 4: CFS Nano slots A-D
# through a 4-to-1 hub (T3-T6).  Switching between Nano slots runs a
# lane-4 changeover: cut/retract, Nano unload old slot, Nano load new slot,
# synchronised extruder+Nano load, purge at the chute.
#
# No firmware flashing, no changes to Creality files: drives the Nano via
# Creality's own extDev primitives and stock G-code commands.  Never sends
# address-set (0xA0) or loader (0x0B) frames.
#
# Command names must not contain digits (Klipper splits the name at the
# first digit: "SEVENC_LANE4_X" -> "SEVENC_LANE"), hence SEVENC_ and no digits.
#
# Copyright (C) 2026  sparkx-i8-7c contributors
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import logging
import math
import os
import re

from .extDev import ExternDevMgr, EXT_DEV_NANO, gChn_map

SLOTS = ('A', 'B', 'C', 'D')
NANO_ADDR = 0x35
CMD_RETRUDE_PROCESS = b'\x11'
CMD_FILAMENT_PRELOAD = b'\x0D'
CMD_EXTRUDE_PROCESS = b'\x10'
UNCLAMP_TIMEOUT = 5
RES_OK = 0x00
RESULTS = {0x00: 'OK', 0x03: 'TIMEOUT_0x03', 0x0A: 'EXTRUDE_ERR6',
           0x0E: 'EXTRUDE_ERR9', 0xFF: 'NO_RESPONSE'}
LANE4_TNN = 'T1D'
TOOLS = ('T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6')
# rough names for the console colour map (nearest RGB)
COLOR_NAMES = (
    ('black', (0, 0, 0)), ('gray', (128, 128, 128)), ('white', (255, 255, 255)),
    ('red', (220, 0, 0)), ('orange', (255, 128, 0)), ('yellow', (255, 230, 0)),
    ('green', (0, 170, 0)), ('cyan', (0, 230, 230)), ('light cyan', (128, 255, 255)),
    ('light blue', (150, 200, 255)), ('blue', (0, 0, 230)),
    ('purple', (130, 0, 200)), ('pink', (255, 120, 190)),
    ('brown', (120, 70, 20)), ('beige', (220, 215, 180)))


def _hex_rgb(text):
    m = re.search(r'([0-9A-Fa-f]{6})\s*$', str(text).strip())
    if not m:
        return None
    h = m.group(1)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _color_name(rgb):
    return min(COLOR_NAMES, key=lambda nc: sum((a - b) ** 2 for a, b
                                               in zip(rgb, nc[1])))[0]


class ChangeError(Exception):
    pass


class GripError(ChangeError):
    pass


class I8SevenColor:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        # --- configuration -------------------------------------------
        self.sensor_name = config.get(
            'lane_sensor', 'filament_switch_sensor filament_sensor_4')
        self.sensor_short = self.sensor_name.split()[-1]
        self.tool_map = {}
        for i, tool in enumerate(('T3', 'T4', 'T5', 'T6')):
            slot = config.get('slot_' + tool.lower(), SLOTS[i]).strip().upper()
            if slot not in SLOTS:
                raise config.error("%s: slot for %s must be A-D" % (self.name, tool))
            self.tool_map[tool] = slot
        self.wrap_tools = config.getboolean('wrap_tools', False)
        self.auto_disable = config.getboolean('auto_disable_box_print', True)
        self.rate = config.getfloat('nano_rate', 2.8, above=0.5)
        self.load_max = config.getint('load_max_mm', 600, minval=100, maxval=1000)
        self.load_fast_until = config.getint('load_fast_until_mm', 240, minval=0)
        self.load_past_sensor = config.getint('load_past_sensor_mm', 40,
                                              minval=0, maxval=80)
        self.park_extra = config.getint('park_behind_mm', 120, minval=40, maxval=300)
        # fast Nano moves (straight feed 0x10/00 + stop 0x10/02, fast
        # retract 0x11/len); False = slow 0x10/05 + 0x1F only
        self.fast_moves = config.getboolean('fast_moves', True)
        self.fast_load_timeout = config.getfloat('fast_load_timeout', 20.,
                                                 minval=3., maxval=40.)
        # straight-feed speed once moving (bench: ~33 mm/s incl. ~1 s spin-up)
        self.fast_rate = config.getfloat('fast_rate', 30., minval=5., maxval=60.)
        # drop duplicate back-to-back IDLE / unclamp frames and skip unclamping
        # between nano_load and sync_load on the same slot
        self.trim_redundant_frames = config.getboolean(
            'trim_redundant_frames', False)
        # True: toggle Nano auto-preload off/on around every swap (today).
        # False: keep it off across swaps while printing, restore when print
        # pauses/ends or on any swap error.
        self.preload_per_swap = config.getboolean('preload_per_swap', True)
        self._preload_held_off = False
        # measuring-wheel distance checks (each read can take ~6 s on a busy bus)
        self.verify_wheel = config.getboolean('verify_wheel', False)
        # lane-4 odometer pulses required during the purge (0 = no check)
        self.min_purge_pulses = config.getint('min_purge_pulses', 2, minval=0)
        # lane-4 odometer pulses per mm of filament: ~0.3 measured (60 mm
        # purge -> 17-19 pulses). Below half the expected count we warn.
        self.purge_pulses_per_mm = config.getfloat('purge_pulses_per_mm', 0.3,
                                                   minval=0.)
        # retract that clears the lane-4 sensor from the lane drive (measured 40)
        self.unload_clear_mm = config.getint('unload_clear_mm', 40, minval=20,
                                             maxval=120)
        self.sync_count = config.getint('sync_count', 6, minval=1, maxval=12)
        self.sync_e = config.getfloat('sync_e_mm', 13., minval=1., maxval=45.)
        self.sync_e_speed = config.getfloat('sync_e_speed', 180., above=0.)
        self.sync_box = config.getint('sync_nano_mm', 14, minval=5, maxval=40)
        # False: skip IDLE+stop frames between consecutive sync rounds and
        # unclamp once after the loop (still stops mid-loop on error != ERR6)
        self.sync_stop_each_round = config.getboolean(
            'sync_stop_each_round', True)
        self.purge_mm = config.getfloat('purge_mm', 60., minval=0., maxval=300.)
        self.purge_speed = config.getfloat('purge_speed', 240., above=0.)
        self.cut_retract = config.getfloat('cut_retract_mm', 50., minval=0., maxval=100.)
        self.cut_retract_speed = config.getfloat('cut_retract_speed', 600.,
                                                 above=0.)
        # True: when already at print temp and lane 4 holds filament, go
        # straight to cut instead of detouring to the chute for M109 first.
        self.skip_warm_chute_before_cut = config.getboolean(
            'skip_warm_chute_before_cut', False)
        # True: queue the cut->chute travel without M400 so it runs in
        # parallel with nano_unload (M400 still runs before sync_load).
        self.overlap_chute_unload = config.getboolean(
            'overlap_chute_unload', False)
        # True: skip redundant post-load go_chute move and _select_lane4 when
        # the head is already at/headed to the chute and selector is on T1D.
        self.skip_redundant_select = config.getboolean(
            'skip_redundant_select', False)
        # optional pre-cut retract to pull hot filament out of the melt zone
        # before cutting only the deformed tip (0 = off, keeps today's cut).
        # Requires a measured blade_to_nozzle_mm and a configurable safety
        # margin (default 5 mm, minimum 2 mm) so the cutter cannot close on
        # air and send an uncut tip into the hub.
        self.blade_to_nozzle = config.getfloat(
            'blade_to_nozzle_mm', 0., minval=0., maxval=80.)
        self.retract_before_cut_margin = config.getfloat(
            'retract_before_cut_margin_mm', 5., minval=2., maxval=30.)
        self.retract_before_cut = config.getfloat(
            'retract_before_cut_mm', 0., minval=0., maxval=60.)
        self.retract_before_cut_speed = config.getfloat(
            'retract_before_cut_speed', 1800., above=0.)
        self.retract_before_cut_dwell = config.getfloat(
            'retract_before_cut_dwell', 0., minval=0., maxval=10.)
        if self.retract_before_cut > 0.:
            if self.blade_to_nozzle <= 0.:
                raise config.error(
                    "%s: retract_before_cut_mm requires blade_to_nozzle_mm "
                    "to be measured and set (> 0)" % (self.name,))
            max_retract = self.blade_to_nozzle - self.retract_before_cut_margin
            if self.retract_before_cut > max_retract:
                raise config.error(
                    "%s: retract_before_cut_mm (%.1f) must be <= "
                    "blade_to_nozzle_mm - retract_before_cut_margin_mm (%.1f) "
                    "so the tip stays below the cutter blade"
                    % (self.name, self.retract_before_cut, max_retract))
        self.blade_to_gears = config.getfloat(
            'blade_to_gears_mm', 30., minval=10., maxval=80.)
        # fast_push: select lane 4 before straight feed, start extruder early
        # so it is turning before the tip hits the gears, stop Nano early when
        # extruder < fast_rate, absorb stop-ack latency inside pre-blade room.
        self.fast_push = config.getboolean('fast_push', False)
        fps_cfg = config.getfloat('fast_push_speed', None,
                                  minval=5., maxval=40.)
        if fps_cfg is not None and fps_cfg > self.fast_rate:
            raise config.error(
                "%s: fast_push_speed (%.1f mm/s) must be <= fast_rate "
                "(%.1f mm/s) so the extruder does not outrun the clamped Nano"
                % (self.name, fps_cfg, self.fast_rate))
        self.fast_push_speed = (min(30., self.fast_rate)
                                if fps_cfg is None else fps_cfg)
        self.fast_push_mm = config.getfloat(
            'fast_push_mm', 12., minval=2., maxval=25.)
        self.fast_push_lead_mm = config.getfloat(
            'fast_push_lead_mm', 10., minval=0., maxval=20.)
        self.fast_push_stop_allowance = config.getfloat(
            'fast_push_stop_allowance', 0.30, minval=0., maxval=0.80)
        self.fast_push_max_surplus = config.getfloat(
            'fast_push_max_surplus_mm', 8., minval=0., maxval=20.)
        self.fast_push_max_stop_latency = config.getfloat(
            'fast_push_max_stop_latency', 0.50, minval=0.05, maxval=1.50)
        self.fast_push_approach_mm = config.getfloat(
            'fast_push_approach_mm', 5., minval=2., maxval=20.)
        # Creality comment puts real straight-feed speed up to 37 mm/s; used
        # to bound early-contact overshoot and report worst-case surplus.
        self.fast_push_max_nano_rate = config.getfloat(
            'fast_push_max_nano_rate', 37., minval=10., maxval=60.)
        # Initial estimate for lookahead/BUFFER_TIME_START delay (0.25 s in
        # mainline Klipper; Creality's fork is inferred). Measured at runtime
        # via toolhead.get_last_move_time() and mcu.estimated_print_time().
        self.fast_push_start_delay = config.getfloat(
            'fast_push_start_delay', 0.25, minval=0., maxval=0.80)
        self._e_start_delay_est = self.fast_push_start_delay
        # Auto-disable fast_push for the rest of a print after N consecutive
        # failed pushes (late start, late stop, or no grip); 0 = never.
        self.fast_push_max_failures = config.getint(
            'fast_push_max_failures', 2, minval=0, maxval=20)
        self._fast_push_consec_fails = 0
        self._fast_push_disabled_for_print = False
        self._fast_push_filename = None
        self._fast_push_saw_not_printing = True
        self._fp_print_stats = self._new_fp_stats()
        # Below the blade (where the cut-off stub starts) default is safe
        # purge_speed; fast_fill_below_blade opts into fast fill in slicer mode.
        self.fast_fill_below_blade = config.getboolean(
            'fast_fill_below_blade', False)
        self._config_error = config.error
        self.purge_mode = config.get('purge_mode', 'chute').strip().lower()
        if self.purge_mode not in ('chute', 'slicer'):
            raise config.error(
                "%s: purge_mode must be 'chute' or 'slicer' (got %r)"
                % (self.name, self.purge_mode))
        self.default_temp = config.getfloat('default_temp', 220., minval=180., maxval=300.)
        self.z_hop = config.getfloat('z_hop', 2., minval=0., maxval=10.)
        self.travel_speed = config.getfloat('travel_speed', 12000., above=0.)
        # default: stock purge position from [box] extrude_pos_x / extrude_pos_y
        self.chute_x = config.getfloat('chute_x', None)
        self.odometer_name = config.get('lane4_odometer', 'position_4')
        self.odo_was_enabled = None
        self.change_started_printing = False
        self.chute_y = config.getfloat('chute_y', None)
        self.pre_cut_x = config.getfloat('pre_cut_x', None)
        self.pre_cut_y = config.getfloat('pre_cut_y', None)
        if self.fast_push:
            self._validate_fast_push(config)
        if self.purge_mode == 'slicer':
            self._validate_slicer_mode(config)
        cfg_dir = os.path.dirname(self.printer.get_start_args()['config_file'])
        self.state_path = config.get('state_file',
                                     os.path.join(cfg_dir, 'i8_7c_state.json'))
        # print-start colour map from the G-code's filament_colour list
        self.color_map_enabled = config.getboolean('color_map', True)
        self.color_mismatch = config.getint('color_mismatch_distance', 120,
                                            minval=0, maxval=442)
        self.color_map = {}
        self._mapped_file = None
        # --- runtime ---------------------------------------------------
        self.mgr = ExternDevMgr(config)
        self.lane4_slot = self._load_state()
        self.orig_tools = {}
        self.in_change = False
        self.gcode = self.printer.lookup_object('gcode')
        self.printer.register_event_handler('klippy:ready', self._handle_ready)
        for cmd, fn, desc in (
                ('SEVENC_STATUS', self.cmd_STATUS, "i8-7c: show lane-4 / Nano state"),
                ('SEVENC_SET_SLOT', self.cmd_SET_SLOT,
                 "i8-7c: record which Nano slot is on lane 4 (SLOT=A-D|NONE)"),
                ('SEVENC_CHANGE', self.cmd_LANE4_CHANGE,
                 "i8-7c: change lane 4 to Nano SLOT=A-D"),
                ('SEVENC_NANO_UNLOAD', self.cmd_NANO_UNLOAD,
                 "i8-7c: park SLOT behind the hub"),
                ('SEVENC_NANO_LOAD', self.cmd_NANO_LOAD,
                 "i8-7c: feed SLOT to the lane-4 sensor"),
                ('SEVENC_NANO_STOP', self.cmd_NANO_STOP,
                 "i8-7c: stop + unclamp SLOT"),
                ('SEVENC_NANO_UNLOAD_ALL', self.cmd_NANO_UNLOAD_ALL,
                 "i8-7c: retract every Nano slot [MM=250] [SLOTS=ABCD] and "
                 "release it, ready to wind out (lane 4 must be unloaded)"),
                ('SEVENC_BENCH_FEED', self.cmd_BENCH_FEED,
                 "i8-7c bench: Nano continuous feed SLOT for SECONDS, "
                 "report wheel distance"),
                ('SEVENC_BENCH_RETRACT', self.cmd_BENCH_RETRACT,
                 "i8-7c bench: Nano fast retract SLOT MM, report wheel "
                 "distance/time"),
                ('SEVENC_BENCH_PUSH', self.cmd_BENCH_PUSH,
                 "i8-7c bench: test fast_push across SLOTS, SPEEDS and "
                 "REPEAT at the chute (idle only)"),
                ('SEVENC_ENGAGE', self.cmd_ENGAGE,
                 "i8-7c: pull the lane-4 slot (at the lane drive) into the "
                 "nozzle: sync load + purge [SLOT=A-D]")):
            self.gcode.register_command(cmd, fn, desc=desc)

    # ------------------------------------------------------------------
    # startup
    # ------------------------------------------------------------------
    def _handle_ready(self):
        if self.auto_disable:
            self.reactor.register_timer(self._box_print_timer,
                                        self.reactor.monotonic() + 10.)
        if self.color_map_enabled:
            self.reactor.register_timer(self._color_map_timer,
                                        self.reactor.monotonic() + 5.)
        # make sure auto-preload is on after any interrupted changeover
        self.reactor.register_timer(self._startup_preload,
                                    self.reactor.monotonic() + 20.)
        if not self.preload_per_swap:
            self.reactor.register_timer(self._preload_restore_timer,
                                        self.reactor.monotonic() + 5.)
        if self.fast_push:
            self._check_fast_push_runtime()
            self.reactor.register_timer(self._fast_push_session_timer,
                                        self.reactor.monotonic() + 3.)
        if self.wrap_tools:
            for tool in ('T3', 'T4', 'T5', 'T6'):
                self.orig_tools[tool] = self.gcode.register_command(tool, None)
                self.gcode.register_command(
                    tool, (lambda gcmd, t=tool: self._cmd_tool(t, gcmd)))
            logging.info("i8_7c: wrapped T3-T6 (originals: %s)",
                         {k: v is not None for k, v in self.orig_tools.items()})

    def _startup_preload(self, eventtime):
        if self._nano_ok():
            if not self._preload_held_off and not self.in_change:
                self._preload(True)
            return self.reactor.NEVER
        return eventtime + 10.

    def _preload_restore_timer(self, eventtime):
        try:
            if (self._preload_held_off and not self.in_change
                    and self._print_state() != 'printing'):
                self._preload(True)
                self._preload_held_off = False
        except Exception:
            logging.exception("i8_7c: preload restore failed")
        return eventtime + 5.

    def _box_print_timer(self, eventtime):
        # Stock firmware enables "box print" on every Nano attach, which
        # breaks the quad_rack print-start material lookup.  Keep it off.
        try:
            if not self._printing(eventtime) and not self.in_change:
                box = self.printer.lookup_object('box', None)
                bs = box.box_action.box_state if box is not None else None
                if (bs is not None and bs.Tn_data.get('state') == 'connect'
                        and str(bs.Tn_data.get('enable', 0)) == '1'):
                    logging.info("i8_7c: disabling box print after Nano attach")
                    self.gcode.run_script("BOX_ENABLE_CFS_PRINT ENABLE=0")
        except Exception:
            logging.exception("i8_7c: box print auto-disable failed")
        return eventtime + 5.

    # ------------------------------------------------------------------
    # colour map
    # ------------------------------------------------------------------
    def _color_map_timer(self, eventtime):
        try:
            ps = self.printer.lookup_object('print_stats').get_status(eventtime)
            fn = ps.get('filename') or None
            if ps.get('state') == 'printing' and fn and fn != self._mapped_file:
                self._mapped_file = fn
                self.color_map = self._read_colors(fn)
                if self.color_map:
                    self.gcode.respond_info(self._color_map_text(eventtime))
            elif ps.get('state') not in ('printing', 'paused'):
                self._mapped_file = None
        except Exception:
            logging.exception("i8_7c: colour map failed")
        return eventtime + 3.

    def _read_colors(self, filename):
        """filament_colour from the slicer's settings block (at the end of
        Orca / Creality Print files)."""
        vsd = self.printer.lookup_object('virtual_sdcard')
        path = os.path.join(vsd.sdcard_dirname, filename)
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2 * 1024 * 1024))
            tail = f.read().decode('utf-8', 'replace')
        m = re.search(r'^; filament_colou?r = (.+)$', tail, re.M)
        if not m:
            return {}
        cols = [c.strip().strip('"') for c in m.group(1).split(';')]
        return {TOOLS[i]: c for i, c in enumerate(cols[:len(TOOLS)])
                if _hex_rgb(c)}

    def _nano_colors(self, eventtime):
        """Slot colours the Nano reports (set on the touchscreen or by
        RFID); None for unknown."""
        out = {}
        try:
            box = self.printer.lookup_object('box', None)
            vals = box.get_status(eventtime)['T1']['color_value']
            for slot, v in zip(SLOTS, vals):
                out[slot] = _hex_rgb(v) if str(v) not in ('unknown', '-1') \
                    else None
        except Exception:
            pass
        return out

    def _color_map_text(self, eventtime):
        parts, warn = [], []
        nano = self._nano_colors(eventtime)
        for tool in TOOLS:
            col = self.color_map.get(tool)
            if col is None:
                continue
            rgb = _hex_rgb(col)
            if tool in self.tool_map:
                slot = self.tool_map[tool]
                where = 'Nano ' + slot
                have = nano.get(slot)
                if have is not None and self.color_mismatch and (
                        sum((a - b) ** 2 for a, b in zip(rgb, have)) ** 0.5
                        > self.color_mismatch):
                    warn.append("%s wants %s (%s) but Nano %s is set to %s"
                                % (tool, _color_name(rgb), col, slot,
                                   _color_name(have)))
            else:
                where = 'lane %d' % (TOOLS.index(tool) + 1)
            parts.append("%s %s %s %s" % (tool, where, col, _color_name(rgb)))
        text = "i8-7c color map:\n  " + "\n  ".join(parts)
        if warn:
            text += "\n  !! CHECK SPOOLS: " + "\n  !! ".join(warn)
        return text

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------
    def _load_state(self):
        try:
            with open(self.state_path) as f:
                slot = json.load(f).get('lane4_slot')
            return slot if slot in SLOTS else None
        except Exception:
            return None

    def _save_state(self):
        tmp = self.state_path + '.tmp'
        try:
            with open(tmp, 'w') as f:
                json.dump({'lane4_slot': self.lane4_slot}, f)
            os.rename(tmp, self.state_path)
        except Exception:
            logging.exception("i8_7c: saving state failed")

    def get_status(self, eventtime):
        return {'lane4_slot': self.lane4_slot or 'none',
                'in_change': self.in_change,
                'tools_wrapped': bool(self.orig_tools),
                'color_map': dict(self.color_map)}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _printing(self, eventtime=None):
        ps = self.printer.lookup_object('print_stats')
        st = ps.get_status(eventtime or self.reactor.monotonic()).get('state')
        return st in ('printing', 'paused')

    def _print_state(self):
        ps = self.printer.lookup_object('print_stats')
        return ps.get_status(self.reactor.monotonic()).get('state')

    def _check_abort(self):
        # A pause/cancel from stock code (runout, air-print, user) under a
        # running change: stop at once instead of carrying on with a nozzle
        # that the pause is cooling down.
        if self.change_started_printing and self._print_state() != 'printing':
            raise ChangeError("print %s during lane-4 change"
                              % (self._print_state(),))

    def _odometer(self):
        return self.printer.lookup_object(
            'filament_odometer ' + self.odometer_name, None)

    def _mute_lane4(self):
        # Stock T3 (lane-4 select) re-arms runout pause and the air-print
        # odometer while printing; our Nano moves make both fire.  Disable
        # them after every select, for the rest of the change.
        self._run("SET_FILAMENT_SENSOR SENSOR=%s ENABLE=0" % (self.sensor_short,))
        odo = self._odometer()
        if odo is not None and getattr(odo, 'enabled', False):
            if self.odo_was_enabled is None:
                self.odo_was_enabled = True
            odo.set_enabled(False)

    def _unmute_lane4(self):
        odo = self._odometer()
        if odo is not None and self.odo_was_enabled:
            odo.set_enabled(True)
        self.odo_was_enabled = None
        self._run("SET_FILAMENT_SENSOR SENSOR=%s ENABLE=1" % (self.sensor_short,))

    def _sensor(self):
        sens = self.printer.lookup_object(self.sensor_name)
        return bool(sens.get_status(self.reactor.monotonic())
                    .get('filament_detected'))

    def _nano_ok(self):
        box = self.printer.lookup_object('box', None)
        if box is None:
            return False
        try:
            st = box.get_status(self.reactor.monotonic())
        except Exception:
            return False
        return st.get('type') == 'CFS-Nano' and st.get('state') == 'connect'

    def _current_tnn(self):
        qr = self.printer.lookup_object('quad_rack', None)
        if qr is None:
            return None
        return qr.get_status(self.reactor.monotonic()).get('current_tnn')

    def _res(self, code):
        return RESULTS.get(code, 'ERR_0x%02X' % (code,))

    def _wait(self, mm):
        self.reactor.pause(self.reactor.monotonic() + mm / self.rate + 1.0)

    def _set_idle(self):
        box = self.printer.lookup_object('box', None)
        try:
            box.box_action.communication_set_box_mode(NANO_ADDR, "IDLE",
                                                       get_info=False)
        except Exception:
            logging.exception("i8_7c: set IDLE failed")

    def _unclamp(self, slot):
        # Same frame as extDev.unclamp_filament but with a short timeout.
        self._set_idle()
        resp = self.mgr._msg_fd.send_data(
            bytes([NANO_ADDR]), CMD_RETRUDE_PROCESS, UNCLAMP_TIMEOUT,
            retry_cnt=1, data=gChn_map[slot] + b'\x02', debug=True)
        return self.mgr.resp_handle(resp)

    def _stop(self, slot):
        # extDev.stop_extrude uses a 150 s timeout and the Nano does not answer
        # it after a stalled extrude -> the changeover hung 155 s.  Same frame
        # (0x11, chn, stage 2), short timeout, IDLE first.
        self._set_idle()
        resp = self.mgr._msg_fd.send_data(
            bytes([NANO_ADDR]), CMD_RETRUDE_PROCESS, UNCLAMP_TIMEOUT,
            retry_cnt=1, data=gChn_map[slot] + b'\x02')
        return self.mgr.resp_handle(resp)

    def _fast_push_plan(self, v_ext=None):
        """Compute fast_push timing, pre-blade room, surplus and 37 mm/s
        early-contact overshoot for extruder speed v_ext (mm/s)."""
        v_ext = self.fast_push_speed if v_ext is None else float(v_ext)
        v_nano = self.fast_rate
        v_max = max(v_nano, self.fast_push_max_nano_rate)
        d_gears = float(self.load_past_sensor)
        d_fast_room = max(0., self.blade_to_gears - self.fast_push_approach_mm)
        t_contact = d_gears / v_nano
        lead_mm = min(self.fast_push_lead_mm, d_gears)
        t_start_e = max(0., (d_gears - lead_mm) / v_nano)
        t_lead = t_contact - t_start_e
        e_lead = v_ext * t_lead
        t_allow = min(self.fast_push_stop_allowance,
                      d_fast_room / v_ext if v_ext > 0. else 0.)
        if v_ext < v_nano:
            dv = v_nano - v_ext
            t_allow = min(t_allow, self.fast_push_max_surplus / dv)
            surplus_left = max(0., self.fast_push_max_surplus - dv * t_allow)
            t_push_surplus = surplus_left / dv
        else:
            t_push_surplus = float('inf')
        t_push_room = max(0., (d_fast_room / v_ext) - t_allow)
        t_push_nano = d_fast_room / v_nano
        t_push = max(0., min(self.fast_push_mm / v_ext, t_push_room,
                             t_push_nano, t_push_surplus))
        e_coupled = v_ext * t_push
        e_allow = v_ext * t_allow
        e_total = e_lead + e_coupled + e_allow
        dt_early = max(0., d_gears / v_nano - d_gears / v_max)
        t_contact_max = d_gears / v_max
        e_active_early = max(0., t_contact - max(t_start_e, t_contact_max))
        overshoot_37 = v_ext * e_active_early
        return {
            'v_ext': v_ext,
            'v_nano': v_nano,
            'v_max': v_max,
            'd_fast_room': d_fast_room,
            't_contact': t_contact,
            't_start_e': t_start_e,
            't_lead': t_lead,
            't_push': t_push,
            't_allow': t_allow,
            'e_lead': e_lead,
            'e_coupled': e_coupled,
            'e_allow': e_allow,
            'e_total': e_total,
            'ext_total_mm': e_coupled + e_allow,
            'dt_early': dt_early,
            'overshoot_37_mm': overshoot_37,
        }

    def _validate_fast_push(self, config):
        if not self.fast_moves:
            raise config.error(
                "%s: fast_push requires fast_moves: True" % (self.name,))
        d_fast_room = self.blade_to_gears - self.fast_push_approach_mm
        if d_fast_room <= 0.:
            raise config.error(
                "%s: fast_push_approach_mm (%.1f) must be < blade_to_gears_mm "
                "(%.1f)" % (self.name, self.fast_push_approach_mm,
                            self.blade_to_gears))
        allow_mm = self.fast_push_speed * self.fast_push_stop_allowance
        if allow_mm >= d_fast_room:
            raise config.error(
                "%s: fast_push_speed * fast_push_stop_allowance (%.1f mm) "
                "must be < pre-blade fast room (%.1f mm = blade_to_gears_mm "
                "- fast_push_approach_mm)"
                % (self.name, allow_mm, d_fast_room))
        plan = self._fast_push_plan(self.fast_push_speed)
        if plan['ext_total_mm'] <= 0.:
            raise config.error(
                "%s: fast_push leaves no coupled push travel (check "
                "fast_push_max_surplus_mm and fast_push_stop_allowance)"
                % (self.name,))

    def _new_fp_stats(self):
        return {
            'attempts': 0,
            'ok': 0,
            'late_start': 0,
            'late_stop': 0,
            'no_grip': 0,
            'fallback': 0,
            'ack_times': [],
            'start_delays': [],
        }

    def _median(self, vals):
        s = sorted(vals)
        n = len(s)
        if not n:
            return 0.
        mid = n // 2
        return s[mid] if (n % 2 == 1) else 0.5 * (s[mid - 1] + s[mid])

    def _fmt_mmm(self, vals):
        if not vals:
            return "n/a"
        return "%.2f/%.2f/%.2f" % (min(vals), self._median(vals), max(vals))

    def _fast_push_session_timer(self, eventtime):
        try:
            st = self.printer.lookup_object('print_stats').get_status(
                eventtime).get('state')
            if st not in ('printing', 'paused'):
                self._fast_push_saw_not_printing = True
        except Exception:
            logging.exception("i8_7c: fast_push session timer failed")
        return eventtime + 3.

    def _maybe_reset_fast_push_for_print(self):
        ps = self.printer.lookup_object('print_stats').get_status(
            self.reactor.monotonic())
        st = ps.get('state')
        fn = ps.get('filename') or None
        if st == 'printing':
            if (self._fast_push_saw_not_printing
                    or (fn is not None and fn != self._fast_push_filename)):
                self._fast_push_consec_fails = 0
                self._fast_push_disabled_for_print = False
                self._fast_push_filename = fn
                self._fast_push_saw_not_printing = False
                self._fp_print_stats = self._new_fp_stats()
        elif st not in ('printing', 'paused'):
            self._fast_push_saw_not_printing = True

    def _record_fp_outcome(self, outcome, gcmd, fp=None):
        """Record an in-print fast_push attempt and disable fast_push for the
        rest of the print after fast_push_max_failures consecutive failures."""
        if not self.change_started_printing:
            return
        st = self._fp_print_stats
        st['attempts'] += 1
        if fp is not None and not fp.get('fallback'):
            st['ack_times'].append(fp['t_ack'])
            st['start_delays'].append(fp['start_delay'])
        if outcome == 'ok':
            st['ok'] += 1
            self._fast_push_consec_fails = 0
            return
        if outcome in st:
            st[outcome] += 1
        if outcome in ('late_start', 'late_stop', 'no_grip', 'fallback'):
            self._fast_push_consec_fails += 1
            if (self.fast_push_max_failures > 0
                    and not self._fast_push_disabled_for_print
                    and self._fast_push_consec_fails
                    >= self.fast_push_max_failures):
                self._fast_push_disabled_for_print = True
                extra = ""
                if (self.purge_mode == 'slicer'
                        and not self._slow_sync_slicer_ok()):
                    extra = (" (switching to chute path because slow sync "
                             "cannot meet the 4-pulse slicer grip floor)")
                msg = (
                    "i8-7c: %d consecutive fast_push failures (last: %s) -- "
                    "disabling fast_push for the rest of this print and "
                    "using slow sync%s"
                    % (self._fast_push_consec_fails, outcome, extra))
                logging.warning(msg)
                if gcmd is not None:
                    gcmd.respond_info(msg)

    def _slicer_push_past_gears(self, use_fast_push=None):
        use_fp = self.fast_push if use_fast_push is None else use_fast_push
        if use_fp:
            plan = self._fast_push_plan(self.fast_push_speed)
            # Reserve 37 mm/s early-contact overshoot so even a fast Nano
            # stays inside the emptied space (30 + L).
            return plan['ext_total_mm'] + plan['overshoot_37_mm']
        return self.sync_count * self.sync_e

    def _slicer_fill_mm(self, use_fast_push=None):
        return ((self.blade_to_gears + self.retract_before_cut)
                - self._slicer_push_past_gears(use_fast_push=use_fast_push))

    def _slow_sync_slicer_ok(self):
        """True if slow sync_load leaves enough room in the emptied space to
        satisfy the slicer-mode grip-check floor."""
        push_past_gears = self._slicer_push_past_gears(use_fast_push=False)
        push_past_blade = max(0., push_past_gears - self.blade_to_gears)
        if push_past_blade >= self.retract_before_cut:
            return False
        fill_mm = self._slicer_fill_mm(use_fast_push=False)
        if self.min_purge_pulses > 0 and self.purge_pulses_per_mm > 0.:
            min_expect = max(4.0, float(self.min_purge_pulses * 2),
                             float(self.min_purge_pulses + 2))
            if fill_mm * self.purge_pulses_per_mm < min_expect:
                return False
        return True

    def _validate_slicer_mode(self, config):
        if self.blade_to_nozzle <= 0.:
            raise config.error(
                "%s: purge_mode=slicer requires blade_to_nozzle_mm to be "
                "measured and set (> 0)" % (self.name,))
        if self.retract_before_cut <= 0.:
            raise config.error(
                "%s: purge_mode=slicer requires retract_before_cut_mm > 0"
                % (self.name,))
        if self.purge_mm <= 0.:
            raise config.error(
                "%s: purge_mode=slicer requires purge_mm > 0 for idle/cold "
                "swaps and chute fallback" % (self.name,))
        push_past_gears = self._slicer_push_past_gears()
        push_past_blade = max(0., push_past_gears - self.blade_to_gears)
        if push_past_blade >= self.retract_before_cut:
            raise config.error(
                "%s: purge_mode=slicer push past blade (%.1f mm from %.1f mm "
                "total push minus %.1f mm blade_to_gears_mm) must be < "
                "retract_before_cut_mm (%.1f mm) so filament stays in the "
                "emptied space"
                % (self.name, push_past_blade, push_past_gears,
                   self.blade_to_gears, self.retract_before_cut))
        fill_mm = self._slicer_fill_mm()
        if self.min_purge_pulses > 0 and self.purge_pulses_per_mm > 0.:
            min_expect = max(4.0, float(self.min_purge_pulses * 2),
                             float(self.min_purge_pulses + 2))
            expect = fill_mm * self.purge_pulses_per_mm
            if expect < min_expect:
                min_mm = min_expect / self.purge_pulses_per_mm
                raise config.error(
                    "%s: purge_mode=slicer leaves only %.1f mm for the "
                    "extruder-only grip check (~%.1f pulses at %.2f "
                    "pulses/mm, need >= %.1f pulses / >= %.1f mm). Reduce "
                    "sync_count * sync_e_mm, enable fast_push, or increase "
                    "retract_before_cut_mm within blade_to_nozzle_mm - "
                    "retract_before_cut_margin_mm"
                    % (self.name, fill_mm, expect, self.purge_pulses_per_mm,
                       min_expect, min_mm))

    def _chute_pos(self):
        # Stock color-change purge position: [box] extrude_pos_x/y (277,130).
        if self.chute_x is not None and self.chute_y is not None:
            return self.chute_x, self.chute_y
        settings = self.printer.lookup_object('configfile').get_status(
            self.reactor.monotonic()).get('settings', {})
        box = settings.get('box', {})
        return (float(box.get('extrude_pos_x', 277.)),
                float(box.get('extrude_pos_y', 130.)))

    def _pre_cut_pos(self):
        # Stock pre-cut position beside the bed: [box] pre_cut_pos_x/y (-7,130).
        if self.pre_cut_x is not None and self.pre_cut_y is not None:
            return self.pre_cut_x, self.pre_cut_y
        settings = self.printer.lookup_object('configfile').get_status(
            self.reactor.monotonic()).get('settings', {})
        box = settings.get('box', {})
        return (float(box.get('pre_cut_pos_x', -7.)),
                float(box.get('pre_cut_pos_y', 130.)))

    def _box_mode(self):
        # '0' IDLE, '1' PRELOADING, '2' PRINTING, ... (box_cfs_nano mode map)
        box = self.printer.lookup_object('box', None)
        try:
            box.box_action.communication_get_box_state(NANO_ADDR)
            return str(box.box_action.box_state.get_box_mode(NANO_ADDR))
        except Exception:
            logging.exception("i8_7c: reading Nano mode failed")
            return None

    def _wait_not_preloading(self, timeout=30.):
        # Same idea as box_cfs_nano.wait_box_preloading.
        end = self.reactor.monotonic() + timeout
        while self._box_mode() == '1':
            if self.reactor.monotonic() > end:
                raise ChangeError("Nano stuck in PRELOADING mode")
            self.reactor.pause(self.reactor.monotonic() + 2.)

    def _preload(self, enable):
        # A spool inserted mid-changeover makes the Nano auto-preload, and
        # while preloading it rejects every command (0x03/0x01).  Keep
        # auto-preload off while we move filament.
        try:
            # same frame as extDev.filament_ctrl (0x0D, all channels 0x0F,
            # 0x01 enable / 0x00 disable) but with a short timeout
            resp = self.mgr._msg_fd.send_data(
                bytes([NANO_ADDR]), CMD_FILAMENT_PRELOAD, UNCLAMP_TIMEOUT,
                retry_cnt=1, data=b'\x0f' + (b'\x01' if enable else b'\x00'),
                debug=True)
            r = self.mgr.resp_handle(resp)
            logging.info("i8_7c: Nano auto-preload %s -> %s",
                         'on' if enable else 'off', self._res(r))
        except Exception:
            logging.exception("i8_7c: preload control failed")

    def _feed(self, slot, mm):
        # Returns the Nano result.  A rejection that comes back immediately is
        # not a stall: wait out any preloading and retry (max 3x).
        for attempt in range(3):
            t0 = self.reactor.monotonic()
            r = self.mgr.extrude_filament_slow(EXT_DEV_NANO, slot, mm)
            quick = self.reactor.monotonic() - t0 < 3.
            if r == RES_OK or not quick:
                return r
            logging.warning("i8_7c: feed %s %dmm rejected (%s) mode=%s, retry",
                            slot, mm, self._res(r), self._box_mode())
            self._wait_not_preloading()
            self._set_idle()
        raise ChangeError("slot %s: Nano rejects feed (%s)" % (slot, self._res(r)))

    def _retract(self, slot, mm):
        for attempt in range(3):
            r = self.mgr.retrude_filament_slow(EXT_DEV_NANO, slot, mm)
            if r == RES_OK:
                self._wait(mm)
                return r
            logging.warning("i8_7c: retract %s %dmm rejected (%s) mode=%s, retry",
                            slot, mm, self._res(r), self._box_mode())
            self._wait_not_preloading()
            self._set_idle()
        raise ChangeError("slot %s: Nano rejects retract (%s)" % (slot, self._res(r)))

    def _run(self, script):
        self.gcode.run_script_from_command(script)

    def _select_lane4(self):
        orig = self.orig_tools.get('T3')
        if orig is None:
            self._run("T3")
        else:
            orig(self.gcode.create_gcode_command("T3", "T3", {}))
        if self.in_change:
            self._mute_lane4()
            self._check_abort()
        if self._current_tnn() != LANE4_TNN:
            raise ChangeError("selector did not reach lane 4 (now %s)"
                              % (self._current_tnn(),))

    # ------------------------------------------------------------------
    # Nano motion primitives (raise ChangeError on failure)
    # ------------------------------------------------------------------
    def nano_unload(self, slot):
        if self.fast_moves:
            return self._nano_unload_fast(slot)
        return self._nano_unload_slow(slot)

    def nano_load(self, slot, unclamp=True):
        if self.fast_moves:
            return self._nano_load_fast(slot, unclamp=unclamp)
        return self._nano_load_slow(slot, unclamp=unclamp)

    def _wheel_safe(self, slot):
        if not self.verify_wheel:
            return None
        try:
            return self._wheel(slot)
        except Exception:
            logging.exception("i8_7c: wheel read failed")
            return None

    def _nano_unload_fast(self, slot):
        """One fast retract of clear + park (each Nano frame costs 2-5 s on
        the shared bus), then 20 mm top-ups while the lane-4 sensor still
        sees filament; distance optionally checked with the wheel."""
        t0 = self.reactor.monotonic()
        w0 = self._wheel_safe(slot)
        first = min(255, self.unload_clear_mm + self.park_extra)
        self._set_idle()
        r = self._retract_fast(slot, first, idle=False)
        if r != RES_OK:
            # the move may still have run: let the sensor decide (top-ups
            # below; they error out at load_max if nothing moves)
            logging.warning("i8_7c: fast retract %s %d mm -> %s, checking "
                            "sensor", slot, first, self._res(r))
        self.reactor.pause(self.reactor.monotonic() + 0.5)
        pulled, extra_steps = first, 0
        try:
            while self._sensor():
                self._check_abort()
                if pulled >= self.load_max:
                    raise ChangeError("slot %s: sensor still detects after %d mm "
                                      "retract" % (slot, pulled))
                self._retract_fast(slot, 20, idle=False)
                self.reactor.pause(self.reactor.monotonic() + 1.0)
                pulled += 20
                extra_steps += 1
            if extra_steps:
                # cleared late: still park the full distance behind the hub
                self._retract_fast(slot, self.park_extra, idle=False)
                self.reactor.pause(self.reactor.monotonic()
                                   + self.park_extra / 40. + 0.5)
                pulled += self.park_extra
        finally:
            if not self.trim_redundant_frames:
                self._set_idle()
            self._unclamp(slot)
        w1 = self._wheel_safe(slot)
        moved = (w0 - w1) if (w0 is not None and w1 is not None) else None
        logging.info("i8_7c: fast unload %s total=%d (+%d top-ups) wheel=%s "
                     "in %.1f s", slot, pulled, extra_steps,
                     "%.0f" % moved if moved is not None else "?",
                     self.reactor.monotonic() - t0)
        if moved is not None and moved < 0.6 * pulled:
            raise ChangeError("slot %s: retract only moved %.0f of %d mm "
                              "(snag?)" % (slot, moved, pulled))
        return pulled - self.park_extra, pulled

    def _nano_load_fast(self, slot, unclamp=True):
        """Straight feed until the lane-4 sensor triggers, keep going for
        load_past_sensor mm (timed at fast_rate), then stop."""
        if self._sensor():
            raise ChangeError("lane-4 sensor already detects filament")
        t0 = self.reactor.monotonic()
        w0 = self._wheel_safe(slot)
        if not self.trim_redundant_frames:
            self._set_idle()
        r = self._feed_straight(slot)
        if r != RES_OK:
            logging.warning("i8_7c: straight feed %s -> %s, slow fallback",
                            slot, self._res(r))
            return self._nano_load_slow(slot, unclamp=unclamp)
        start = self.reactor.monotonic()
        hit = False
        aborted = False
        try:
            while self.reactor.monotonic() - start < self.fast_load_timeout:
                if self._sensor():
                    hit = True
                    break
                self._check_abort()
                self.reactor.pause(self.reactor.monotonic() + 0.05)
        except Exception:
            aborted = True
            raise
        finally:
            if hit and self.load_past_sensor:
                # keep the straight feed running for the last stretch to the
                # lane drive (replaces ~15 s of slow feed)
                self.reactor.pause(self.reactor.monotonic()
                                   + self.load_past_sensor / self.fast_rate)
            rs = self._stop_straight(slot)
            if rs != RES_OK:
                logging.warning("i8_7c: straight stop %s, fallback stop",
                                self._res(rs))
                self._stop(slot)
            if aborted:
                self._unclamp(slot)
        t_feed = self.reactor.monotonic() - start
        if not hit:
            # slow, stall-tolerant feed for the rest (jam -> clear error)
            logging.warning("i8_7c: fast load %s: no sensor after %.1f s, "
                            "slow fallback", slot, t_feed)
            self._set_idle()
            return self._nano_load_slow(slot, unclamp=unclamp)
        extra = self.load_past_sensor
        if not self.trim_redundant_frames:
            self._set_idle()
            self._unclamp(slot)
        elif unclamp:
            self._unclamp(slot)
        w1 = self._wheel_safe(slot)
        fed = (w1 - w0) if (w0 is not None and w1 is not None) else -1
        logging.info("i8_7c: fast load %s sensor after %.1f s, wheel %.0f mm "
                     "(incl +%d), total %.1f s", slot, t_feed, fed, extra,
                     self.reactor.monotonic() - t0)
        return fed

    def _nano_unload_slow(self, slot):
        """Retract until lane-4 sensor clears, then park_extra mm more."""
        pulled = 0
        while self._sensor():
            self._check_abort()
            if pulled >= self.load_max:
                raise ChangeError("slot %s: sensor still detects after %d mm "
                                  "retract" % (slot, pulled))
            self._retract(slot, 20)
            pulled += 20
        cleared = pulled
        left = self.park_extra
        while left > 0:
            step = min(40, left)
            self._retract(slot, step)
            pulled += step
            left -= step
        self._unclamp(slot)
        logging.info("i8_7c: unload %s cleared=%d total=%d", slot, cleared, pulled)
        return cleared, pulled

    def _nano_load_slow(self, slot, unclamp=True):
        """Feed in steps until lane-4 sensor triggers, then load_past_sensor."""
        if self._sensor():
            raise ChangeError("lane-4 sensor already detects filament")
        fed = 0
        while True:
            self._check_abort()
            if fed >= self.load_max:
                self._unclamp(slot)
                raise ChangeError("slot %s: sensor not triggered after %d mm "
                                  "(jam at hub?)" % (slot, fed))
            step = 30 if fed < self.load_fast_until else 10
            r = self._feed(slot, step)
            fed += step
            if self._sensor():
                break
            if r not in (RES_OK, 0x03):
                self._unclamp(slot)
                raise ChangeError("slot %s: Nano feed error %s at %d mm"
                                  % (slot, self._res(r), fed))
        extra = self.load_past_sensor
        if extra:
            # pushes up to the lane drive; 0x03 (stall at contact) is expected
            self._feed(slot, extra)
        if not self.trim_redundant_frames:
            self._stop(slot)
            self._unclamp(slot)
        elif unclamp:
            self._unclamp(slot)
        logging.info("i8_7c: load %s fed=%d (+%d)", slot, fed, extra)
        return fed

    def _pause_abortable(self, duration, step=0.05):
        """Pause for duration seconds in short slices, aborting promptly on
        a print pause/cancel."""
        if duration <= 0.:
            return
        end = self.reactor.monotonic() + duration
        while True:
            self._check_abort()
            rem = end - self.reactor.monotonic()
            if rem <= 0.:
                return
            self.reactor.pause(self.reactor.monotonic() + min(step, rem))

    def _check_fast_push_runtime(self):
        """Verify toolhead/mcu timing APIs needed to measure actual extruder
        move start time; fail at ready/bench entry rather than mid-swap."""
        th = self.printer.lookup_object('toolhead', None)
        mcu = self.printer.lookup_object('mcu', None)
        if (th is None or not callable(getattr(th, 'get_last_move_time', None))
                or mcu is None
                or not callable(getattr(mcu, 'estimated_print_time', None))):
            raise self._config_error(
                "%s: fast_push requires toolhead.get_last_move_time() and "
                "mcu.estimated_print_time(), which are unavailable on this "
                "Klipper build" % (self.name,))
        return th, mcu

    def _extruder_accel(self):
        """Extruder-only acceleration limit (mm/s^2) from [extruder] config,
        falling back to Klipper's nozzle/filament ratio or 500 mm/s^2."""
        settings = self.printer.lookup_object('configfile').get_status(
            self.reactor.monotonic()).get('settings', {})
        ext = settings.get('extruder', {})
        if ext.get('max_extrude_only_accel') is not None:
            return float(ext['max_extrude_only_accel'])
        printer_cfg = settings.get('printer', {})
        if printer_cfg.get('max_accel') is not None:
            max_accel = float(printer_cfg['max_accel'])
            nozzle_d = float(ext.get('nozzle_diameter', 0.4))
            fil_d = float(ext.get('filament_diameter', 1.75))
            fil_area = math.pi * (fil_d * 0.5) ** 2
            ratio = (4.0 * nozzle_d * nozzle_d) / fil_area
            return max_accel * ratio
        return 500.

    def _extrude_move_duration(self, mm, speed):
        """Trapezoidal/triangular duration (s) of an extruder-only move."""
        mm = max(0., float(mm))
        speed = float(speed)
        if mm <= 0. or speed <= 0.:
            return 0.
        accel = self._extruder_accel()
        if accel <= 0.:
            return mm / speed
        ramp_mm = (speed * speed) / accel
        if mm >= ramp_mm:
            return mm / speed + speed / accel
        return 2.0 * math.sqrt(mm / accel)

    def _fast_push_load(self, slot, speed=None):
        """Straight-feed load with lane 4 already selected and the extruder
        queued early so motion actually starts before gear contact.

        Measures real lookahead/buffer start delay via toolhead.get_last_move_time()
        and mcu.estimated_print_time(), times the Nano stop from the actual
        extruder schedule, measures real 0x10/02 send-to-ack latency, and
        marks late starts or late/high-surplus stops as failed pushes.

        Records lane4_slot immediately when the sensor triggers. Never sends
        IDLE before 0x10/02. Always stops and unclamps the Nano without hiding
        any original exception.
        """
        if self._sensor():
            raise ChangeError("lane-4 sensor already detects filament")
        toolhead, mcu = self._check_fast_push_runtime()
        plan = self._fast_push_plan(speed)
        v_ext = plan['v_ext']
        move_dur = self._extrude_move_duration(plan['e_total'], v_ext)
        t0 = self.reactor.monotonic()
        if not self.trim_redundant_frames:
            self._set_idle()
        r = self._feed_straight(slot)
        if r != RES_OK:
            logging.warning("i8_7c: fast_push straight feed %s -> %s, "
                            "slow fallback", slot, self._res(r))
            return {'fallback': True, 'reason': 'straight_feed_%s' % self._res(r)}
        start = self.reactor.monotonic()
        hit = False
        t_hit = 0.
        t_ack = 0.
        stop_exc = False
        orig_exc = None
        t_push_eff = plan['t_push']
        t_allow_eff = plan['t_allow']
        start_delay = 0.
        start_offset = 0.
        ext_after_contact_mm = plan['ext_total_mm']
        late_start = False
        try:
            while self.reactor.monotonic() - start < self.fast_load_timeout:
                if self._sensor():
                    hit = True
                    t_hit = self.reactor.monotonic()
                    # New filament is physically past filament_sensor_4 now:
                    # persist state immediately so an abort/pause names
                    # SEVENC_ENGAGE SLOT=<slot> and never fails with unknown slot.
                    self.lane4_slot = slot
                    self._save_state()
                    break
                self._check_abort()
                self.reactor.pause(self.reactor.monotonic() + 0.05)
            if hit:
                t_contact_abs = t_hit + plan['t_contact']
                t_queue_wait = max(0., plan['t_start_e'] - self._e_start_delay_est)
                self._pause_abortable(t_queue_wait)
                t_queued = self.reactor.monotonic()
                # One continuous extruder move covering lead-in + coupled push
                # + stop-latency allowance (no M400 so it runs while the Nano
                # feeds and while 0x10/02 is in flight).
                self._run("M83\nG1 E%.2f F%.0f"
                          % (plan['e_total'], v_ext * 60.))
                # Flush lookahead and derive real reactor start/end schedule.
                end_pt = toolhead.get_last_move_time()
                now = self.reactor.monotonic()
                now_pt = mcu.estimated_print_time(now)
                t_end_real = now + (end_pt - now_pt)
                t_start_real = t_end_real - move_dur
                start_delay = max(0., t_start_real - t_queued)
                self._e_start_delay_est = start_delay
                # Negative = started before nominal contact; >= 0 = late.
                start_offset = t_start_real - t_contact_abs
                ext_after_contact = max(0., t_end_real - t_contact_abs)
                # Actual mm extruded after nominal contact (bounded by e_total).
                ext_before_contact = v_ext * max(0., t_contact_abs - t_start_real)
                ext_after_contact_mm = max(0., plan['e_total'] - ext_before_contact)
                if (start_offset >= 0.
                        or ext_after_contact_mm > plan['d_fast_room'] + 0.05):
                    # Extruder started at/after nominal contact OR its delayed
                    # schedule would push past the pre-blade fast room: stop
                    # the Nano immediately and mark as failed push.
                    late_start = True
                    t_push_eff = 0.
                    t_allow_eff = min(plan['t_allow'], ext_after_contact)
                else:
                    t_allow_eff = min(plan['t_allow'], ext_after_contact)
                    t_push_eff = min(
                        plan['t_push'],
                        max(0., ext_after_contact - t_allow_eff))
                    rem_to_stop = (t_contact_abs + t_push_eff
                                   - self.reactor.monotonic())
                    self._pause_abortable(rem_to_stop)
        except BaseException as exc:
            orig_exc = exc
            raise
        finally:
            t_stop0 = self.reactor.monotonic()
            stopped_ok = False
            try:
                rs = self._stop_straight(slot)
                t_ack = self.reactor.monotonic() - t_stop0
                if rs == RES_OK:
                    stopped_ok = True
                else:
                    logging.warning("i8_7c: fast_push straight stop %s, "
                                    "fallback stop", self._res(rs))
            except Exception:
                stop_exc = True
                t_ack = self.reactor.monotonic() - t_stop0
                logging.exception("i8_7c: fast_push straight stop raised")
            try:
                if stopped_ok:
                    self._unclamp(slot)
                else:
                    self._stop(slot)
                    t_ack = self.reactor.monotonic() - t_stop0
            except Exception as exc:
                logging.exception("i8_7c: fast_push unclamp/stop raised")
                if orig_exc is None:
                    raise ChangeError(
                        "slot %s: failed to release Nano after fast_push: %s"
                        % (slot, exc))
        if not hit:
            logging.warning("i8_7c: fast_push %s: no sensor after %.1f s, "
                            "slow fallback", slot,
                            self.reactor.monotonic() - start)
            return {'fallback': True, 'reason': 'sensor_timeout'}
        # Wait for the queued extruder allowance move to finish before any
        # odometer baseline read.
        self._run("M400")
        self._check_abort()
        v_nano = plan['v_nano']
        v_max = plan['v_max']
        if start_offset >= 0.:
            nano_mm = v_nano * (start_offset + t_ack)
            ext_mm = v_ext * min(t_ack, t_allow_eff)
        else:
            nano_mm = v_nano * (t_push_eff + t_ack)
            ext_mm = v_ext * (t_push_eff + min(t_ack, t_allow_eff))
        surplus_mm = max(0., nano_mm - ext_mm)
        nano_worst_mm = v_max * (plan['dt_early'] + max(0., start_offset)
                                 + t_push_eff + t_ack)
        ext_worst_mm = plan['overshoot_37_mm'] + ext_mm
        worst_surplus_mm = max(0., nano_worst_mm - ext_worst_mm)
        late_stop = (stop_exc
                     or late_start
                     or t_ack > self.fast_push_max_stop_latency + 1e-6
                     or surplus_mm > self.fast_push_max_surplus + 1e-6)
        logging.info(
            "i8_7c: fast_push %s speed=%.1fmm/s start_delay=%.3fs "
            "start_offset=%.3fs stop_ack=%.3fs nano=%.1fmm ext=%.1fmm "
            "surplus=%.1fmm worst37_surplus=%.1fmm late_start=%s "
            "late_stop=%s total=%.1fs",
            slot, v_ext, start_delay, start_offset, t_ack, nano_mm, ext_mm,
            surplus_mm, worst_surplus_mm, late_start, late_stop,
            self.reactor.monotonic() - t0)
        return {
            'fallback': False,
            'late_start': late_start,
            'late_stop': late_stop,
            'start_delay': start_delay,
            'start_offset': start_offset,
            't_ack': t_ack,
            't_push': t_push_eff,
            't_allow': t_allow_eff,
            'ext_mm': ext_mm,
            'ext_total_mm': ext_after_contact_mm,
            'nano_mm': nano_mm,
            'surplus_mm': surplus_mm,
            'worst_surplus_mm': worst_surplus_mm,
            'overshoot_37_mm': plan['overshoot_37_mm'],
        }

    def sync_load(self, slot):
        """Extruder and Nano push together (Creality sync pattern)."""
        res = []
        move = "M400\nG91\nG0 E%.2f F%.0f\nG90" % (self.sync_e,
                                                   self.sync_e_speed)
        if not self.trim_redundant_frames and self.sync_stop_each_round:
            for _ in range(self.sync_count):
                self._check_abort()
                self._run(move)
                r = self._feed(slot, self.sync_box)
                self._run("M400")
                self._stop(slot)
                res.append(r)
            self._unclamp(slot)
        else:
            stopped = False
            try:
                for i in range(self.sync_count):
                    stopped = False
                    self._check_abort()
                    self._run(move)
                    r = self._feed(slot, self.sync_box)
                    self._run("M400")
                    last = (i == self.sync_count - 1)
                    if self.sync_stop_each_round or (
                            not last and r not in (RES_OK, 0x0A)):
                        self._stop(slot)
                        stopped = True
                    res.append(r)
            finally:
                if not stopped:
                    self._unclamp(slot)
        # EXTRUDE_ERR6 on every round is common when the spool drags a little
        # and the extruder grabs anyway (Mario test, slot A x2): log only. The
        # odometer-checked purge that follows is the real grab test.
        logging.info("i8_7c: sync load %s %s", slot, [self._res(r) for r in res])

    # ------------------------------------------------------------------
    # lane-4 changeover
    # ------------------------------------------------------------------
    def lane4_change(self, slot, gcmd):
        if not self._nano_ok():
            raise ChangeError("no connected CFS-Nano")
        toolhead = self.printer.lookup_object('toolhead')
        extruder = self.printer.lookup_object('extruder')
        now = self.reactor.monotonic()
        ext_st = extruder.get_status(now)
        target = ext_st.get('target', 0.)
        cur_temp = ext_st.get('temperature', 0.)
        temp = target if target >= 180. else self.default_temp
        warm_at_temp = (target >= 180. and abs(cur_temp - temp) <= 3.)
        chute_x, chute_y = self._chute_pos()
        printing = self._printing()
        old = self.lane4_slot
        entry_tnn = self._current_tnn()
        self.in_change = True
        self.change_started_printing = self._print_state() == 'printing'
        self._maybe_reset_fast_push_for_print()
        use_fast_push = (self.fast_push
                         and not (self.change_started_printing
                                  and self._fast_push_disabled_for_print))
        homed = toolhead.get_status(now).get('homed_axes', '')
        if not printing and not all(a in homed for a in 'xyz'):
            self._run("G28")
        self._run("SAVE_GCODE_STATE NAME=SEVENC_CHANGE\nM400")
        start = toolhead.get_position()
        failed = False
        try:
            gcmd.respond_info("i8-7c: lane 4 %s -> %s" % (old or '?', slot))
            if printing and self.z_hop:
                self._run("G91\nG1 Z%.2f F600\nG90" % (self.z_hop,))
            # lane-4 sensor goes empty on purpose: mute runout + air-print
            self._mute_lane4()
            if self.preload_per_swap or not self._preload_held_off:
                self._preload(False)
                if not self.preload_per_swap and self.change_started_printing:
                    self._preload_held_off = True
            # wait (heat, Nano moves) over the chute, never over the bed/part
            go_chute_async = ("G90\nG1 X%.2f Y%.2f F%.0f"
                              % (chute_x, chute_y, self.travel_speed))
            go_chute = go_chute_async + "\nM400"
            use_slicer = False
            if self.purge_mode == 'slicer':
                slicer_reasons = []
                if not self.change_started_printing:
                    slicer_reasons.append("not printing")
                if not warm_at_temp:
                    slicer_reasons.append("cold nozzle")
                if not self._sensor():
                    slicer_reasons.append("lane-4 sensor empty")
                if old is None:
                    slicer_reasons.append("lane-4 slot unknown")
                if entry_tnn != LANE4_TNN:
                    slicer_reasons.append("entry selector %s != %s"
                                          % (entry_tnn, LANE4_TNN))
                if self._odometer() is None:
                    slicer_reasons.append("lane-4 odometer missing")
                if not use_fast_push and not self._slow_sync_slicer_ok():
                    slicer_reasons.append(
                        "fast_push disabled for print and slow sync fails "
                        "slicer 4-pulse/space check")
                if not slicer_reasons:
                    use_slicer = True
                    logging.info(
                        "i8_7c: purge_mode=slicer -> chute-free path "
                        "(direct %s swap %s -> %s, fast_push=%s)",
                        entry_tnn, old, slot, use_fast_push)
                else:
                    logging.info(
                        "i8_7c: purge_mode=slicer -> chute path (%s)",
                        ", ".join(slicer_reasons))
            if use_slicer:
                self._lane4_change_slicer(
                    slot, old, go_chute, toolhead, gcmd,
                    use_fast_push=use_fast_push)
            else:
                at_or_going_chute = False
                # Do not skip the chute detour when retract_before_cut is enabled
                # (pre-cut retract/dwell must happen over the chute, not the part).
                if not (self.skip_warm_chute_before_cut and warm_at_temp
                        and not self.retract_before_cut and self._sensor()):
                    self._run(go_chute)
                    self._run("M109 S%.0f" % (temp,))
                    at_or_going_chute = True
                # 1. old filament out of the head: stock cut + retract
                #    (always: after a restart the selector state does not tell
                #    us whether lane 4's filament is still in the hot end; if it
                #    is parked above the cutter the cut closes on nothing)
                if self._sensor():
                    if old is None:
                        raise ChangeError("lane 4 holds filament but its slot is "
                                          "unknown: run SEVENC_SET_SLOT")
                    self._select_lane4()
                    if self.retract_before_cut:
                        self._run("M83\nG1 E-%.2f F%.0f\nM400"
                                  % (self.retract_before_cut,
                                     self.retract_before_cut_speed))
                        if self.retract_before_cut_dwell:
                            self.reactor.pause(self.reactor.monotonic()
                                               + self.retract_before_cut_dwell)
                            self._check_abort()
                    self._run("BOX_MOVE_TO_CUT\nM400")
                    self._run("M83\nG1 E-%.2f F%.0f\nM400"
                              % (self.cut_retract, self.cut_retract_speed))
                    if self.overlap_chute_unload:
                        self._run(go_chute_async)
                    else:
                        self._run(go_chute)
                    at_or_going_chute = True
                    # 2. Nano parks the old slot behind the hub
                    self.nano_unload(old)
                self.lane4_slot = None
                self._save_state()
                if use_fast_push:
                    # Select lane 4 and ensure head is at chute BEFORE feeding.
                    if self.skip_redundant_select and at_or_going_chute:
                        if self.overlap_chute_unload:
                            self._run("M400")
                    else:
                        self._run(go_chute)
                    if not (self.skip_redundant_select
                            and self._current_tnn() == LANE4_TNN):
                        self._select_lane4()
                    fp = self._fast_push_load(slot)
                    if fp['fallback']:
                        self._record_fp_outcome('fallback', gcmd, fp)
                        self._slow_load_and_chute_purge(
                            slot, go_chute, gcmd, move_to_chute=False)
                    elif fp['late_stop']:
                        outcome = ('late_start' if fp['late_start']
                                   else 'late_stop')
                        self._record_fp_outcome(outcome, gcmd, fp)
                        err = GripError(
                            "slot %s: fast_push %s "
                            "(start_offset %.2f s, ack %.2f s, surplus %.1f mm)"
                            % (slot, outcome.replace('_', ' '),
                               fp['start_offset'], fp['t_ack'], fp['surplus_mm']))
                        self._chute_fallback(
                            slot, go_chute, gcmd, err, move_to_chute=False)
                    else:
                        # On the chute path (incl. after another lane where
                        # L is treated as 0), fast motion stops strictly
                        # before the blade; normal purge_speed from there.
                        d_fast_room = (self.blade_to_gears
                                       - self.fast_push_approach_mm)
                        fast_rem = max(0., d_fast_room - fp['ext_total_mm'])
                        slow_to_blade = max(
                            0., self.blade_to_gears - fp['ext_total_mm']
                            - fast_rem)
                        if fast_rem > 0.:
                            self._run("M83\nG1 E%.2f F%.0f\nM400"
                                      % (fast_rem,
                                         self.fast_push_speed * 60.))
                        if slow_to_blade > 0.:
                            self._run("M83\nG1 E%.2f F%.0f\nM400"
                                      % (slow_to_blade, self.purge_speed))
                        try:
                            self._purge_checked(slot, gcmd)
                            self._record_fp_outcome('ok', gcmd, fp)
                            self._run("BOX_NOZZLE_CLEAN\nM400")
                        except GripError as e:
                            self._record_fp_outcome('no_grip', gcmd, fp)
                            self._chute_fallback(
                                slot, go_chute, gcmd, e, move_to_chute=False)
                else:
                    # 3. new slot up to the lane drive
                    self.nano_load(slot, unclamp=not self.trim_redundant_frames)
                    clamped_before_sync = self.trim_redundant_frames
                    try:
                        # the new slot is in lane 4 now, gripped or not: record
                        # it so a failed grab only needs SEVENC_ENGAGE, not
                        # SEVENC_SET_SLOT
                        self.lane4_slot = slot
                        self._save_state()
                        # 4. select lane 4 and pull it in with the Nano pushing
                        if self.skip_redundant_select and at_or_going_chute:
                            if self.overlap_chute_unload:
                                self._run("M400")
                        else:
                            self._run(go_chute)
                        if not (self.skip_redundant_select
                                and self._current_tnn() == LANE4_TNN):
                            self._select_lane4()
                        clamped_before_sync = False
                    except Exception:
                        if clamped_before_sync:
                            try:
                                self._unclamp(slot)
                            except Exception:
                                logging.exception(
                                    "i8_7c: unclamp after failed load")
                        raise
                    # 5. purge + wipe at the chute (the purge checks the grab)
                    self._grab_and_purge(slot, gcmd)
                    self._run("BOX_NOZZLE_CLEAN\nM400")
        except Exception:
            failed = True
            try:
                self._run("RESTORE_GCODE_STATE NAME=SEVENC_CHANGE")
            except Exception:
                logging.exception("i8_7c: restore after failed change")
            raise
        finally:
            started_printing = self.change_started_printing
            self.in_change = False
            self.change_started_printing = False
            if (self.preload_per_swap or failed or not started_printing
                    or self._print_state() != 'printing'):
                self._preload(True)
                self._preload_held_off = False
            self._unmute_lane4()
        # 6. back to where we were (XY at hop height, then Z)
        if printing:
            self._run("G90\nG1 X%.3f Y%.3f F%.0f\nG1 Z%.3f F600"
                      % (start[0], start[1], self.travel_speed, start[2]))
        self._run("RESTORE_GCODE_STATE NAME=SEVENC_CHANGE")
        gcmd.respond_info("i8-7c: lane 4 now slot %s" % (slot,))

    def _lane4_change_slicer(self, slot, old, go_chute, toolhead, gcmd,
                             use_fast_push=False):
        """Warm in-print chute-free swap: park beside the bed at pre_cut_pos
        (X=-7, Y=130), retract out of the melt zone, cut, unload, load and
        push there, fill the remaining emptied length with the extruder alone
        while checking odometer pulses. On a grip failure, fall back once to
        slow sync + checked purge + wipe at the chute."""
        pre_x, pre_y = self._pre_cut_pos()
        go_pre_cut = ("G90\nG1 X%.2f Y%.2f F%.0f\nM400"
                      % (pre_x, pre_y, self.travel_speed))
        self._run(go_pre_cut)
        self._check_abort()
        if not self.skip_redundant_select:
            self._select_lane4()
        # Slicer's own toolchange retract (0.8 mm in the Orca presets) sits
        # inside the >= 2 mm blade margin and cancels on unretract after Tn.
        self._run("M83\nG1 E-%.2f F%.0f\nM400"
                  % (self.retract_before_cut, self.retract_before_cut_speed))
        self._check_abort()
        if self.retract_before_cut_dwell:
            self.reactor.pause(self.reactor.monotonic()
                               + self.retract_before_cut_dwell)
            self._check_abort()
        self._run("BOX_MOVE_TO_CUT\nM400")
        self._check_abort()
        self._run("M83\nG1 E-%.2f F%.0f\nM400"
                  % (self.cut_retract, self.cut_retract_speed))
        self._check_abort()
        # Defensive check: ensure we stay off the bed (X < 0) even if
        # BOX_MOVE_TO_CUT ended elsewhere.
        if toolhead.get_position()[0] >= 0.:
            self._run(go_pre_cut)
        self.nano_unload(old)
        self.lane4_slot = None
        self._save_state()
        if use_fast_push:
            # Select lane 4 BEFORE feeding (already T1D at entry; skip only if
            # skip_redundant_select is enabled).
            if not (self.skip_redundant_select
                    and self._current_tnn() == LANE4_TNN):
                self._select_lane4()
            fp = self._fast_push_load(slot)
            if fp['fallback']:
                self._record_fp_outcome('fallback', gcmd, fp)
                self._slow_load_and_chute_purge(
                    slot, go_chute, gcmd, move_to_chute=True)
                return
            if fp['late_stop']:
                outcome = 'late_start' if fp['late_start'] else 'late_stop'
                self._record_fp_outcome(outcome, gcmd, fp)
                err = GripError(
                    "slot %s: fast_push %s "
                    "(start_offset %.2f s, ack %.2f s, surplus %.1f mm)"
                    % (slot, outcome.replace('_', ' '),
                       fp['start_offset'], fp['t_ack'], fp['surplus_mm']))
                self._chute_fallback(slot, go_chute, gcmd, err)
                return
            fill_mm = max(
                0., (self.blade_to_gears + self.retract_before_cut)
                - fp['ext_total_mm'] - fp['overshoot_37_mm'])
            d_fast_room = self.blade_to_gears - self.fast_push_approach_mm
            above_blade_fast = min(
                fill_mm, max(0., d_fast_room - fp['ext_total_mm']))
            if self.fast_fill_below_blade:
                fast_mm = max(above_blade_fast,
                              max(0., fill_mm - self.fast_push_approach_mm))
            else:
                # Default: normal purge_speed below the blade (stub starts
                # right at the blade).
                fast_mm = above_blade_fast
            try:
                self._slicer_fill_and_check(
                    slot, fill_mm, gcmd, fast_mm=fast_mm)
                self._record_fp_outcome('ok', gcmd, fp)
            except GripError as e:
                self._record_fp_outcome('no_grip', gcmd, fp)
                self._chute_fallback(slot, go_chute, gcmd, e)
            return
        self.nano_load(slot, unclamp=not self.trim_redundant_frames)
        clamped_before_sync = self.trim_redundant_frames
        try:
            self.lane4_slot = slot
            self._save_state()
            if not (self.skip_redundant_select
                    and self._current_tnn() == LANE4_TNN):
                self._select_lane4()
            clamped_before_sync = False
        except Exception:
            if clamped_before_sync:
                try:
                    self._unclamp(slot)
                except Exception:
                    logging.exception("i8_7c: unclamp after failed load")
            raise
        self.sync_load(slot)
        fill_mm = self._slicer_fill_mm(use_fast_push=False)
        try:
            self._slicer_fill_and_check(slot, fill_mm, gcmd)
        except GripError as e:
            self._chute_fallback(slot, go_chute, gcmd, e)

    def _slicer_fill_and_check(self, slot, fill_mm, gcmd, fast_mm=0.):
        """Fill the remaining emptied length with the extruder alone (Nano
        already stopped and unclamped) and verify grip on the odometer.
        Any fast_mm runs at fast_push_speed; the remainder (below the blade by
        default) runs at purge_speed."""
        self._check_abort()
        odo = self._odometer()
        p0 = odo.get_pulse_count() if odo is not None else None
        fast_mm = max(0., min(fill_mm, fast_mm))
        slow_mm = max(0., fill_mm - fast_mm)
        if fast_mm > 0.:
            self._run("M83\nG1 E%.2f F%.0f\nM400"
                      % (fast_mm, self.fast_push_speed * 60.))
            self._check_abort()
        if slow_mm > 0.:
            self._run("M83\nG1 E%.2f F%.0f\nM400"
                      % (slow_mm, self.purge_speed))
            self._check_abort()
        if p0 is None:
            return
        self.reactor.pause(self.reactor.monotonic() + 0.8)  # counter lag
        self._check_abort()
        delta = (odo.get_pulse_count() - p0) & 0xffffffff
        logging.info("i8_7c: slicer fill %s %.1f mm odometer pulses +%d",
                     slot, fill_mm, delta)
        if self.min_purge_pulses and delta < self.min_purge_pulses:
            raise GripError(
                "slot %s: extruder did not grab the filament (%d lane-4 "
                "pulses during %.1f mm fill; check the spool turns freely)"
                % (slot, delta, fill_mm))
        expect = fill_mm * self.purge_pulses_per_mm
        if gcmd is not None and expect > 0. and delta < expect / 2.:
            gcmd.respond_info(
                "i8-7c: slot %s fill weak (%d pulses, ~%.0f expected): "
                "check its spool turns freely and the nozzle is not clogging"
                % (slot, delta, expect))

    def _slow_load_and_chute_purge(self, slot, go_chute, gcmd,
                                   move_to_chute=True):
        """Shared fallback when fast_push straight feed fails or times out:
        move to chute if needed, run slow load, select lane 4, slow sync +
        checked purge + wipe."""
        if move_to_chute:
            self._run(go_chute)
            self._check_abort()
        self._nano_load_slow(slot, unclamp=not self.trim_redundant_frames)
        self.lane4_slot = slot
        self._save_state()
        if self._current_tnn() != LANE4_TNN:
            self._select_lane4()
        self._grab_and_purge(slot, gcmd)
        self._run("BOX_NOZZLE_CLEAN\nM400")

    def _chute_fallback(self, slot, go_chute, gcmd, err, move_to_chute=True):
        """Shared fallback once to slow sync + checked purge + wipe at chute."""
        self._check_abort()
        where = "moving to chute for slow sync + purge fallback" if move_to_chute else "falling back to slow sync + purge"
        gcmd.respond_info("i8-7c: %s -- %s" % (err, where))
        if move_to_chute:
            self._run(go_chute)
            self._check_abort()
        if self._current_tnn() != LANE4_TNN:
            self._select_lane4()
        self.sync_load(slot)
        self._purge_checked(slot, gcmd)
        self._run("BOX_NOZZLE_CLEAN\nM400")

    def _grab_and_purge(self, slot, gcmd):
        # sync load + odometer-checked purge, retried once: a marginal grab
        # (spool drag, squashed tip) often takes on the second push
        self.sync_load(slot)
        try:
            self._purge_checked(slot, gcmd)
        except GripError as e:
            gcmd.respond_info("i8-7c: %s -- retrying once" % (e,))
            self.sync_load(slot)
            self._purge_checked(slot, gcmd)

    def _purge_checked(self, slot, gcmd=None):
        # Purge with the extruder alone; the lane-4 odometer must see the
        # filament move, else the sync load did not get it gripped.
        if not self.purge_mm:
            return
        odo = self._odometer()
        p0 = odo.get_pulse_count() if odo is not None else None
        self._run("M83\nG1 E%.2f F%.0f\nM400"
                  % (self.purge_mm, self.purge_speed))
        if p0 is None:
            return
        self.reactor.pause(self.reactor.monotonic() + 0.8)  # counter report lag
        delta = (odo.get_pulse_count() - p0) & 0xffffffff
        logging.info("i8_7c: purge %s odometer pulses +%d", slot, delta)
        if delta < self.min_purge_pulses:
            raise GripError("slot %s: extruder did not grab the filament "
                            "(%d lane-4 pulses during purge; check the "
                            "spool turns freely)" % (slot, delta))
        expect = self.purge_mm * self.purge_pulses_per_mm
        if gcmd is not None and delta < expect / 2.:
            gcmd.respond_info("i8-7c: slot %s purge weak (%d pulses, ~%.0f "
                              "expected): check its spool turns freely and "
                              "the nozzle is not clogging"
                              % (slot, delta, expect))

    def lane4_engage(self, slot, gcmd):
        """Recovery: lane-4 filament sits at the lane drive (after
        SEVENC_NANO_LOAD or an interrupted change) but the extruder has not
        pulled it in, so the stock print-start lane check fails (key1302).
        Select lane 4, sync load, purge."""
        if not self._nano_ok():
            raise ChangeError("no connected CFS-Nano")
        if not self._sensor():
            raise ChangeError("lane-4 sensor is empty: use SEVENC_CHANGE "
                              "SLOT=%s" % (slot,))
        toolhead = self.printer.lookup_object('toolhead')
        extruder = self.printer.lookup_object('extruder')
        now = self.reactor.monotonic()
        target = extruder.get_status(now).get('target', 0.)
        temp = target if target >= 180. else self.default_temp
        chute_x, chute_y = self._chute_pos()
        self.in_change = True
        self.change_started_printing = False
        homed = toolhead.get_status(now).get('homed_axes', '')
        if not all(a in homed for a in 'xyz'):
            self._run("G28")
        self._run("SAVE_GCODE_STATE NAME=SEVENC_CHANGE\nM400")
        try:
            gcmd.respond_info("i8-7c: engaging lane 4 slot %s" % (slot,))
            self._mute_lane4()
            self._preload(False)
            self._run("G90\nG1 X%.2f Y%.2f F%.0f\nM400"
                      % (chute_x, chute_y, self.travel_speed))
            self._run("M109 S%.0f" % (temp,))
            self._select_lane4()
            self.lane4_slot = slot
            self._save_state()
            self._grab_and_purge(slot, gcmd)
            self._run("BOX_NOZZLE_CLEAN\nM400")
        except Exception:
            try:
                self._run("RESTORE_GCODE_STATE NAME=SEVENC_CHANGE")
            except Exception:
                logging.exception("i8_7c: restore after failed engage")
            raise
        finally:
            self.in_change = False
            self._preload(True)
            self._unmute_lane4()
        self._run("RESTORE_GCODE_STATE NAME=SEVENC_CHANGE")
        gcmd.respond_info("i8-7c: lane 4 slot %s engaged" % (slot,))

    def _fail(self, gcmd, err, started_printing=False, slot=None):
        msg = "i8-7c: lane-4 change failed: %s" % (err,)
        logging.error(msg)
        state = self._print_state()
        target = slot or self.lane4_slot or '?'
        if target in SLOTS and self.lane4_slot == target and self._sensor():
            recovery = "SEVENC_ENGAGE SLOT=%s" % (target,)
        else:
            recovery = "SEVENC_CHANGE SLOT=%s" % (target,)
        if state == 'printing':
            gcmd.respond_info(msg + " -- pausing. Fix the cause (spool "
                              "drag, tangle, jam), then run %s and RESUME."
                              % (recovery,))
            self._run("PAUSE")
            return
        if started_printing:
            if state == 'paused':
                gcmd.respond_info(
                    msg + " -- aborted (print is paused). Do NOT resume yet: "
                    "run %s, then RESUME." % (recovery,))
            else:
                gcmd.respond_info(msg + " -- aborted (print is %s)." % (state,))
            return
        raise gcmd.error(msg)

    # ------------------------------------------------------------------
    # T-command wrapper
    # ------------------------------------------------------------------
    def _cmd_tool(self, tool, gcmd):
        slot = self.tool_map[tool]
        if slot != self.lane4_slot or not self._sensor():
            was_printing = self._print_state() == 'printing'
            try:
                self.lane4_change(slot, gcmd)
            except ChangeError as e:
                self._fail(gcmd, e, started_printing=was_printing, slot=slot)
                return
        orig = self.orig_tools.get('T3')
        if orig is not None:
            orig(self.gcode.create_gcode_command("T3", "T3", {}))
        else:
            self._run("T3")

    # ------------------------------------------------------------------
    # console commands
    # ------------------------------------------------------------------
    def _slot_param(self, gcmd, allow_none=False):
        slot = gcmd.get('SLOT').strip().upper()
        if allow_none and slot == 'NONE':
            return None
        if slot not in SLOTS:
            raise gcmd.error("SLOT must be A-D" + ("/NONE" if allow_none else ""))
        return slot

    def _idle_check(self, gcmd):
        if self._printing():
            raise gcmd.error("i8-7c: not allowed while printing")
        if not self._nano_ok():
            raise gcmd.error("i8-7c: no connected CFS-Nano")

    def cmd_STATUS(self, gcmd):
        tmap = ' '.join("%s=%s" % (t, s) for t, s in sorted(self.tool_map.items()))
        lines = [
            "i8-7c: lane4_slot=%s sensor4=%s nano=%s selector=%s wrapped=%s"
            % (self.lane4_slot or 'none',
               'filament' if self._sensor() else 'empty',
               'connected' if self._nano_ok() else 'NOT connected',
               self._current_tnn(), bool(self.orig_tools)),
            "  map: %s" % (tmap,),
        ]
        st = self._fp_print_stats
        if self.fast_push or st['attempts']:
            state_tag = ("DISABLED_FOR_PRINT"
                         if self._fast_push_disabled_for_print else "active")
            lines.append(
                "  fast_push (in-print): %s attempts=%d ok=%d late_start=%d "
                "late_stop=%d no_grip=%d fallback=%d ack(min/med/max)=%ss "
                "start_delay(min/med/max)=%ss"
                % (state_tag, st['attempts'], st['ok'], st['late_start'],
                   st['late_stop'], st['no_grip'], st['fallback'],
                   self._fmt_mmm(st['ack_times']),
                   self._fmt_mmm(st['start_delays'])))
        gcmd.respond_info("\n".join(lines))
        if self.color_map:
            gcmd.respond_info(self._color_map_text(self.reactor.monotonic()))

    def cmd_SET_SLOT(self, gcmd):
        self.lane4_slot = self._slot_param(gcmd, allow_none=True)
        self._save_state()
        gcmd.respond_info("i8-7c: lane4_slot=%s" % (self.lane4_slot or 'none',))

    def cmd_LANE4_CHANGE(self, gcmd):
        slot = self._slot_param(gcmd)
        was_printing = self._print_state() == 'printing'
        try:
            self.lane4_change(slot, gcmd)
        except ChangeError as e:
            self._fail(gcmd, e, started_printing=was_printing, slot=slot)

    def cmd_NANO_UNLOAD(self, gcmd):
        self._idle_check(gcmd)
        slot = self._slot_param(gcmd)
        try:
            cleared, total = self.nano_unload(slot)
        except ChangeError as e:
            raise gcmd.error("i8-7c: %s" % (e,))
        if self.lane4_slot == slot:
            self.lane4_slot = None
            self._save_state()
        gcmd.respond_info("i8-7c: %s parked (sensor clear at %d mm, total %d mm)"
                          % (slot, cleared, total))

    def cmd_NANO_LOAD(self, gcmd):
        self._idle_check(gcmd)
        slot = self._slot_param(gcmd)
        try:
            fed = self.nano_load(slot)
        except ChangeError as e:
            raise gcmd.error("i8-7c: %s" % (e,))
        gcmd.respond_info("i8-7c: %s at lane drive (sensor after %d mm); "
                          "run SEVENC_ENGAGE SLOT=%s to pull it into the nozzle"
                          % (slot, fed, slot))

    def cmd_ENGAGE(self, gcmd):
        # allowed idle or paused (recovery after a failed mid-print grab)
        if self._print_state() == 'printing':
            raise gcmd.error("i8-7c: not allowed while printing (pause first)")
        if not self._nano_ok():
            raise gcmd.error("i8-7c: no connected CFS-Nano")
        slot = gcmd.get('SLOT', None)
        slot = self._slot_param(gcmd) if slot is not None else self.lane4_slot
        if slot is None:
            raise gcmd.error("i8-7c: lane-4 slot unknown: give SLOT=A-D")
        try:
            self.lane4_engage(slot, gcmd)
        except ChangeError as e:
            raise gcmd.error("i8-7c: engage failed: %s" % (e,))

    # ------------------------------------------------------------------
    # bench: measure the Nano's fast primitives (idle only)
    # ------------------------------------------------------------------
    def _wheel(self, slot):
        # Nano measuring wheel (mm) for the slot, via the stock box action
        box = self.printer.lookup_object('box')
        box.box_action.communication_measuring_wheel(NANO_ADDR, "GET")
        return float(box.box_action.measuring_wheel_list[SLOTS.index(slot)])

    def _send_short(self, cmd, data, timeout=3):
        resp = self.mgr._msg_fd.send_data(bytes([NANO_ADDR]), cmd, timeout,
                                          retry_cnt=1, data=data, debug=True)
        return self.mgr.resp_handle(resp)

    def _feed_straight(self, slot):
        # extDev.extrude_filament_straight frame (0x10 chn 00 00), short
        # timeout: continuous feed until stopped (stock load path)
        self._set_idle()
        return self._send_short(CMD_EXTRUDE_PROCESS,
                                gChn_map[slot] + b'\x00\x00')

    def _stop_straight(self, slot):
        # stock stops a straight feed with communication_extrude_process(
        # stage=2) = 0x10 chn 02 (no IDLE first: the Nano ignores mode
        # changes while feeding -> that cost ~7 s of overrun)
        return self._send_short(CMD_EXTRUDE_PROCESS,
                                gChn_map[slot] + b'\x02\x00', timeout=2)

    def _retract_fast(self, slot, mm, idle=True):
        # extDev.retrude_filament frame (0x11 chn len).  The Nano answers a
        # long move only when it is done: size the timeout to the move, or
        # the bus layer resends and the duplicate is rejected (0x03).
        if idle:
            self._set_idle()
        mm = max(5, min(255, int(mm)))
        return self._send_short(CMD_RETRUDE_PROCESS, gChn_map[slot] + bytes([mm]),
                                timeout=3 + mm / 30.)

    def cmd_BENCH_FEED(self, gcmd):
        self._idle_check(gcmd)
        slot = self._slot_param(gcmd)
        secs = gcmd.get_float('SECONDS', 0.5, minval=0.1, maxval=2.)
        w0 = self._wheel(slot)
        sens0 = self._sensor()
        self._set_idle()
        t0 = self.reactor.monotonic()
        r = self._send_short(CMD_EXTRUDE_PROCESS, gChn_map[slot] + b'\x00\x00')
        t_ack = self.reactor.monotonic() - t0
        t0 = self.reactor.monotonic()
        hit = None
        end = t0 + secs
        while self.reactor.monotonic() < end:
            if self._sensor() and not sens0 and hit is None:
                hit = self.reactor.monotonic() - t0
                break
            self.reactor.pause(self.reactor.monotonic() + 0.05)
        rs = self._stop_straight(slot)
        t1 = self.reactor.monotonic() - t0
        if rs != RES_OK:
            logging.warning("i8_7c: straight stop %s, falling back", self._res(rs))
            self._stop(slot)
            t1 = self.reactor.monotonic() - t0
        self.reactor.pause(self.reactor.monotonic() + 0.5)
        ru = self._unclamp(slot)
        w1 = self._wheel(slot)
        msg = ("i8-7c bench feed %s: start=%s (ack %.2f s) stop=%s unclamp=%s ran %.2f s, "
               "wheel %.1f -> %.1f (%.1f mm, %.1f mm/s)%s"
               % (slot, self._res(r), t_ack, self._res(rs), self._res(ru), t1, w0, w1,
                  w1 - w0, (w1 - w0) / t1 if t1 else 0,
                  " SENSOR HIT at %.2f s" % hit if hit is not None else ""))
        logging.info(msg)
        gcmd.respond_info(msg)

    def cmd_BENCH_RETRACT(self, gcmd):
        self._idle_check(gcmd)
        slot = self._slot_param(gcmd)
        mm = gcmd.get_int('MM', 20, minval=5, maxval=60)
        w0 = self._wheel(slot)
        t0 = self.reactor.monotonic()
        r = self._retract_fast(slot, mm)
        samples, last, still = [], w0, 0
        while self.reactor.monotonic() - t0 < 30.:
            self.reactor.pause(self.reactor.monotonic() + 0.5)
            w = self._wheel(slot)
            samples.append(round(w - w0, 1))
            still = still + 1 if abs(w - last) < 0.2 else 0
            last = w
            if still >= 3:
                break
        if not self.trim_redundant_frames:
            self._set_idle()
        ru = self._unclamp(slot)
        moved = [x for x in samples if abs(x - samples[-1]) >= 0.2]
        t_move = 0.5 * (len(moved) + 1)
        msg = ("i8-7c bench retract %s %d mm: start=%s unclamp=%s wheel %.1f mm "
               "in ~%.1f s (~%.1f mm/s) samples=%s"
               % (slot, mm, self._res(r), self._res(ru), samples[-1] if samples else 0,
                  t_move, abs(samples[-1]) / t_move if samples else 0, samples))
        logging.info(msg)
        gcmd.respond_info(msg)

    def _bench_push_summary(self, speeds, results):
        """Format per-speed summary table, fastest zero-miss speed, overall
        latency min/median/max, and plain fast_push vs slow-sync verdict."""
        lines = ["i8-7c bench push summary:"]
        best_speed = None
        all_acks = [r['t_ack'] for r in results]
        all_delays = [r['start_delay'] for r in results]
        for spd in speeds:
            rs = [r for r in results if abs(r['speed'] - spd) < 1e-6]
            if not rs:
                continue
            n = len(rs)
            ok = sum(1 for r in rs if r['passed'])
            late = sum(1 for r in rs if r['late_stop'])
            weak = sum(1 for r in rs if r['grip'] == 'WEAK')
            no_grip = sum(1 for r in rs if r['grip'] == 'NO')
            avg_t = sum(r['seconds'] for r in rs) / n
            avg_p = sum(r['seen'] for r in rs) / n
            max_ws = max(r['worst_surplus'] for r in rs)
            acks = [r['t_ack'] for r in rs]
            delays = [r['start_delay'] for r in rs]
            lines.append(
                "  speed=%4.1fmm/s  ok=%d/%d  late=%d  weak=%d  no_grip=%d  "
                "avg_pulses=%.1f  avg_time=%.1fs  ack(min/med/max)=%ss  "
                "start_delay(min/med/max)=%ss  max_worst37_surplus=%.1fmm"
                % (spd, ok, n, late, weak, no_grip, avg_p, avg_t,
                   self._fmt_mmm(acks), self._fmt_mmm(delays), max_ws))
            if ok == n and (best_speed is None or spd > best_speed):
                best_speed = spd
        if best_speed is not None:
            lines.append(
                "  fastest zero-miss speed: %.1f mm/s" % (best_speed,))
        else:
            lines.append(
                "  fastest zero-miss speed: none (every tested speed had "
                "misses or late stops)")
        lines.append(
            "  overall stop_ack(min/med/max)=%ss  "
            "start_delay(min/med/max)=%ss"
            % (self._fmt_mmm(all_acks), self._fmt_mmm(all_delays)))
        if (best_speed is not None and all_acks
                and max(all_acks) <= self.fast_push_max_stop_latency + 1e-6):
            lines.append(
                "  verdict: fast_push at %.1f mm/s is expected to be faster "
                "than slow sync at measured latency (max ack %.2fs <= %.2fs "
                "limit)."
                % (best_speed, max(all_acks),
                   self.fast_push_max_stop_latency))
        else:
            max_a = max(all_acks) if all_acks else 0.
            lines.append(
                "  verdict: slow sync is expected to be faster and more "
                "reliable than fast_push at measured latency/grab results "
                "(max ack %.2fs, limit %.2fs)."
                % (max_a, self.fast_push_max_stop_latency))
        lines.append(
            "  note: idle bus latency may be lower than in-print latency; "
            "check SEVENC_STATUS after a real print.")
        return "\n".join(lines), best_speed

    def cmd_BENCH_PUSH(self, gcmd):
        """Bench-test fast_push across SLOTS, SPEEDS and REPEAT with real
        swaps at the chute (always purges at the chute; idle only)."""
        self._idle_check(gcmd)
        if not self.fast_moves:
            raise gcmd.error("i8-7c: SEVENC_BENCH_PUSH requires fast_moves: True")
        if self.purge_mm <= 0.:
            raise gcmd.error("i8-7c: SEVENC_BENCH_PUSH requires purge_mm > 0")
        odo = self._odometer()
        if odo is None:
            raise gcmd.error(
                "i8-7c: SEVENC_BENCH_PUSH requires lane-4 odometer (%s)"
                % (self.odometer_name,))
        if self._sensor() and self.lane4_slot is None:
            raise gcmd.error(
                "i8-7c: lane 4 holds filament but its slot is unknown: "
                "run SEVENC_SET_SLOT first")
        try:
            self._check_fast_push_runtime()
        except self._config_error as e:
            raise gcmd.error(str(e))
        raw_slots = gcmd.get('SLOTS', 'ABCD').strip().upper()
        slots = []
        for c in raw_slots:
            if c not in SLOTS:
                raise gcmd.error(
                    "i8-7c: SLOTS must contain only A-D (got %r)" % (raw_slots,))
            if c not in slots:
                slots.append(c)
        if not slots:
            raise gcmd.error("i8-7c: SLOTS must not be empty")
        raw_speeds = gcmd.get('SPEEDS', '30').strip()
        speeds = []
        for tok in raw_speeds.split(','):
            tok = tok.strip()
            if not tok:
                continue
            try:
                spd = float(tok)
            except ValueError:
                raise gcmd.error(
                    "i8-7c: invalid speed %r in SPEEDS" % (tok,))
            if spd < 5. or spd > 40.:
                raise gcmd.error(
                    "i8-7c: speed %.1f out of range [5, 40] mm/s" % (spd,))
            if spd > self.fast_rate:
                raise gcmd.error(
                    "i8-7c: speed %.1f mm/s exceeds fast_rate (%.1f mm/s)"
                    % (spd, self.fast_rate))
            speeds.append(spd)
        if not speeds:
            raise gcmd.error("i8-7c: SPEEDS must not be empty")
        repeat = gcmd.get_int('REPEAT', 2, minval=1, maxval=20)
        extruder = self.printer.lookup_object('extruder')
        toolhead = self.printer.lookup_object('toolhead')
        now = self.reactor.monotonic()
        orig_target = extruder.get_status(now).get('target', 0.)
        default_t = orig_target if orig_target >= 180. else self.default_temp
        temp = gcmd.get_float('TEMP', default_t, minval=180., maxval=300.)
        chute_x, chute_y = self._chute_pos()
        go_chute = ("G90\nG1 X%.2f Y%.2f F%.0f\nM400"
                    % (chute_x, chute_y, self.travel_speed))

        total_swaps = len(speeds) * repeat * len(slots)
        est_min = total_swaps * 42. / 60.
        est_mm = total_swaps * (self.blade_to_gears + self.purge_mm)
        est_g = est_mm * 2.405 * 1.24 / 1000.
        gcmd.respond_info(
            "i8-7c bench push plan: %d swaps (%d speed(s) x %d repeat(s) x "
            "%d slot(s)), est. ~%.1f min, ~%.0f mm filament (~%.1f g PLA) "
            "at chute (note: cannot be cancelled mid-run except emergency stop)"
            % (total_swaps, len(speeds), repeat, len(slots),
               est_min, est_mm, est_g))

        results = []
        state_saved = False
        muted = False
        preload_off = False
        heated = False
        consec_no_grip = 0
        self.in_change = True
        self.change_started_printing = False
        try:
            homed = toolhead.get_status(self.reactor.monotonic()).get(
                'homed_axes', '')
            if not all(a in homed for a in 'xyz'):
                self._run("G28")
            self._run("SAVE_GCODE_STATE NAME=SEVENC_BENCH_PUSH\nM400")
            state_saved = True
            self._mute_lane4()
            muted = True
            self._preload(False)
            preload_off = True
            self._run(go_chute)
            heated = True
            self._run("M109 S%.0f" % (temp,))
            expect = self.purge_mm * self.purge_pulses_per_mm
            half_expect = expect / 2.
            d_fast_room = self.blade_to_gears - self.fast_push_approach_mm
            for spd in speeds:
                for _ in range(repeat):
                    order = list(slots)
                    if len(order) > 1 and self.lane4_slot in order:
                        idx = order.index(self.lane4_slot)
                        order = order[idx + 1:] + order[:idx + 1]
                    for slot in order:
                        t_att0 = self.reactor.monotonic()
                        if self._sensor():
                            old = self.lane4_slot
                            if old is None:
                                raise ChangeError(
                                    "lane 4 holds filament but its slot is "
                                    "unknown")
                            self._select_lane4()
                            self._run("BOX_MOVE_TO_CUT\nM400")
                            self._run("M83\nG1 E-%.2f F%.0f\nM400"
                                      % (self.cut_retract,
                                         self.cut_retract_speed))
                            self._run(go_chute)
                            self.nano_unload(old)
                            self.lane4_slot = None
                            self._save_state()
                        self._run(go_chute)
                        self._select_lane4()
                        fp = self._fast_push_load(slot, speed=spd)
                        if fp['fallback']:
                            raise ChangeError(
                                "slot %s at %.1f mm/s: %s (jam/no sensor)"
                                % (slot, spd, fp['reason']))
                        if not fp['late_stop']:
                            fast_rem = max(0., d_fast_room - fp['ext_total_mm'])
                            slow_to_blade = max(
                                0., self.blade_to_gears - fp['ext_total_mm']
                                - fast_rem)
                            if fast_rem > 0.:
                                self._run("M83\nG1 E%.2f F%.0f\nM400"
                                          % (fast_rem, spd * 60.))
                            if slow_to_blade > 0.:
                                self._run("M83\nG1 E%.2f F%.0f\nM400"
                                          % (slow_to_blade, self.purge_speed))
                        # Always purge at the chute and judge grip on this
                        # extruder-only segment (Nano stopped and released).
                        p0 = odo.get_pulse_count()
                        self._run("M83\nG1 E%.2f F%.0f\nM400"
                                  % (self.purge_mm, self.purge_speed))
                        self.reactor.pause(self.reactor.monotonic() + 0.8)
                        seen = (odo.get_pulse_count() - p0) & 0xffffffff
                        if self.min_purge_pulses and seen < self.min_purge_pulses:
                            grip = 'NO'
                        elif expect > 0. and seen < half_expect:
                            grip = 'WEAK'
                        else:
                            grip = 'YES'
                        if grip != 'NO':
                            self._run("BOX_NOZZLE_CLEAN\nM400")
                            consec_no_grip = 0
                        else:
                            consec_no_grip += 1
                        dt = self.reactor.monotonic() - t_att0
                        passed = (grip == 'YES') and not fp['late_stop']
                        rec = {
                            'slot': slot,
                            'speed': spd,
                            'expected': expect,
                            'seen': seen,
                            'grip': grip,
                            'grabbed': grip != 'NO',
                            'late_start': fp['late_start'],
                            'late_stop': fp['late_stop'],
                            'passed': passed,
                            't_ack': fp['t_ack'],
                            'start_delay': fp['start_delay'],
                            'surplus': fp['surplus_mm'],
                            'worst_surplus': fp['worst_surplus_mm'],
                            'seconds': dt,
                        }
                        results.append(rec)
                        late_tag = (
                            'LATE_START' if fp['late_start'] else
                            ('LATE_STOP' if fp['late_stop'] else 'OK'))
                        gcmd.respond_info(
                            "i8-7c bench push: slot=%s speed=%.1fmm/s "
                            "pulses=%d/%.1f grabbed=%s timing=%s ack=%.3fs "
                            "start_delay=%.3fs surplus=%.1fmm worst37=%.1fmm "
                            "time=%.1fs"
                            % (slot, spd, seen, expect, grip, late_tag,
                               fp['t_ack'], fp['start_delay'],
                               fp['surplus_mm'], fp['worst_surplus_mm'], dt))
                        if consec_no_grip >= 3:
                            raise ChangeError(
                                "3 consecutive ungripped attempts -- stopping "
                                "to avoid grinding standing filament")
        except ChangeError as e:
            if results:
                summary, _ = self._bench_push_summary(speeds, results)
                gcmd.respond_info(summary)
            raise gcmd.error("i8-7c bench push stopped on error: %s" % (e,))
        finally:
            self.in_change = False
            if heated:
                try:
                    self._run("M104 S%.0f" % (orig_target,))
                except Exception:
                    logging.exception("i8_7c: restoring nozzle target failed")
            if preload_off:
                self._preload(True)
                self._preload_held_off = False
            if muted:
                self._unmute_lane4()
            if state_saved:
                try:
                    self._run("RESTORE_GCODE_STATE NAME=SEVENC_BENCH_PUSH")
                except Exception:
                    logging.exception("i8_7c: restore after bench push failed")
        summary, _ = self._bench_push_summary(speeds, results)
        gcmd.respond_info(summary)

    def cmd_NANO_UNLOAD_ALL(self, gcmd):
        """Pull every slot back towards the Nano and release it so the
        spools can be wound out by hand.  Lane 4 must already be out of the
        toolhead (screen Unload) so we never pull against the extruder."""
        self._idle_check(gcmd)
        mm = gcmd.get_int('MM', 250, minval=20, maxval=600)
        slots = gcmd.get('SLOTS', ''.join(SLOTS)).strip().upper()
        if not slots or any(c not in SLOTS for c in slots):
            raise gcmd.error("i8-7c: SLOTS must be letters A-D, e.g. SLOTS=AC")
        if self._sensor() and not gcmd.get_int('FORCE', 0):
            raise gcmd.error(
                "i8-7c: lane-4 sensor still sees filament. Unload lane 4 first "
                "(screen Unload), or add FORCE=1 if it is only at the lane "
                "inlet and not in the extruder")
        self._preload(False)
        report = []
        try:
            for slot in slots:
                t0 = self.reactor.monotonic()
                self._set_idle()
                done, res = 0, RES_OK
                while done < mm:
                    step = min(255, mm - done)
                    res = self._retract_fast(slot, step, idle=False)
                    if res != RES_OK:
                        break
                    done += step
                if not self.trim_redundant_frames:
                    self._set_idle()
                unc = self._unclamp(slot)
                report.append("%s: %s %d mm, release %s (%.0f s)" % (
                    slot, 'retracted' if res == RES_OK else
                    'stopped at %s after' % self._res(res), done,
                    self._res(unc), self.reactor.monotonic() - t0))
                logging.info("i8_7c: unload-all %s", report[-1])
        finally:
            self._preload(True)
        if self.lane4_slot in slots:
            self.lane4_slot = None
            self._save_state()
        gcmd.respond_info("i8-7c: Nano unload-all\n  " + "\n  ".join(report)
                          + "\n  Wind the spools out slowly by hand.")

    def cmd_NANO_STOP(self, gcmd):
        slot = self._slot_param(gcmd)
        if self.trim_redundant_frames:
            r = self._unclamp(slot)
            gcmd.respond_info("i8-7c: %s stop, unclamp %s"
                              % (slot, self._res(r)))
            return
        self._stop(slot)
        gcmd.respond_info("i8-7c: %s stop, unclamp %s"
                          % (slot, self._res(self._unclamp(slot))))


def load_config(config):
    return I8SevenColor(config)

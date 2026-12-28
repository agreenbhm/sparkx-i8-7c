# i8_7c_probe.py - bench-test commands for a CFS Nano on a SPARKX i8
#
# Phase-1 probe for the sparkx-i8-7c project. Adds console commands that
# feed / retract one Nano slot using Creality's own extDev primitives
# (the same calls box_cfs_nano.py makes). It never sends address-set (0xA0)
# or loader (0x0B) frames and refuses to run while a print is active.
#
# Enable:  [i8_7c_probe] in an included cfg.  Remove the include to revert.
#
# NOTE: command names must not start with letter+digit (e.g. "I8_") - Klipper parses those as G-code "I8".
# Copyright (C) 2026  sparkx-i8-7c contributors
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from .extDev import ExternDevMgr, EXT_DEV_NANO, gChn_map

NANO_ADDR = 0x35
CMD_RETRUDE_PROCESS = b'\x11'
UNCLAMP_TIMEOUT = 5

SLOTS = ('A', 'B', 'C', 'D')
RESULTS = {0x00: 'OK', 0x0A: 'EXTRUDE_ERR6', 0x0E: 'EXTRUDE_ERR9',
           0xFF: 'NO_RESPONSE'}


class I8_7C_Probe:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.max_mm = config.getint('max_mm', 100, minval=5, maxval=250)
        # Nano feed rate observed in stock code is ~3 mm/s.
        self.rate = config.getfloat('assumed_rate', 3.0, above=0.5)
        self.load_max = config.getint('load_max_mm', 600, minval=50, maxval=1000)
        self.fast_until = config.getint('load_fast_until_mm', 240, minval=0)
        self.sensor_name = config.get('lane_sensor',
                                      'filament_switch_sensor filament_sensor_4')
        self.mgr = ExternDevMgr(config)
        # Stock firmware sets "box print" enabled on every Nano attach, which
        # breaks the quad_rack print-start material lookup. Keep it disabled.
        self.auto_disable = config.getboolean('auto_disable_box_print', True)
        self.printer.register_event_handler('klippy:ready', self._handle_ready)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('NANO_PROBE_STATUS', self.cmd_STATUS,
                               desc="i8-7c: show CFS Nano slot state")
        gcode.register_command('NANO_PROBE_FEED', self.cmd_FEED,
                               desc="i8-7c: feed a Nano slot SLOT=A MM=30")
        gcode.register_command('NANO_PROBE_RETRACT', self.cmd_RETRACT,
                               desc="i8-7c: retract a Nano slot SLOT=A MM=30")
        gcode.register_command('NANO_PROBE_LOAD', self.cmd_LOAD,
                               desc="i8-7c: feed SLOT until lane-4 sensor triggers")
        gcode.register_command('NANO_PROBE_UNLOAD', self.cmd_UNLOAD,
                               desc="i8-7c: retract SLOT until lane-4 sensor clears + CLEAR mm")
        gcode.register_command('NANO_PROBE_SYNC_LOAD', self.cmd_SYNC_LOAD,
                               desc="i8-7c: extruder + Nano push together (lane 4 selected, hot)")
        gcode.register_command('NANO_PROBE_STOP', self.cmd_STOP,
                               desc="i8-7c: stop + unclamp a Nano slot")

    def _handle_ready(self):
        if self.auto_disable:
            self.reactor.register_timer(self._box_print_timer,
                                        self.reactor.monotonic() + 10.)

    def _box_print_timer(self, eventtime):
        try:
            ps = self.printer.lookup_object('print_stats')
            if ps.get_status(eventtime).get('state') not in ('printing', 'paused'):
                box = self.printer.lookup_object('box', None)
                bs = box.box_action.box_state if box is not None else None
                if (bs is not None and bs.Tn_data.get('state') == 'connect'
                        and str(bs.Tn_data.get('enable', 0)) == '1'):
                    logging.info("i8_7c_probe: box print enabled by attach; "
                                 "disabling (BOX_ENABLE_CFS_PRINT ENABLE=0)")
                    self.printer.lookup_object('gcode').run_script(
                        "BOX_ENABLE_CFS_PRINT ENABLE=0")
        except Exception:
            logging.exception("i8_7c_probe: box print auto-disable failed")
        return eventtime + 5.

    # helpers ---------------------------------------------------------
    def _box_status(self):
        box = self.printer.lookup_object('box', None)
        if box is None:
            return None
        try:
            return box.get_status(self.reactor.monotonic())
        except Exception:
            logging.exception("i8_7c_probe: box.get_status failed")
            return None

    def _check(self, gcmd):
        ps = self.printer.lookup_object('print_stats')
        state = ps.get_status(self.reactor.monotonic()).get('state')
        if state in ('printing', 'paused'):
            raise gcmd.error("i8_7c_probe: refused while print is %s" % state)
        st = self._box_status()
        if not st or st.get('type') != 'CFS-Nano' or st.get('state') != 'connect':
            raise gcmd.error("i8_7c_probe: no connected CFS-Nano")
        slot = gcmd.get('SLOT', 'A').strip().upper()
        if slot not in SLOTS:
            raise gcmd.error("i8_7c_probe: SLOT must be A-D")
        return slot

    def _res(self, code):
        return RESULTS.get(code, 'ERR_0x%02X' % (code,))

    def _set_idle(self):
        # Stock box_cfs_nano always sets IDLE before unclamping.
        box = self.printer.lookup_object('box', None)
        try:
            return box.box_action.communication_set_box_mode(
                NANO_ADDR, "IDLE", get_info=False)
        except Exception:
            logging.exception("i8_7c_probe: set IDLE failed")
            return None

    def _unclamp(self, slot):
        # Same frame as extDev.unclamp_filament (0x11, chn, stage 2) but with
        # a short timeout so a missing reply cannot block the gcode queue.
        self._set_idle()
        resp = self.mgr._msg_fd.send_data(
            bytes([NANO_ADDR]), CMD_RETRUDE_PROCESS, UNCLAMP_TIMEOUT,
            retry_cnt=1, data=gChn_map[slot] + b'\x02', debug=True)
        return self.mgr.resp_handle(resp)

    def _wait(self, mm):
        self.reactor.pause(self.reactor.monotonic() + mm / self.rate + 1.0)

    def _sensor(self):
        sens = self.printer.lookup_object(self.sensor_name)
        return bool(sens.get_status(self.reactor.monotonic())
                    .get('filament_detected'))

    # commands --------------------------------------------------------
    def cmd_LOAD(self, gcmd):
        slot = self._check(gcmd)
        if self._sensor():
            raise gcmd.error("i8_7c_probe: lane-4 sensor already detects "
                             "filament; empty port 4 first")
        fed = 0
        ok = False
        while fed < self.load_max:
            # 30 mm ~= 11 s at ~2.8 mm/s, safely inside the Nano's 15 s limit
            step = 30 if fed < self.fast_until else 10
            step = min(step, self.load_max - fed)
            r = self.mgr.extrude_filament_slow(EXT_DEV_NANO, slot, step)
            fed += step
            if self._sensor():
                ok = True
                break
            if r != 0x00:
                gcmd.respond_info("i8-7c: feed step -> %s at %d mm"
                                  % (self._res(r), fed))
                break
        self.mgr.stop_extrude(EXT_DEV_NANO, slot)
        r3 = self._unclamp(slot)
        logging.info("i8_7c_probe: LOAD slot=%s fed=%d triggered=%s", slot, fed, ok)
        gcmd.respond_info("i8-7c: LOAD %s fed=%d mm sensor=%s (unclamp %s)"
                          % (slot, fed, 'TRIGGERED' if ok else 'not triggered',
                             self._res(r3)))

    def cmd_SYNC_LOAD(self, gcmd):
        # Mirrors box_cfs_nano.sync_extrude_filament: queue an E move, then
        # run the (blocking) Nano extrude while the toolhead executes it.
        slot = self._check(gcmd)
        count = gcmd.get_int('COUNT', 6, minval=1, maxval=12)
        e_mm = gcmd.get_float('E', 13., minval=1., maxval=20.)
        box_mm = gcmd.get_int('BOX', 14, minval=5, maxval=30)
        now = self.reactor.monotonic()
        ext = self.printer.lookup_object('extruder').get_status(now)
        if ext.get('temperature', 0.) < 180. or ext.get('target', 0.) < 180.:
            raise gcmd.error("i8_7c_probe: heat the nozzle first (M109 S220)")
        qr = self.printer.lookup_object('quad_rack', None)
        tnn = qr.get_status(now).get('current_tnn') if qr is not None else None
        if tnn != 'T1D':
            raise gcmd.error("i8_7c_probe: select lane 4 first (T3); current %s"
                             % (tnn,))
        run = self.printer.lookup_object('gcode').run_script_from_command
        results = []
        for i in range(count):
            run("M400\nG91\nG0 E%.2f F180\nG90" % (e_mm,))
            r = self.mgr.extrude_filament_slow(EXT_DEV_NANO, slot, box_mm)
            run("M400")
            self.mgr.stop_extrude(EXT_DEV_NANO, slot)
            results.append(self._res(r))
        r3 = self._unclamp(slot)
        logging.info("i8_7c_probe: SYNC_LOAD slot=%s %s", slot, results)
        gcmd.respond_info("i8-7c: SYNC_LOAD %s %d x (E%.0f + Nano %d): %s; unclamp %s"
                          % (slot, count, e_mm, box_mm, ' '.join(results),
                             self._res(r3)))

    def cmd_UNLOAD(self, gcmd):
        slot = self._check(gcmd)
        clear = gcmd.get_int('CLEAR', 120, minval=0, maxval=400)
        pulled = 0
        while self._sensor() and pulled < self.load_max:
            self.mgr.retrude_filament_slow(EXT_DEV_NANO, slot, 20)
            self._wait(20)
            pulled += 20
        at_clear = pulled
        while clear > 0:
            step = min(40, clear)
            self.mgr.retrude_filament_slow(EXT_DEV_NANO, slot, step)
            self._wait(step)
            pulled += step
            clear -= step
        r3 = self._unclamp(slot)
        logging.info("i8_7c_probe: UNLOAD slot=%s sensor_clear_at=%d total=%d",
                     slot, at_clear, pulled)
        gcmd.respond_info("i8-7c: UNLOAD %s sensor clear after %d mm, total %d mm, "
                          "sensor=%s (unclamp %s)" % (slot, at_clear, pulled,
                          'still detects!' if self._sensor() else 'clear',
                          self._res(r3)))

    def cmd_STATUS(self, gcmd):
        st = self._box_status()
        if not st:
            gcmd.respond_info("i8-7c: box object not available")
            return
        t1 = st.get('T1', {}) or {}
        lines = ["i8-7c: box type=%s state=%s fw=%s mode=%s" % (
            st.get('type'), st.get('state'), t1.get('version'), t1.get('mode'))]
        for i, s in enumerate(SLOTS):
            def g(k):
                v = t1.get(k)
                return v[i] if isinstance(v, list) and len(v) > i else '?'
            lines.append("  slot %s: vender=%s material=%s color=%s loaded=%s"
                         % (s, g('vender'), g('material_type'),
                            g('color_value'), g('filament_loaded')))
        gcmd.respond_info("\n".join(lines))

    def cmd_FEED(self, gcmd):
        slot = self._check(gcmd)
        mm = gcmd.get_int('MM', 30, minval=5, maxval=self.max_mm)
        logging.info("i8_7c_probe: FEED slot=%s mm=%d", slot, mm)
        r = self.mgr.extrude_filament_slow(EXT_DEV_NANO, slot, mm)
        gcmd.respond_info("i8-7c: feed %s %dmm -> %s" % (slot, mm, self._res(r)))
        self._wait(mm)
        r2 = self.mgr.stop_extrude(EXT_DEV_NANO, slot)
        r3 = self._unclamp(slot)
        gcmd.respond_info("i8-7c: stop -> %s, unclamp -> %s"
                          % (self._res(r2), self._res(r3)))

    def cmd_RETRACT(self, gcmd):
        slot = self._check(gcmd)
        mm = gcmd.get_int('MM', 30, minval=5, maxval=self.max_mm)
        logging.info("i8_7c_probe: RETRACT slot=%s mm=%d", slot, mm)
        r = self.mgr.retrude_filament_slow(EXT_DEV_NANO, slot, mm)
        gcmd.respond_info("i8-7c: retract %s %dmm -> %s"
                          % (slot, mm, self._res(r)))
        self._wait(mm)
        r3 = self._unclamp(slot)
        gcmd.respond_info("i8-7c: unclamp -> %s" % (self._res(r3),))

    def cmd_STOP(self, gcmd):
        slot = self._check(gcmd)
        r2 = self.mgr.stop_extrude(EXT_DEV_NANO, slot)
        r3 = self._unclamp(slot)
        gcmd.respond_info("i8-7c: stop -> %s, unclamp -> %s"
                          % (self._res(r2), self._res(r3)))


def load_config(config):
    return I8_7C_Probe(config)

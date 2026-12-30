"""Offline fake Klipper environment for running the real klipper/extras/i8_7c.py.

All timings produced by this harness are SIMULATED ESTIMATES calibrated to the
measured timings in docs/recon.md, never hardware measurements.

Python 3.9 compatible, stdlib only.
"""
import importlib.util
import math
import os
import re
import sys
import tempfile
import types

SLOTS = ('A', 'B', 'C', 'D')
EXT_DEV_NANO = 'CFS-Nano'
GCHN_MAP = {'A': b'\x01', 'B': b'\x02', 'C': b'\x03', 'D': b'\x04'}


def load_i8_7c_module():
    """Import the real klipper/extras/i8_7c.py with a stubbed .extDev module."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src_path = os.path.join(repo_root, 'klipper', 'extras', 'i8_7c.py')

    pkg_name = '_i8_7c_testpkg'
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [os.path.dirname(src_path)]
        sys.modules[pkg_name] = pkg

    extdev_name = pkg_name + '.extDev'
    extdev = types.ModuleType(extdev_name)
    extdev.ExternDevMgr = FakeExternDevMgr
    extdev.EXT_DEV_NANO = EXT_DEV_NANO
    extdev.gChn_map = dict(GCHN_MAP)
    sys.modules[extdev_name] = extdev

    mod_name = pkg_name + '.i8_7c'
    spec = importlib.util.spec_from_file_location(mod_name, src_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeReactor:
    NEVER = float('inf')

    def __init__(self, start_time=100.0):
        self.now = float(start_time)
        self.timers = []
        self._tick_hooks = []

    def monotonic(self):
        return self.now

    def add_tick_hook(self, fn):
        self._tick_hooks.append(fn)

    def advance(self, dt):
        if dt <= 0:
            return
        self.now += dt
        for hook in list(self._tick_hooks):
            hook(self.now, dt)

    def pause(self, waketime):
        if waketime > self.now:
            self.advance(waketime - self.now)
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        entry = {'cb': callback, 'waketime': waketime}
        self.timers.append(entry)
        return entry

    def run_due_timers(self):
        ran = 0
        for entry in list(self.timers):
            if entry['waketime'] <= self.now:
                nxt = entry['cb'](self.now)
                entry['waketime'] = self.NEVER if nxt is None else nxt
                ran += 1
        return ran


class FakeGCodeCommand:
    def __init__(self, name, params=None, responses=None):
        self._name = name
        self._params = dict(params or {})
        self._responses = responses if responses is not None else []

    class error(Exception):
        pass

    def get(self, name, default=None):
        if name in self._params:
            return str(self._params[name])
        if default is not None:
            return default
        raise self.error("Missing parameter %s" % (name,))

    def get_int(self, name, default=None, minval=None, maxval=None):
        val = int(self.get(name, default))
        if minval is not None and val < minval:
            raise self.error("%s below min %s" % (name, minval))
        if maxval is not None and val > maxval:
            raise self.error("%s above max %s" % (name, maxval))
        return val

    def get_float(self, name, default=None, minval=None, maxval=None):
        val = float(self.get(name, default))
        if minval is not None and val < minval:
            raise self.error("%s below min %s" % (name, minval))
        if maxval is not None and val > maxval:
            raise self.error("%s above max %s" % (name, maxval))
        return val

    def respond_info(self, msg):
        self._responses.append(msg)


class FakeSensor:
    """Models filament_switch_sensor filament_sensor_4."""

    def __init__(self, detected=True):
        self.detected = bool(detected)
        self.enabled = True
        self.enable_history = []
        self.runout_triggered = False

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.enable_history.append(self.enabled)

    def set_detected(self, detected, printing=False):
        was = self.detected
        self.detected = bool(detected)
        if was and not self.detected and self.enabled and printing:
            self.runout_triggered = True

    def get_status(self, eventtime):
        return {
            'filament_detected': self.detected,
            'enabled': self.enabled,
        }


class FakeOdometer:
    """Models filament_odometer position_4."""

    def __init__(self, pulses_per_mm=0.3):
        self.pulses_per_mm = pulses_per_mm
        self.enabled = True
        self.enable_history = []
        self._pulses = 0.0
        self.air_print_triggered = False

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.enable_history.append(self.enabled)

    def add_mm(self, mm):
        if mm > 0:
            self._pulses += mm * self.pulses_per_mm

    def get_pulse_count(self):
        return int(round(self._pulses)) & 0xffffffff


class FakeExtruder:
    def __init__(self, temperature=220.0, target=220.0):
        self.temperature = float(temperature)
        self.target = float(target)

    def get_status(self, eventtime):
        return {
            'temperature': self.temperature,
            'target': self.target,
        }


class FakeMCU:
    def __init__(self, reactor, pt_offset=10.0):
        self.reactor = reactor
        self.pt_offset = float(pt_offset)

    def estimated_print_time(self, eventtime):
        return float(eventtime) + self.pt_offset


class FakeToolhead:
    def __init__(self, reactor, pos=None, homed='xyz', mcu=None,
                 buffer_time_start=0.0, extrude_accel=None):
        self.reactor = reactor
        self.pos = list(pos if pos is not None else [130.0, 130.0, 5.0, 0.0])
        self.homed_axes = homed
        self.mcu = mcu
        self.buffer_time_start = float(buffer_time_start)
        self.extrude_accel = extrude_accel
        self.pending_move_end = reactor.monotonic()

    def get_position(self):
        return list(self.pos)

    def get_status(self, eventtime):
        return {
            'homed_axes': self.homed_axes,
            'position': list(self.pos),
        }

    def queue_move(self, dt, is_extrude_only=False):
        now = self.reactor.monotonic()
        if self.pending_move_end <= now:
            start = now + (self.buffer_time_start if is_extrude_only else 0.0)
        else:
            start = self.pending_move_end
        self.pending_move_end = start + dt

    def get_last_move_time(self):
        end = max(self.reactor.monotonic(), self.pending_move_end)
        if self.mcu is not None:
            return self.mcu.estimated_print_time(end)
        return end

    def wait_moves(self):
        if self.pending_move_end > self.reactor.monotonic():
            self.reactor.pause(self.pending_move_end)


class FakePrintStats:
    def __init__(self, state='printing', filename='test.gcode'):
        self.state = state
        self.filename = filename

    def get_status(self, eventtime):
        return {'state': self.state, 'filename': self.filename}


class FakeQuadRack:
    def __init__(self, current_tnn='T1A'):
        self.current_tnn = current_tnn

    def get_status(self, eventtime):
        return {'current_tnn': self.current_tnn}


class FakeConfigFile:
    def __init__(self, chute_x=277.0, chute_y=130.0,
                 pre_cut_x=-7.0, pre_cut_y=130.0):
        self.chute_x = chute_x
        self.chute_y = chute_y
        self.pre_cut_x = pre_cut_x
        self.pre_cut_y = pre_cut_y

    def get_status(self, eventtime):
        return {
            'settings': {
                'box': {
                    'extrude_pos_x': self.chute_x,
                    'extrude_pos_y': self.chute_y,
                    'pre_cut_pos_x': self.pre_cut_x,
                    'pre_cut_pos_y': self.pre_cut_y,
                }
            }
        }


class FakeBoxState:
    def __init__(self):
        self.Tn_data = {'state': 'connect', 'enable': 0}
        self.mode = '0'

    def get_box_mode(self, addr):
        return self.mode


class FakeBoxAction:
    def __init__(self, bus):
        self.bus = bus
        self.box_state = FakeBoxState()
        self.measuring_wheel_list = [0.0, 0.0, 0.0, 0.0]

    def communication_set_box_mode(self, addr, mode, get_info=False):
        self.bus.send_set_mode(addr, mode)
        if mode == 'IDLE':
            self.box_state.mode = '0'
        return 0

    def communication_get_box_state(self, addr):
        self.bus.send_get_state(addr)
        return 0

    def communication_measuring_wheel(self, addr, op):
        self.bus.send_wheel(addr)
        self.measuring_wheel_list = [
            self.bus.wheel_mm[s] for s in SLOTS
        ]
        return 0


class FakeBox:
    def __init__(self, bus):
        self.bus = bus
        self.box_action = FakeBoxAction(bus)
        self.connected = True
        self.slot_colors = ['-1', '-1', '-1', '-1']

    def get_status(self, eventtime):
        return {
            'type': 'CFS-Nano',
            'state': 'connect' if self.connected else 'disconnect',
            'T1': {
                'version': '1.5.4',
                'mode': self.box_action.box_state.mode,
                'color_value': list(self.slot_colors),
            }
        }


class FakeMsgFd:
    def __init__(self, bus):
        self.bus = bus

    def send_data(self, addr, cmd, timeout, retry_cnt=1, data=b'', debug=False):
        return self.bus.send_raw(addr, cmd, data, timeout)


class FakeExternDevMgr:
    """Stub for Creality's ExternDevMgr, backed by the printer's FakeNanoBus."""

    def __init__(self, config):
        printer = config.get_printer()
        self.bus = printer.lookup_object('_fake_bus')
        self._msg_fd = FakeMsgFd(self.bus)

    def resp_handle(self, resp):
        if resp is None:
            return 0xFF
        return resp

    def extrude_filament_slow(self, dev_type, slot, mm):
        return self.bus.slow_feed(slot, mm)

    def retrude_filament_slow(self, dev_type, slot, mm):
        return self.bus.slow_retract(slot, mm)


class FakeNanoBus:
    """Simulates the CFS Nano on the shared CAN/RS485 bus and filament geometry.

    Slot tip position convention (mm relative to filament_sensor_4):
      > 0  : past the sensor towards/inside the extruder (e.g. +90 in nozzle,
             +40 at lane drive after cut+retract or load_past_sensor)
      <= 0 : behind the sensor towards the hub/Nano (e.g. -120 parked behind hub)
    """

    def __init__(self, reactor, sensor, odometer, print_stats,
                 frame_overhead=0.75,
                 load_frame_overhead=0.65,
                 sync_frame_overhead=1.5,
                 fast_retract_rate=45.0,
                 straight_spinup=1.0,
                 straight_rate=30.0,
                 slow_rate=3.0):
        self.reactor = reactor
        self.sensor = sensor
        self.odometer = odometer
        self.print_stats = print_stats

        # Latency model (estimated from docs/recon.md measured steps:
        # ~0.6-0.9 s/frame in unload/load, ~1.5 s/frame in sync)
        self.frame_overhead = frame_overhead
        self.load_frame_overhead = load_frame_overhead
        self.sync_frame_overhead = sync_frame_overhead
        self.fast_retract_rate = fast_retract_rate
        self.straight_spinup = straight_spinup
        self.straight_rate = straight_rate
        self.slow_rate = slow_rate
        self._in_sync_window = False
        self._in_load_window = False

        # Filament positions per slot (mm relative to sensor_4)
        self.tip_pos = {'A': 90.0, 'B': -150.0, 'C': -150.0, 'D': -150.0}
        self.wheel_mm = {'A': 0.0, 'B': 0.0, 'C': 0.0, 'D': 0.0}
        self.clamped_slot = None
        self.preload_enabled = True
        self.straight_active = None  # (slot, start_time)

        # Grab state: becomes True after sync_load unless fault-injected
        self.extruder_gripped = True
        self.fail_grab_attempts = 0
        self.grab_attempts = 0
        self._attempt_counted = False
        self.grab_pulse_scale = 1.0

        # Fault injection knobs
        self.reject_next_feeds = 0
        self.preload_cycles_on_reject = 1
        self._preload_polls_left = 0
        self.err6_on_sync = False
        self.straight_feed_reject = False
        self.straight_no_sensor = False
        self.fast_retract_reject = False
        self.straight_stop_delay = 0.25
        self.raise_on_straight_stop = False
        self.raise_on_unclamp = False
        self.extra_clear_mm = 0.0
        self.pause_after_frame_idx = None
        self.pause_on_phase = None  # e.g. 'unload', 'load', 'sync', 'sync_round_2', 'post_load_select'
        self._slow_feed_count = 0

        self.frames = []
        self.box = None  # attached by FakePrinter
        self.toolhead = None  # attached by FakePrinter
        self.reactor.add_tick_hook(self._on_tick)

    def _printing_now(self):
        return self.print_stats.state == 'printing'

    def _update_sensor(self):
        any_past = any(pos > 0.0 for pos in self.tip_pos.values())
        self.sensor.set_detected(any_past, printing=self._printing_now())

    def _record_frame(self, label, cmd, data, resp, t0):
        x = self.toolhead.pos[0] if self.toolhead is not None else None
        self.frames.append({
            'index': len(self.frames) + 1,
            'label': label,
            'cmd': cmd,
            'data': data,
            'resp': resp,
            't_start': t0,
            't_end': self.reactor.monotonic(),
            'x': x,
        })
        if (self.pause_after_frame_idx is not None
                and len(self.frames) == self.pause_after_frame_idx):
            self.print_stats.state = 'paused'

    def _on_tick(self, now, dt):
        if self.straight_active is None:
            return
        slot, t_start = self.straight_active
        # Motion starts after straight_spinup seconds
        t_prev = now - dt
        move_start = max(t_prev, t_start + self.straight_spinup)
        if now > move_start:
            moved = (now - move_start) * self.straight_rate
            prev_pos = self.tip_pos[slot]
            if not self.straight_no_sensor:
                self.tip_pos[slot] += moved
                self.wheel_mm[slot] += moved
            # Nano pushing filament past the lane-4 odometer also turns it
            if self.tip_pos[slot] > 0.0:
                odo_mm = self.tip_pos[slot] - max(0.0, prev_pos)
                if odo_mm > 0.0:
                    self.odometer.add_mm(odo_mm)
                if (self.pause_on_phase == 'fast_push_after_hit'
                        and prev_pos <= 0.0):
                    self.print_stats.state = 'paused'
                elif (self.pause_on_phase == 'fast_push_coupled'
                        and self.tip_pos[slot] >= 35.0):
                    self.print_stats.state = 'paused'
            self._update_sensor()

    def _slot_from_chn(self, chn_byte):
        for s, b in GCHN_MAP.items():
            if b == bytes([chn_byte]):
                return s
        return '?'

    def _overhead(self):
        if self._in_sync_window:
            return self.sync_frame_overhead
        if self._in_load_window:
            return self.load_frame_overhead
        return self.frame_overhead

    def send_set_mode(self, addr, mode):
        t0 = self.reactor.monotonic()
        self.reactor.advance(self._overhead())
        self._record_frame('SET_MODE_%s' % mode, 0x04, mode, 0x00, t0)

    def send_get_state(self, addr):
        t0 = self.reactor.monotonic()
        self.reactor.advance(self.frame_overhead)
        if self._preload_polls_left > 0:
            self._preload_polls_left -= 1
            if self.box is not None:
                self.box.box_action.box_state.mode = '1'
        else:
            if self.box is not None:
                self.box.box_action.box_state.mode = '0'
        self._record_frame('GET_STATE', 0x0C, b'', 0x00, t0)

    def send_wheel(self, addr):
        t0 = self.reactor.monotonic()
        self.reactor.advance(self.frame_overhead * 2.0)
        self._record_frame('WHEEL_GET', 0x0E, b'', 0x00, t0)

    def send_raw(self, addr, cmd, data, timeout):
        t0 = self.reactor.monotonic()
        cmd_b = cmd[0] if isinstance(cmd, (bytes, bytearray)) else cmd
        if cmd_b == 0x0D:  # CMD_FILAMENT_PRELOAD
            self._in_sync_window = False
            self._in_load_window = False
            enable = len(data) >= 2 and data[1] == 1
            self.preload_enabled = enable
            self.reactor.advance(self.frame_overhead)
            self._record_frame('PRELOAD_%s' % ('ON' if enable else 'OFF'),
                               0x0D, data, 0x00, t0)
            return 0x00
        if cmd_b == 0x10:  # CMD_EXTRUDE_PROCESS
            slot = self._slot_from_chn(data[0])
            stage = data[1] if len(data) > 1 else 0
            if stage == 0x00:  # straight feed start
                self._in_sync_window = False
                self._in_load_window = True
                self.reactor.advance(self.load_frame_overhead)
                if self.straight_feed_reject:
                    self._record_frame('STRAIGHT_START_ERR_%s' % slot,
                                       0x10, data, 0x03, t0)
                    return 0x03
                self.clamped_slot = slot
                self.straight_active = (slot, self.reactor.monotonic())
                self._record_frame('STRAIGHT_START_%s' % slot,
                                   0x10, data, 0x00, t0)
                if self.pause_on_phase == 'load':
                    self.print_stats.state = 'paused'
                return 0x00
            if stage == 0x02:  # straight feed stop
                if self.raise_on_straight_stop:
                    self.raise_on_straight_stop = False
                    raise RuntimeError("injected straight stop bus error")
                self.reactor.advance(self.straight_stop_delay)  # recon.md: 0.03 s quiet bus
                self.straight_active = None
                self._record_frame('STRAIGHT_STOP_%s' % slot,
                                   0x10, data, 0x00, t0)
                if self.pause_on_phase == 'fast_push_stop':
                    self.print_stats.state = 'paused'
                return 0x00
        if cmd_b == 0x11:  # CMD_RETRUDE_PROCESS
            slot = self._slot_from_chn(data[0])
            arg = data[1] if len(data) > 1 else 0
            if arg == 0x02:  # unclamp / stop
                if (self.raise_on_unclamp is True
                        or self.raise_on_unclamp == slot):
                    self.raise_on_unclamp = False
                    raise RuntimeError("injected unclamp bus error")
                self.straight_active = None
                self.clamped_slot = None
                self._attempt_counted = False
                self.reactor.advance(self._overhead())
                self._record_frame('UNCLAMP_%s' % slot, 0x11, data, 0x00, t0)
                return 0x00
            # Fast retract of `arg` mm: Nano replies only when done
            self._in_sync_window = False
            self._in_load_window = False
            mm = float(arg)
            if self.fast_retract_reject:
                self.reactor.advance(self.frame_overhead)
                self._record_frame('FAST_RETRACT_ERR_%s_%d' % (slot, int(mm)),
                                   0x11, data, 0x03, t0)
                return 0x03
            self.clamped_slot = slot
            move_time = mm / self.fast_retract_rate
            self.reactor.advance(move_time + self.frame_overhead)
            actual = max(0.0, mm - self.extra_clear_mm)
            self.extra_clear_mm = 0.0
            self.tip_pos[slot] -= actual
            self.wheel_mm[slot] -= actual
            self._update_sensor()
            self._record_frame('FAST_RETRACT_%s_%d' % (slot, int(mm)),
                               0x11, data, 0x00, t0)
            if self.pause_on_phase == 'unload':
                self.print_stats.state = 'paused'
            return 0x00
        self.reactor.advance(self._overhead())
        self._record_frame('RAW_0x%02X' % cmd_b, cmd_b, data, 0x00, t0)
        return 0x00

    def slow_feed(self, slot, mm):
        t0 = self.reactor.monotonic()
        self._in_sync_window = True
        self._in_load_window = False
        if self.reject_next_feeds > 0:
            self.reject_next_feeds -= 1
            self._preload_polls_left = self.preload_cycles_on_reject
            if self.box is not None:
                self.box.box_action.box_state.mode = '1'
            # Instant rejection (< 3 s)
            self.reactor.advance(0.4)
            self._record_frame('SLOW_FEED_REJ_%s_%d' % (slot, int(mm)),
                               0x10, (slot, mm), 0x03, t0)
            return 0x03
        self.clamped_slot = slot
        # Hardware cap: 0x10/05 stops at 15.0 s (~45 mm) with 0x03
        raw_time = mm / self.slow_rate
        if raw_time > 15.0:
            self.reactor.advance(15.0 + self.sync_frame_overhead)
            moved = 15.0 * self.slow_rate
            resp = 0x03
        else:
            self.reactor.advance(raw_time + self.sync_frame_overhead)
            moved = float(mm)
            resp = 0x0A if self.err6_on_sync else 0x00
        self.tip_pos[slot] += moved
        self.wheel_mm[slot] += moved
        self._update_sensor()
        self._record_frame('SLOW_FEED_%s_%d' % (slot, int(mm)),
                           0x10, (slot, mm), resp, t0)
        self._slow_feed_count += 1
        if self.pause_on_phase == 'sync':
            self.print_stats.state = 'paused'
        elif self.pause_on_phase == 'sync_round_2' and self._slow_feed_count == 2:
            self.print_stats.state = 'paused'
        return resp

    def slow_retract(self, slot, mm):
        t0 = self.reactor.monotonic()
        self.clamped_slot = slot
        self.reactor.advance(self.frame_overhead)
        self.tip_pos[slot] -= float(mm)
        self.wheel_mm[slot] -= float(mm)
        self._update_sensor()
        self._record_frame('SLOW_RETRACT_%s_%d' % (slot, int(mm)),
                           0x1F, (slot, mm), 0x00, t0)
        return 0x00


class FakeGCode:
    def __init__(self, printer):
        self.printer = printer
        self.commands = {}
        self.scripts = []
        self.responses = []
        self.saved_states = {}
        self.relative_pos = False
        self.relative_e = False
        self.pause_calls = 0
        self.select_t3_calls = 0
        self.stock_t3_time = 1.6
        self.stock_t3_same_time = 0.3
        self.cut_time = 6.5
        self.clean_time = 1.8
        self.on_m109 = None
        self.fail_g28 = False

        # Register stock T3-T6 handlers
        for t in ('T3', 'T4', 'T5', 'T6'):
            self.commands[t] = self._stock_t3

    def _stock_t3(self, gcmd):
        self.select_t3_calls += 1
        qr = self.printer.lookup_object('quad_rack')
        th = self.printer.lookup_object('toolhead')
        th.wait_moves()
        dt = (self.stock_t3_same_time if qr.current_tnn == 'T1D'
              else self.stock_t3_time)
        self.printer.reactor.advance(dt)
        qr.current_tnn = 'T1D'
        # Stock T3 re-arms sensor_4 and odometer while printing (recon.md L262)
        ps = self.printer.lookup_object('print_stats')
        bus = self.printer.lookup_object('_fake_bus')
        if (bus.pause_on_phase == 'first_select'
                and self.select_t3_calls == 1):
            ps.state = 'paused'
        elif (bus.pause_on_phase == 'post_load_select'
                and self.select_t3_calls == 2):
            ps.state = 'paused'
        if ps.state == 'printing':
            self.printer.lookup_object(
                'filament_switch_sensor filament_sensor_4').set_enabled(True)
            odo = self.printer.lookup_object(
                'filament_odometer position_4', None)
            if odo is not None:
                odo.set_enabled(True)

    def register_command(self, name, func, desc=None):
        old = self.commands.get(name)
        if func is None:
            self.commands.pop(name, None)
        else:
            self.commands[name] = func
        return old

    def create_gcode_command(self, command, commandline, params):
        return FakeGCodeCommand(command, params, self.responses)

    def respond_info(self, msg):
        self.responses.append(msg)

    def run_script(self, script):
        self.run_script_from_command(script)

    def run_script_from_command(self, script):
        self.scripts.append(script)
        for raw in script.splitlines():
            line = raw.strip()
            if not line or line.startswith(';'):
                continue
            self._exec_line(line)

    def _exec_line(self, line):
        th = self.printer.lookup_object('toolhead')
        ext = self.printer.lookup_object('extruder')
        bus = self.printer.lookup_object('_fake_bus')
        sens = self.printer.lookup_object(
            'filament_switch_sensor filament_sensor_4')
        odo = self.printer.lookup_object('filament_odometer position_4', None)
        qr = self.printer.lookup_object('quad_rack')
        ps = self.printer.lookup_object('print_stats')

        parts = line.split()
        cmd = parts[0].upper()

        if cmd == 'M400':
            th.wait_moves()
        elif cmd == 'G90':
            self.relative_pos = False
        elif cmd == 'G91':
            self.relative_pos = True
        elif cmd == 'M82':
            self.relative_e = False
        elif cmd == 'M83':
            self.relative_e = True
        elif cmd == 'G28':
            if self.fail_g28:
                raise RuntimeError("injected G28 homing error")
            th.wait_moves()
            self.printer.reactor.advance(15.0)
            th.homed_axes = 'xyz'
        elif cmd in ('G0', 'G1'):
            params = {}
            for p in parts[1:]:
                if len(p) >= 2 and p[0].upper() in 'XYZEF':
                    params[p[0].upper()] = float(p[1:])
            speed = params.get('F', 6000.0) / 60.0  # mm/s
            dx = dy = dz = de = 0.0
            if 'X' in params:
                dx = params['X'] if self.relative_pos else params['X'] - th.pos[0]
                th.pos[0] += dx
            if 'Y' in params:
                dy = params['Y'] if self.relative_pos else params['Y'] - th.pos[1]
                th.pos[1] += dy
            if 'Z' in params:
                dz = params['Z'] if self.relative_pos else params['Z'] - th.pos[2]
                th.pos[2] += dz
            if 'E' in params:
                de = params['E'] if (self.relative_pos or self.relative_e) else params['E'] - th.pos[3]
                th.pos[3] += de
            dist_xyz = math.sqrt(dx * dx + dy * dy + dz * dz)
            is_e_only = (dist_xyz == 0.0 and abs(de) > 0.0)
            dist = max(dist_xyz, abs(de))
            if is_e_only and th.extrude_accel is not None and speed > 0:
                accel = float(th.extrude_accel)
                ramp = (speed * speed) / accel
                if dist >= ramp:
                    dt = dist / speed + speed / accel
                else:
                    dt = 2.0 * math.sqrt(dist / accel)
            else:
                dt = (dist / speed) + (0.15 if dist_xyz > 1.0 else 0.0) if speed > 0 else 0.0
            th.queue_move(dt, is_extrude_only=is_e_only)
            if de < 0 and qr.current_tnn == 'T1D':
                # Retract active lane-4 filament
                for s, pos in bus.tip_pos.items():
                    if pos > 0:
                        bus.tip_pos[s] += de
                        break
                bus._update_sensor()
            elif de > 0 and qr.current_tnn == 'T1D':
                # Extrude on lane 4: _purge_checked / _slicer_fill_and_check
                # run G1 E... with Nano unclamped; sync_load runs G0 E...
                if cmd == 'G1' and bus.clamped_slot is None:
                    if not bus._attempt_counted:
                        bus.grab_attempts += 1
                        bus._attempt_counted = True
                    if bus.grab_attempts <= bus.fail_grab_attempts:
                        pass  # failed grab -> 0 odometer pulses
                    elif bus.extruder_gripped and odo is not None:
                        odo.add_mm(de * bus.grab_pulse_scale)
                    if bus.pause_on_phase == 'slicer_fill':
                        ps.state = 'paused'
                elif odo is not None:
                    odo.add_mm(de)
        elif cmd == 'M109':
            th.wait_moves()
            for p in parts[1:]:
                if p.upper().startswith('S'):
                    target = float(p[1:])
                    ext.target = target
                    if abs(ext.temperature - target) > 2.0:
                        self.printer.reactor.advance(
                            abs(target - ext.temperature) * 0.5)
                        ext.temperature = target
                    else:
                        self.printer.reactor.advance(0.2)
                    if self.on_m109 is not None:
                        self.on_m109()
        elif cmd == 'M104':
            for p in parts[1:]:
                if p.upper().startswith('S'):
                    ext.target = float(p[1:])
        elif cmd == 'SAVE_GCODE_STATE':
            m = re.search(r'NAME=(\S+)', line)
            name = m.group(1) if m else 'default'
            self.saved_states[name] = (self.relative_pos, self.relative_e)
        elif cmd == 'RESTORE_GCODE_STATE':
            m = re.search(r'NAME=(\S+)', line)
            name = m.group(1) if m else 'default'
            if name in self.saved_states:
                self.relative_pos, self.relative_e = self.saved_states[name]
        elif cmd == 'SET_FILAMENT_SENSOR':
            m = re.search(r'ENABLE=(\d)', line)
            if m:
                sens.set_enabled(int(m.group(1)) != 0)
        elif cmd == 'BOX_MOVE_TO_CUT':
            th.wait_moves()
            # Move from current X to pre_cut (-7) then cut (-36.9) and back (-7)
            dist = abs(th.pos[0] - (-7.0))
            travel_dt = dist / (10000.0 / 60.0) + 0.15 if dist > 1.0 else 0.0
            # Blade press (-7 -> -36.9 -> -7) ~4.8 s (30 mm @ 10 mm/s + return)
            self.printer.reactor.advance(travel_dt + 4.8)
            th.pos[0] = -7.0
            th.pos[1] = 130.0
        elif cmd == 'BOX_NOZZLE_CLEAN':
            th.wait_moves()
            self.printer.reactor.advance(self.clean_time)
        elif cmd == 'BOX_ENABLE_CFS_PRINT':
            box = self.printer.lookup_object('box')
            m = re.search(r'ENABLE=(\d)', line)
            if m:
                box.box_action.box_state.Tn_data['enable'] = int(m.group(1))
        elif cmd == 'PAUSE':
            self.pause_calls += 1
            ps.state = 'paused'
        elif cmd in self.commands:
            self.commands[cmd](self.create_gcode_command(cmd, line, {}))


class FakeConfig:
    class error(Exception):
        pass

    def __init__(self, printer, options=None, name='i8_7c'):
        self._printer = printer
        self._options = dict(options or {})
        self._name = name

    def get_printer(self):
        return self._printer

    def get_name(self):
        return self._name

    def get(self, option, default=None):
        return self._options.get(option, default)

    def getboolean(self, option, default=False):
        val = self._options.get(option, default)
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in ('1', 'true', 'yes', 'on')

    def getint(self, option, default=0, minval=None, maxval=None):
        raw = self._options.get(option, default)
        if raw is None:
            return None
        val = int(raw)
        if minval is not None and val < minval:
            raise self.error("%s < %s" % (option, minval))
        if maxval is not None and val > maxval:
            raise self.error("%s > %s" % (option, maxval))
        return val

    def getfloat(self, option, default=0.0, minval=None, maxval=None,
                 above=None):
        raw = self._options.get(option, default)
        if raw is None:
            return None
        val = float(raw)
        if minval is not None and val < minval:
            raise self.error("%s < %s" % (option, minval))
        if maxval is not None and val > maxval:
            raise self.error("%s > %s" % (option, maxval))
        if above is not None and val <= above:
            raise self.error("%s <= %s" % (option, above))
        return val


class FakePrinter:
    def __init__(self, bus_kwargs=None, start_temp=220.0, print_state='printing',
                 initial_tnn='T1A', buffer_time_start=0.0, extrude_accel=None):
        self.tmpdir = tempfile.mkdtemp(prefix='i8_7c_test_')
        self.reactor = FakeReactor()
        self.mcu = FakeMCU(self.reactor)
        self.sensor = FakeSensor(detected=True)
        self.odometer = FakeOdometer()
        self.extruder = FakeExtruder(temperature=start_temp, target=start_temp)
        self.toolhead = FakeToolhead(
            self.reactor, mcu=self.mcu,
            buffer_time_start=buffer_time_start,
            extrude_accel=extrude_accel)
        self.print_stats = FakePrintStats(state=print_state)
        self.quad_rack = FakeQuadRack(current_tnn=initial_tnn)
        self.configfile = FakeConfigFile()
        self.bus = FakeNanoBus(
            self.reactor, self.sensor, self.odometer, self.print_stats,
            **(bus_kwargs or {})
        )
        self.box = FakeBox(self.bus)
        self.bus.box = self.box
        self.bus.toolhead = self.toolhead
        self.gcode = FakeGCode(self)
        self._events = {}
        self._objects = {
            'gcode': self.gcode,
            'mcu': self.mcu,
            'toolhead': self.toolhead,
            'extruder': self.extruder,
            'print_stats': self.print_stats,
            'quad_rack': self.quad_rack,
            'configfile': self.configfile,
            'box': self.box,
            'filament_switch_sensor filament_sensor_4': self.sensor,
            'filament_odometer position_4': self.odometer,
            '_fake_bus': self.bus,
        }

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {'config_file': os.path.join(self.tmpdir, 'printer.cfg')}

    def lookup_object(self, name, default=KeyError):
        if name in self._objects:
            return self._objects[name]
        if default is not KeyError:
            return default
        raise KeyError(name)

    def register_event_handler(self, event, cb):
        self._events.setdefault(event, []).append(cb)

    def send_event(self, event):
        for cb in self._events.get(event, []):
            cb()

    def build_addon(self, options=None, initial_slot='A'):
        mod = load_i8_7c_module()
        opts = {
            'wrap_tools': True,
            'sync_count': 3,
            'purge_mm': 60.0,
            'park_behind_mm': 120,
            'load_past_sensor_mm': 40,
            'color_map': False,
        }
        if options:
            opts.update(options)
        cfg = FakeConfig(self, opts)
        addon = mod.load_config(cfg)
        addon.lane4_slot = initial_slot
        addon._save_state()
        self.send_event('klippy:ready')
        return addon, mod

    def cleanup(self):
        for fn in os.listdir(self.tmpdir):
            try:
                os.unlink(os.path.join(self.tmpdir, fn))
            except OSError:
                pass
        try:
            os.rmdir(self.tmpdir)
        except OSError:
            pass

"""Offline unit tests for klipper/extras/i8_7c.py using fake Klipper objects.

Run with: python3 -m unittest discover -s tests -v
"""
import unittest

from tests.fake_klipper import FakeGCodeCommand, FakePrinter


# Exact G-code scripts and Nano bus frames produced by commit 1d02f75 with
# default options (wrap_tools=True, sync_count=3, purge_mm=60, fast_moves=True,
# warm in-print swap A -> B starting from X130 Y130 Z5).
EXPECTED_1D02F75_SCRIPTS = [
    'SAVE_GCODE_STATE NAME=SEVENC_CHANGE\nM400',
    'G91\nG1 Z2.00 F600\nG90',
    'SET_FILAMENT_SENSOR SENSOR=filament_sensor_4 ENABLE=0',
    'G90\nG1 X277.00 Y130.00 F12000\nM400',
    'M109 S220',
    'SET_FILAMENT_SENSOR SENSOR=filament_sensor_4 ENABLE=0',
    'BOX_MOVE_TO_CUT\nM400',
    'M83\nG1 E-50.00 F600\nM400',
    'G90\nG1 X277.00 Y130.00 F12000\nM400',
    'G90\nG1 X277.00 Y130.00 F12000\nM400',
    'SET_FILAMENT_SENSOR SENSOR=filament_sensor_4 ENABLE=0',
    'M400\nG91\nG0 E13.00 F180\nG90',
    'M400',
    'M400\nG91\nG0 E13.00 F180\nG90',
    'M400',
    'M400\nG91\nG0 E13.00 F180\nG90',
    'M400',
    'M83\nG1 E60.00 F240\nM400',
    'BOX_NOZZLE_CLEAN\nM400',
    'SET_FILAMENT_SENSOR SENSOR=filament_sensor_4 ENABLE=1',
    'G90\nG1 X130.000 Y130.000 F12000\nG1 Z5.000 F600',
    'RESTORE_GCODE_STATE NAME=SEVENC_CHANGE',
]

EXPECTED_1D02F75_FRAMES = [
    'PRELOAD_OFF',
    'SET_MODE_IDLE',
    'FAST_RETRACT_A_160',
    'SET_MODE_IDLE',
    'SET_MODE_IDLE',
    'UNCLAMP_A',
    'SET_MODE_IDLE',
    'SET_MODE_IDLE',
    'STRAIGHT_START_B',
    'STRAIGHT_STOP_B',
    'SET_MODE_IDLE',
    'SET_MODE_IDLE',
    'UNCLAMP_B',
    'SLOW_FEED_B_14',
    'SET_MODE_IDLE',
    'UNCLAMP_B',
    'SLOW_FEED_B_14',
    'SET_MODE_IDLE',
    'UNCLAMP_B',
    'SLOW_FEED_B_14',
    'SET_MODE_IDLE',
    'UNCLAMP_B',
    'SET_MODE_IDLE',
    'UNCLAMP_B',
    'PRELOAD_ON',
]


class TestI8SevenColorBaseline(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()

    def tearDown(self):
        self.printer.cleanup()

    def _run_tool(self, tool):
        gcmd = FakeGCodeCommand(tool, {}, self.printer.gcode.responses)
        self.printer.gcode.commands[tool](gcmd)
        return gcmd

    def test_baseline_swap_success_and_safety_checks(self):
        addon, _ = self.printer.build_addon()
        t0 = self.printer.reactor.monotonic()

        # Swap from slot A (loaded on lane 4) to slot B (T4)
        self._run_tool('T4')

        elapsed = self.printer.reactor.monotonic() - t0
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertFalse(addon.in_change)
        self.assertEqual(self.printer.quad_rack.current_tnn, 'T1D')
        # Safety: no runout fired, sensor and odometer restored enabled, preload on
        self.assertFalse(self.printer.sensor.runout_triggered)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)
        self.assertIsNone(self.printer.bus.clamped_slot)
        # Odometer saw the 60 mm purge (~18 pulses)
        self.assertGreaterEqual(self.printer.odometer.get_pulse_count(), 15)
        # Baseline sends 25 Nano bus frames (sync_count=3)
        self.assertEqual(len(self.printer.bus.frames), 25)
        # Simulated time should be in the calibrated ~80-95 s range (estimate)
        self.assertGreater(elapsed, 60.0)
        self.assertLess(elapsed, 110.0)

    def test_same_slot_skips_changeover(self):
        addon, _ = self.printer.build_addon(initial_slot='A')
        self._run_tool('T3')
        self.assertEqual(addon.lane4_slot, 'A')
        self.assertEqual(len(self.printer.bus.frames), 0)
        self.assertEqual(self.printer.quad_rack.current_tnn, 'T1D')

    def test_failed_grab_retries_and_succeeds(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.fail_grab_attempts = 1

        self._run_tool('T4')

        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.print_stats.state, 'printing')
        self.assertEqual(self.printer.gcode.pause_calls, 0)
        self.assertTrue(any('retrying once' in m
                            for m in self.printer.gcode.responses))
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)

    def test_failed_grab_twice_pauses_print(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.fail_grab_attempts = 2

        self._run_tool('T4')

        # Slot B was recorded before grab so user only needs SEVENC_ENGAGE
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.print_stats.state, 'paused')
        self.assertEqual(self.printer.gcode.pause_calls, 1)
        self.assertFalse(addon.in_change)
        # Safety checks restored in finally
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)

    def test_err6_during_sync_does_not_fail_swap(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.err6_on_sync = True

        self._run_tool('T4')

        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.print_stats.state, 'printing')
        self.assertEqual(self.printer.gcode.pause_calls, 0)

    def test_pause_during_swap_aborts_and_restores_safety(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        # Simulate user/stock pause firing during straight-feed load
        self.printer.bus.pause_on_phase = 'load'

        self._run_tool('T4')

        self.assertFalse(addon.in_change)
        self.assertEqual(self.printer.print_stats.state, 'paused')
        # Safety restored even after mid-swap abort
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)
        # G-code relative extrusion mode restored to saved M82 state
        self.assertFalse(self.printer.gcode.relative_e)

    def test_rejected_frames_wait_out_preloading_and_retry(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.reject_next_feeds = 2
        self.printer.bus.preload_cycles_on_reject = 1

        self._run_tool('T4')

        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.print_stats.state, 'printing')
        labels = [f['label'] for f in self.printer.bus.frames]
        self.assertTrue(any('SLOW_FEED_REJ' in l for l in labels))
        self.assertTrue(any(l == 'GET_STATE' for l in labels))

    def test_persistent_rejected_frames_fail_swap(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.reject_next_feeds = 5

        self._run_tool('T4')

        self.assertEqual(self.printer.print_stats.state, 'paused')
        self.assertEqual(self.printer.gcode.pause_calls, 1)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)

    def test_straight_feed_reject_falls_back_to_slow_load(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.straight_feed_reject = True

        self._run_tool('T4')

        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.print_stats.state, 'printing')
        labels = [f['label'] for f in self.printer.bus.frames]
        self.assertTrue(any('STRAIGHT_START_ERR' in l for l in labels))
        self.assertTrue(any(l.startswith('SLOW_FEED_B_30') for l in labels))

    def test_trim_redundant_frames_drops_seven_frames(self):
        addon, _ = self.printer.build_addon({'trim_redundant_frames': True})
        t0 = self.printer.reactor.monotonic()

        self._run_tool('T4')

        elapsed = self.printer.reactor.monotonic() - t0
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(len(self.printer.bus.frames), 18)
        self.assertIsNone(self.printer.bus.clamped_slot)
        self.assertFalse(self.printer.sensor.runout_triggered)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        # No back-to-back SET_MODE_IDLE frames
        labels = [f['label'] for f in self.printer.bus.frames]
        for a, b in zip(labels, labels[1:]):
            self.assertFalse(a == 'SET_MODE_IDLE' and b == 'SET_MODE_IDLE',
                             "duplicate IDLE in %s" % (labels,))
        self.assertLess(elapsed, 82.0)

    def test_trim_redundant_frames_still_unclamps_on_standalone_load_and_abort(self):
        # Standalone idle SEVENC_NANO_LOAD must still unclamp
        self.printer.print_stats.state = 'standby'
        self.printer.bus.tip_pos['A'] = -150.0
        self.printer.bus._update_sensor()
        addon, _ = self.printer.build_addon({'trim_redundant_frames': True},
                                            initial_slot=None)
        gcmd = FakeGCodeCommand('SEVENC_NANO_LOAD', {'SLOT': 'B'},
                                self.printer.gcode.responses)
        addon.cmd_NANO_LOAD(gcmd)
        self.assertIsNone(self.printer.bus.clamped_slot)

        # Abort mid-load with trim_redundant_frames must still unclamp
        p2 = FakePrinter()
        try:
            addon2, _ = p2.build_addon({'trim_redundant_frames': True})
            p2.bus.pause_on_phase = 'load'
            gcmd2 = FakeGCodeCommand('T4', {}, p2.gcode.responses)
            p2.gcode.commands['T4'](gcmd2)
            self.assertIsNone(p2.bus.clamped_slot)
            self.assertFalse(addon2.in_change)
        finally:
            p2.cleanup()

    def test_default_options_match_1d02f75_gcode_and_frames(self):
        addon, _ = self.printer.build_addon()
        self._run_tool('T4')
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(self.printer.gcode.scripts, EXPECTED_1D02F75_SCRIPTS)
        self.assertEqual([f['label'] for f in self.printer.bus.frames],
                         EXPECTED_1D02F75_FRAMES)

    def test_trim_pause_during_sync_round_2_unclamps(self):
        addon, _ = self.printer.build_addon({'trim_redundant_frames': True})
        self.printer.bus.pause_on_phase = 'sync_round_2'
        self._run_tool('T4')
        self.assertFalse(addon.in_change)
        self.assertEqual(self.printer.print_stats.state, 'paused')
        self.assertIsNone(self.printer.bus.clamped_slot)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)

    def test_trim_pause_at_lane_select_after_load_unclamps(self):
        addon, _ = self.printer.build_addon({'trim_redundant_frames': True})
        self.printer.bus.pause_on_phase = 'post_load_select'
        self._run_tool('T4')
        self.assertFalse(addon.in_change)
        self.assertEqual(self.printer.print_stats.state, 'paused')
        self.assertIsNone(self.printer.bus.clamped_slot)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)

    def test_sync_stop_each_round_false_and_single_long_round(self):
        # 3 rounds without mid-loop stops: 18 - 4 = 14 frames
        addon, _ = self.printer.build_addon({
            'trim_redundant_frames': True,
            'sync_stop_each_round': False,
        })
        self._run_tool('T4')
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertEqual(len(self.printer.bus.frames), 14)
        self.assertIsNone(self.printer.bus.clamped_slot)

        # Single long sync round (E35 + Nano 36): 12 frames total
        p2 = FakePrinter()
        try:
            addon2, _ = p2.build_addon({
                'trim_redundant_frames': True,
                'sync_stop_each_round': False,
                'sync_count': 1,
                'sync_e_mm': 35.0,
                'sync_nano_mm': 36,
                'sync_e_speed': 175.0,
            })
            gcmd = FakeGCodeCommand('T4', {}, p2.gcode.responses)
            p2.gcode.commands['T4'](gcmd)
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertEqual(len(p2.bus.frames), 12)
            self.assertIsNone(p2.bus.clamped_slot)
            self.assertIn('M400\nG91\nG0 E35.00 F175\nG90', p2.gcode.scripts)
        finally:
            p2.cleanup()

        # Pause on round 2 with sync_stop_each_round=False still unclamps
        p3 = FakePrinter()
        try:
            addon3, _ = p3.build_addon({
                'trim_redundant_frames': True,
                'sync_stop_each_round': False,
            })
            p3.bus.pause_on_phase = 'sync_round_2'
            gcmd3 = FakeGCodeCommand('T4', {}, p3.gcode.responses)
            p3.gcode.commands['T4'](gcmd3)
            self.assertIsNone(p3.bus.clamped_slot)
            self.assertFalse(addon3.in_change)
        finally:
            p3.cleanup()

    def test_preload_per_swap_false_saves_frames_and_restores_on_end_or_fail(self):
        addon, _ = self.printer.build_addon({
            'trim_redundant_frames': True,
            'sync_stop_each_round': False,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'preload_per_swap': False,
        })
        # First swap sends PRELOAD_OFF once and leaves preload off while printing
        self._run_tool('T4')
        self.assertFalse(self.printer.bus.preload_enabled)
        self.assertEqual(len(self.printer.bus.frames), 11)
        # Second swap during same print sends 0 preload frames (10 frames total)
        self.printer.bus.frames.clear()
        self._run_tool('T5')
        self.assertEqual(addon.lane4_slot, 'C')
        self.assertEqual(len(self.printer.bus.frames), 10)
        labels = [f['label'] for f in self.printer.bus.frames]
        self.assertNotIn('PRELOAD_OFF', labels)
        self.assertNotIn('PRELOAD_ON', labels)
        # When print finishes, timer restores auto-preload on
        self.printer.print_stats.state = 'complete'
        self.printer.reactor.advance(10.0)
        self.printer.reactor.run_due_timers()
        self.assertTrue(self.printer.bus.preload_enabled)

        # On swap failure, preload is restored immediately in finally
        p2 = FakePrinter()
        try:
            addon2, _ = p2.build_addon({'preload_per_swap': False})
            p2.bus.fail_grab_attempts = 2
            gcmd = FakeGCodeCommand('T4', {}, p2.gcode.responses)
            p2.gcode.commands['T4'](gcmd)
            self.assertEqual(p2.print_stats.state, 'paused')
            self.assertTrue(p2.bus.preload_enabled)
        finally:
            p2.cleanup()

    def test_retract_before_cut_runs_before_cut_with_optional_dwell(self):
        addon, _ = self.printer.build_addon({
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
            'retract_before_cut_speed': 1800.0,
            'retract_before_cut_dwell': 1.0,
        })
        t0 = self.printer.reactor.monotonic()
        self._run_tool('T4')
        elapsed_with = self.printer.reactor.monotonic() - t0
        self.assertEqual(addon.lane4_slot, 'B')
        scripts = self.printer.gcode.scripts
        pre_idx = scripts.index('M83\nG1 E-20.00 F1800\nM400')
        cut_idx = scripts.index('BOX_MOVE_TO_CUT\nM400')
        post_idx = scripts.index('M83\nG1 E-50.00 F600\nM400')
        self.assertLess(pre_idx, cut_idx)
        self.assertLess(cut_idx, post_idx)

        # Compare elapsed time vs no retract_before_cut: adds ~20/30 + 1.0 = ~1.67 s
        p2 = FakePrinter()
        try:
            p2.build_addon()
            t2 = p2.reactor.monotonic()
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            elapsed_base = p2.reactor.monotonic() - t2
            self.assertAlmostEqual(elapsed_with - elapsed_base,
                                   20.0 / 30.0 + 1.0, places=2)
        finally:
            p2.cleanup()

    def test_retract_before_cut_config_validation(self):
        from tests.fake_klipper import FakeConfig
        # Refusal 1: retract_before_cut_mm > 0 without blade_to_nozzle_mm
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({'retract_before_cut_mm': 15.0})
        # Refusal 2: retract_before_cut_mm > blade_to_nozzle_mm - 5
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_mm': 26.0,
            })
        # Accepted: exact 5 mm default safety margin (25.0 <= 30.0 - 5.0)
        addon, _ = self.printer.build_addon({
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 25.0,
        })
        self.assertEqual(addon.blade_to_nozzle, 30.0)
        self.assertEqual(addon.retract_before_cut, 25.0)
        self.assertEqual(addon.retract_before_cut_margin, 5.0)

        # Configurable margin: minimum 2 mm enforced
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_margin_mm': 1.9,
                'retract_before_cut_mm': 20.0,
            })
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_margin_mm': 2.0,
                'retract_before_cut_mm': 28.5,
            })
        addon2, _ = self.printer.build_addon({
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_margin_mm': 2.0,
            'retract_before_cut_mm': 28.0,
        })
        self.assertEqual(addon2.retract_before_cut_margin, 2.0)
        self.assertEqual(addon2.retract_before_cut, 28.0)

    def test_overlap_and_warm_cut_options_save_time_and_preserve_safety(self):
        # Warm mid-print swap: skips pre-cut chute detour, fast cut retract,
        # overlaps cut->chute travel with unload, skips redundant post-load select
        addon, _ = self.printer.build_addon({
            'cut_retract_speed': 1800.0,
            'travel_speed': 24000.0,
            'skip_warm_chute_before_cut': True,
            'overlap_chute_unload': True,
            'skip_redundant_select': True,
        })
        t0 = self.printer.reactor.monotonic()
        self._run_tool('T4')
        elapsed_opt = self.printer.reactor.monotonic() - t0
        self.assertEqual(addon.lane4_slot, 'B')
        scripts = self.printer.gcode.scripts
        self.assertNotIn('M109 S220', scripts)
        self.assertIn('M83\nG1 E-50.00 F1800\nM400', scripts)
        # Chute move queued without M400 so unload overlaps travel
        self.assertIn('G90\nG1 X277.00 Y130.00 F24000', scripts)
        # Stock T3 called twice (cut select + final _cmd_tool), not 3 times
        self.assertEqual(self.printer.gcode.select_t3_calls, 2)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        # Compare vs baseline: should be several seconds faster
        p_base = FakePrinter()
        try:
            p_base.build_addon()
            t_b = p_base.reactor.monotonic()
            p_base.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_base.gcode.responses))
            elapsed_base = p_base.reactor.monotonic() - t_b
            self.assertLess(elapsed_opt, elapsed_base - 5.0)
        finally:
            p_base.cleanup()

        # Cold nozzle with skip_warm_chute_before_cut=True MUST still move to
        # chute and heat with M109 before cutting (never heat over bed/part)
        p_cold = FakePrinter(start_temp=150.0)
        try:
            p_cold.extruder.target = 220.0
            p_cold.build_addon({'skip_warm_chute_before_cut': True})
            p_cold.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_cold.gcode.responses))
            self.assertIn('M109 S220', p_cold.gcode.scripts)
            chute_i = p_cold.gcode.scripts.index('G90\nG1 X277.00 Y130.00 F12000\nM400')
            m109_i = p_cold.gcode.scripts.index('M109 S220')
            cut_i = p_cold.gcode.scripts.index('BOX_MOVE_TO_CUT\nM400')
            self.assertLess(chute_i, m109_i)
            self.assertLess(m109_i, cut_i)
        finally:
            p_cold.cleanup()

        # skip_warm_chute_before_cut + retract_before_cut_mm > 0 MUST still
        # move to the chute before pre-cut retract/dwell (never ooze over part)
        p_rbc = FakePrinter()
        try:
            p_rbc.build_addon({
                'skip_warm_chute_before_cut': True,
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_mm': 20.0,
                'retract_before_cut_dwell': 0.5,
            })
            p_rbc.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_rbc.gcode.responses))
            chute_i = p_rbc.gcode.scripts.index('G90\nG1 X277.00 Y130.00 F12000\nM400')
            pre_i = p_rbc.gcode.scripts.index('M83\nG1 E-20.00 F1800\nM400')
            self.assertLess(chute_i, pre_i)
        finally:
            p_rbc.cleanup()

    def test_sensor_state_changing_during_m109_is_reread(self):
        # Default behaviour: if filament clears during a long M109 heat,
        # lane4_change re-reads the sensor after M109 and skips cut+unload.
        self.printer.extruder.temperature = 140.0
        addon, _ = self.printer.build_addon()

        def pull_out_during_heat():
            self.printer.bus.tip_pos['A'] = -150.0
            self.printer.bus._update_sensor()

        self.printer.gcode.on_m109 = pull_out_during_heat
        self._run_tool('T4')
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertNotIn('BOX_MOVE_TO_CUT\nM400', self.printer.gcode.scripts)
        labels = [f['label'] for f in self.printer.bus.frames]
        self.assertFalse(any(l.startswith('FAST_RETRACT_A') for l in labels))

    def test_lane4_engage_restores_gcode_state_on_failure(self):
        self.printer.print_stats.state = 'paused'
        addon, _ = self.printer.build_addon({'purge_mm': 30.0}, initial_slot='B')
        self.printer.bus.tip_pos['B'] = 40.0
        self.printer.bus._update_sensor()
        self.printer.bus.fail_grab_attempts = 2
        self.assertFalse(self.printer.gcode.relative_e)
        gcmd = FakeGCodeCommand('SEVENC_ENGAGE', {'SLOT': 'B'},
                                self.printer.gcode.responses)
        with self.assertRaises(FakeGCodeCommand.error):
            addon.cmd_ENGAGE(gcmd)
        self.assertFalse(self.printer.gcode.relative_e)
        self.assertFalse(addon.in_change)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)
        self.assertTrue(self.printer.bus.preload_enabled)

    def test_fail_avoids_double_pause_and_reports_error_when_paused(self):
        # 1. Pause at the first lane select (old slot A still at sensor!):
        #    must tell the user SEVENC_CHANGE SLOT=B and NEVER SEVENC_ENGAGE,
        #    and running that command while paused must load slot B.
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        self.printer.bus.pause_on_phase = 'first_select'
        self._run_tool('T4')
        self.assertEqual(addon.lane4_slot, 'A')
        self.assertTrue(self.printer.sensor.detected)
        self.assertEqual(self.printer.gcode.pause_calls, 0)
        abort_msgs = [m for m in self.printer.gcode.responses
                      if 'Do NOT resume yet' in m]
        self.assertEqual(len(abort_msgs), 1)
        self.assertIn('SEVENC_CHANGE SLOT=B', abort_msgs[0])
        self.assertNotIn('SEVENC_ENGAGE', abort_msgs[0])
        # Execute the named recovery command while paused -> slot B loaded
        self.printer.bus.pause_on_phase = None
        addon.cmd_LANE4_CHANGE(
            FakeGCodeCommand('SEVENC_CHANGE', {'SLOT': 'B'},
                             self.printer.gcode.responses))
        self.assertEqual(addon.lane4_slot, 'B')
        self.assertTrue(self.printer.sensor.detected)

        # 2. Two failed grabs during a print: slot B is already at the sensor,
        #    so the message must name SEVENC_ENGAGE SLOT=B (never SEVENC_CHANGE),
        #    and running SEVENC_ENGAGE SLOT=B while paused after fixing spool
        #    drag must engage slot B cleanly.
        p_grab = FakePrinter()
        try:
            addon_g, _ = p_grab.build_addon({'purge_mm': 30.0})
            p_grab.bus.fail_grab_attempts = 2
            p_grab.gcode.commands['T4'](
                FakeGCodeCommand('T4', {}, p_grab.gcode.responses))
            self.assertEqual(p_grab.print_stats.state, 'paused')
            self.assertEqual(p_grab.gcode.pause_calls, 1)
            fail_msgs = [m for m in p_grab.gcode.responses
                         if 'lane-4 change failed' in m]
            self.assertEqual(len(fail_msgs), 1)
            self.assertIn('SEVENC_ENGAGE SLOT=B', fail_msgs[0])
            self.assertNotIn('SEVENC_CHANGE', fail_msgs[0])
            # Fix spool drag and run the named command while paused
            p_grab.bus.fail_grab_attempts = 0
            p_grab.bus.grab_attempts = 0
            addon_g.cmd_ENGAGE(
                FakeGCodeCommand('SEVENC_ENGAGE', {'SLOT': 'B'},
                                 p_grab.gcode.responses))
            self.assertEqual(addon_g.lane4_slot, 'B')
            self.assertTrue(p_grab.sensor.detected)
            self.assertGreaterEqual(p_grab.odometer.get_pulse_count(), 8)
        finally:
            p_grab.cleanup()

        # 3. Manual SEVENC_CHANGE run while already paused that fails: raises
        #    gcmd.error instead of silently calling PAUSE (no-op)
        p2 = FakePrinter(print_state='paused')
        try:
            addon2, _ = p2.build_addon({'purge_mm': 30.0})
            p2.bus.fail_grab_attempts = 2
            gcmd = FakeGCodeCommand('SEVENC_CHANGE', {'SLOT': 'B'},
                                    p2.gcode.responses)
            with self.assertRaises(FakeGCodeCommand.error):
                addon2.cmd_LANE4_CHANGE(gcmd)
            self.assertEqual(p2.gcode.pause_calls, 0)
        finally:
            p2.cleanup()

    def test_abort_during_unload_topup_unclamps_slot(self):
        addon, _ = self.printer.build_addon({'purge_mm': 30.0})
        # Initial fast retract doesn't clear sensor -> enters top-up loop,
        # and print pauses after initial fast retract
        self.printer.bus.extra_clear_mm = 150.0
        self.printer.bus.pause_on_phase = 'unload'
        self._run_tool('T4')
        self.assertFalse(addon.in_change)
        self.assertIsNone(self.printer.bus.clamped_slot)
        self.assertTrue(self.printer.sensor.enabled)
        self.assertTrue(self.printer.odometer.enabled)

    def test_slicer_mode_config_validation(self):
        from tests.fake_klipper import FakeConfig
        base = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        # Invalid mode name
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({'purge_mode': 'invalid'})
        # Missing blade_to_nozzle_mm / retract_before_cut_mm
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({'purge_mode': 'slicer', 'purge_mm': 30.0})
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'purge_mode': 'slicer', 'purge_mm': 30.0,
                'blade_to_nozzle_mm': 30.0,
            })
        # Zero purge_mm refused (needed for idle/cold and chute fallback)
        bad_purge = dict(base, purge_mm=0.0)
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon(bad_purge)
        # Push past blade >= retract_before_cut_mm refused (39 - 30 = 9 >= 9)
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'purge_mode': 'slicer', 'purge_mm': 30.0,
                'sync_count': 3, 'sync_e_mm': 13.0,
                'blade_to_nozzle_mm': 30.0, 'retract_before_cut_mm': 9.0,
            })
        # Fill too short for 4-pulse grip floor (39 - 30 = 9, L=20 -> 11 mm = 3.3 pulses < 4)
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'purge_mode': 'slicer', 'purge_mm': 30.0,
                'sync_count': 3, 'sync_e_mm': 13.0,
                'blade_to_nozzle_mm': 30.0, 'retract_before_cut_mm': 20.0,
            })
        # Valid: 35 - 30 = 5 mm past blade, L=20 -> fill=15 mm (4.5 pulses >= 4.0)
        addon, _ = self.printer.build_addon(base)
        self.assertEqual(addon.purge_mode, 'slicer')
        self.assertAlmostEqual(addon._slicer_fill_mm(), 15.0, places=2)

    def test_slicer_mode_direct_lane4_swap_skips_chute_and_checks_grip(self):
        # Direct Nano-to-Nano (T3 -> T4): selector is already T1D at entry
        p = FakePrinter(initial_tnn='T1D')
        try:
            opts = {
                'purge_mode': 'slicer',
                'purge_mm': 30.0,
                'trim_redundant_frames': True,
                'sync_stop_each_round': False,
                'sync_count': 1,
                'sync_e_mm': 35.0,
                'sync_nano_mm': 36,
                'cut_retract_speed': 1800.0,
                'travel_speed': 24000.0,
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_mm': 20.0,
                'retract_before_cut_dwell': 0.5,
            }
            addon, _ = p.build_addon(opts, initial_slot='A')
            p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))

            self.assertEqual(addon.lane4_slot, 'B')
            self.assertEqual(p.print_stats.state, 'printing')
            self.assertIsNone(p.bus.clamped_slot)
            self.assertTrue(p.sensor.enabled)
            self.assertTrue(p.odometer.enabled)
            self.assertTrue(p.bus.preload_enabled)
            # Moved to pre-cut (-7, 130), NEVER to chute (277), no wipe, no 30 mm purge
            self.assertIn('G90\nG1 X-7.00 Y130.00 F24000\nM400', p.gcode.scripts)
            self.assertFalse(any('X277' in s for s in p.gcode.scripts))
            self.assertNotIn('BOX_NOZZLE_CLEAN\nM400', p.gcode.scripts)
            self.assertNotIn('M83\nG1 E30.00 F240\nM400', p.gcode.scripts)
            # Filled 15 mm at purge_speed (safe default below the blade)
            self.assertIn('M83\nG1 E15.00 F240\nM400', p.gcode.scripts)
            # Returned to start position
            self.assertIn('G90\nG1 X130.000 Y130.000 F24000\nG1 Z5.000 F600',
                          p.gcode.scripts)
            # All Nano unload/load/sync frames ran beside the bed (X < 0), never over bed
            move_frames = [f for f in p.bus.frames
                           if f['label'] not in ('PRELOAD_OFF', 'PRELOAD_ON')]
            self.assertTrue(move_frames)
            for f in move_frames:
                self.assertLess(f['x'], 0.0, "frame %s ran at X=%s" % (f['label'], f['x']))
            # Without skip_redundant_select, stock T3 is still called before cut,
            # after load, and at the end of _cmd_tool (3 calls total).
            self.assertEqual(p.gcode.select_t3_calls, 3)
        finally:
            p.cleanup()

        # With skip_redundant_select=True, skips pre-cut & post-load T3 (only final orig T3)
        p2 = FakePrinter(initial_tnn='T1D')
        try:
            opts2 = dict(opts, skip_redundant_select=True)
            addon2, _ = p2.build_addon(opts2, initial_slot='A')
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertEqual(p2.gcode.select_t3_calls, 1)
        finally:
            p2.cleanup()

    def test_slicer_mode_non_direct_and_non_qualifying_swaps_use_chute_path(self):
        slicer_opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }

        # 1. T0 -> T4 (entry selector is T1A, not T1D): MUST use chute path
        #    with the exact same scripts and frame trace as purge_mode=chute.
        p_t0 = FakePrinter(initial_tnn='T1A')
        p_chute_ref = FakePrinter(initial_tnn='T1A')
        try:
            addon, _ = p_t0.build_addon(slicer_opts, initial_slot='A')
            p_t0.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_t0.gcode.responses))
            chute_opts = dict(slicer_opts, purge_mode='chute')
            p_chute_ref.build_addon(chute_opts, initial_slot='A')
            p_chute_ref.gcode.commands['T4'](
                FakeGCodeCommand('T4', {}, p_chute_ref.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertEqual(p_t0.gcode.scripts, p_chute_ref.gcode.scripts)
            self.assertEqual([f['label'] for f in p_t0.bus.frames],
                             [f['label'] for f in p_chute_ref.bus.frames])
        finally:
            p_t0.cleanup()
            p_chute_ref.cleanup()

        # 2. current_tnn is None: MUST use chute path
        p_none = FakePrinter(initial_tnn=None)
        try:
            addon, _ = p_none.build_addon(slicer_opts, initial_slot='A')
            p_none.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_none.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertTrue(any('X277' in s for s in p_none.gcode.scripts))
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p_none.gcode.scripts)
        finally:
            p_none.cleanup()

        # 3. Missing odometer object: MUST decide chute path BEFORE cut
        p_noodo = FakePrinter(initial_tnn='T1D')
        try:
            del p_noodo._objects['filament_odometer position_4']
            addon, _ = p_noodo.build_addon(slicer_opts, initial_slot='A')
            p_noodo.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_noodo.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            chute_i = next(i for i, s in enumerate(p_noodo.gcode.scripts)
                           if 'X277' in s)
            cut_i = p_noodo.gcode.scripts.index('BOX_MOVE_TO_CUT\nM400')
            self.assertLess(chute_i, cut_i)
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p_noodo.gcode.scripts)
        finally:
            p_noodo.cleanup()

        # 4. Idle swap: MUST use chute path
        p_idle = FakePrinter(print_state='standby', initial_tnn='T1D')
        try:
            addon, _ = p_idle.build_addon(slicer_opts, initial_slot='A')
            p_idle.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_idle.gcode.responses))
            self.assertTrue(any('X277' in s for s in p_idle.gcode.scripts))
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p_idle.gcode.scripts)
        finally:
            p_idle.cleanup()

        # 5. Cold nozzle while printing: MUST use chute path & M109
        p_cold = FakePrinter(start_temp=150.0, initial_tnn='T1D')
        try:
            p_cold.extruder.target = 220.0
            addon, _ = p_cold.build_addon(slicer_opts, initial_slot='A')
            p_cold.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_cold.gcode.responses))
            self.assertIn('M109 S220', p_cold.gcode.scripts)
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p_cold.gcode.scripts)
        finally:
            p_cold.cleanup()

        # 6. First load (sensor empty): MUST use chute path
        p_first = FakePrinter(initial_tnn='T1D')
        try:
            p_first.bus.tip_pos['A'] = -150.0
            p_first.bus._update_sensor()
            addon, _ = p_first.build_addon(slicer_opts, initial_slot=None)
            p_first.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_first.gcode.responses))
            self.assertTrue(any('X277' in s for s in p_first.gcode.scripts))
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p_first.gcode.scripts)
        finally:
            p_first.cleanup()

        # 7. Unknown slot with filament present: uses chute path and errors cleanly
        p_unk = FakePrinter(initial_tnn='T1D')
        try:
            addon, _ = p_unk.build_addon(slicer_opts, initial_slot=None)
            p_unk.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_unk.gcode.responses))
            self.assertEqual(p_unk.print_stats.state, 'paused')
            self.assertTrue(any('SEVENC_SET_SLOT' in m for m in p_unk.gcode.responses))
        finally:
            p_unk.cleanup()

    def test_slicer_mode_grip_failure_falls_back_to_chute_and_both_fail_pauses(self):
        slicer_opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        # 1. Slicer grip check fails once -> moves to chute, slow sync + purge + wipe succeeds
        p1 = FakePrinter(initial_tnn='T1D')
        try:
            addon, _ = p1.build_addon(slicer_opts, initial_slot='A')
            p1.bus.fail_grab_attempts = 1
            p1.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p1.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertEqual(p1.print_stats.state, 'printing')
            self.assertEqual(p1.gcode.pause_calls, 0)
            self.assertTrue(any('moving to chute' in m for m in p1.gcode.responses))
            fill_i = p1.gcode.scripts.index('M83\nG1 E15.00 F240\nM400')
            chute_i = next(i for i, s in enumerate(p1.gcode.scripts) if 'X277' in s)
            purge_i = p1.gcode.scripts.index('M83\nG1 E30.00 F240\nM400')
            clean_i = p1.gcode.scripts.index('BOX_NOZZLE_CLEAN\nM400')
            self.assertLess(fill_i, chute_i)
            self.assertLess(chute_i, purge_i)
            self.assertLess(purge_i, clean_i)
            self.assertIsNone(p1.bus.clamped_slot)
            self.assertTrue(p1.sensor.enabled)
            self.assertTrue(p1.odometer.enabled)
        finally:
            p1.cleanup()

        # 2. Both slicer fill AND chute fallback fail -> pause with SEVENC_ENGAGE SLOT=B
        p2 = FakePrinter(initial_tnn='T1D')
        try:
            addon2, _ = p2.build_addon(slicer_opts, initial_slot='A')
            p2.bus.fail_grab_attempts = 2
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertEqual(p2.print_stats.state, 'paused')
            self.assertEqual(p2.gcode.pause_calls, 1)
            fail_msgs = [m for m in p2.gcode.responses if 'lane-4 change failed' in m]
            self.assertEqual(len(fail_msgs), 1)
            self.assertIn('SEVENC_ENGAGE SLOT=B', fail_msgs[0])
            self.assertNotIn('SEVENC_CHANGE', fail_msgs[0])
            self.assertIsNone(p2.bus.clamped_slot)
            self.assertTrue(p2.sensor.enabled)
            self.assertTrue(p2.odometer.enabled)
            self.assertTrue(p2.bus.preload_enabled)
            self.assertFalse(p2.gcode.relative_e)
        finally:
            p2.cleanup()

    def test_slicer_mode_pause_during_fill_aborts_without_chute_fallback(self):
        slicer_opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        p = FakePrinter(initial_tnn='T1D')
        try:
            addon, _ = p.build_addon(slicer_opts, initial_slot='A')
            p.bus.pause_on_phase = 'slicer_fill'
            p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
            self.assertFalse(addon.in_change)
            self.assertEqual(p.print_stats.state, 'paused')
            self.assertEqual(p.gcode.pause_calls, 0)
            self.assertFalse(any('X277' in s for s in p.gcode.scripts))
            self.assertIsNone(p.bus.clamped_slot)
            self.assertTrue(p.sensor.enabled)
            self.assertTrue(p.odometer.enabled)
            self.assertTrue(p.bus.preload_enabled)
            self.assertFalse(p.gcode.relative_e)
        finally:
            p.cleanup()

    def test_fast_push_config_and_ready_validation(self):
        from tests.fake_klipper import FakeConfig
        # Refusal: fast_push_speed > fast_rate
        with self.assertRaises(FakeConfig.error):
            self.printer.build_addon({
                'fast_rate': 30.0,
                'fast_push_speed': 35.0,
            })
        # Default fast_push_speed matches fast_rate (30.0, or lower if fast_rate < 30)
        addon, _ = self.printer.build_addon({'fast_rate': 25.0})
        self.assertEqual(addon.fast_push_speed, 25.0)
        # Refusal: fast_push with fast_moves=False
        p2 = FakePrinter()
        try:
            with self.assertRaises(FakeConfig.error):
                p2.build_addon({'fast_push': True, 'fast_moves': False})
        finally:
            p2.cleanup()
        # Refusal: stop allowance eats entire pre-blade room
        p3 = FakePrinter()
        try:
            with self.assertRaises(FakeConfig.error):
                p3.build_addon({
                    'fast_push': True,
                    'fast_push_speed': 30.0,
                    'fast_push_stop_allowance': 0.80,
                    'fast_push_approach_mm': 10.0,  # room=20 < 30*0.8=24
                })
        finally:
            p3.cleanup()
        # Refusal at klippy:ready when toolhead/mcu timing APIs are missing
        p4 = FakePrinter()
        try:
            del p4._objects['mcu']
            with self.assertRaises(FakeConfig.error):
                p4.build_addon({'fast_push': True})
        finally:
            p4.cleanup()

    def test_fast_push_slicer_mode_and_fast_fill_below_blade(self):
        base_opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'trim_redundant_frames': True,
            'preload_per_swap': False,
            'cut_retract_speed': 1800.0,
            'travel_speed': 24000.0,
            'skip_redundant_select': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
            'retract_before_cut_dwell': 0.5,
        }
        # Default (fast_fill_below_blade=False): below the blade uses purge_speed
        p1 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            addon, _ = p1.build_addon(base_opts, initial_slot='A')
            t0 = p1.reactor.monotonic()
            p1.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p1.gcode.responses))
            dt_safe = p1.reactor.monotonic() - t0
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertEqual(p1.print_stats.state, 'printing')
            self.assertIsNone(p1.bus.clamped_slot)
            self.assertIsNone(p1.bus.straight_active)
            # No chute move, no wipe, no slow sync frames
            self.assertFalse(any('X277' in s for s in p1.gcode.scripts))
            self.assertNotIn('BOX_NOZZLE_CLEAN\nM400', p1.gcode.scripts)
            labels = [f['label'] for f in p1.bus.frames]
            self.assertFalse(any(l.startswith('SLOW_FEED') for l in labels))
            # NEVER send SET_MODE_IDLE immediately before STRAIGHT_STOP
            for a, b in zip(labels, labels[1:]):
                self.assertFalse(a == 'SET_MODE_IDLE' and b.startswith('STRAIGHT_STOP'),
                                 "IDLE before STRAIGHT_STOP in %s" % (labels,))
            # Below-blade fill runs at F240 (purge_speed)
            self.assertTrue(any('F240\nM400' in s for s in p1.gcode.scripts))
            # ~32-38 s simulated
            self.assertLess(dt_safe, 40.0)
        finally:
            p1.cleanup()

        # Opt-in fast_fill_below_blade=True: faster fill, still ends at purge_speed
        p2 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            addon2, _ = p2.build_addon(
                dict(base_opts, fast_fill_below_blade=True), initial_slot='A')
            t0 = p2.reactor.monotonic()
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            dt_fast = p2.reactor.monotonic() - t0
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertLess(dt_fast, dt_safe - 1.5)
            # Final approach still at purge_speed (F240)
            self.assertIn('M83\nG1 E5.00 F240\nM400', p2.gcode.scripts)
        finally:
            p2.cleanup()

    def test_fast_push_stop_latency_0_03_06_15(self):
        opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'trim_redundant_frames': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        # 0.0 s and 0.3 s stop ack: within allowance & limit -> succeed chute-free
        for delay in (0.0, 0.3):
            p = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                            extrude_accel=500.0)
            try:
                p.bus.straight_stop_delay = delay
                addon, _ = p.build_addon(opts, initial_slot='A')
                p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
                self.assertEqual(addon.lane4_slot, 'B')
                self.assertEqual(p.print_stats.state, 'printing')
                self.assertFalse(any('X277' in s for s in p.gcode.scripts),
                                 "delay=%.1f unexpectedly fell back" % delay)
                self.assertIsNone(p.bus.clamped_slot)
            finally:
                p.cleanup()

        # 0.6 s and 1.5 s stop ack: MUST count as failed push -> chute fallback
        for delay in (0.6, 1.5):
            p = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                            extrude_accel=500.0)
            try:
                p.bus.straight_stop_delay = delay
                addon, _ = p.build_addon(opts, initial_slot='A')
                p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
                self.assertEqual(addon.lane4_slot, 'B')
                self.assertEqual(p.print_stats.state, 'printing')
                self.assertTrue(any('late stop' in m for m in p.gcode.responses),
                                "delay=%.1f did not report late stop" % delay)
                self.assertTrue(any('X277' in s for s in p.gcode.scripts),
                                "delay=%.1f did not fall back to chute" % delay)
                self.assertIn('BOX_NOZZLE_CLEAN\nM400', p.gcode.scripts)
                self.assertIsNone(p.bus.clamped_slot)
            finally:
                p.cleanup()

    def test_fast_push_start_delays_0_025_05(self):
        opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'trim_redundant_frames': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        # 0.0 s and 0.25 s toolhead start delay: succeed chute-free on first swap
        for bts in (0.0, 0.25):
            p = FakePrinter(initial_tnn='T1D', buffer_time_start=bts,
                            extrude_accel=500.0)
            try:
                addon, _ = p.build_addon(opts, initial_slot='A')
                p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
                self.assertEqual(addon.lane4_slot, 'B')
                self.assertFalse(any('X277' in s for s in p.gcode.scripts),
                                 "bts=%.2f unexpectedly fell back" % bts)
                self.assertAlmostEqual(addon._e_start_delay_est, bts, places=2)
            finally:
                p.cleanup()

        # 0.50 s unexpected start delay: swap 1 detects overshoot past pre-blade
        # room -> counts as late start & falls back safely, learns 0.50 s delay;
        # swap 2 queues earlier and succeeds chute-free!
        p5 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.50,
                         extrude_accel=500.0)
        try:
            addon5, _ = p5.build_addon(opts, initial_slot='A')
            p5.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p5.gcode.responses))
            self.assertEqual(addon5.lane4_slot, 'B')
            self.assertTrue(any('late start' in m for m in p5.gcode.responses))
            self.assertTrue(any('X277' in s for s in p5.gcode.scripts))
            self.assertAlmostEqual(addon5._e_start_delay_est, 0.50, places=2)
            # Second swap now pre-compensates 0.50 s and stays chute-free
            p5.gcode.scripts.clear()
            p5.gcode.responses.clear()
            p5.gcode.commands['T5'](FakeGCodeCommand('T5', {}, p5.gcode.responses))
            self.assertEqual(addon5.lane4_slot, 'C')
            self.assertFalse(any('X277' in s for s in p5.gcode.scripts))
        finally:
            p5.cleanup()

    def test_fast_push_chute_mode_and_after_other_lane_stops_before_blade(self):
        # T0 -> T4 (initial_tnn='T1A') with fast_push + retract_before_cut_mm:
        # chute path MUST select lane 4 before feeding and stop fast motion
        # strictly before the blade (treating L as 0).
        p = FakePrinter(initial_tnn='T1A', buffer_time_start=0.25,
                        extrude_accel=500.0)
        try:
            opts = {
                'purge_mode': 'slicer',  # forces chute path because T1A != T1D
                'purge_mm': 30.0,
                'fast_push': True,
                'fast_fill_below_blade': True,
                'trim_redundant_frames': True,
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_mm': 20.0,
            }
            addon, _ = p.build_addon(opts, initial_slot='A')
            p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertEqual(p.print_stats.state, 'printing')
            self.assertTrue(any('X277' in s for s in p.gcode.scripts))
            # Fast remainder above blade is 4.0 mm (25 - 21), then 5.0 mm @ F240
            # to blade, then 30.0 mm @ F240 purge — zero fast motion below blade!
            self.assertIn('M83\nG1 E4.00 F1800\nM400', p.gcode.scripts)
            self.assertIn('M83\nG1 E5.00 F240\nM400', p.gcode.scripts)
            self.assertIn('M83\nG1 E30.00 F240\nM400', p.gcode.scripts)
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p.gcode.scripts)
            self.assertIsNone(p.bus.clamped_slot)
        finally:
            p.cleanup()

        # Pure chute mode with fast_push + straight_feed timeout -> slow fallback
        p2 = FakePrinter(initial_tnn='T1A', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            p2.bus.straight_no_sensor = True
            addon2, _ = p2.build_addon({
                'purge_mode': 'chute',
                'purge_mm': 30.0,
                'fast_push': True,
                'fast_load_timeout': 3.0,
            }, initial_slot='A')
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertEqual(p2.print_stats.state, 'printing')
            labels = [f['label'] for f in p2.bus.frames]
            self.assertTrue(any(l.startswith('SLOW_FEED_B_30') for l in labels))
            self.assertIsNone(p2.bus.clamped_slot)
        finally:
            p2.cleanup()

    def test_fast_push_pause_after_hit_coupled_and_stop_records_slot_and_recovers(self):
        opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'trim_redundant_frames': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        for phase in ('fast_push_after_hit', 'fast_push_coupled', 'fast_push_stop'):
            p = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                            extrude_accel=500.0)
            try:
                addon, _ = p.build_addon(opts, initial_slot='A')
                p.bus.pause_on_phase = phase
                p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))

                self.assertFalse(addon.in_change)
                self.assertEqual(p.print_stats.state, 'paused')
                self.assertEqual(p.gcode.pause_calls, 0)
                # Slot B MUST already be recorded because sensor triggered!
                self.assertEqual(addon.lane4_slot, 'B',
                                 "phase=%s left lane4_slot=%s" % (phase, addon.lane4_slot))
                self.assertTrue(p.sensor.detected)
                self.assertIsNone(p.bus.clamped_slot)
                self.assertIsNone(p.bus.straight_active)
                self.assertTrue(p.sensor.enabled)
                self.assertTrue(p.odometer.enabled)
                self.assertTrue(p.bus.preload_enabled)
                self.assertFalse(p.gcode.relative_e)
                # Recovery message MUST name SEVENC_ENGAGE SLOT=B (never SEVENC_CHANGE)
                msgs = [m for m in p.gcode.responses if 'Do NOT resume yet' in m]
                self.assertEqual(len(msgs), 1, "phase=%s msgs=%s" % (phase, p.gcode.responses))
                self.assertIn('SEVENC_ENGAGE SLOT=B', msgs[0])
                self.assertNotIn('SEVENC_CHANGE', msgs[0])
                # Running the exact named command while paused MUST succeed!
                p.bus.pause_on_phase = None
                addon.cmd_ENGAGE(FakeGCodeCommand('SEVENC_ENGAGE', {'SLOT': 'B'},
                                                  p.gcode.responses))
                self.assertEqual(addon.lane4_slot, 'B')
                self.assertTrue(p.sensor.detected)
                self.assertIsNone(p.bus.clamped_slot)
            finally:
                p.cleanup()

    def test_fast_push_finally_exceptions_do_not_hide_error_or_leave_clamped(self):
        opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        # 1. _stop_straight raises during a pause abort: original pause error is
        #    preserved AND fallback _stop() still unclamps the slot!
        p1 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            addon1, _ = p1.build_addon(opts, initial_slot='A')
            p1.bus.pause_on_phase = 'fast_push_coupled'
            p1.bus.raise_on_straight_stop = True
            p1.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p1.gcode.responses))
            self.assertIsNone(p1.bus.clamped_slot)
            self.assertFalse(addon1.in_change)
            self.assertTrue(any('print paused during lane-4 change' in m
                                for m in p1.gcode.responses))
            self.assertTrue(p1.sensor.enabled)
            self.assertTrue(p1.odometer.enabled)
        finally:
            p1.cleanup()

        # 2. _unclamp raises during a pause abort: original pause error is preserved!
        p2 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            addon2, _ = p2.build_addon(opts, initial_slot='A')
            p2.bus.pause_on_phase = 'fast_push_coupled'
            p2.bus.raise_on_unclamp = 'B'
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            self.assertFalse(addon2.in_change)
            self.assertTrue(any('print paused during lane-4 change' in m
                                for m in p2.gcode.responses))
            self.assertTrue(p2.sensor.enabled)
            self.assertTrue(p2.odometer.enabled)
        finally:
            p2.cleanup()

    def test_fast_push_slower_extruder_surplus_bound(self):
        # Extruder slower than Nano (20 mm/s vs 30 mm/s): Nano stops early so
        # surplus <= fast_push_max_surplus_mm (8 mm) at 0.0 and 0.3 s ack,
        # and fails at 0.6 s ack (17 mm > 8 mm).
        opts = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'fast_push_speed': 20.0,
            'fast_push_max_surplus_mm': 8.0,
            'trim_redundant_frames': True,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        p_ok = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                           extrude_accel=500.0)
        try:
            p_ok.bus.straight_stop_delay = 0.3
            addon, _ = p_ok.build_addon(opts, initial_slot='A')
            plan = addon._fast_push_plan(20.0)
            self.assertAlmostEqual(plan['t_push'], 0.50, places=2)
            self.assertAlmostEqual(plan['t_allow'], 0.30, places=2)
            p_ok.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_ok.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'B')
            self.assertFalse(any('X277' in s for s in p_ok.gcode.scripts))
        finally:
            p_ok.cleanup()

        p_late = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                             extrude_accel=500.0)
        try:
            p_late.bus.straight_stop_delay = 0.6
            addon2, _ = p_late.build_addon(opts, initial_slot='A')
            p_late.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_late.gcode.responses))
            self.assertEqual(addon2.lane4_slot, 'B')
            self.assertTrue(any('late stop' in m for m in p_late.gcode.responses))
            self.assertTrue(any('X277' in s for s in p_late.gcode.scripts))
        finally:
            p_late.cleanup()

    def test_fast_push_auto_disables_after_consecutive_failures_and_resets_next_print(self):
        # Case A: slow sync (E35, L=20 -> 15 mm = 4.5 pulses) passes 4-pulse floor,
        # so after 2 consecutive late stops, swap 3 stays chute-free using slow sync.
        opts_ok_slow = {
            'purge_mode': 'slicer',
            'purge_mm': 30.0,
            'fast_push': True,
            'fast_push_max_failures': 2,
            'trim_redundant_frames': True,
            'sync_stop_each_round': False,
            'sync_count': 1,
            'sync_e_mm': 35.0,
            'sync_nano_mm': 36,
            'blade_to_nozzle_mm': 30.0,
            'retract_before_cut_mm': 20.0,
        }
        p = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                        extrude_accel=500.0)
        try:
            p.bus.straight_stop_delay = 0.6
            addon, _ = p.build_addon(opts_ok_slow, initial_slot='A')
            # Swap 1: 1st late stop -> still enabled
            p.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p.gcode.responses))
            self.assertFalse(addon._fast_push_disabled_for_print)
            # Swap 2: 2nd consecutive late stop -> disables with ONE message
            p.gcode.commands['T5'](FakeGCodeCommand('T5', {}, p.gcode.responses))
            self.assertTrue(addon._fast_push_disabled_for_print)
            disable_msgs = [m for m in p.gcode.responses
                            if 'disabling fast_push for the rest of this print' in m]
            self.assertEqual(len(disable_msgs), 1)
            # SEVENC_STATUS reports in-print fast_push summary
            status_resp = []
            addon.cmd_STATUS(FakeGCodeCommand('SEVENC_STATUS', {}, status_resp))
            self.assertTrue(any('DISABLED_FOR_PRINT' in m and 'late_stop=2' in m
                                for m in status_resp))
            # Swap 3: uses slow sync on slicer path (no chute X277, no second disable msg)
            p.gcode.scripts.clear()
            p.bus.frames.clear()
            p.gcode.commands['T6'](FakeGCodeCommand('T6', {}, p.gcode.responses))
            self.assertEqual(addon.lane4_slot, 'D')
            self.assertFalse(any('X277' in s for s in p.gcode.scripts))
            self.assertIn('M83\nG1 E15.00 F240\nM400', p.gcode.scripts)
            self.assertTrue(any(f['label'].startswith('SLOW_FEED_D')
                                for f in p.bus.frames))
            disable_msgs2 = [m for m in p.gcode.responses
                             if 'disabling fast_push for the rest of this print' in m]
            self.assertEqual(len(disable_msgs2), 1)
            # Next print resets auto-disable and re-enables fast_push
            p.print_stats.state = 'complete'
            p.reactor.advance(5.0)
            p.reactor.run_due_timers()
            p.print_stats.state = 'printing'
            p.bus.straight_stop_delay = 0.25
            p.gcode.scripts.clear()
            p.bus.frames.clear()
            p.gcode.commands['T3'](FakeGCodeCommand('T3', {}, p.gcode.responses))
            self.assertFalse(addon._fast_push_disabled_for_print)
            self.assertEqual(addon._fp_print_stats['ok'], 1)
            self.assertFalse(any(f['label'].startswith('SLOW_FEED')
                                 for f in p.bus.frames))
            self.assertFalse(any('X277' in s for s in p.gcode.scripts))
        finally:
            p.cleanup()

        # Case B: slow sync (3x13=39 mm, L=20 -> 11 mm = 3.3 pulses < 4) FAILS
        # the 4-pulse floor -> after 2 no-grip failures, swap 3 MUST use chute path!
        opts_short_slow = dict(opts_ok_slow, sync_count=3, sync_e_mm=13.0,
                               sync_nano_mm=14)
        p2 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            addon2, _ = p2.build_addon(opts_short_slow, initial_slot='A')
            # Swap 1: grip fails once on fast_push, chute fallback succeeds
            p2.bus.fail_grab_attempts = 1
            p2.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p2.gcode.responses))
            self.assertFalse(addon2._fast_push_disabled_for_print)
            # Swap 2: grip fails once again -> 2 consecutive failures -> disables!
            p2.bus.grab_attempts = 0
            p2.bus.fail_grab_attempts = 1
            p2.gcode.commands['T5'](FakeGCodeCommand('T5', {}, p2.gcode.responses))
            self.assertTrue(addon2._fast_push_disabled_for_print)
            self.assertEqual(addon2._fp_print_stats['no_grip'], 2)
            # Swap 3: slow sync fails 4-pulse floor -> takes chute path!
            p2.bus.fail_grab_attempts = 0
            p2.gcode.scripts.clear()
            p2.gcode.commands['T6'](FakeGCodeCommand('T6', {}, p2.gcode.responses))
            self.assertEqual(addon2.lane4_slot, 'D')
            self.assertTrue(any('X277' in s for s in p2.gcode.scripts))
            self.assertIn('BOX_NOZZLE_CLEAN\nM400', p2.gcode.scripts)
        finally:
            p2.cleanup()

        # Case C: fast_push_max_failures=0 never disables; non-consecutive resets
        p3 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            p3.bus.straight_stop_delay = 0.6
            addon3, _ = p3.build_addon(
                dict(opts_ok_slow, fast_push_max_failures=0), initial_slot='A')
            for tool in ('T4', 'T5', 'T6'):
                p3.gcode.commands[tool](FakeGCodeCommand(tool, {}, p3.gcode.responses))
            self.assertFalse(addon3._fast_push_disabled_for_print)
            self.assertEqual(addon3._fp_print_stats['late_stop'], 3)
        finally:
            p3.cleanup()

        # Case D: fallback (straight feed reject / timeout) counts toward
        # consecutive failures too!
        p4 = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            p4.bus.straight_feed_reject = True
            addon4, _ = p4.build_addon(opts_ok_slow, initial_slot='A')
            p4.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p4.gcode.responses))
            self.assertFalse(addon4._fast_push_disabled_for_print)
            p4.gcode.commands['T5'](FakeGCodeCommand('T5', {}, p4.gcode.responses))
            self.assertTrue(addon4._fast_push_disabled_for_print)
            self.assertEqual(addon4._fp_print_stats['fallback'], 2)
        finally:
            p4.cleanup()

    def test_bench_push_refusals_and_failing_g28(self):
        # 1. Refused while printing or paused
        for st in ('printing', 'paused'):
            p = FakePrinter(print_state=st)
            try:
                addon, _ = p.build_addon({'purge_mm': 30.0})
                with self.assertRaises(FakeGCodeCommand.error):
                    addon.cmd_BENCH_PUSH(
                        FakeGCodeCommand('SEVENC_BENCH_PUSH', {}, p.gcode.responses))
            finally:
                p.cleanup()

        # 2. Refused when speed > fast_rate, fast_moves=False, unknown slot, or missing odometer
        p2 = FakePrinter(print_state='standby')
        try:
            addon, _ = p2.build_addon({'purge_mm': 30.0, 'fast_rate': 30.0},
                                      initial_slot='A')
            with self.assertRaises(FakeGCodeCommand.error):
                addon.cmd_BENCH_PUSH(FakeGCodeCommand(
                    'SEVENC_BENCH_PUSH', {'SPEEDS': '10,35'}, p2.gcode.responses))
            addon.lane4_slot = None
            with self.assertRaises(FakeGCodeCommand.error):
                addon.cmd_BENCH_PUSH(FakeGCodeCommand(
                    'SEVENC_BENCH_PUSH', {}, p2.gcode.responses))
        finally:
            p2.cleanup()

        p3 = FakePrinter(print_state='standby')
        try:
            del p3._objects['filament_odometer position_4']
            addon, _ = p3.build_addon({'purge_mm': 30.0}, initial_slot='A')
            with self.assertRaises(FakeGCodeCommand.error):
                addon.cmd_BENCH_PUSH(FakeGCodeCommand(
                    'SEVENC_BENCH_PUSH', {}, p3.gcode.responses))
        finally:
            p3.cleanup()

        p4 = FakePrinter(print_state='standby')
        try:
            addon, _ = p4.build_addon({'purge_mm': 30.0, 'fast_moves': False},
                                      initial_slot='A')
            with self.assertRaises(FakeGCodeCommand.error):
                addon.cmd_BENCH_PUSH(FakeGCodeCommand(
                    'SEVENC_BENCH_PUSH', {}, p4.gcode.responses))
        finally:
            p4.cleanup()

        # 3. Failing G28 MUST NOT leave in_change=True or break sensor/odometer
        p5 = FakePrinter(print_state='standby', start_temp=25.0)
        try:
            p5.extruder.target = 0.0
            p5.toolhead.homed_axes = ''
            p5.gcode.fail_g28 = True
            addon5, _ = p5.build_addon({'purge_mm': 30.0}, initial_slot='A')
            with self.assertRaises(RuntimeError):
                addon5.cmd_BENCH_PUSH(FakeGCodeCommand(
                    'SEVENC_BENCH_PUSH', {'SLOTS': 'AB', 'REPEAT': '1'},
                    p5.gcode.responses))
            self.assertFalse(addon5.in_change)
            self.assertTrue(p5.sensor.enabled)
            self.assertTrue(p5.odometer.enabled)
            self.assertEqual(p5.extruder.target, 0.0)
        finally:
            p5.cleanup()

    def test_bench_push_defaults_chute_plan_and_target_restore(self):
        # Default SPEEDS=30, REPEAT=2, SLOTS=ABCD -> 8 swaps; starts from cold
        # target=0 and restores nozzle target=0 on success; always purges at chute.
        p = FakePrinter(print_state='standby', start_temp=25.0,
                        initial_tnn='T1D', buffer_time_start=0.25,
                        extrude_accel=500.0)
        try:
            p.extruder.target = 0.0
            p.bus.straight_stop_delay = 0.20
            addon, _ = p.build_addon({
                'purge_mode': 'slicer',
                'purge_mm': 30.0,
                'fast_push': True,
                'blade_to_nozzle_mm': 30.0,
                'retract_before_cut_mm': 20.0,
            }, initial_slot='A')
            addon.cmd_BENCH_PUSH(FakeGCodeCommand(
                'SEVENC_BENCH_PUSH', {}, p.gcode.responses))

            # Plan printed before moving anything (8 swaps = 1 speed x 2 repeats x 4 slots)
            plan_lines = [m for m in p.gcode.responses
                          if m.startswith('i8-7c bench push plan:')]
            self.assertEqual(len(plan_lines), 1)
            self.assertIn('8 swaps', plan_lines[0])
            self.assertIn('cannot be cancelled', plan_lines[0])
            att_lines = [m for m in p.gcode.responses
                         if m.startswith('i8-7c bench push: ')]
            self.assertEqual(len(att_lines), 8)
            for line in att_lines:
                self.assertIn('grabbed=YES', line)
            summary = [m for m in p.gcode.responses
                       if m.startswith('i8-7c bench push summary:')][0]
            self.assertIn('fastest zero-miss speed: 30.0 mm/s', summary)
            self.assertIn('weak=0  no_grip=0', summary)
            self.assertIn('ack(min/med/max)=', summary)
            self.assertIn('start_delay(min/med/max)=', summary)
            self.assertIn('idle bus latency may be lower than in-print', summary)
            self.assertIn('expected to be faster than slow sync', summary)
            # Always purged at chute and restored target=0
            self.assertTrue(any('X277' in s for s in p.gcode.scripts))
            self.assertEqual(p.extruder.target, 0.0)
            self.assertIn('M104 S0', p.gcode.scripts)
            self.assertFalse(addon.in_change)
            self.assertIsNone(p.bus.clamped_slot)
            self.assertTrue(p.sensor.enabled)
            self.assertTrue(p.odometer.enabled)
            self.assertTrue(p.bus.preload_enabled)
            self.assertFalse(p.gcode.relative_e)
        finally:
            p.cleanup()

    def test_bench_push_weak_grip_late_stop_consec_misses_and_jam_restore(self):
        # 1. Weak grip (3 of 9 expected pulses, 2 <= 3 < 4.5): reported WEAK,
        #    NOT counted as ok/pass!
        p_weak = FakePrinter(print_state='standby', start_temp=200.0,
                             buffer_time_start=0.25, extrude_accel=500.0)
        try:
            p_weak.extruder.target = 200.0
            p_weak.bus.straight_stop_delay = 0.20
            p_weak.bus.grab_pulse_scale = 0.33  # 30*0.3*0.33 = ~3 pulses (< 4.5)
            addon_w, _ = p_weak.build_addon({'purge_mm': 30.0}, initial_slot='A')
            addon_w.cmd_BENCH_PUSH(FakeGCodeCommand('SEVENC_BENCH_PUSH', {
                'SLOTS': 'AB', 'SPEEDS': '30', 'REPEAT': '1',
            }, p_weak.gcode.responses))
            att_lines = [m for m in p_weak.gcode.responses
                         if m.startswith('i8-7c bench push: ')]
            self.assertEqual(len(att_lines), 2)
            self.assertTrue(all('grabbed=WEAK' in l for l in att_lines))
            summary = [m for m in p_weak.gcode.responses
                       if m.startswith('i8-7c bench push summary:')][0]
            self.assertIn('ok=0/2', summary)
            self.assertIn('weak=2  no_grip=0', summary)
            self.assertIn('fastest zero-miss speed: none', summary)
            # Restores prior target (200)
            self.assertEqual(p_weak.extruder.target, 200.0)
        finally:
            p_weak.cleanup()

        # 2. Late stop (0.6 s): NEVER counted as ok/pass; verdict advises slow sync
        p1 = FakePrinter(print_state='standby', buffer_time_start=0.25,
                         extrude_accel=500.0)
        try:
            p1.bus.straight_stop_delay = 0.60
            addon1, _ = p1.build_addon({'purge_mm': 30.0}, initial_slot='A')
            addon1.cmd_BENCH_PUSH(FakeGCodeCommand('SEVENC_BENCH_PUSH', {
                'SLOTS': 'AB', 'SPEEDS': '20,30', 'REPEAT': '1',
            }, p1.gcode.responses))
            summary = [m for m in p1.gcode.responses
                       if m.startswith('i8-7c bench push summary:')][0]
            self.assertIn('fastest zero-miss speed: none', summary)
            self.assertIn('late=2  weak=0  no_grip=0', summary)
            self.assertIn('slow sync is expected to be faster', summary)
        finally:
            p1.cleanup()

        # 3. 3 consecutive ungripped attempts -> stops automatically & restores target=0
        p_miss = FakePrinter(print_state='standby', start_temp=25.0,
                             buffer_time_start=0.25, extrude_accel=500.0)
        try:
            p_miss.extruder.target = 0.0
            p_miss.bus.extruder_gripped = False
            addon_m, _ = p_miss.build_addon({'purge_mm': 30.0}, initial_slot='A')
            with self.assertRaises(FakeGCodeCommand.error) as ctx:
                addon_m.cmd_BENCH_PUSH(FakeGCodeCommand('SEVENC_BENCH_PUSH', {
                    'SLOTS': 'ABCD', 'SPEEDS': '30', 'REPEAT': '2',
                }, p_miss.gcode.responses))
            self.assertIn('3 consecutive ungripped', str(ctx.exception))
            att_lines = [m for m in p_miss.gcode.responses
                         if m.startswith('i8-7c bench push: ')]
            self.assertEqual(len(att_lines), 3)
            self.assertEqual(p_miss.extruder.target, 0.0)
            self.assertFalse(addon_m.in_change)
            self.assertTrue(p_miss.sensor.enabled)
            self.assertTrue(p_miss.odometer.enabled)
            self.assertTrue(p_miss.bus.preload_enabled)
        finally:
            p_miss.cleanup()

        # 4. Jam-like error (sensor never triggers) stops immediately, restores target=0
        p2 = FakePrinter(print_state='standby', start_temp=25.0,
                         buffer_time_start=0.25, extrude_accel=500.0)
        try:
            p2.extruder.target = 0.0
            p2.bus.straight_no_sensor = True
            addon2, _ = p2.build_addon({
                'purge_mm': 30.0,
                'fast_load_timeout': 3.0,
            }, initial_slot='A')
            with self.assertRaises(FakeGCodeCommand.error) as ctx:
                addon2.cmd_BENCH_PUSH(FakeGCodeCommand('SEVENC_BENCH_PUSH', {
                    'SLOTS': 'ABCD', 'SPEEDS': '20,30', 'REPEAT': '2',
                }, p2.gcode.responses))
            self.assertIn('stopped on error', str(ctx.exception))
            self.assertIsNone(addon2.lane4_slot)
            self.assertEqual(p2.extruder.target, 0.0)
            self.assertFalse(addon2.in_change)
            self.assertIsNone(p2.bus.clamped_slot)
            self.assertIsNone(p2.bus.straight_active)
            self.assertTrue(p2.sensor.enabled)
            self.assertTrue(p2.odometer.enabled)
            self.assertTrue(p2.bus.preload_enabled)
            self.assertFalse(p2.gcode.relative_e)
        finally:
            p2.cleanup()

    def test_documented_copy_paste_config_blocks_refused_at_zero_and_work_measured(self):
        # Parse both copy-paste [i8_7c] config blocks from docs/faster-swaps.md:
        # 1. As printed (blade_to_nozzle_mm: 0), Klipper MUST refuse to start.
        # 2. Once replaced with a measured value (30), both pass startup +
        #    klippy:ready validation and complete a direct Nano-to-Nano swap.
        import os
        import re
        from tests.fake_klipper import FakeConfig
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        doc_path = os.path.join(repo_root, 'docs', 'faster-swaps.md')
        with open(doc_path) as f:
            doc = f.read()
        blocks = re.findall(r'```ini\n(\[i8_7c\]\n.*?)```', doc, re.S)
        self.assertEqual(len(blocks), 2, "expected 2 [i8_7c] ini blocks in docs/faster-swaps.md")
        for idx, block in enumerate(blocks):
            opts = {}
            for line in block.splitlines()[1:]:
                code = line.split('#', 1)[0].strip()
                if not code or ':' not in code:
                    continue
                k, v = code.split(':', 1)
                opts[k.strip()] = v.strip()
            self.assertEqual(opts.get('blade_to_nozzle_mm'), '0')

            # 1. As printed: MUST be refused at startup
            p_refuse = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                                   extrude_accel=500.0)
            try:
                with self.assertRaises(FakeConfig.error):
                    p_refuse.build_addon(opts, initial_slot='A')
            finally:
                p_refuse.cleanup()

            # 2. With measured value (30): starts and completes direct swap
            measured_opts = dict(opts, blade_to_nozzle_mm='30')
            p_ok = FakePrinter(initial_tnn='T1D', buffer_time_start=0.25,
                               extrude_accel=500.0)
            try:
                addon, _ = p_ok.build_addon(measured_opts, initial_slot='A')
                self.assertEqual(addon.purge_mode, 'slicer')
                self.assertEqual(addon.fast_push, idx == 1)
                p_ok.gcode.commands['T4'](FakeGCodeCommand('T4', {}, p_ok.gcode.responses))
                self.assertEqual(addon.lane4_slot, 'B')
                self.assertEqual(p_ok.print_stats.state, 'printing')
                self.assertFalse(any('X277' in s for s in p_ok.gcode.scripts))
            finally:
                p_ok.cleanup()


if __name__ == '__main__':
    unittest.main()

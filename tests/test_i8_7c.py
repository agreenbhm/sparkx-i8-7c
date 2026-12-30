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


if __name__ == '__main__':
    unittest.main()

"""Offline unit tests for klipper/extras/i8_7c.py using fake Klipper objects.

Run with: python3 -m unittest discover -s tests -v
"""
import unittest

from tests.fake_klipper import FakeGCodeCommand, FakePrinter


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


if __name__ == '__main__':
    unittest.main()

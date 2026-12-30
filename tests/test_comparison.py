"""Before-vs-after frame count and simulated time comparison tests.

All timings are SIMULATED ESTIMATES calibrated to docs/recon.md, never
hardware measurements.
"""
import os
import sys
import unittest

if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.fake_klipper import FakeGCodeCommand, FakePrinter


SCENARIOS = (
    ('baseline_60mm', {
        'purge_mm': 60.0,
    }, False),
    ('current_cfg_30mm', {
        'purge_mm': 30.0,
    }, False),
    ('tier1_trim_frames', {
        'purge_mm': 30.0,
        'trim_redundant_frames': True,
    }, False),
    ('tier2_sync2_nopreload', {
        'purge_mm': 30.0,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 2,
        'sync_e_mm': 19.5,
        'sync_nano_mm': 20,
        'preload_per_swap': False,
    }, True),
    ('tier3_sync1_overlaps', {
        'purge_mm': 30.0,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_warm_chute_before_cut': True,
        'overlap_chute_unload': True,
        'skip_redundant_select': True,
    }, True),
    ('tier3_plus_retract_before_cut', {
        'purge_mm': 30.0,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_warm_chute_before_cut': True,
        'overlap_chute_unload': True,
        'skip_redundant_select': True,
        'blade_to_nozzle_mm': 30.0,
        'retract_before_cut_mm': 20.0,
        'retract_before_cut_speed': 1800.0,
        'retract_before_cut_dwell': 0.5,
    }, True, 'T1A'),
    ('slicer_slow_sync1_direct', {
        'purge_mode': 'slicer',
        'purge_mm': 30.0,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_redundant_select': True,
        'blade_to_nozzle_mm': 30.0,
        'retract_before_cut_mm': 20.0,
        'retract_before_cut_speed': 1800.0,
        'retract_before_cut_dwell': 0.5,
    }, True, 'T1D'),
    ('chute_fast_push_after_l1', {
        'purge_mode': 'slicer',
        'purge_mm': 30.0,
        'fast_push': True,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_warm_chute_before_cut': True,
        'overlap_chute_unload': True,
        'skip_redundant_select': True,
        'blade_to_nozzle_mm': 30.0,
        'retract_before_cut_mm': 20.0,
        'retract_before_cut_speed': 1800.0,
        'retract_before_cut_dwell': 0.5,
    }, True, 'T1A'),
    ('slicer_fast_push_safe', {
        'purge_mode': 'slicer',
        'purge_mm': 30.0,
        'fast_push': True,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_redundant_select': True,
        'blade_to_nozzle_mm': 30.0,
        'retract_before_cut_mm': 20.0,
        'retract_before_cut_speed': 1800.0,
        'retract_before_cut_dwell': 0.5,
    }, True, 'T1D'),
    ('slicer_fast_push_fast_fill', {
        'purge_mode': 'slicer',
        'purge_mm': 30.0,
        'fast_push': True,
        'fast_fill_below_blade': True,
        'trim_redundant_frames': True,
        'sync_stop_each_round': False,
        'sync_count': 1,
        'sync_e_mm': 35.0,
        'sync_nano_mm': 36,
        'preload_per_swap': False,
        'cut_retract_speed': 1800.0,
        'travel_speed': 24000.0,
        'skip_redundant_select': True,
        'blade_to_nozzle_mm': 30.0,
        'retract_before_cut_mm': 20.0,
        'retract_before_cut_speed': 1800.0,
        'retract_before_cut_dwell': 0.5,
    }, True, 'T1D'),
)


def run_scenario(options, measure_second_swap=False, bus_kwargs=None,
                 entry_tnn='T1A'):
    """Run one warm in-print swap (or the 2nd swap in a print to capture
    steady-state preload_per_swap=False) and return (frames, sim_seconds)."""
    p = FakePrinter(
        bus_kwargs=bus_kwargs,
        initial_tnn=entry_tnn,
        buffer_time_start=0.25 if options.get('fast_push') else 0.0,
        extrude_accel=500.0 if options.get('fast_push') else None,
    )
    try:
        addon, _ = p.build_addon(options, initial_slot='A')
        if measure_second_swap:
            p.gcode.commands['T4'](
                FakeGCodeCommand('T4', {}, p.gcode.responses))
            p.quad_rack.current_tnn = entry_tnn
            p.toolhead.pos = [130.0, 130.0, 5.0, 0.0]
            p.bus.frames.clear()
            t0 = p.reactor.monotonic()
            p.gcode.commands['T5'](
                FakeGCodeCommand('T5', {}, p.gcode.responses))
            dt = p.reactor.monotonic() - t0
            assert addon.lane4_slot == 'C'
        else:
            t0 = p.reactor.monotonic()
            p.gcode.commands['T4'](
                FakeGCodeCommand('T4', {}, p.gcode.responses))
            dt = p.reactor.monotonic() - t0
            assert addon.lane4_slot == 'B'
        assert p.sensor.enabled
        assert p.odometer.enabled
        assert p.bus.clamped_slot is None
        return len(p.bus.frames), dt
    finally:
        p.cleanup()


class TestBeforeAfterComparison(unittest.TestCase):
    def test_frame_count_and_simulated_time_improve_monotonically(self):
        results = {}
        for row in SCENARIOS:
            name, opts, second = row[0], row[1], row[2]
            entry_tnn = row[3] if len(row) > 3 else 'T1A'
            results[name] = run_scenario(
                opts, measure_second_swap=second, entry_tnn=entry_tnn)

        f_base60, t_base60 = results['baseline_60mm']
        f_cfg30, t_cfg30 = results['current_cfg_30mm']
        f_t1, t_t1 = results['tier1_trim_frames']
        f_t2, t_t2 = results['tier2_sync2_nopreload']
        f_t3, t_t3 = results['tier3_sync1_overlaps']
        f_rbc, t_rbc = results['tier3_plus_retract_before_cut']
        f_sl_slow, t_sl_slow = results['slicer_slow_sync1_direct']
        f_ch_fp, t_ch_fp = results['chute_fast_push_after_l1']
        f_sl_fp, t_sl_fp = results['slicer_fast_push_safe']
        f_sl_ff, t_sl_ff = results['slicer_fast_push_fast_fill']

        # Exact frame counts (deterministic)
        self.assertEqual(f_base60, 25)
        self.assertEqual(f_cfg30, 25)
        self.assertEqual(f_t1, 18)
        self.assertEqual(f_t2, 11)
        self.assertEqual(f_t3, 10)
        self.assertEqual(f_rbc, 10)
        self.assertEqual(f_sl_slow, 10)
        self.assertEqual(f_ch_fp, 9)
        self.assertEqual(f_sl_fp, 9)
        self.assertEqual(f_sl_ff, 9)

        # Simulated time (estimate) drops monotonically across tiers 1 -> 3
        self.assertAlmostEqual(t_base60 - t_cfg30, 7.5, places=1)
        self.assertLess(t_t1, t_cfg30)
        self.assertLess(t_t2, t_t1)
        self.assertLess(t_t3, t_t2)
        self.assertGreater(t_rbc, t_t3)
        # Chute-free slow sync beats chute + retract_before_cut
        self.assertLess(t_sl_slow, t_t3)
        # Fast push beats slow sync in both chute and slicer modes (quiet ack)
        self.assertLess(t_ch_fp, t_rbc)
        self.assertLess(t_sl_fp, t_sl_slow)
        self.assertLess(t_sl_ff, t_sl_fp)


if __name__ == '__main__':
    print("Simulated estimate (NOT measured on hardware):")
    bus_profiles = (
        ('low ', {'frame_overhead': 0.60, 'load_frame_overhead': 0.60,
                  'sync_frame_overhead': 1.25}),
        ('nom ', {'frame_overhead': 0.75, 'load_frame_overhead': 0.65,
                  'sync_frame_overhead': 1.50}),
        ('high', {'frame_overhead': 0.90, 'load_frame_overhead': 0.90,
                  'sync_frame_overhead': 1.75}),
    )
    for row in SCENARIOS:
        name, opts, second = row[0], row[1], row[2]
        entry_tnn = row[3] if len(row) > 3 else 'T1A'
        vals = []
        frames = 0
        for label, bkw in bus_profiles:
            frames, dt = run_scenario(opts, second, bkw, entry_tnn=entry_tnn)
            vals.append('%s=%.1fs' % (label.strip(), dt))
        print("  %-30s  frames=%2d  %s" % (name, frames, '  '.join(vals)))

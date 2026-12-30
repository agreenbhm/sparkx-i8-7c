"""Before-vs-after frame count and simulated time comparison tests.

All timings are SIMULATED ESTIMATES calibrated to docs/recon.md, never
hardware measurements.
"""
import os
import re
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
    }, True),
)


def run_scenario(options, measure_second_swap=False, bus_kwargs=None):
    """Run one warm in-print swap (or the 2nd swap in a print to capture
    steady-state preload_per_swap=False) and return (frames, sim_seconds)."""
    p = FakePrinter(bus_kwargs=bus_kwargs)
    try:
        addon, _ = p.build_addon(options, initial_slot='A')
        if measure_second_swap:
            p.gcode.commands['T4'](
                FakeGCodeCommand('T4', {}, p.gcode.responses))
            # Simulate printing on another lane between swaps so selector is T1A
            p.quad_rack.current_tnn = 'T1A'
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
        for name, opts, second in SCENARIOS:
            results[name] = run_scenario(opts, measure_second_swap=second)

        f_base60, t_base60 = results['baseline_60mm']
        f_cfg30, t_cfg30 = results['current_cfg_30mm']
        f_t1, t_t1 = results['tier1_trim_frames']
        f_t2, t_t2 = results['tier2_sync2_nopreload']
        f_t3, t_t3 = results['tier3_sync1_overlaps']
        f_rbc, t_rbc = results['tier3_plus_retract_before_cut']

        # Exact frame counts (deterministic)
        self.assertEqual(f_base60, 25)
        self.assertEqual(f_cfg30, 25)
        self.assertEqual(f_t1, 18)
        self.assertEqual(f_t2, 11)
        self.assertEqual(f_t3, 10)
        self.assertEqual(f_rbc, 10)

        # Simulated time (estimate) drops monotonically across tiers 1 -> 3
        self.assertAlmostEqual(t_base60 - t_cfg30, 7.5, places=1)
        self.assertLess(t_t1, t_cfg30)
        self.assertLess(t_t2, t_t1)
        self.assertLess(t_t3, t_t2)
        # Adding retract_before_cut without shrinking purge_mm adds pre-cut
        # retract + dwell + chute detour (volume reduction reported separately)
        self.assertGreater(t_rbc, t_t3)

    def test_faster_swaps_doc_citations_exist_in_sources(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        doc_path = os.path.join(repo_root, 'docs', 'faster-swaps.md')
        with open(doc_path, encoding='utf-8') as f:
            doc = f.read()
        # No file.ext:123 line-number citations anywhere in docs/faster-swaps.md
        self.assertIsNone(
            re.search(r'\.(?:md|py|cfg|txt|json):\d+', doc),
            "found numeric line-number citation in docs/faster-swaps.md")
        # Every quoted number/phrase actually exists in its cited source file
        checks = {
            'docs/recon.md': [
                '84–90 s', '7.8–8.9 s', '7.3 s', '40–75 mm/s', '10.3–11.7 s',
                '6.3–8.0 s', '0.03 s', '30 s', '57', '62 s', '6.5 s',
                '15.0 s', '45 mm', '2–5 s', '6 s', '17', '18 s', '60 mm',
                '83 mm', '61 mm', '22 mm', '150 mm', '+11',
                'addr[2..4] is not in CFS-Nano',
            ],
            'docs/i8-firmware-notes.md': ['1.6 s'],
            'recon/stock-config/box.cfg': [
                'pre_cut_velocity: 10000', 'cut_velocity: 600',
                'retract_len_before_cut: 0 #30', 'buffer_empty_len: 30',
            ],
            'recon/stock-config/quad_rack.cfg': [
                'retract_len_before_cut: 0 #30', 'buffer_empty_len: 30',
            ],
            'recon/stock-config/printer.cfg': [
                'max_extrude_only_velocity:40', 'max_velocity: 500',
                'cut_pos_x = -36.91', 'sensor_poll_time = 0.2',
                '[filament_switch_sensor filament_sensor_4]',
            ],
            'recon/nano/attach-log.txt': [
                'REACTOR STALL detected: dispatch not advanced for 1.62s',
                'cmd = 0x1 0x3 0x0 0xa3',
            ],
            'recon/gcode-help.txt': ['Size:64277302'],
            'README.md': ['~20 s', '84–90 s'],
            'klipper/i8_7c.cfg': ['purge_mm: 30', 'park_behind_mm: 120',
                                  'load_past_sensor_mm: 40', 'sync_count: 3'],
            'slicer/orca/presets/machine/SPARKX i8 0.4 nozzle (i8-7c).json': [
                'G0 X266 F30000', 'G1 E37', 'G4 P2000',
            ],
        }
        for rel, needles in checks.items():
            with open(os.path.join(repo_root, rel), encoding='utf-8') as f:
                text = f.read()
            for needle in needles:
                self.assertIn(needle, text,
                              "%r not found in %s" % (needle, rel))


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
    for name, opts, second in SCENARIOS:
        row = []
        frames = 0
        for label, bkw in bus_profiles:
            frames, dt = run_scenario(opts, second, bkw)
            row.append('%s=%.1fs' % (label.strip(), dt))
        print("  %-30s  frames=%2d  %s" % (name, frames, '  '.join(row)))

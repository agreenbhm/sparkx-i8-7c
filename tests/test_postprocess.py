"""Offline unit tests for slicer/orca/i8_postprocess.py."""
import importlib.util
import os
import unittest


def load_postprocess():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(repo_root, 'slicer', 'orca', 'i8_postprocess.py')
    spec = importlib.util.spec_from_file_location('i8_postprocess', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE_GCODE = [
    '; HEADER_BLOCK_START\n',
    '; estimated printing time (normal mode) = 10m 0s\n',
    '; HEADER_BLOCK_END\n',
    ';LAYER_CHANGE\n',
    '; layer #1\n',
    'M73 P10 R9\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T0\n',
    ';LAYER_CHANGE\n',
    '; layer #2\n',
    'M73 P40 R6\n',
    'T0\n',
    'T4\n',
    'T3\n',
    'T5\n',
    ';LAYER_CHANGE\n',
    '; layer #3\n',
    'M73 P70 R3\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T1\n',
    ';LAYER_CHANGE\n',
    '; layer #4\n',
    'M73 P90 R1\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T2\n',
    'T6\n',
    '; filament_colour = #FFFFFF;#000000;#FF0000;#00FF00;#0000FF;#FFFF00;#FF00FF\n',
]

# Byte-identical expected output of commit 1d02f75 process(SAMPLE_GCODE, 90)
EXPECTED_DEFAULT_OUTPUT = [
    '; HEADER_BLOCK_START\n',
    '; estimated printing time (normal mode) = 28m 0s\n',
    '; HEADER_BLOCK_END\n',
    '; i8_postprocess: TIME_ELAPSED markers added, layer markers deduplicated\n',
    '; i8-7c: 12 Nano slot swaps, ~18m 0s added to the estimate (90s each)\n',
    ';LAYER_CHANGE\n',
    '; orca_layer 1\n',
    'M73 P10 R9\n',
    ';TIME_ELAPSED:60.0\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T0\n',
    ';LAYER_CHANGE\n',
    '; orca_layer 2\n',
    'M73 P40 R6\n',
    ';TIME_ELAPSED:420.0\n',
    'T0\n',
    'T4\n',
    'T3\n',
    'T5\n',
    ';LAYER_CHANGE\n',
    '; orca_layer 3\n',
    'M73 P70 R3\n',
    ';TIME_ELAPSED:870.0\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T1\n',
    ';LAYER_CHANGE\n',
    '; orca_layer 4\n',
    'M73 P90 R1\n',
    ';TIME_ELAPSED:1260.0\n',
    'T3\n',
    'T4\n',
    'T5\n',
    'T2\n',
    'T6\n',
    '; filament_colour = #FFFFFF;#000000;#FF0000;#00FF00;#0000FF;#FFFF00;#FF00FF\n',
]


class TestPostprocess(unittest.TestCase):
    def setUp(self):
        self.pp = load_postprocess()

    def test_default_output_is_byte_identical_to_1d02f75(self):
        out, swaps, total, extra = self.pp.process(SAMPLE_GCODE, 90)
        self.assertEqual(swaps, 12)
        self.assertEqual(total, 600)
        self.assertEqual(extra, 1080)
        self.assertEqual(out, EXPECTED_DEFAULT_OUTPUT)

    def test_analyze_lanes_gives_color_advice_and_avoidable_swaps(self):
        info = self.pp.analyze_lanes(SAMPLE_GCODE)
        # Putting busy trio (T3, T4, T5) on lanes 1-3 leaves only T0,T1,T2,T6
        # on the Nano: T0 -> T0 -> T1(1) -> T2(2) -> T6(3) = 3 swaps (saves 9).
        self.assertEqual(info['current_swaps'], 12)
        self.assertEqual(info['best_fast'], ('T3', 'T4', 'T5'))
        self.assertEqual(info['best_swaps'], 3)
        # Layer 1 ends Nano on T5, layer 2 has T5 but starts Nano on T4 (1)
        # Layer 2 ends Nano on T5, layer 3 has T5 but starts Nano on T3 (2)
        # Layer 3 ends Nano on T5, layer 4 has T5 but starts Nano on T3 (3)
        self.assertEqual(info['avoidable_cross_layer'], 3)

        out, swaps, _, _ = self.pp.process(
            SAMPLE_GCODE, 90, analyze_lanes_flag=True)
        self.assertEqual(swaps, 12)  # does not rewrite tools
        opt_lines = [l for l in out if l.startswith('; i8-7c-opt:')]
        self.assertEqual(len(opt_lines), 2)
        # Advice includes hex colors, asks user to reassign in Orca and slice
        # again, and marks savings as an estimate
        self.assertIn('T3 (#00FF00), T4 (#0000FF), T5 (#FFFF00)', opt_lines[0])
        self.assertIn('lanes 1-3', opt_lines[0])
        self.assertIn('reassign in Orca and slice again', opt_lines[0])
        self.assertIn('est. saving 9 swaps', opt_lines[0])
        self.assertIn('re-slicing may change tool order', opt_lines[0])
        self.assertIn('3 avoidable cross-layer Nano swaps', opt_lines[1])
        # Executable G-code lines untouched
        self.assertEqual([l for l in out if l.startswith('T')],
                         [l for l in SAMPLE_GCODE if l.startswith('T')])

    def test_analyze_lanes_already_optimal(self):
        optimal_gcode = [
            '; HEADER_BLOCK_START\n',
            '; HEADER_BLOCK_END\n',
            ';LAYER_CHANGE\n',
            'T0\n', 'T1\n', 'T2\n', 'T3\n',
            ';LAYER_CHANGE\n',
            'T0\n', 'T1\n', 'T2\n', 'T3\n', 'T4\n',
        ]
        info = self.pp.analyze_lanes(optimal_gcode)
        self.assertEqual(info['current_swaps'], 1)
        self.assertEqual(info['best_swaps'], 1)
        self.assertEqual(info['avoidable_cross_layer'], 0)
        advice = self.pp.format_lane_advice(info, 90)
        self.assertEqual(len(advice), 1)
        self.assertIn('already optimal', advice[0])

    def test_check_purge_e_formats_retract_netting_and_header_cap(self):
        # Covers E-.8, E+.8, E.8, E-0.8, E5, E5., and absolute E with G92.
        gcode = [
            '; HEADER_BLOCK_START\n',
            '; estimated printing time (normal mode) = 10m 0s\n',
            '; HEADER_BLOCK_END\n',
            ';LAYER_CHANGE\n',
            'M83\n',
            'T3\n',
            ';TYPE:Outer wall\n',
            'G1 X10 Y10 E5\n',
            # Pre-toolchange retract E-.8 (signed leading dot) + unretract E+.8
            # after T4 MUST net to 0.0 mm! Plus E.8 + E5. + E4.2 = 10.0 mm tower
            # and E25.0 infill = 35.0 mm (~84.2 mm3 >= 80 OK).
            'G1 E-.8\n',
            'T4\n',
            ';TYPE:Prime tower\n',
            'G1 E+.8\n',
            'G1 X15 E.8\n',
            'G1 X18 E5.\n',
            'G1 X20 E4.2\n',
            ';TYPE:Sparse infill\n',
            'G1 E-0.8\n',
            'G1 E0.8\n',
            'G1 X30 E25.0\n',
            ';TYPE:Outer wall\n',
            'G1 X40 E50.0\n',
            ';LAYER_CHANGE\n',
            # Absolute E with G92 E0, via T0 -> T5: only 5 mm tower (~12.0 mm3)
            # before Inner wall -> WARN (< 80 mm3)
            'M82\n',
            'G92 E0\n',
            'T0\n',
            'G1 X10 E5\n',
            'T5\n',
            'G92 E0\n',
            ';TYPE:Prime tower\n',
            'G1 X20 E5.\n',
            ';TYPE:Inner wall\n',
            'G1 X30 E40.\n',
            '; filament_colour = #FFFFFF;#000000;#FF0000;#00FF00;#0000FF;#FFFF00;#FF00FF\n',
        ]
        rep = self.pp.check_nano_purges(gcode, min_purge_mm3=80.0)
        self.assertEqual(len(rep['swaps']), 2)
        s1, s2 = rep['swaps']
        self.assertEqual((s1['old'], s1['new'], s1['direct']), ('T3', 'T4', True))
        self.assertAlmostEqual(s1['tower_mm'], 10.0, places=3)
        self.assertAlmostEqual(s1['infill_mm'], 25.0, places=3)
        self.assertAlmostEqual(s1['total_mm3'], 35.0 * self.pp.FILAMENT_AREA_MM2, places=2)
        self.assertFalse(s1['below_limit'])

        self.assertEqual((s2['old'], s2['new'], s2['direct']), ('T4', 'T5', False))
        self.assertAlmostEqual(s2['tower_mm'], 5.0, places=3)
        self.assertAlmostEqual(s2['infill_mm'], 0.0, places=3)
        self.assertTrue(s2['below_limit'])
        self.assertEqual(len(rep['warnings']), 1)

        out, _, _, _ = self.pp.process(
            gcode, 90, check_purge_flag=True, min_purge_mm3=80.0)
        purge_lines = [l for l in out if l.startswith('; i8-7c-purge:')]
        self.assertEqual(len(purge_lines), 3)
        self.assertIn('starting guess', purge_lines[0])
        self.assertIn('1 below limit', purge_lines[0])
        self.assertIn('WARN swap #2', purge_lines[1])
        self.assertIn('T4 (#0000FF) -> T5 (#FFFF00)', purge_lines[1])
        self.assertIn('infill counts ALL infill', purge_lines[2])

        # Header warning cap: 25 under-purged swaps -> only 20 WARN lines in
        # G-code header + "and 5 more", while max_warnings=None gives all 25.
        many = ['; HEADER_BLOCK_START\n', '; HEADER_BLOCK_END\n', 'M83\n', 'T3\n']
        for i in range(25):
            many.append(';LAYER_CHANGE\n')
            many.append('T4\n' if i % 2 == 0 else 'T3\n')
            many.append(';TYPE:Prime tower\n')
            many.append('G1 X10 E2.\n')
            many.append(';TYPE:Outer wall\n')
            many.append('G1 X20 E10.\n')
        many_rep = self.pp.check_nano_purges(many, min_purge_mm3=80.0)
        self.assertEqual(len(many_rep['warnings']), 25)
        hdr_lines = self.pp.format_purge_report(many_rep)
        hdr_warns = [l for l in hdr_lines if 'WARN swap #' in l]
        self.assertEqual(len(hdr_warns), 20)
        self.assertTrue(any('and 5 more warnings' in l for l in hdr_lines))
        full_lines = self.pp.format_purge_report(many_rep, max_warnings=None)
        full_warns = [l for l in full_lines if 'WARN swap #' in l]
        self.assertEqual(len(full_warns), 25)

    def test_chute_free_orca_preset_differs_only_in_expected_keys(self):
        import json
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc_dir = os.path.join(repo_root, 'slicer', 'orca', 'presets', 'process')
        std_path = os.path.join(proc_dir, '0.20mm Standard @SPARKX i8 (i8-7c).json')
        cf_path = os.path.join(proc_dir, '0.20mm Standard Chute-Free @SPARKX i8 (i8-7c).json')
        with open(std_path) as f:
            std = json.load(f)
        with open(cf_path) as f:
            cf = json.load(f)
        self.assertEqual(std['flush_into_infill'], '0')
        self.assertEqual(cf['flush_into_infill'], '1')
        self.assertEqual(cf['enable_prime_tower'], '1')
        self.assertEqual(cf['flush_into_objects'], '0')
        self.assertEqual(cf['flush_into_support'], '0')
        allowed_diff = {'name', 'print_settings_id', 'flush_into_infill',
                        'enable_prime_tower'}
        all_keys = set(std.keys()) | set(cf.keys())
        diff_keys = {k for k in all_keys if std.get(k) != cf.get(k)}
        self.assertEqual(diff_keys, allowed_diff)


if __name__ == '__main__':
    unittest.main()

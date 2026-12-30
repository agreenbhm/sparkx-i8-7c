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


if __name__ == '__main__':
    unittest.main()

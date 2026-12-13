#!/usr/bin/env python3
"""عدّاد مشاهدات الفيديو تراكمى — مستحيل ينزل. القراءة الأقل من السابقة = ربط غلط، مش نزول."""
import os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'scripts'))
import analytics_csv as ac  # noqa: E402


class T(unittest.TestCase):
    def test_decrease_is_inconsistent(self):
        st, why = ac.consistency(4, 290)
        self.assertEqual(st, 'mapping_inconsistent')
        self.assertIn('290', why)

    def test_increase_and_equal_are_fine(self):
        self.assertEqual(ac.consistency(67, 49)[0], 'ok')
        self.assertEqual(ac.consistency(5, 5)[0], 'ok')

    def test_no_previous_reading_is_ok(self):
        self.assertEqual(ac.consistency(5, None)[0], 'ok')

    def test_load_previous_reads_summary_rows_only(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, 'prev.csv')
        with open(p, 'w', encoding='utf-8-sig') as f:
            f.write('section,video_id,views\nsummary,AAA,290\ntraffic_source,AAA,99\nsummary,BBB,\n')
        prev = ac.load_previous(p)
        self.assertEqual(prev.get('AAA'), 290)
        self.assertNotIn('BBB', prev)

    def test_missing_previous_file_is_empty_not_error(self):
        self.assertEqual(ac.load_previous('/tmp/does-not-exist-%d.csv' % os.getpid()), {})


if __name__ == '__main__':
    unittest.main(verbosity=2)

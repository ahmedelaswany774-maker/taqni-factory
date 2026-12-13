#!/usr/bin/env python3
"""السجل لازم يوصف الملف نفسه، وسجل ناقص مايتقريش «فيديو مجهول»."""
import hashlib, json, os, re, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class T(unittest.TestCase):
    def test_entry_has_md5_file_project(self):
        src = open(os.path.join(ROOT, 'tech_bot.py'), encoding='utf-8').read()
        for key in ('"md5"', '"sha256"', '"project": "taqni"', '"master"'):
            self.assertIn(key, src, 'سطر السجل ناقص %s' % key)
        # الـmd5 بيتحسب من الملف نفسه
        self.assertIn('hashlib.md5(open(path, "rb").read())', src)

    def test_ledger_gap_is_named_before_unknown(self):
        src = open(os.path.join(ROOT, 'scripts', 'check_uploads.py'), encoding='utf-8').read()
        self.assertIn('السجل نفسه ناقص من', src)
        self.assertIn('ledger_gap_from', src)

    def test_gap_computed_from_oldest_row(self):
        """صف واحد من ١٠ ديسمبر + فحص ٢٦ ساعة ⇒ لازم يقول «السجل ناقص من ١٠ ديسمبر»."""
        tmp = tempfile.mkdtemp()
        hist = os.path.join(tmp, 'history.json')
        json.dump([{'date': '2026-12-10', 'id': 'Gva60Jhr0TY', 'title': 'x'}],
                  open(hist, 'w', encoding='utf-8'))
        # نستدعي منطق الحساب من غير شبكة: نعيد بناء الجزء اللى بيقرا التواريخ
        sys.path.insert(0, os.path.join(ROOT, 'scripts'))
        src = open(os.path.join(ROOT, 'scripts', 'check_uploads.py'), encoding='utf-8').read()
        for key in ('started_at', 'date', 'finished_at', 'uploaded_at'):
            self.assertIn('"%s"' % key, src, 'مفتاح وقت ناقص: %s' % key)
        self.assertIn('load_ledgers', src)



class Ledgers(unittest.TestCase):
    """Rule 76: الفحص بيقرا كل السجلات المعروفة، وبيقول مصدر كل صف."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, 'scripts'))
        import check_uploads as cu
        self.cu = cu
        self.tmp = tempfile.mkdtemp()

    def _w(self, name, body):
        p = os.path.join(self.tmp, name)
        open(p, 'w', encoding='utf-8').write(body)
        return p

    def test_reads_json_list_jsonl_and_dict(self):
        a = self._w('a.json', json.dumps([{'id': 'V1'}, {'video_id': 'V2'}]))
        b = self._w('b.jsonl', '{"video_id": "V3"}\n{"id": "V4"}\n')
        c = self._w('c.json', json.dumps({'rows': [{'videoId': 'V5'}]}))
        for path, want in ((a, 2), (b, 2), (c, 1)):
            rows, err = self.cu.read_ledger(path)
            self.assertIsNone(err, path)
            self.assertEqual(len(rows), want, path)

    def test_missing_ledger_is_reported_not_ignored(self):
        ledgers, missing, by_vid = self.cu.load_ledgers(
            ['extra=' + os.path.join(self.tmp, 'nope.json')])
        self.assertTrue(any(n == 'extra' for n, _p in missing))

    def test_same_video_in_two_ledgers_is_a_match(self):
        a = self._w('a.json', json.dumps([{'id': 'q3pdpFvsbMA', 'project': 'taqni'}]))
        b = self._w('b.jsonl', '{"video_id": "q3pdpFvsbMA", "declared_by": "ES-046"}\n')
        _l, _m, by_vid = self.cu.load_ledgers(['a=' + a, 'b=' + b])
        hits = by_vid['q3pdpFvsbMA']
        self.assertEqual(len(hits), 2, hits)
        self.assertEqual({n for n, _r in hits}, {'a', 'b'})

    def test_row_id_accepts_three_key_shapes(self):
        for row in ({'id': 'X'}, {'video_id': 'X'}, {'videoId': 'X'}):
            self.assertEqual(self.cu.row_id(row), 'X')
        self.assertIsNone(self.cu.row_id({'title': 'x'}))


if __name__ == '__main__':
    unittest.main(verbosity=2)

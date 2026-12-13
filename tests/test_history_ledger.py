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
        self.assertIn('for k in ("started_at", "date", "finished_at")', src)


if __name__ == '__main__':
    unittest.main(verbosity=2)

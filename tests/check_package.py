#!/usr/bin/env python3
"""Checks for the approved-package path in tech_bot.py.

An episode that already has an approved title, description and tags must be published with those
exact words. These cases prove the pipeline either uses them verbatim or refuses to run, and never
quietly substitutes a generated title.

Run with the standard library only:  python3 tests/check_package.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tech_bot  # noqa: E402

TITLE = "الحرارة بتبطّئ شحن موبايلك؟ سبب محتمل"
DESC = "سطرين وصف معتمدين.\n\n#Shorts #تقني"
TAGS = ["شحن", "موبايل", "بطارية", "حرارة", "ايفون", "اندرويد", "شاحن", "USB-C"]


def pkg(**over):
    d = {"title": TITLE, "description": DESC, "tags": list(TAGS),
         "scenes": [{"narration": "مشهد رقم %d" % i, "on_screen": "كلمة"} for i in range(5)]}
    d.update(over)
    return d


class PackageVerbatim(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, data, name="p.json"):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        return p

    def test_words_come_from_the_package(self):
        data = tech_bot.load_package(self.write(pkg()))
        self.assertEqual(data["title"], TITLE)
        self.assertEqual(data["description"], DESC)
        self.assertEqual(data["tags"], TAGS)
        self.assertEqual(data["_source"], "package")

    def test_description_is_not_decorated(self):
        data = tech_bot.load_package(self.write(pkg()))
        self.assertEqual(tech_bot.build_description(data), DESC)

    def test_generated_episode_still_gets_hashtags(self):
        self.assertTrue(tech_bot.build_description({"description": "وصف"}).endswith("#Shorts #تقني"))

    def test_missing_metadata_is_refused_not_generated(self):
        for field in ("title", "description", "tags"):
            data = pkg()
            data.pop(field)
            with self.assertRaises(SystemExit) as cm:
                tech_bot.load_package(self.write(data))
            self.assertIn(field, str(cm.exception))

    def test_long_title_is_refused(self):
        with self.assertRaises(SystemExit):
            tech_bot.load_package(self.write(pkg(title="ع" * 101)))

    def test_too_few_scenes_is_refused(self):
        with self.assertRaises(SystemExit):
            tech_bot.load_package(self.write(pkg(scenes=[{"narration": "واحد"}] * 2)))

    def test_missing_file_is_refused(self):
        with self.assertRaises(SystemExit):
            tech_bot.load_package(os.path.join(self.dir, "nope.json"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

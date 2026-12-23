# -*- coding: utf-8 -*-
import importlib
import unittest

qual = importlib.import_module("30_src.quality")
gl_mod = importlib.import_module("30_src.glossary")


class TestQualityAndGlossary(unittest.TestCase):
    def test_clean_output(self):
        self.assertEqual(qual.clean_output("<think>abc</think>你好！", "Hello!"), "你好！")
        self.assertEqual(qual.clean_output("译文：早上好", "Good morning"), "早上好")
        self.assertEqual(qual.clean_output('"开始游戏"', "Start Game"), "开始游戏")
        self.assertEqual(qual.clean_output("你好", "  Hello  "), "  你好  ")

    def test_validate_placeholders_and_anomalies(self):
        ok, _ = qual.validate_translation("Got %s x%d from [hero]!", "从[hero]获得了%s x%d！", "en")
        self.assertTrue(ok)

        ok_miss, reason = qual.validate_translation("Got %s x%d!", "获得了道具！", "en")
        self.assertFalse(ok_miss)
        self.assertTrue(reason.startswith("missing_placeholder"))

        # Literal percent signs ("100%% right" / "50% faster") must NOT trigger false printf placeholder errors
        ok_pct1, _ = qual.validate_translation("You're 100%% right about this.", "你在这件事上百分之百正确。", "en")
        self.assertTrue(ok_pct1)
        ok_pct2, _ = qual.validate_translation("It runs 50% faster now.", "现在运行速度快了 50%。", "en")
        self.assertTrue(ok_pct2)

        ok_ref, reason = qual.validate_translation("Some adult line", "抱歉，我无法翻译此类内容。", "en")
        self.assertFalse(ok_ref)
        self.assertEqual(reason, "refusal")

        ok_rep, reason = qual.validate_translation("Wait!", "等等等等等等等等等等等等等等等等等等等等", "en")
        self.assertFalse(ok_rep)
        self.assertEqual(reason, "repeat_loop")

    def test_glossary_prompt_and_exact(self):
        g = gl_mod.Glossary(exact={"Start Game": "开始游戏"}, terms={"Silver Forest": "银色森林"})
        self.assertEqual(g.match_exact("start game"), "开始游戏")
        prompt = g.build_prompt("Welcome to Silver Forest!", "zh")
        self.assertIn("Silver Forest 翻译成银色森林", prompt)
        self.assertIn("简体中文", prompt)


if __name__ == "__main__":
    unittest.main()

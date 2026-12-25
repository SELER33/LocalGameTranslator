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

        # Math comparisons ("x < 10 and y > 5") must NOT be treated as XML/HTML tags
        ok_math, _ = qual.validate_translation("When x < 10 and y > 5, you win.", "当 x < 10 且 y > 5 时你获胜。", "en")
        self.assertTrue(ok_math)

        # Ren'Py double-escaped literal {{word}} / [[word]] must NOT lock plain text as placeholder
        ok_esc, _ = qual.validate_translation("Type {{help}} or [[menu]] to open.", "输入 {{帮助}} 或 [[菜单]] 打开。", "en")
        self.assertTrue(ok_esc)

        # Cosmetic inline {i}/{b} dropped as a balanced pair passes; unbalanced orphan fails
        ok_cos, _ = qual.validate_translation("I {i}will{/i} find {b}something{/b}.", "我一定会找到些什么。", "en")
        self.assertTrue(ok_cos)
        ok_unbal, _ = qual.validate_translation("I {i}will{/i} find it.", "我{i}一定会找到它。", "en")
        self.assertFalse(ok_unbal)

        # Source-inherent repetition (e.g. "Sleeping ........") must NOT false-trigger repeat_loop
        ok_src_rep, _ = qual.validate_translation("Sleeping .............................", "正在睡觉.............................", "en")
        self.assertTrue(ok_src_rep)

        # Long font tag (>40 chars) & nested [dict['key']] placeholder protection
        long_src = "{font=gui/fonts/NotoSansSC-VariableFont_wght.ttf}Score: [stats['points']]{/font}"
        ok_long, _ = qual.validate_translation(long_src, "{font=gui/fonts/NotoSansSC-VariableFont_wght.ttf}得分：[stats['points']]{/font}", "en")
        self.assertTrue(ok_long)
        ok_long_miss, _ = qual.validate_translation(long_src, "{font=gui/fonts/NotoSansSC-VariableFont_wght.ttf}得分：无{/font}", "en")
        self.assertFalse(ok_long_miss)

        # Outer style tag stripping helper (Ren'Py {tag} & Unity <tag>)
        pre, inner, suf = qual.strip_outer_style_tags("{size=-8}{color=#ff0}Whispered line.{/color}{/size}")
        self.assertEqual((pre, inner, suf), ("{size=-8}{color=#ff0}", "Whispered line.", "{/color}{/size}"))
        self.assertEqual(
            qual.strip_outer_style_tags("<color=yellow>Recommended for beginners</color>"),
            ("<color=yellow>", "Recommended for beginners", "</color>"),
        )
        self.assertEqual(qual.strip_outer_style_tags("<b>Title</b>"), ("<b>", "Title", "</b>"))
        # Must NOT strip non-wrapping sibling tags
        self.assertEqual(qual.strip_outer_style_tags("{i}One{/i} and {i}Two{/i}"), ("", "{i}One{/i} and {i}Two{/i}", ""))
        self.assertEqual(qual.strip_outer_style_tags("<b>One</b> and <b>Two</b>"), ("", "<b>One</b> and <b>Two</b>", ""))

        # Leading structural bracket tag stripping ([stage1][text] / [ch1]「台詞」)
        self.assertEqual(
            qual.strip_leading_bracket_tags("[stage1][古い塔の記録]"),
            ("[stage1][", "古い塔の記録", "]"),
        )
        self.assertEqual(
            qual.strip_leading_bracket_tags("[ch02]「おはようございます」"),
            ("[ch02]", "「おはようございます」", ""),
        )
        # Must NOT strip grammatical subject placeholders like "[hero] is here!"
        self.assertEqual(
            qual.strip_leading_bracket_tags("[hero] is here!"),
            ("", "[hero] is here!", ""),
        )
        # Must NOT strip bare single ASCII placeholder
        self.assertEqual(qual.strip_leading_bracket_tags("[stage1]"), ("", "[stage1]", ""))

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

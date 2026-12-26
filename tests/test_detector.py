# -*- coding: utf-8 -*-
import importlib
import unittest

det = importlib.import_module("30_src.detector")


class TestDetector(unittest.TestCase):
    def test_code_and_asset_filters(self):
        non_text = [
            "0",
            "---",
            "gui/status/status_xray_27a_18_23.webm",
            'Movie(play="gui/status/test.webm", loop=True, size=(560, 315))',
            "renpy.alpha renpy.matrixcolor renpy.texture",
            "u.state == u.FINISHING",
            "nvl_spacing",
            "_navigation",
            "030000008916000000fd000000000000,Razer Onza",
            "SetField(state, 'mode', 'kind')",
            "_SetRenderer(1)",
            "defaultdict(list)",
            "BubbleCharacter.expand_area",
            "https://example.com/page",
            "EV001",
            "%s %d",
            "gui/slider/vertical_[prefix_]thumb.png",
            "gui/fonts/NotoSansThai-VariableFont_wdth,wght.ttf",
            "[player_info['hp_value']]",
            "{font=gui/fonts/NotoSansSC-VariableFont_wght.ttf}...{/font}",
        ]
        for s in non_text:
            self.assertTrue(det.is_code_or_non_text(s), f"Should filter as code/asset: {s!r}")

        real_text = [
            "Good morning, everyone!",
            "You received %s x%d from [player_name].",
            "Wait... what happened?",
            "{size=-8}----go tell him----come back soon----{/size}",
            "Fast (15 days)",
            "Death (x1.3)",
            "IronMan (x1.3)",
            "Bonus (additive):",
            "おはよう、元気？",
            "攻撃",
        ]
        for s in real_text:
            self.assertFalse(det.is_code_or_non_text(s), f"Should keep as translatable text: {s!r}")

    def test_english_primary_skips_spanish_and_chinese(self):
        keys = [
            "Welcome to the city, traveler.",
            "I think we should investigate the basement tonight.",
            "Are you sure you want to continue?",
            "She smiles and hands me the key.",
            "gui/title.png",
            "这是一段原本就已经翻译好的中文剧情文本。",
            "¿Están incomunicados?",
            "No ha sido nada, tranquilo.",
            "Ya está, adelante con el plan.",
            "Espiar a Vargas o seguir adelante?",
        ]
        res = det.scan_entries(keys, forced_lang="auto", skip_secondary=True)
        self.assertEqual(res.primary_lang, "en")
        kept = [keys[i] for i in res.to_translate_indices]
        self.assertIn("Welcome to the city, traveler.", kept)
        self.assertIn("She smiles and hands me the key.", kept)
        self.assertNotIn("gui/title.png", kept)
        self.assertNotIn("这是一段原本就已经翻译好的中文剧情文本。", kept)
        self.assertNotIn("¿Están incomunicados?", kept)
        self.assertNotIn("Ya está, adelante con el plan.", kept)

    def test_japanese_primary_keeps_kanji_and_skips_english(self):
        keys = [
            "これはテストの文章です。",
            "おはよう、元気？",
            "宝箱を開けますか？",
            "攻撃",
            "防御",
            "魔法を使う",
            "gui/title.png",
            "This is an English translation string in another pack.",
            "Welcome to the village, hero.",
        ]
        res = det.scan_entries(keys, forced_lang="auto", skip_secondary=True)
        self.assertEqual(res.primary_lang, "ja")
        kept = [keys[i] for i in res.to_translate_indices]
        self.assertIn("攻撃", kept)
        self.assertIn("防御", kept)
        self.assertIn("宝箱を開けますか？", kept)
        self.assertNotIn("Welcome to the village, hero.", kept)


if __name__ == "__main__":
    unittest.main()

import unittest

from scripts.ftb_snbt import FtbSnbtError, parse_snbt


class FtbSnbtTests(unittest.TestCase):
    def test_multiline_compound_without_commas(self):
        value = parse_snbt("""
        {
            filename: "queststfg"
            id: "ABC123"
            order_index: 0
            enabled: true
        }
        """)
        self.assertEqual(value["filename"], "queststfg")
        self.assertEqual(value["id"], "ABC123")
        self.assertEqual(value["order_index"], 0)
        self.assertIs(value["enabled"], True)

    def test_nested_compounds_and_lists(self):
        value = parse_snbt("""
        {
            images: [
                {
                    image: "example:texture.png"
                    width: 12.154d
                }
                {
                    click: "https://example.test/page"
                    height: 1.0d
                }
            ]
            quests: [
                {
                    id: "QUEST1"
                    dependencies: ["QUEST0"]
                }
            ]
        }
        """)
        self.assertEqual(len(value["images"]), 2)
        self.assertAlmostEqual(value["images"][0]["width"], 12.154)
        self.assertEqual(value["quests"][0]["dependencies"], ["QUEST0"])

    def test_inline_commas_and_empty_lists(self):
        value = parse_snbt('{a:1,b:[2,3], c: [ ]}')
        self.assertEqual(value, {"a": 1, "b": [2, 3], "c": []})

    def test_quoted_escapes(self):
        value = parse_snbt(r'''{"text": "line\nquote: \"ok\""}''')
        self.assertEqual(value["text"], 'line\nquote: "ok"')
        single = parse_snbt(r"{single: 'it\'s fine'}")
        self.assertEqual(single["single"], "it's fine")

    def test_unsuffixed_integers_keep_all_digits(self):
        self.assertEqual(parse_snbt("123"), 123)
        self.assertEqual(parse_snbt("2026"), 2026)
        self.assertEqual(parse_snbt("-42"), -42)

    def test_typed_numeric_suffixes(self):
        value = parse_snbt("{byte: 1b short: 2s long: 3L float: 1.5f double: 2.5d}")
        self.assertEqual(value, {
            "byte": 1, "short": 2, "long": 3, "float": 1.5, "double": 2.5
        })

    def test_typed_arrays(self):
        self.assertEqual(parse_snbt("[B; 1b 2b 3b]"), [1, 2, 3])

    def test_rejects_trailing_content(self):
        with self.assertRaises(FtbSnbtError):
            parse_snbt("{a: 1} extra")


if __name__ == "__main__":
    unittest.main()

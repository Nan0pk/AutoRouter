"""The installer and validator must interpret OpenCode JSONC without changing string values."""
import json
import unittest

from scripts.validate_router import strip_jsonc


class Jsonc(unittest.TestCase):
    def test_comments_and_trailing_commas_only_outside_strings(self):
        value = 'escaped " quote, } / slash, ] /*not a comment*/ // neither'
        raw = '{"keep": [//' + '\n' + json.dumps(value) + ', /* after item */ ],}'
        self.assertEqual(json.loads(strip_jsonc(raw)), {"keep": [value]})

    def test_invalid_comments_do_not_turn_into_valid_settings(self):
        for raw in ('{} /* unfinished', '{"port": 1/*comment*/2}', '[/*empty*/,]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                json.loads(strip_jsonc(raw))

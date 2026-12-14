"""Offline checks of the experimental template synthesizer. No model or database."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent/"auto_intake_trial"))
from citation_induction import induce, resolver
from unittest.mock import patch


class Induction(unittest.TestCase):
    ref = "code:sha256:"+"1"*64+"#chip.one/driver/unit.c/Configure"

    def test_generalizes_delimiters_not_present_in_the_training_archive(self):
        key = "Configure@unit.c"
        self.assertEqual(induce([(key,self.ref)]), {"{symbol}@{file}":1})

    def test_duplicate_trials_do_not_increase_support(self):
        self.assertEqual(induce([("Configure",self.ref)]*3), {"{symbol}":1})

    def test_cannot_learn_names_or_wildcards_for_unrelated_words(self):
        self.assertEqual(induce([(k,self.ref) for k in
                                 ("unit.c","Other","Configure_other","unit.c:Wrong","")]), {})

    def test_ambiguous_field_identity_is_not_learned(self):
        # Both role:symbol and symbol:role contain the required symbol.
        self.assertEqual(induce([("driver:driver",self.ref.replace("Configure","driver"))]), {})

    def test_duplicate_symbol_is_ambiguous_until_file_is_known(self):
        cfg = dict(code_catalog="unused", code_pins={"chip.one/driver/x.c":"a", "chip.one/test/y.c":"b"})
        with patch("citation_induction.read_json",return_value={"functions":{"same":[1,4]}}):
            aliases = resolver(cfg,["chip.one"],"same",["{symbol}", "{file}:{symbol}"])
            self.assertNotIn("same", aliases)
            self.assertEqual(set(aliases),{"x.c:same","y.c:same"})
            self.assertFalse(resolver(cfg,["chip.one"],"same_extra",["{symbol}"]))


if __name__ == "__main__":
    unittest.main()

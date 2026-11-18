import unittest

from fttune import finding
from fttune.finding import Index, Thing


def titles(answer):
    return [result["title"] for result in answer["results"]]


class WordsTest(unittest.TestCase):
    def test_names_of_ft_manager_are_taken_apart_into_their_words(self):
        self.assertEqual(finding.pieces("nodeInjFastDecayPulse"), ["inj", "fast", "decay", "pulse"])
        self.assertEqual(finding.pieces("Config/FastInjDeltaMaxTps_0"), ["fast", "inj", "delta", "max", "tps", "0"])
        self.assertEqual(finding.pieces("TPSIndex"), ["tps", "index"])
        self.assertEqual(finding.pieces("SEC_ITEM_MAPINJ_FASTINJDECAY"), ["mapinj", "fastinjdecay"])
        self.assertEqual(finding.words("Fan #1 PWM, °C"), ["fan", "1", "pwm", "c"])

    def test_slips_are_one_letter_or_two_in_a_long_word(self):
        self.assertTrue(finding._near("acceleraton", "acceleration", 2))
        self.assertTrue(finding._near("presure", "pressure", 1))
        self.assertTrue(finding._near("ignitoin", "ignition", 1))           # two letters swapped
        self.assertFalse(finding._near("boost", "toast", 1))


class RankTest(unittest.TestCase):
    def setUp(self):
        self.index = Index([
            Thing("page", "Acceleration fuel enrichment and decay", "Fuel", "#page/nodeInjFastDecayPulse",
                  keys=["nodeInjFastDecayPulse"], place=["Fuel"], has=["Max fuel pump shot when engine is cold"],
                  text=["More fuel for a moment when the throttle opens quickly."]),
            Thing("setting", "Max fuel pump shot when engine is cold", "200 %", "#page/nodeInjFastDecayPulse",
                  keys=["Config/FastInjColdPercent"], place=["Acceleration fuel enrichment and decay"],
                  page="#page/nodeInjFastDecayPulse"),
            Thing("channel", "Idle", "live value", "#live/5140", keys=["IdleIndex"]),
            Thing("page", "Idle actuator", "Idle", "#page/nodeConfigIdleActuator", keys=["nodeConfigIdleActuator"],
                  place=["Idle"]),
            Thing("page", "Active traction control", "Traction", "#page/nodeFuncTractionControl", off=True),
            Thing("page", "Fans and pumps", "Cooling", "#page/our:fans", parts=["Fan #1", "Fuel pump"]),
            Thing("channel", "Fuel pump", "live value", "#live/80"),
        ])

    def test_every_word_has_to_be_found(self):
        self.assertEqual(self.index.rank("fuel zzz")["results"], [])
        self.assertEqual(self.index.rank("  ")["results"], [])

    def test_a_name_counts_more_than_where_a_thing_is_and_that_more_than_the_help(self):
        self.assertEqual(titles(self.index.rank("idle")), ["Idle actuator", "Idle"])
        answer = self.index.rank("throttle")
        self.assertEqual(titles(answer), ["Acceleration fuel enrichment and decay"])
        self.assertIn("throttle opens quickly", answer["results"][0]["detail"])      # the piece of help it was found by

    def test_one_of_ft_managers_names_whole_or_a_piece_of_it(self):
        self.assertEqual(titles(self.index.rank("InjFastDecayPulse")), ["Acceleration fuel enrichment and decay"])
        self.assertEqual(self.index.rank("fastdecay")["results"][0]["detail"], "Fuel · nodeInjFastDecayPulse")

    def test_a_page_found_by_a_setting_found_as_itself_is_not_told_twice(self):
        self.assertEqual(titles(self.index.rank("pump shot")), ["Max fuel pump shot when engine is cold"])

    def test_a_page_is_found_by_the_names_of_what_it_puts_together(self):
        answer = self.index.rank("fuel pump")
        self.assertEqual(titles(answer)[:2], ["Fans and pumps", "Fuel pump"])
        self.assertEqual(answer["results"][0]["detail"], "Cooling · has Fuel pump")

    def test_what_is_off_is_counted_unless_it_is_to_be_found(self):
        self.assertEqual(self.index.rank("traction"), {"results": [], "more": 0, "off": 1})
        self.assertEqual(titles(self.index.rank("traction", off_too=True)), ["Active traction control"])

    def test_the_best_few_are_told_and_the_rest_counted(self):
        answer = self.index.rank("fuel", limit=2)
        self.assertEqual(len(answer["results"]), 2)
        self.assertEqual(answer["more"], 2)

    def test_what_the_view_asked_from_shows_comes_first_then_a_few_of_the_rest(self):
        kinds = lambda answer: [result["kind"] for result in answer["results"]]
        tune = ("page", "table", "setting")
        # the live value fits best; asked from the tables, the tune's own come first and the live value after them
        self.assertEqual(kinds(self.index.rank("fuel")), ["channel", "page", "page", "setting"])
        answer = self.index.rank("fuel", here=tune)
        self.assertEqual(kinds(answer), ["page", "page", "setting", "channel"])
        self.assertEqual(answer["here"], list(tune))
        self.assertNotIn("here", self.index.rank("fuel"))
        small = self.index.rank("fuel", limit=2, here=tune)
        self.assertEqual(titles(small), ["Acceleration fuel enrichment and decay", "Fans and pumps"])
        self.assertEqual(small["more"], 2)
        # however much the view has, a few of what the others show are told after it, and the rest counted
        crowded = Index([Thing("page", "Fuel %d" % n, "Fuel", "#page/%d" % n) for n in range(15)] +
                        [Thing("channel", "Fuel flow %d" % n, "live value", "#live/%d" % n) for n in range(2)])
        answer = crowded.rank("fuel", here=("page",))
        self.assertEqual(kinds(answer), ["page"] * 10 + ["channel"] * 2)
        self.assertEqual(answer["more"], 5)
        # "Show all": what was told stays where it was, and what the view shows comes first among the rest
        self.assertEqual(kinds(crowded.rank("fuel", limit=200, here=("page",))), ["page"] * 10 + ["channel"] * 2 + ["page"] * 5)


if __name__ == "__main__":
    unittest.main()

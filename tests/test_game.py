import unittest

from memory_game.game import Challenge

DECK = ("雨傘", "鑰匙", "耳機", "悠遊卡", "口罩", "水壺", "眼鏡")


class ChallengeTests(unittest.TestCase):
    def test_submit_validates_the_complete_order_before_changing_the_round(self):
        challenge = Challenge.start(DECK[:5], now=10)
        challenge.begin_answering(now=11)
        challenge.choose(DECK[0])

        with self.assertRaises(ValueError):
            challenge.submit_order(DECK[:4] + (DECK[0],), now=12)
        self.assertEqual(challenge.choices, DECK[:1])
        self.assertIsNone(challenge.current_result)

        order = (DECK[0], DECK[2], DECK[3], DECK[1], DECK[4])
        result = challenge.submit_order(order, now=14)
        self.assertEqual((result.chosen_order, result.elapsed_ms, result.score), (order, 4_000, 2))

    def test_two_cleared_levels_and_one_failure_preserve_the_right_times(self):
        challenge = Challenge.start(DECK[:5], now=10)
        challenge.begin_answering(now=11)
        for card in DECK[:5]:
            challenge.choose(card)
        first = challenge.submit(now=13)

        challenge.next_level(DECK[:6], now=100)
        challenge.begin_answering(now=101)
        for card in DECK[:6]:
            challenge.choose(card)
        second = challenge.submit(now=105)

        challenge.next_level(DECK, now=200)
        challenge.begin_answering(now=202)
        wrong_order = DECK[:2] + (DECK[3], DECK[2]) + DECK[4:]
        for card in wrong_order:
            challenge.choose(card)
        failure = challenge.submit(now=207)

        self.assertEqual(
            (first.passed, second.passed, failure.passed, failure.first_error, challenge.finished,
             challenge.highest_cleared, challenge.total_elapsed_ms),
            (True, True, False, 3, True, 6, 15_000),
        )

    def test_undo_frees_the_last_card_and_keeps_the_clock_running(self):
        challenge = Challenge.start(DECK[:5], now=10)
        challenge.begin_answering(now=12)
        challenge.choose("雨傘")
        challenge.choose("耳機")

        challenge.undo_last()
        challenge.choose("鑰匙")
        challenge.choose("耳機")

        self.assertEqual((challenge.choices, challenge.elapsed_ms(now=14)), (("雨傘", "鑰匙", "耳機"), 4_000))

    def test_memorizing_waits_for_player_and_rejects_incomplete_submission(self):
        challenge = Challenge.start(DECK[:5], now=10)

        self.assertEqual((challenge.phase, challenge.elapsed_ms(now=42)), ("memorizing", 32_000))
        with self.assertRaises(ValueError):
            challenge.choose("雨傘")

        challenge.begin_answering(now=42)
        challenge.choose("耳機")
        self.assertFalse(challenge.finished)
        with self.assertRaises(ValueError):
            challenge.submit(now=44)
        self.assertEqual(challenge.results, ())

    def test_duplicate_submission_cannot_change_score_or_advance_after_failure(self):
        challenge = Challenge.start(DECK[:5], now=10)
        challenge.begin_answering(now=11)
        for card in reversed(DECK[:5]):
            challenge.choose(card)
        first = challenge.submit(now=14)
        repeated = challenge.submit(now=100)

        self.assertEqual((first, repeated, len(challenge.results), challenge.highest_cleared), (first, first, 1, 0))
        with self.assertRaises(ValueError):
            challenge.next_level(DECK[:6], now=101)

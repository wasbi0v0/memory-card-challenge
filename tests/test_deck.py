import unittest

from memory_game.deck import draw_deck


class DeckTests(unittest.TestCase):
    def test_cards_keep_distinct_labels_and_icons_beyond_the_base_deck(self):
        for size in (11, 65):
            with self.subTest(size=size):
                cards = draw_deck(size)
                self.assertEqual(len({card.label for card in cards}), size)
                self.assertTrue(all(card.icon and card.color for card in cards))

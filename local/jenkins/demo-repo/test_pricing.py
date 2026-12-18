"""Tests for pricing.py."""

import unittest

from pricing import total


class TotalTest(unittest.TestCase):
    """Checks total()."""

    def test_adds_up_items(self):
        """Prices are multiplied by quantity and added."""
        self.assertEqual(total({"items": [(5, 2), (1, 3)]}), 13)

    def test_empty_cart_is_free(self):
        """A cart that was never used has None for its items."""
        self.assertEqual(total({"items": None}), 0)


if __name__ == "__main__":
    unittest.main()

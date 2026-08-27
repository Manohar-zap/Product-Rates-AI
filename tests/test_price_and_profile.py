"""
tests/test_price_and_profile.py — Test for price_info extraction and DB persistence.
"""

import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from db import find_product_in_db, save_product_to_db, _init_sqlite_db


class TestPriceAndProfile(unittest.TestCase):

    def setUp(self):
        _init_sqlite_db()

    def test_price_info_storage_and_retrieval(self):
        sample_data = {
            "brand": "CeraVe",
            "product_name": "Moisturizing Cream",
            "overall_rating": 9.2,
            "buy_recommendation": "Yes",
            "quick_summary": "Rich non-greasy moisturizing cream.",
            "price_info": {
                "estimated_price": "$14.99 - $18.99",
                "budget_category": "Budget Friendly",
                "value_verdict": "Excellent value for large size."
            },
            "skin_types": {
                "dry": "Excellent",
                "sensitive": "Great",
                "oily": "Neutral"
            }
        }

        saved = save_product_to_db(sample_data)
        self.assertTrue(saved)

        cached = find_product_in_db("CeraVe", "Moisturizing Cream")
        self.assertIsNotNone(cached)
        self.assertIn("price_info", cached)
        self.assertEqual(cached["price_info"]["budget_category"], "Budget Friendly")
        self.assertEqual(cached["price_info"]["estimated_price"], "$14.99 - $18.99")


if __name__ == "__main__":
    unittest.main()

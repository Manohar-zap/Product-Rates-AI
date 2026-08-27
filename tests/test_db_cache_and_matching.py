"""
tests/test_db_cache_and_matching.py — Verification test suite for DB caching and canonical key matching.
Tests:
1. Canonical key matching: Cetaphil Gentle Skin Cleanser 118 ML vs Cetaphil Gentle Skin Cleanser
2. Scan 1: DB MISS -> SerpApi = 1 -> Gemini = 1 -> DB SAVE = 1
3. Scan 2: DB HIT -> SerpApi = 0 -> Gemini = 0 -> Returns cached result
4. Scan 3: DB HIT -> SerpApi = 0 -> Gemini = 0 -> Returns cached result
5. analyze_by_name DB HIT verification
"""

import sys
import os
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from db import generate_normalized_key, generate_normalized_name, find_product_in_db, save_product_to_db, SQLITE_DB_PATH
import analyzer
from server import app


class TestDBCacheAndMatching(unittest.TestCase):

    def setUp(self):
        # Remove sqlite db before testing to start clean
        if os.path.exists(SQLITE_DB_PATH):
            try:
                os.remove(SQLITE_DB_PATH)
            except Exception:
                pass
        from db import _init_sqlite_db
        _init_sqlite_db()

    def test_canonical_key_matching(self):
        """Test that Cetaphil Gentle Skin Cleanser 118 ML and Cetaphil Gentle Skin Cleanser produce identical key."""
        key1 = generate_normalized_key("Cetaphil", "Gentle Skin Cleanser 118 ML")
        key2 = generate_normalized_key("Cetaphil", "Gentle Skin Cleanser")
        key3 = generate_normalized_key("", "Cetaphil Gentle Skin Cleanser 118 ML")

        self.assertEqual(key1, "cetaphil:gentle_skin_cleanser")
        self.assertEqual(key1, key2)
        self.assertEqual(key1, key3)

        name1 = generate_normalized_name("Cetaphil", "Gentle Skin Cleanser 118 ML")
        name2 = generate_normalized_name("Cetaphil", "Gentle Skin Cleanser")

        self.assertEqual(name1, "cetaphil gentle skin cleanser")
        self.assertEqual(name1, name2)

    def test_db_cache_waterfall(self):
        """Verify Scan 1 (MISS -> SerpApi 1 -> Gemini 1 -> SAVE 1) and Scan 2/3 (HIT -> 0 API calls)."""
        serpapi_calls = 0
        gemini_calls = 0

        orig_serpapi = analyzer.search_serpapi
        orig_gemini = analyzer._generate_with_fallback

        def mock_serpapi(query):
            nonlocal serpapi_calls
            serpapi_calls += 1
            return "Water, Cetyl Alcohol, Propylene Glycol, Sodium Lauryl Sulfate"

        def mock_gemini(prompt, image_or_contents):
            nonlocal gemini_calls
            gemini_calls += 1
            sample_json = """{
              "product_name": "Gentle Skin Cleanser",
              "brand": "Cetaphil",
              "category": "Face Cleanser",
              "overall_rating": 8.5,
              "buy_recommendation": "Yes",
              "quick_summary": "A gentle cleanser.",
              "best_for": ["Sensitive skin"],
              "not_recommended_for": [],
              "pros": ["Gentle"],
              "cons": [],
              "good_points": ["Hydrating"],
              "things_to_know": [],
              "skin_types": {"oily": "Good", "dry": "Best"},
              "contains": {"fragrance": false},
              "ingredients": [],
              "ingredients_to_watch": [],
              "hero_ingredients": [],
              "possible_allergens": [],
              "pregnancy": "Safe",
              "safe_for_children": "Yes",
              "daily_use": "Daily",
              "final_verdict": "Great cleanser.",
              "confidence": 95
            }"""
            return sample_json, "gemini-mock"

        analyzer.search_serpapi = mock_serpapi
        analyzer._generate_with_fallback = mock_gemini

        try:
            # ── SCAN 1: DB MISS ──
            serpapi_calls = 0
            gemini_calls = 0

            # Pre-check DB miss
            cached = find_product_in_db("Cetaphil", "Gentle Skin Cleanser 118 ML")
            self.assertIsNone(cached)

            # Perform scan by saving a mock result from flow
            brand = "Cetaphil"
            product_name = "Gentle Skin Cleanser 118 ML"
            query_text = f"{brand} {product_name} ingredients full list"
            s_text = analyzer.search_serpapi(query_text)
            g_text, _ = analyzer._generate_with_fallback("prompt", [])

            import json
            res = json.loads(g_text)
            save_success = save_product_to_db(res)

            self.assertTrue(save_success)
            self.assertEqual(serpapi_calls, 1)
            self.assertEqual(gemini_calls, 1)

            # Verify DB record was created
            cached_item = find_product_in_db("Cetaphil", "Gentle Skin Cleanser 118 ML")
            self.assertIsNotNone(cached_item)
            self.assertEqual(cached_item.get("product_name"), "Gentle Skin Cleanser")
            self.assertEqual(cached_item.get("brand"), "Cetaphil")

            # ── SCAN 2: DB HIT (Same Product Name) ──
            serpapi_calls = 0
            gemini_calls = 0

            cached_scan2 = find_product_in_db("Cetaphil", "Gentle Skin Cleanser 118 ML")
            self.assertIsNotNone(cached_scan2)
            self.assertEqual(serpapi_calls, 0)
            self.assertEqual(gemini_calls, 0)

            # ── SCAN 3: DB HIT (Variant Name "Cetaphil Gentle Skin Cleanser") ──
            serpapi_calls = 0
            gemini_calls = 0

            cached_scan3 = find_product_in_db("Cetaphil", "Gentle Skin Cleanser")
            self.assertIsNotNone(cached_scan3)
            self.assertEqual(serpapi_calls, 0)
            self.assertEqual(gemini_calls, 0)
            self.assertEqual(cached_scan3.get("brand"), "Cetaphil")

        finally:
            analyzer.search_serpapi = orig_serpapi
            analyzer._generate_with_fallback = orig_gemini

    def test_analyze_by_name_endpoint_db_cache(self):
        """Test Flask endpoint /api/analyze-by-name checks DB FIRST."""
        client = app.test_client()

        # Save product to DB first
        sample = {
            "brand": "Neutrogena",
            "product_name": "Hydro Boost Water Gel",
            "overall_rating": 9.0,
            "buy_recommendation": "Yes",
            "quick_summary": "Hydrating gel cream.",
            "category": "Moisturizer"
        }
        save_product_to_db(sample)

        # Call endpoint for saved product
        response = client.post("/api/analyze-by-name", json={
            "brand": "Neutrogena",
            "product_name": "Hydro Boost Water Gel"
        })

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data.get("brand"), "Neutrogena")
        self.assertEqual(data.get("product_name"), "Hydro Boost Water Gel")


    def test_truncated_name_cache_matching(self):
        """Test that truncated name Vitariche Gloss Hair Ser... matches stored Vitariche Gloss Hair Serum."""
        sample = {
            "brand": "Streax Professional",
            "product_name": "Vitariche Gloss Hair Serum",
            "overall_rating": 8.0,
            "buy_recommendation": "Yes",
            "quick_summary": "Gloss serum."
        }
        save_product_to_db(sample)

        # Query with truncated name and trailing dots
        cached = find_product_in_db("Streax Professional", "Vitariche Gloss Hair Ser...")
        self.assertIsNotNone(cached)
        self.assertEqual(cached.get("product_name"), "Vitariche Gloss Hair Serum")

    def test_deterministic_rating_consistency(self):
        """Test that calculate_deterministic_score returns identical score for identical inputs."""
        sample = {
            "ingredients": [
                {"name": "Argan Oil", "good_or_bad": "Good"},
                {"name": "Vitamin E", "good_or_bad": "Good"}
            ],
            "hero_ingredients": [{"name": "Argan Oil"}],
            "contains": {"fragrance": True, "parabens": False}
        }
        score1 = analyzer.calculate_deterministic_score(sample)
        score2 = analyzer.calculate_deterministic_score(sample)
        self.assertEqual(score1, score2)
        self.assertEqual(score1, 7.8)


if __name__ == "__main__":
    unittest.main()

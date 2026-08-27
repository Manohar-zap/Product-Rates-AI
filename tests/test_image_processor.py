"""
tests/test_image_processor.py — Test suite for image_processor module.
Runs comprehensive tests for image loading, quality metrics, noise filtering,
brand detection, candidate extraction, normalization, and confidence scoring.
"""

import sys
import os
import io
import unittest
from PIL import Image, ImageDraw, ImageFont

# Add project root to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from image_processor import (
    load_and_orient_image,
    smart_resize,
    measure_image_quality,
    generate_image_variants,
    is_tesseract_available,
    is_noise_line,
    clean_volume_and_promotions,
    detect_brand,
    extract_product_name_candidate,
    normalize_product_identifiers,
    calculate_identification_confidence,
    process_product_image,
    get_known_brands
)


class TestImageProcessor(unittest.TestCase):

    def create_dummy_image(self, width=800, height=1000, text="CETAPHIL\nGENTLE SKIN CLEANSER\n118 ML"):
        img = Image.new("RGB", (width, height), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Draw text onto dummy image
        y = 50
        for line in text.split("\n"):
            draw.text((50, y), line, fill=(0, 0, 0))
            y += 40
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return buf.getvalue()

    def test_image_loading_and_resizing(self):
        img_bytes = self.create_dummy_image(2000, 2400)
        img = load_and_orient_image(img_bytes)
        self.assertEqual(img.size, (2000, 2400))

        resized = smart_resize(img, max_dim=1600)
        self.assertLessEqual(max(resized.size), 1600)

    def test_quality_diagnostics(self):
        img_bytes = self.create_dummy_image()
        img = load_and_orient_image(img_bytes)
        quality = measure_image_quality(img)

        self.assertIn("width", quality)
        self.assertIn("height", quality)
        self.assertIn("blur_score", quality)
        self.assertIn("brightness", quality)

    def test_noise_filtering(self):
        # Ingredient lines
        self.assertTrue(is_noise_line("INGREDIENTS: WATER, CETYL ALCOHOL"))
        self.assertTrue(is_noise_line("AQUA, GLYCERIN, PHENOXYETHANOL"))
        # Directions lines
        self.assertTrue(is_noise_line("APPLY TO WET FACE DAILY"))
        self.assertTrue(is_noise_line("MASSAGE GENTLY AND RINSE"))
        # Warnings lines
        self.assertTrue(is_noise_line("WARNING: KEEP OUT OF EYES"))
        # Manufacturing lines
        self.assertTrue(is_noise_line("MFG BY DERMA LABS INDIA"))
        self.assertTrue(is_noise_line("EXP: 12/2027 BATCH 4021"))
        # Volume only lines
        self.assertTrue(is_noise_line("118 ML"))
        self.assertTrue(is_noise_line("4 FL OZ"))

        # Valid product name lines should NOT be noise
        self.assertFalse(is_noise_line("GENTLE SKIN CLEANSER"))
        self.assertFalse(is_noise_line("SPF 50 ULTRA LIGHT SUNSCREEN"))
        self.assertFalse(is_noise_line("10% NIACINAMIDE SERUM"))
        self.assertFalse(is_noise_line("HYDRATING FOAMING FACIAL CLEANSER"))

    def test_volume_and_promotions_cleaning(self):
        cleaned = clean_volume_and_promotions("GENTLE SKIN CLEANSER 118 ML")
        self.assertEqual(cleaned, "GENTLE SKIN CLEANSER")

        cleaned2 = clean_volume_and_promotions("FOAMING FACE WASH 200ML NET VOL")
        self.assertEqual(cleaned2, "FOAMING FACE WASH")

        # Must preserve active ingredient descriptors like SPF 50
        cleaned3 = clean_volume_and_promotions("SPF 50 SUNSCREEN GEL 50G")
        self.assertEqual(cleaned3, "SPF 50 SUNSCREEN GEL")

    def test_known_brand_dataset_detection(self):
        known = get_known_brands()
        self.assertIn("cetaphil", known)
        self.assertIn("cerave", known)
        self.assertIn("minimalist", known)

        lines = [
            {"text": "CETAPHIL", "conf": 95, "top": 50, "height": 30},
            {"text": "GENTLE SKIN CLEANSER", "conf": 90, "top": 100, "height": 25}
        ]
        brand, score = detect_brand(lines, known)
        self.assertEqual(brand, "Cetaphil")
        self.assertEqual(score, 1.0)

    def test_product_name_extraction_cetaphil_scenario(self):
        """
        CRITICAL TEST:
        "CETAPHIL
         GENTLE SKIN CLEANSER
         FOR NORMAL TO DRY SKIN
         118 ML
         INGREDIENTS: WATER, CETYL ALCOHOL..."
        Must produce:
        brand: Cetaphil
        product_name: Gentle Skin Cleanser
        and NOT Water Cetyl Alcohol or 118 ML or For Normal To Dry Skin.
        """
        lines = [
            {"text": "CETAPHIL", "conf": 98, "top": 40, "height": 35},
            {"text": "GENTLE SKIN CLEANSER", "conf": 96, "top": 90, "height": 28},
            {"text": "FOR NORMAL TO DRY SKIN", "conf": 92, "top": 130, "height": 18},
            {"text": "118 ML", "conf": 99, "top": 160, "height": 16},
            {"text": "INGREDIENTS: WATER, CETYL ALCOHOL, PROPYLENE GLYCOL", "conf": 94, "top": 200, "height": 14}
        ]

        known = get_known_brands()
        brand, b_score = detect_brand(lines, known)
        self.assertEqual(brand, "Cetaphil")

        product_name, p_score = extract_product_name_candidate(lines, brand)
        self.assertEqual(product_name, "Gentle Skin Cleanser")
        self.assertNotEqual(product_name, "Water Cetyl Alcohol")
        self.assertNotEqual(product_name, "118 ML")
        self.assertNotEqual(product_name, "For Normal To Dry Skin")

        norm = normalize_product_identifiers(brand, product_name)
        self.assertEqual(norm["brand"], "Cetaphil")
        self.assertEqual(norm["product_name"], "Gentle Skin Cleanser")
        self.assertEqual(norm["normalized_name"], "cetaphil gentle skin cleanser")

    def test_confidence_scoring(self):
        lines = [
            {"text": "CERAVE", "conf": 95, "top": 40, "height": 35},
            {"text": "HYDRATING FACIAL CLEANSER", "conf": 92, "top": 90, "height": 28}
        ]
        score, level = calculate_identification_confidence(
            lines, brand_score=1.0, product_score=0.9, ocr_available=True,
            image_quality={"is_blurry": False, "is_dark": False}
        )
        self.assertGreaterEqual(score, 0.75)
        self.assertEqual(level, "HIGH")

    def test_full_process_product_image_pipeline(self):
        img_bytes = self.create_dummy_image()
        result = process_product_image(img_bytes)

        self.assertIn("ocr_available", result)
        self.assertIn("extracted_brand", result)
        self.assertIn("extracted_product", result)
        self.assertIn("confidence_score", result)
        self.assertIn("confidence_level", result)
        self.assertIn("normalized_name", result)


if __name__ == "__main__":
    unittest.main()

"""
tests/test_end_to_end_analysis.py — End-to-End Pipeline Execution Test
Tests the complete pipeline: Image -> Preprocessing -> OCR -> Identification -> SerpApi -> Gemini Final Analysis
"""

import sys
import os
import io
import unittest
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from analyzer import analyze_product


class TestEndToEndAnalysis(unittest.TestCase):

    def create_sample_product_image(self):
        img = Image.new("RGB", (800, 1000), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((100, 100), "CETAPHIL", fill=(0, 0, 0))
        draw.text((100, 180), "GENTLE SKIN CLEANSER", fill=(0, 0, 0))
        draw.text((100, 240), "FOR NORMAL TO DRY SKIN", fill=(0, 0, 0))
        draw.text((100, 300), "118 ML", fill=(0, 0, 0))
        draw.text((100, 360), "INGREDIENTS: WATER, CETYL ALCOHOL, PROPYLENE GLYCOL", fill=(0, 0, 0))

        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return buf.getvalue()

    def test_full_pipeline_execution(self):
        print("\n======================================================================")
        print("          END-TO-END PIPELINE EXECUTION TEST")
        print("======================================================================\n")

        img_bytes = self.create_sample_product_image()
        result = analyze_product(img_bytes)

        print("\n--- Final Analysis Output Result ---")
        print(f"Product Name: {result.get('product_name')}")
        print(f"Brand: {result.get('brand')}")
        print(f"Category: {result.get('category')}")
        print(f"Overall Rating: {result.get('overall_rating')}/10")
        print(f"Buy Recommendation: {result.get('buy_recommendation')}")
        print(f"Summary: {result.get('quick_summary')}")
        print(f"Confidence: {result.get('confidence')}%")
        print("------------------------------------\n")

        # Verify key JSON schema fields exist and match expectations
        self.assertIn("product_name", result)
        self.assertIn("brand", result)
        self.assertIn("overall_rating", result)
        self.assertIn("buy_recommendation", result)
        self.assertIn("ingredients", result)

        # Ensure noise like Water or 118ml was NOT set as the product title
        prod = str(result.get("product_name")).lower()
        self.assertNotIn("water", prod)
        self.assertNotIn("118 ml", prod)
        self.assertNotIn("for normal to dry skin", prod)


if __name__ == "__main__":
    unittest.main()

"""
tests/test_analyzer_pipeline.py — Integration test for the analyzer pipeline.
"""

import sys
import os
import io
import unittest
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from image_processor import process_product_image
from analyzer import analyze_product


class TestAnalyzerPipeline(unittest.TestCase):

    def create_dummy_image(self, text="CETAPHIL\nGENTLE SKIN CLEANSER\nFOR NORMAL TO DRY SKIN\n118 ML"):
        img = Image.new("RGB", (600, 800), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = 50
        for line in text.split("\n"):
            draw.text((50, y), line, fill=(0, 0, 0))
            y += 50
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return buf.getvalue()

    def test_image_processor_output(self):
        img_bytes = self.create_dummy_image()
        res = process_product_image(img_bytes)

        print("\n--- Image Processor Diagnostics ---")
        print(f"OCR Available: {res['ocr_available']}")
        print(f"Size: {res['image_size']}")
        print(f"Brand: {res['extracted_brand']}")
        print(f"Product: {res['extracted_product']}")
        print(f"Confidence: {res['confidence_score']} ({res['confidence_level']})")
        print("------------------------------------\n")

        self.assertIsNotNone(res["extracted_brand"])
        self.assertIsNotNone(res["extracted_product"])


if __name__ == "__main__":
    unittest.main()

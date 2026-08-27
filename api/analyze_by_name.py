"""
api/analyze_by_name.py — Vercel Python Serverless Function for product analysis by name
"""

import sys
import os

# Add project root to path so analyzer.py and db.py can be imported
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from flask import Flask, request, jsonify
from flask_cors import CORS
from db import find_product_in_db, save_product_to_db

app = Flask(__name__)
CORS(app)


@app.route('/api/analyze-by-name', methods=['POST'])
def analyze_by_name():
    data = request.get_json() or {}
    product_name = data.get("product_name", "").strip()
    brand = data.get("brand", "").strip()

    if not product_name:
        return jsonify({"error": "No product name provided"}), 400

    try:
        # Step 0: Check Supabase / DB FIRST
        cached_result = find_product_in_db(brand, product_name)
        if cached_result:
            print(f"[api/analyze_by_name] DB CACHE HIT: '{brand}' - '{product_name}'")
            return jsonify(cached_result), 200

        print(f"[api/analyze_by_name] DB CACHE MISS: '{brand}' - '{product_name}'. Running SerpApi + Gemini.")

        from analyzer import search_serpapi, _generate_with_fallback
        import json

        # Step 1: Search for ingredients & pricing in India (INR) using SerpApi
        query = f"{brand} {product_name} ingredients price in India INR buy".strip()
        search_text = search_serpapi(query)

        # Step 2: Generate full analysis using Gemini
        prompt = f"""
You are an expert skincare and cosmetic product advisor.

Product Name: {product_name}
Brand: {brand}
{f"Web search results for ingredients and pricing in India:\\n{search_text}" if search_text else ""}

Based on the above, provide a comprehensive ingredient and price analysis.
Return ONLY valid JSON in this exact format:

{{
  "product_name": "{product_name}",
  "brand": "{brand}",
  "category": "",
  "overall_rating": 0,
  "buy_recommendation": "Yes | Maybe | No",
  "quick_summary": "",
  "price_info": {{
    "estimated_price": "₹...",
    "budget_category": "Budget Friendly | Mid-Range | Luxury",
    "value_verdict": ""
  }},
  "best_for": [],
  "not_recommended_for": [],
  "pros": [],
  "cons": [],
  "good_points": [],
  "things_to_know": [],
  "skin_types": {{"oily":"","dry":"","combination":"","normal":"","sensitive":"","acne_prone":""}},
  "contains": {{"fragrance":false,"parabens":false,"sulfates":false,"silicones":false,"drying_alcohol":false,"mineral_oil":false}},
  "ingredients": [{{"name":"","purpose":"","good_or_bad":"Good | Neutral | Use with Caution","simple_explanation":""}}],
  "ingredients_to_watch": [{{"name":"","why":"","who_should_avoid":[]}}],
  "hero_ingredients": [{{"name":"","benefit":""}}],
  "possible_allergens": [],
  "pregnancy": "",
  "safe_for_children": "",
  "daily_use": "",
  "final_verdict": "",
  "confidence": 0
}}

Rules:
1. CRITICAL: You MUST list EVERY SINGLE INGREDIENT in the 'ingredients' array in full sequence as found in the INCI web text. DO NOT abbreviate, truncate, skip, or summarize. List all ingredients individually (even if there are 20, 30, or 50+ ingredients). Never invent ingredients.
2. Explain everything in simple language.
3. Estimate price in Indian Rupees (₹). Format estimated_price using '₹' (e.g. "₹299 - ₹450"). Categorize budget_category: "Budget Friendly" (< ₹500), "Mid-Range" (₹500 - ₹1,500), or "Luxury" (> ₹1,500).
4. Return ONLY JSON.
"""
        text, model = _generate_with_fallback(prompt, [prompt])
        text = text.replace("```json", "").replace("```", "").strip()
        result = json.loads(text)

        from analyzer import calculate_deterministic_score
        result["overall_rating"] = calculate_deterministic_score(result)

        if not result.get("brand") or result.get("brand") == "Unknown":
            if brand:
                result["brand"] = brand
        if not result.get("product_name") or result.get("product_name") == "Unknown":
            if product_name:
                result["product_name"] = product_name

        save_product_to_db(result)
        return jsonify(result), 200

    except Exception as e:
        print(f"[api/analyze_by_name] Error: {e}")
        return jsonify({"error": "Failed to analyze product by name."}), 500

"""
api/search_product.py — Vercel Python Serverless Function for product search
"""

import sys
import os

# Add project root to path so analyzer.py can be imported
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)


@app.route('/api/search-product', methods=['POST'])
def search_product():
    data = request.get_json() or {}
    query = data.get("query", "").strip()
    if not query:
        return jsonify({"error": "No query provided"}), 400

    try:
        from analyzer import search_serpapi, SERPAPI_KEYS

        if not SERPAPI_KEYS:
            return jsonify({"error": "SerpApi key not configured."}), 500

        search_text = search_serpapi(f"{query} skincare beauty product buy")

        products = []
        lines = search_text.split("\n")
        seen = set()
        for line in lines:
            line = line.strip()
            if len(line) > 10 and query.lower() in line.lower():
                key = line[:50]
                if key not in seen:
                    seen.add(key)
                    products.append({"name": query, "brand": "", "snippet": line[:120]})
                    if len(products) >= 5:
                        break

        if not products:
            products = [{"name": query, "brand": "", "snippet": f"Analyze '{query}' using AI"}]

        return jsonify({"products": products}), 200

    except Exception as e:
        print(f"[api/search_product] Error: {e}")
        return jsonify({"error": "Failed to search product."}), 500

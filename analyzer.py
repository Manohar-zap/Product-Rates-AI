import os
import json
import io
import requests
import itertools
from google import genai
from dotenv import load_dotenv
from PIL import Image

from image_processor import process_product_image
from db import find_product_in_db, save_product_to_db

# Load .env file
load_dotenv()

def get_api_keys(prefix="GEMINI_API_KEY"):
    keys = []
    # Primary key
    if os.getenv(prefix):
        keys.append(os.getenv(prefix))
    # Fallback keys 1 through 10
    for i in range(1, 11):
        key = os.getenv(f"{prefix}_{i}")
        if key:
            keys.append(key)
    return keys

GEMINI_KEYS = get_api_keys("GEMINI_API_KEY")
SERPAPI_KEYS = get_api_keys("SERPAPI_KEY")

# Model waterfall — tried in order, auto-skips on quota OR model-not-found errors
FALLBACK_MODELS = [
    "models/gemini-3.1-flash-lite",
    "models/gemini-3-flash-preview",
    "models/gemini-2.0-flash-lite",
    "models/gemini-2.0-flash",
]

def calculate_deterministic_score(result: dict) -> float:
    """
    Computes an objective, reproducible rating score (0.0 - 10.0 scale)
    based on ingredient benefits, flags, and warnings.
    """
    if not isinstance(result, dict):
        return 7.0

    base_score = 75.0

    ingredients = result.get("ingredients", [])
    if isinstance(ingredients, list):
        for ing in ingredients:
            if isinstance(ing, dict):
                status = str(ing.get("good_or_bad", "")).lower()
                if status == "good":
                    base_score += 3.0
                elif "caution" in status or "avoid" in status or "bad" in status:
                    base_score -= 10.0

    hero = result.get("hero_ingredients", [])
    if isinstance(hero, list):
        base_score += min(len(hero) * 2.5, 10.0)

    watch = result.get("ingredients_to_watch", [])
    if isinstance(watch, list):
        base_score -= len(watch) * 8.0

    contains = result.get("contains", {})
    if isinstance(contains, dict):
        if contains.get("parabens"):
            base_score -= 15.0
        if contains.get("sulfates"):
            base_score -= 10.0
        if contains.get("drying_alcohol"):
            base_score -= 12.0
        if contains.get("mineral_oil"):
            base_score -= 5.0
        if contains.get("fragrance"):
            base_score -= 5.0

    clamped = max(15.0, min(98.0, base_score))
    return round(clamped / 10.0, 1)

def _should_try_next(err: Exception) -> bool:
    """Returns True if we should skip to the next model/key (quota exhausted, model unavailable)."""
    msg = str(err).lower()
    return (
        "429"              in msg  # rate limit
        or "resource_exhausted" in msg
        or "quota"         in msg
        or "exhausted"     in msg
        or "404"           in msg  # model not found / deprecated
        or "not_found"     in msg
        or "no longer available" in msg
        or "deprecated"    in msg
        or "400"           in msg  # invalid request
        or "invalid"       in msg
    )

def _generate_with_fallback(prompt, image_or_contents):
    """Tries models and keys until one succeeds, returns text and successful model."""
    if not GEMINI_KEYS:
        raise Exception("No GEMINI_API_KEY found in environment variables.")

    last_error = None
    tried_models = []

    for model in FALLBACK_MODELS:
        tried_models.append(model)
        for key in GEMINI_KEYS:
            try:
                client = genai.Client(api_key=key)
                print(f"[analyzer] Trying {model} with Gemini key ...{key[-4:]}")
                
                contents = []
                if isinstance(image_or_contents, list):
                    contents = image_or_contents
                else:
                    contents = [prompt, image_or_contents]
                    
                response = client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=genai.types.GenerateContentConfig(temperature=0.0)
                )
                
                text = response.text.strip()
                # Remove markdown fences if Gemini returns ```json
                text = text.replace("```json", "").replace("```", "").strip()
                return text, model
                
            except Exception as e:
                if _should_try_next(e):
                    print(f"[analyzer] Skipping key/model due to: {type(e).__name__} - {e}")
                    last_error = e
                    continue
                else:
                    raise

    raise Exception(f"429 RESOURCE_EXHAUSTED. Failed to generate content. Models tried: {tried_models}. Last error: {last_error}")

def _fetch_page_text(url, max_chars=4000):
    """Fetch a webpage and extract readable text, looking for ingredients section."""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        res = requests.get(url, headers=headers, timeout=8)
        if res.status_code != 200:
            return ""
        # Simple HTML tag stripper
        import re
        text = re.sub(r'<[^>]+>', ' ', res.text)
        text = re.sub(r'\s+', ' ', text).strip()
        # Try to find the ingredients section
        lower = text.lower()
        idx = lower.find('ingredients')
        if idx != -1:
            # Return text around the ingredients section
            start = max(0, idx)
            return text[start:start + max_chars]
        return text[:max_chars]
    except Exception as e:
        print(f"[analyzer] Page fetch failed: {e}")
        return ""

def search_serpapi(query):
    if not SERPAPI_KEYS:
        print("[analyzer] No SERPAPI_KEY found in .env, skipping web search.")
        return ""
        
    for key in SERPAPI_KEYS:
        try:
            print(f"[analyzer] Searching SerpApi for: {query}")
            url = "https://serpapi.com/search"
            params = {
                "q": query,
                "engine": "google",
                "api_key": key,
                "num": 5
            }
            res = requests.get(url, params=params, timeout=10)
            if res.status_code != 200:
                print(f"[analyzer] SerpApi error {res.status_code}")
                continue
                
            data = res.json()
            text_parts = []
            
            # 1. Check answer_box (most complete, direct answer)
            ab = data.get("answer_box", {})
            if ab.get("answer"): text_parts.append(ab["answer"])
            if ab.get("snippet"): text_parts.append(ab["snippet"])
            
            # 2. Check knowledge graph
            kg = data.get("knowledge_graph", {})
            if kg.get("description"): text_parts.append(kg["description"])
            
            # 3. Collect snippets from organic results
            organic = data.get("organic_results", [])
            for item in organic[:5]:
                if item.get("snippet"):
                    text_parts.append(item["snippet"])
                    
            # 4. Try to fetch the actual first result page for full ingredients
            if organic and organic[0].get("link"):
                page_text = _fetch_page_text(organic[0]["link"])
                if page_text:
                    text_parts.append(page_text)
                    
            if text_parts:
                return "\n\n".join(text_parts)
                
        except Exception as e:
            print(f"[analyzer] SerpApi request failed: {e}")
            continue
            
    return ""

def analyze_product(image_bytes):
    # ─────────────────────────────────────────
    # STEP 1: Preprocessing, OCR, & Product ID
    # ─────────────────────────────────────────
    proc_res = process_product_image(image_bytes)

    ocr_available = proc_res["ocr_available"]
    image_size = proc_res["image_size"]
    image_quality = proc_res["image_quality"]
    raw_ocr_text = proc_res.get("raw_ocr_text", "")
    extracted_brand = proc_res["extracted_brand"]
    extracted_product = proc_res["extracted_product"]
    conf_score = proc_res["confidence_score"]
    conf_level = proc_res["confidence_level"]
    best_variant_image = proc_res["best_variant_image"]

    print("==================================================")
    print(f"[analyzer] IMAGE SIZE: {image_size}")
    print(f"[analyzer] IMAGE QUALITY: {image_quality}")
    print(f"[analyzer] OCR AVAILABLE: {ocr_available}")
    if raw_ocr_text:
        preview_ocr = raw_ocr_text[:300].replace('\n', ' ')
        print(f"[analyzer] OCR RAW TEXT PREVIEW: {preview_ocr}...")
    print(f"[analyzer] EXTRACTED BRAND: {extracted_brand}")
    print(f"[analyzer] EXTRACTED PRODUCT: {extracted_product}")
    print(f"[analyzer] IDENTIFICATION CONFIDENCE: {conf_score} ({conf_level})")

    brand = extracted_brand
    product_name = extracted_product
    gemini_fallback_used = False

    # Check if Gemini Vision Fallback is required
    needs_fallback = (
        not ocr_available
        or conf_level in ["LOW", "MEDIUM"]
        or brand == "Unknown"
        or product_name in ["", "Unknown"]
    )

    if needs_fallback:
        gemini_fallback_used = True
        print("[analyzer] GEMINI FALLBACK USED: YES (OCR low/medium confidence or brand/name unknown)")

        fallback_prompt = f"""
Look at this product label image and identify its brand and exact product name.
{f'Raw OCR text candidates extracted from image:\\n{raw_ocr_text}\\n' if raw_ocr_text else ''}

Rules:
1. Identify ONLY the actual brand name and product title (e.g. brand: "Cetaphil", product_name: "Gentle Skin Cleanser").
2. DO NOT include ingredients (e.g. Water, Cetyl Alcohol), volume/weight (e.g. 118ml, 4 fl oz), directions, warnings, skin types ("for normal to dry skin"), or addresses in the product_name.
3. Retain active ingredient descriptors if part of the product title (e.g. "SPF 50", "Vitamin C", "2% Salicylic Acid").
4. If the product label is unreadable, completely blurry, or does not show a skincare/cosmetic product, return brand: "Unknown", product_name: "Unknown". DO NOT invent a product name.
5. Return ONLY a valid JSON object with this exact format:
{{
    "brand": "Brand name or 'Unknown'",
    "product_name": "Product title or 'Unknown'",
    "category": "Category name",
    "confidence": 0.85,
    "evidence": "Short reason"
}}
"""
        try:
            text1, _ = _generate_with_fallback(fallback_prompt, best_variant_image)
            info = json.loads(text1)
            fallback_brand = info.get("brand", "Unknown").strip()
            fallback_product = info.get("product_name", "Unknown").strip()

            if fallback_brand and fallback_brand != "Unknown":
                brand = fallback_brand
            if fallback_product and fallback_product != "Unknown":
                product_name = fallback_product

            print(f"[analyzer] Gemini Fallback Identified: Brand='{brand}', Product='{product_name}'")

        except Exception as e:
            print(f"[analyzer] Gemini Fallback identification failed: {e}")
    else:
        print("[analyzer] GEMINI FALLBACK USED: NO (Accepted high-confidence OCR identification)")

    print("==================================================")

    # ─────────────────────────────────────────
    # STEP 2: Database-First Cache Lookup
    # ─────────────────────────────────────────
    if brand != "Unknown" and product_name not in ["", "Unknown"]:
        cached_result = find_product_in_db(brand, product_name)
        if cached_result:
            print(f"[analyzer] CACHE HIT: Returning stored database analysis for '{brand}' - '{product_name}' (Bypassing SerpApi & Step 3 Gemini)")
            return cached_result

    print(f"[analyzer] CACHE MISS: Product '{brand}' - '{product_name}' not in DB. Proceeding with SerpApi + Gemini analysis.")

    # ─────────────────────────────────────────
    # STEP 3: Web Search for Ingredients
    # ─────────────────────────────────────────
    search_text = ""
    if product_name != "Unknown":
        query = f"{brand} {product_name} ingredients price in India INR buy".strip()
        search_text = search_serpapi(query)

    # ─────────────────────────────────────────
    # STEP 4: Final JSON Generation
    # ─────────────────────────────────────────
    step4_prompt = f"""
You are an expert skincare and cosmetic product advisor.

I am providing an image of a product.
{f'I have also searched the web for its ingredients and pricing in India. Here is some text from the web:\\n{search_text}\\n' if search_text else ''}

Return ONLY valid JSON.

{{
  "product_name": "{product_name if product_name != 'Unknown' else ''}",
  "brand": "{brand if brand != 'Unknown' else ''}",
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
  "skin_types": {{
    "oily": "",
    "dry": "",
    "combination": "",
    "normal": "",
    "sensitive": "",
    "acne_prone": ""
  }},
  "contains": {{
    "fragrance": false,
    "parabens": false,
    "sulfates": false,
    "silicones": false,
    "drying_alcohol": false,
    "mineral_oil": false
  }},
  "ingredients": [
    {{
      "name": "",
      "purpose": "",
      "good_or_bad": "Good | Neutral | Use with Caution",
      "simple_explanation": ""
    }}
  ],
  "ingredients_to_watch": [
    {{
      "name": "",
      "why": "",
      "who_should_avoid": []
    }}
  ],
  "hero_ingredients": [
    {{
      "name": "",
      "benefit": ""
    }}
  ],
  "possible_allergens": [],
  "pregnancy": "",
  "safe_for_children": "",
  "daily_use": "",
  "final_verdict": "",
  "confidence": 0
}}

Rules:
1. CRITICAL: You MUST list EVERY SINGLE INGREDIENT in the 'ingredients' array in full sequence as found on the product label or INCI web text. DO NOT abbreviate, truncate, skip, or summarize the ingredient list. List all ingredients individually (even if there are 20, 30, or 50+ ingredients).
2. Never invent ingredients.
3. Explain everything in simple language suitable for a teenager.
4. Avoid scientific or medical jargon unless absolutely necessary.
5. Focus on helping the user decide whether the product is right for them.
6. For every harmful ingredient, explain why it may be a concern and which skin types should avoid it.
7. For every beneficial ingredient, explain what it does in one short sentence.
8. The quick_summary must be 2–3 simple sentences.
9. Estimate price in Indian Rupees (₹). Format estimated_price using '₹' (e.g. "₹299 - ₹450"). Categorize into budget_category: "Budget Friendly" (< ₹500), "Mid-Range" (₹500 - ₹1,500), or "Luxury" (> ₹1,500).
10. Overall rating must be between 0 and 10.
11. Confidence must be between 0 and 100.
12. Return ONLY JSON.
"""
    
    text3, final_model = _generate_with_fallback(step4_prompt, best_variant_image)
    
    try:
        result = json.loads(text3)
        print(f"[analyzer] Success with final model: {final_model}")

        # Recompute overall_rating deterministically based on ingredient breakdown
        result["overall_rating"] = calculate_deterministic_score(result)

        # Ensure brand and product_name are assigned if missing in result
        if not result.get("brand") or result.get("brand") == "Unknown":
            if brand and brand != "Unknown":
                result["brand"] = brand
        if not result.get("product_name") or result.get("product_name") == "Unknown":
            if product_name and product_name != "Unknown":
                result["product_name"] = product_name

        # Save valid result to DB cache
        if save_product_to_db(result):
            print(f"[analyzer] DB SAVE SUCCESS: Stored '{result.get('brand')}' - '{result.get('product_name')}' to DB cache.")
        else:
            print("[analyzer] DB SAVE SKIPPED: Result invalid or missing brand/product_name.")

        return result
    except json.JSONDecodeError:
        raise Exception(f"Gemini did not return valid JSON.\n\nResponse:\n{text3}")
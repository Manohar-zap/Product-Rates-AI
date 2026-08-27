"""
image_processor.py — Image preprocessing, OCR analysis, brand detection,
text filtering, product name candidate extraction, and confidence scoring pipeline.
"""

import os
import re
import io
import json
import glob
from typing import Dict, List, Tuple, Optional, Any
from PIL import Image, ImageOps, ImageEnhance, ImageFilter

# Optional OpenCV & NumPy imports for advanced image processing & quality diagnostics
try:
    import cv2
    import numpy as np
    HAS_OPENCV = True
except ImportError:
    HAS_OPENCV = False
    cv2 = None
    np = None

# Optional pytesseract for OCR
try:
    import pytesseract
    from pytesseract import Output
    HAS_PYTESSERACT = True
except ImportError:
    HAS_PYTESSERACT = False
    pytesseract = None

# ─────────────────────────────────────────────────────────────────────────────
# 1. KNOWN BRANDS DATASET & CATEGORY DICTIONARIES
# ─────────────────────────────────────────────────────────────────────────────

# Default baseline skincare/cosmetic brands
DEFAULT_BRANDS = {
    "cetaphil", "cerave", "neutrogena", "minimalist", "mamaearth", "plum",
    "dot & key", "the ordinary", "cosrx", "l'oreal", "l'oreal paris", "himalaya",
    "garnier", "vaseline", "aqualogica", "foxtale", "pond's", "biotique",
    "re'equil", "fixderma", "tonymoly", "kama ayurveda", "forest essentials",
    "deyga", "lakme", "khadi", "deconstruct", "lotus herbals", "shesha",
    "ayur", "dabur", "brillare", "skin1004", "suganda", "pilgrim", "plix",
    "hyphen", "renee", "wishcare", "good vibes", "vichy", "la roche-posay",
    "kiehl's", "innisfree", "laneige", "paula's choice", "dermatouch", "olay",
    "nivea", "bioderma", "avene", "simple", "clean & clear", "biore", "rohto",
    "hada labo", "anua", "beauty of joseon", "some by mi", "isntree", "klairs",
    "dharmani", "lacto calamine", "o3+", "derma co", "the derma co", "seoulskin",
    "orgatre", "plix life", "sugar cosmetics", "typsy beauty", "inde wild"
}

SKINCARE_CATEGORIES = [
    "cleanser", "serum", "moisturizer", "sunscreen", "toner", "lotion", "gel",
    "face wash", "eye cream", "cream", "mask", "scrub", "shampoo", "conditioner",
    "micellar water", "spot treatment", "peel", "balm", "essence", "emulsion",
    "facewash", "sunscreen gel", "moisturising cream", "cleansing lotion",
    "sunscreen lotion", "body wash", "face cream", "night cream", "day cream"
]

MEANINGFUL_VARIANTS = [
    "spf 50", "spf 30", "spf 15", "pa+++", "pa++++", "pa++",
    "vitamin c", "salicylic acid", "niacinamide", "retinol", "hyaluronic acid",
    "glycolic acid", "lactic acid", "foaming", "hydrating", "sensitive",
    "oil control", "soothing", "brightening", "gentle", "deep clean",
    "anti-acne", "acne control", "calming", "barrier repair", "moisturizing",
    "clarifying", "restorative", "tinted", "matte", "ultra-light", "daily"
]

# Patterns for obvious non-product text (ingredients, directions, warnings, etc.)
INGREDIENTS_KEYWORD_PATTERN = re.compile(r'\b(ingredients|inci|composition|contains|active ingredients)\b', re.IGNORECASE)
INGREDIENT_ITEMS_PATTERN = re.compile(
    r'\b(water|aqua|glycerin|cetyl alcohol|stearyl alcohol|sodium laureth|paraben|phenoxyethanol|dimethicone|tocopherol|butylene glycol|xanthan gum|disodium edta|citric acid|stearic acid|caprylyl glycol)\b',
    re.IGNORECASE
)
DIRECTIONS_PATTERN = re.compile(
    r'\b(apply to|use daily|directions|how to use|massage|rinse|avoid eye|for best results|recommended use|gently massage|apply generously|store in|keep in cool)\b',
    re.IGNORECASE
)
WARNINGS_PATTERN = re.compile(
    r'\b(warning|caution|keep out of|external use|for external use|irritation occurs|discontinue use)\b',
    re.IGNORECASE
)
SKIN_TYPES_PATTERN = re.compile(
    r'\b(for\s+(normal|dry|oily|combination|sensitive|acne[- ]prone|all)\s+skin|all\s+skin\s+types|dermatologically\s+tested|dermatologist\s+recommended|for\s+face\s+and\s+body)\b',
    re.IGNORECASE
)
MARKETING_CLAIMS_PATTERN = re.compile(
    r'\b(paraben\s+free|cruelty\s+free|100%\s+vegan|clinically\s+proven|24\s+hour\s+hydration|new\s+&\s+improved|dermatologist\s+tested|hypoallergenic|non-comedogenic)\b',
    re.IGNORECASE
)
MFG_PATTERN = re.compile(
    r'\b(mfg|manufactured|distributed by|dist\. by|made in|address|batch|batch no|exp|mfd|lic no|net wt|net vol)\b',
    re.IGNORECASE
)
VOLUME_ONLY_PATTERN = re.compile(r'^\s*([\d\.\s\/\\(a-zA-Z\)]*(ml|g|gm|kg|fl\s*oz|oz|l|net\s*vol|net\s*wt))\s*$', re.IGNORECASE)

_cached_known_brands: Optional[set] = None


def get_known_brands(dataset_dir: str = "output") -> set:
    """Scans dataset files in `output/` and merges extracted brand names with defaults."""
    global _cached_known_brands
    if _cached_known_brands is not None:
        return _cached_known_brands

    brands = set(DEFAULT_BRANDS)

    if os.path.exists(dataset_dir):
        json_files = glob.glob(os.path.join(dataset_dir, "**", "*.json"), recursive=True)
        for filepath in json_files:
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    items = data if isinstance(data, list) else [data]
                    for item in items:
                        if isinstance(item, dict) and "brand" in item:
                            b = str(item["brand"]).strip().lower()
                            if b and len(b) > 1 and b not in {"unknown", "n/a", "none"}:
                                brands.add(b)
            except Exception:
                continue

    _cached_known_brands = brands
    return _cached_known_brands


# ─────────────────────────────────────────────────────────────────────────────
# 2. IMAGE PREPROCESSING & DIAGNOSTICS
# ─────────────────────────────────────────────────────────────────────────────

def load_and_orient_image(image_bytes: bytes) -> Image.Image:
    """Loads image from raw bytes and applies EXIF orientation correction."""
    img = Image.open(io.BytesIO(image_bytes))
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def smart_resize(img: Image.Image, max_dim: int = 1600) -> Image.Image:
    """Resizes image if max dimension exceeds max_dim, preserving aspect ratio."""
    w, h = img.size
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        new_w, new_h = int(w * scale), int(h * scale)
        return img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    return img


def measure_image_quality(img: Image.Image) -> Dict[str, Any]:
    """Calculates diagnostics: dimensions, blur (Laplacian variance), contrast, and brightness."""
    w, h = img.size
    diagnostics = {
        "width": w,
        "height": h,
        "blur_score": 100.0,
        "brightness": 128.0,
        "contrast": 50.0,
        "is_blurry": False,
        "is_dark": False,
        "is_overexposed": False,
    }

    if HAS_OPENCV:
        try:
            np_img = np.array(img)
            gray = cv2.cvtColor(np_img, cv2.COLOR_RGB2GRAY)
            # Blur detection using Laplacian variance
            lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            brightness = float(np.mean(gray))
            contrast = float(np.std(gray))

            diagnostics["blur_score"] = round(lap_var, 2)
            diagnostics["brightness"] = round(brightness, 2)
            diagnostics["contrast"] = round(contrast, 2)
            diagnostics["is_blurry"] = lap_var < 70.0  # Threshold for obvious blur
            diagnostics["is_dark"] = brightness < 40.0
            diagnostics["is_overexposed"] = brightness > 220.0
        except Exception:
            pass

    return diagnostics


def generate_image_variants(img: Image.Image) -> List[Tuple[str, Image.Image]]:
    """Generates preprocessing image variants for OCR."""
    variants = []

    # Variant A: Normalized Original (Resized)
    variants.append(("original", img))

    if HAS_OPENCV:
        try:
            np_img = np.array(img)
            gray = cv2.cvtColor(np_img, cv2.COLOR_RGB2GRAY)

            # Variant B: Grayscale + CLAHE + Sharpening (Best for low light & glare)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            enhanced_gray = clahe.apply(gray)
            kernel = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]], dtype=np.float32)
            sharpened = cv2.filter2D(enhanced_gray, -1, kernel)
            variants.append(("clahe_sharpened", Image.fromarray(sharpened)))

            # Variant C: Adaptive Thresholding (Best for low-contrast text)
            thresh = cv2.adaptiveThreshold(
                enhanced_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY, 11, 2
            )
            variants.append(("adaptive_threshold", Image.fromarray(thresh)))

            # Variant D: Contrast Boosted + Denoised
            contrast_img = cv2.convertScaleAbs(gray, alpha=1.3, beta=10)
            denoised = cv2.fastNlMeansDenoising(contrast_img, h=10)
            variants.append(("denoised_contrast", Image.fromarray(denoised)))

        except Exception as e:
            print(f"[image_processor] OpenCV variant generation error: {e}")
            # Fallback PIL variant if OpenCV fails
            grayscale = ImageOps.grayscale(img)
            enhancer = ImageEnhance.Contrast(grayscale)
            contrast_pil = enhancer.enhance(1.5)
            variants.append(("pil_contrast", contrast_pil))
    else:
        # Pure PIL Variants
        grayscale = ImageOps.grayscale(img)
        enhancer = ImageEnhance.Contrast(grayscale)
        contrast_pil = enhancer.enhance(1.6)
        sharpened_pil = contrast_pil.filter(ImageFilter.SHARPEN)
        variants.append(("pil_contrast_sharpened", sharpened_pil))

    return variants


# ─────────────────────────────────────────────────────────────────────────────
# 3. OCR EXECUTION & AVAILABILITY CHECK
# ─────────────────────────────────────────────────────────────────────────────

def is_tesseract_available() -> bool:
    """Safely checks if pytesseract module and native Tesseract executable are present."""
    if not HAS_PYTESSERACT:
        return False
    try:
        _ = pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def run_ocr_on_variant(img: Image.Image) -> Dict[str, Any]:
    """Runs Tesseract OCR on a single image variant and returns structured text lines."""
    if not is_tesseract_available():
        return {"available": False, "lines": [], "raw_text": ""}

    try:
        # psm 6 or 11 works well for product label layouts
        data = pytesseract.image_to_data(
            img,
            config="--psm 6",
            output_type=Output.DICT
        )

        lines_dict: Dict[int, List[Dict[str, Any]]] = {}
        n_boxes = len(data["text"])

        for i in range(n_boxes):
            text = str(data["text"][i]).strip()
            conf = float(data["conf"][i])
            if text and conf > 15:  # Filter out low-confidence OCR noise
                line_num = data["line_num"][i]
                item = {
                    "text": text,
                    "conf": conf,
                    "top": data["top"][i],
                    "left": data["left"][i],
                    "height": data["height"][i],
                    "width": data["width"][i]
                }
                if line_num not in lines_dict:
                    lines_dict[line_num] = []
                lines_dict[line_num].append(item)

        structured_lines = []
        full_text_lines = []

        for line_num in sorted(lines_dict.keys()):
            words = lines_dict[line_num]
            line_str = " ".join([w["text"] for w in words])
            avg_conf = sum([w["conf"] for w in words]) / len(words)
            min_top = min([w["top"] for w in words])
            avg_height = sum([w["height"] for w in words]) / len(words)

            structured_lines.append({
                "text": line_str,
                "conf": round(avg_conf, 2),
                "top": min_top,
                "height": round(avg_height, 2)
            })
            full_text_lines.append(line_str)

        raw_text = "\n".join(full_text_lines)

        return {
            "available": True,
            "lines": structured_lines,
            "raw_text": raw_text
        }
    except Exception as e:
        print(f"[image_processor] Tesseract execution exception: {e}")
        return {"available": False, "lines": [], "raw_text": ""}


# ─────────────────────────────────────────────────────────────────────────────
# 4. OCR NOISE FILTERING & PARSING
# ─────────────────────────────────────────────────────────────────────────────

def is_noise_line(line_text: str) -> bool:
    """Returns True if the line is identified as ingredient list, directions, warnings, skin-types, or mfg data."""
    text = line_text.strip()
    if not text:
        return True

    # Check structural keywords
    if INGREDIENTS_KEYWORD_PATTERN.search(text):
        return True
    if INGREDIENT_ITEMS_PATTERN.search(text):
        return True
    if DIRECTIONS_PATTERN.search(text):
        return True
    if WARNINGS_PATTERN.search(text):
        return True
    if SKIN_TYPES_PATTERN.search(text):
        return True
    if MARKETING_CLAIMS_PATTERN.search(text):
        return True
    if MFG_PATTERN.search(text):
        return True
    if VOLUME_ONLY_PATTERN.match(text):
        return True

    # Ignore lines that are pure barcodes/numbers or short random symbols
    if re.match(r'^[\d\s\-\:\.\,\/\\\%]+$', text) and not re.search(r'spf|pa', text, re.I):
        return True

    return False


def clean_volume_and_promotions(text: str) -> str:
    """Strips net weight/volume (e.g. 118 ml, 4 fl oz) and promotional slogans from line."""
    cleaned = re.sub(r'\b\d+(\.\d+)?\s*(ml|g|gm|kg|fl\s*oz|oz|l)\b', '', text, flags=re.IGNORECASE)
    cleaned = re.sub(r'\b(net\s*wt|net\s*vol|pack\s*of\s*\d+|for\s+normal\s+to\s+dry\s+skin|all\s+skin\s+types)\b', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned


# ─────────────────────────────────────────────────────────────────────────────
# 5. BRAND & PRODUCT NAME EXTRACTION
# ─────────────────────────────────────────────────────────────────────────────

def detect_brand(text_lines: List[Dict[str, Any]], known_brands: set) -> Tuple[str, float]:
    """Detects brand name from OCR lines matching known brand database or brand patterns."""
    best_brand = ""
    best_score = 0.0

    full_text = " ".join([l["text"] for l in text_lines]).lower()

    # Exact or substring match in known brands
    for brand in sorted(known_brands, key=lambda x: len(x), reverse=True):
        pattern = r'\b' + re.escape(brand) + r'\b'
        if re.search(pattern, full_text, re.IGNORECASE):
            # Formally format brand name (Title case or standard casing)
            formatted_brand = brand.title()
            if brand.lower() in {"o3+", "cosrx", "l'oreal", "la roche-posay", "dr."}:
                formatted_brand = brand.upper() if brand in {"cosrx"} else brand.title()
            return formatted_brand, 1.0

    # Pattern based fallback: Check first 3 lines for standalone prominent brand word
    for line in text_lines[:4]:
        words = line["text"].split()
        if len(words) <= 3:
            w_clean = line["text"].strip()
            if len(w_clean) >= 3 and not is_noise_line(w_clean):
                if w_clean.isupper() or w_clean.istitle():
                    return w_clean.title(), 0.70

    return "Unknown", 0.0


def extract_product_name_candidate(
    text_lines: List[Dict[str, Any]],
    detected_brand: str
) -> Tuple[str, float]:
    """
    Extracts candidate product title using line location, title casing,
    category keywords, and brand proximity.
    """
    candidates = []

    clean_brand = detected_brand.lower().replace("'", "").strip()

    for idx, line_obj in enumerate(text_lines):
        raw_line = line_obj["text"].strip()
        if is_noise_line(raw_line):
            continue

        line = clean_volume_and_promotions(raw_line)
        if not line or len(line) < 3:
            continue

        # Skip line if it's identical to the brand name alone
        if clean_brand and clean_brand in line.lower() and len(line.lower().replace(clean_brand, "").strip()) < 2:
            continue

        # Remove brand name prefix if included in line
        if clean_brand and line.lower().startswith(clean_brand):
            line = line[len(clean_brand):].strip()
            if line.startswith("-") or line.startswith(":"):
                line = line[1:].strip()

        if not line:
            continue

        score = 0.0

        # Position signal: top 60% of image gets higher priority
        top_pos = line_obj.get("top", 500)
        if top_pos < 600:
            score += 0.25

        # Font height signal: larger text lines are given priority
        height = line_obj.get("height", 20)
        if height > 25:
            score += 0.20

        # Category keyword signal
        has_category = any(cat in line.lower() for cat in SKINCARE_CATEGORIES)
        if has_category:
            score += 0.40

        # Meaningful variant signal
        has_variant = any(var in line.lower() for var in MEANINGFUL_VARIANTS)
        if has_variant:
            score += 0.20

        # Title Case or ALL CAPS signal
        if line.istitle() or line.isupper():
            score += 0.15

        candidates.append((line, score, idx))

    if not candidates:
        return "", 0.0

    # Sort candidates by highest score, then by vertical line index (top-to-bottom)
    candidates.sort(key=lambda c: (c[1], -c[2]), reverse=True)
    best_candidate_str, best_score, _ = candidates[0]

    # Format title cleanly
    formatted_name = best_candidate_str.strip()
    if formatted_name.isupper():
        formatted_name = formatted_name.title()

    return formatted_name, min(round(best_score, 2), 1.0)


# ─────────────────────────────────────────────────────────────────────────────
# 6. PRODUCT NORMALIZATION & CONFIDENCE SCORE
# ─────────────────────────────────────────────────────────────────────────────

def normalize_product_identifiers(brand: str, product_name: str) -> Dict[str, str]:
    """Generates display values and clean normalized search string."""
    clean_b = brand.strip()
    clean_p = product_name.strip()

    if clean_b.lower() == "unknown":
        clean_b = ""

    norm_str = f"{clean_b} {clean_p}".strip().lower()
    norm_str = re.sub(r'[^\w\s]', '', norm_str)
    norm_str = re.sub(r'\s+', ' ', norm_str).strip()

    return {
        "brand": clean_b if clean_b else "Unknown",
        "product_name": clean_p if clean_p else "Unknown",
        "normalized_name": norm_str
    }


def calculate_identification_confidence(
    ocr_lines: List[Dict[str, Any]],
    brand_score: float,
    product_score: float,
    ocr_available: bool,
    image_quality: Dict[str, Any]
) -> Tuple[float, str]:
    """Calculates overall confidence numeric score (0.0 to 1.0) and level (HIGH/MEDIUM/LOW)."""
    if not ocr_available or not ocr_lines:
        return 0.0, "LOW"

    avg_ocr_conf = (sum([l["conf"] for l in ocr_lines]) / len(ocr_lines)) / 100.0 if ocr_lines else 0.0

    # Weight factors
    overall = (
        0.20 * avg_ocr_conf +
        0.40 * brand_score +
        0.40 * product_score
    )

    # Strict Cap: If brand is unknown (brand_score < 0.7) OR product candidate is weak (product_score < 0.5),
    # overall confidence CANNOT be HIGH.
    if brand_score < 0.7 or product_score < 0.5:
        overall = min(overall, 0.65)

    # Penalize for blurry or severe dark image
    if image_quality.get("is_blurry", False):
        overall *= 0.75
    if image_quality.get("is_dark", False):
        overall *= 0.85

    overall_score = round(min(max(overall, 0.0), 1.0), 2)

    if overall_score >= 0.75:
        level = "HIGH"
    elif overall_score >= 0.50:
        level = "MEDIUM"
    else:
        level = "LOW"

    return overall_score, level


# ─────────────────────────────────────────────────────────────────────────────
# 7. MAIN INTEGRATED ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def process_product_image(image_bytes: bytes) -> Dict[str, Any]:
    """
    Main pipeline entry point:
    1. EXIF orientation correction & resizing
    2. Quality metrics calculation
    3. Multi-variant generation
    4. Multi-variant OCR extraction
    5. Brand detection & candidate extraction
    6. Confidence calculation & normalization
    """
    # 1. Load & EXIF orient
    img = load_and_orient_image(image_bytes)
    img_resized = smart_resize(img, max_dim=1600)

    # 2. Diagnostics
    quality = measure_image_quality(img_resized)

    # 3. Variants
    variants = generate_image_variants(img_resized)

    ocr_available = is_tesseract_available()
    all_lines: List[Dict[str, Any]] = []
    raw_texts = []

    # 4. Run OCR over variants
    if ocr_available:
        for name, var_img in variants:
            res = run_ocr_on_variant(var_img)
            if res.get("available") and res.get("lines"):
                all_lines.extend(res["lines"])
                raw_texts.append(f"--- Variant: {name} ---\n" + res.get("raw_text", ""))

    # Deduplicate lines while keeping order
    seen = set()
    unique_lines = []
    for line_obj in all_lines:
        txt = line_obj["text"].lower().strip()
        if txt not in seen:
            seen.add(txt)
            unique_lines.append(line_obj)

    # 5. Dataset & Brand Detection
    known_brands = get_known_brands()
    brand, brand_score = detect_brand(unique_lines, known_brands)

    # 6. Product Name Extraction
    product_name, product_score = extract_product_name_candidate(unique_lines, brand)

    # 7. Confidence & Normalization
    conf_score, conf_level = calculate_identification_confidence(
        unique_lines, brand_score, product_score, ocr_available, quality
    )

    normalized_info = normalize_product_identifiers(brand, product_name)

    return {
        "ocr_available": ocr_available,
        "image_size": f"{quality['width']}x{quality['height']}",
        "image_quality": quality,
        "raw_ocr_text": "\n".join(raw_texts),
        "extracted_brand": normalized_info["brand"],
        "extracted_product": normalized_info["product_name"],
        "normalized_name": normalized_info["normalized_name"],
        "confidence_score": conf_score,
        "confidence_level": conf_level,
        "best_variant_image": variants[0][1] if variants else img_resized
    }

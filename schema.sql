-- Supabase PostgreSQL Schema for Product Rates AI

CREATE TABLE IF NOT EXISTS products (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Canonical Normalized Keys & Search Indices
    normalized_key TEXT NOT NULL UNIQUE,          -- e.g. "cetaphil:gentle_skin_cleanser"
    brand TEXT NOT NULL,                          -- e.g. "Cetaphil"
    product_name TEXT NOT NULL,                   -- e.g. "Gentle Skin Cleanser"
    normalized_name TEXT NOT NULL,                -- e.g. "cetaphil gentle skin cleanser"

    -- Categorization & Rating
    category TEXT,                                -- e.g. "Face Cleanser"
    overall_rating NUMERIC(3, 1),                 -- e.g. 8.5
    buy_recommendation TEXT,                      -- "Yes" | "Maybe" | "No"
    quick_summary TEXT,                           -- 2-3 sentence summary

    -- Key Structured Fields
    best_for JSONB DEFAULT '[]'::jsonb,
    not_recommended_for JSONB DEFAULT '[]'::jsonb,
    pros JSONB DEFAULT '[]'::jsonb,
    cons JSONB DEFAULT '[]'::jsonb,
    good_points JSONB DEFAULT '[]'::jsonb,
    things_to_know JSONB DEFAULT '[]'::jsonb,

    skin_types JSONB NOT NULL DEFAULT '{}'::jsonb,
    contains JSONB NOT NULL DEFAULT '{}'::jsonb,

    -- Ingredients Breakdown
    ingredients JSONB NOT NULL DEFAULT '[]'::jsonb,
    ingredients_to_watch JSONB NOT NULL DEFAULT '[]'::jsonb,
    hero_ingredients JSONB NOT NULL DEFAULT '[]'::jsonb,
    possible_allergens JSONB DEFAULT '[]'::jsonb,

    -- Safety & Verdict
    pregnancy TEXT,
    safe_for_children TEXT,
    daily_use TEXT,
    final_verdict TEXT,
    confidence INT DEFAULT 0,

    -- Full Stored Analysis JSON (for 100% fidelity frontend reproduction)
    analysis_json JSONB NOT NULL,

    -- Tracking & Audit
    scan_count INT DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indices for sub-millisecond lookup
CREATE INDEX IF NOT EXISTS idx_products_normalized_name ON products(normalized_name);
CREATE INDEX IF NOT EXISTS idx_products_brand ON products(LOWER(brand));

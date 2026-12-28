# MarginLens — Ecommerce Profit Margin, Fee & Break-Even ROAS Calculator Suite

A fast, zero-dependency, privacy-first static web app that generates **81 SEO-ready calculator & guide pages** covering 8 major selling platforms and 8 product niches, plus a side-by-side platform comparator, break-even ROAS planner, and freelance rate calculator.

## Quick Start (Local Preview)

No `npm install` or Node runtime required — only Python 3!

```bash
# 1. Build all 81 static pages into dist/
python3 build.py

# 2. Serve locally
python3 -m http.server 8000 --directory dist
```

Open `http://localhost:8000` in your browser.
Append `?adpreview=1` to any URL to inspect optional AdSense placement slots without enabling ads.

## Project Structure

- `build.py` — Zero-dependency static site & programmatic SEO generator (`sitemap.xml`, `robots.txt`, `ads.txt`, JSON-LD schema)
- `src/config/monetization.json` — Single config for domain, email, AdSense IDs, affiliate links, and sponsor banner
- `src/data/platforms.json` — Verified 2026 fee models for Shopify Basic, Etsy, Amazon FBA, TikTok Shop, eBay, WooCommerce, Gumroad, and Stripe Direct
- `src/data/niches.json` — Benchmarks for Apparel, Jewelry, Beauty, Supplements, Electronics, Home Goods, Handmade & POD, and Digital Products
- `src/assets/` — Design system (`styles.css`), client-side engine (`calculator.js`), and brand mark (`favicon.svg`)
- `PASSIVE_INCOME_BLUEPRINT.md` — Research rationale, monetization playbook, deployment guide, and legal checklist
- `dist/` — Deployable static site output

## Deploy Free (Cloudflare Pages / Netlify / Vercel)

- **Build command:** `python3 build.py`
- **Publish / Output directory:** `dist`
